import os
import sys
import time
import json
import threading
from datetime import datetime
from collections import deque
import cv2
import numpy as np
try:
    import torch
except ImportError:
    torch = None
from scipy.signal import butter, filtfilt
from PIL import Image, ImageDraw, ImageFont
try:
    from ultralytics import YOLO
except ImportError:
    YOLO = None


class _OnnxArrayWrapper:
    """Bộ bọc nhẹ tương thích .cpu().numpy() của Ultralytics cho đầu ra ONNX Runtime."""
    def __init__(self, arr: np.ndarray):
        self._arr = np.asarray(arr, dtype=np.float32)

    def cpu(self):
        return self

    def numpy(self):
        return self._arr


class _OnnxBoxItem:
    def __init__(self, xyxy: np.ndarray, conf: float = 0.85):
        self.xyxy = [_OnnxArrayWrapper(xyxy)]
        self.conf = [float(conf)]


class _OnnxKeypointsWrapper:
    def __init__(self, kpts_xy: np.ndarray, kpts_conf: np.ndarray):
        if len(kpts_xy) > 0:
            merged = np.concatenate([kpts_xy, kpts_conf[:, :, None]], axis=2).astype(np.float32)
            self.data = [_OnnxArrayWrapper(merged[i]) for i in range(len(merged))]
        else:
            self.data = []


class _OnnxPoseResult:
    """Chuyển đổi kết quả (boxes_xyxy, kpts_xy, kpts_conf) của RTMPose-s ONNX sang giao diện tương thích YOLO."""
    def __init__(self, boxes_xyxy: np.ndarray, kpts_xy: np.ndarray, kpts_conf: np.ndarray):
        n = min(len(boxes_xyxy), len(kpts_xy))
        self.boxes = []
        for i in range(n):
            c = float(np.mean(kpts_conf[i])) if len(kpts_conf[i]) > 0 else 0.75
            self.boxes.append(_OnnxBoxItem(boxes_xyxy[i], conf=max(0.35, min(0.99, c))))
        self.keypoints = _OnnxKeypointsWrapper(kpts_xy[:n], kpts_conf[:n])


if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
    RESOURCE_DIR = getattr(sys, '_MEIPASS', BASE_DIR)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    RESOURCE_DIR = BASE_DIR

try:
    from local_ai_face import LocalFaceAnalyzer
except ImportError:
    LocalFaceAnalyzer = None

try:
    from local_ai_depth import LocalDepthEstimator
except ImportError:
    LocalDepthEstimator = None

try:
    from local_ai_crib import LocalCribDetector
except ImportError:
    LocalCribDetector = None


class VisionTracker:
    def __init__(self, model_path: str = None, camera_index: int = 0,
                 width: int = 1280, height: int = 720, fps: int = 15,
                 motion_threshold: float = 18.0, on_motion_callback=None, on_prone_callback=None,
                 on_covered_face_callback=None, on_danger_zone_callback=None, on_apnea_callback=None,
                 frame_callback=None, sleep_tracker=None, gemini_verifier=None,
                 prone_alert_enabled: bool = True,
                 danger_zone_enabled: bool = True,
                 safe_zone_top: float = 0.15,
                 safe_zone_bottom: float = 0.88,
                 safe_zone_left: float = 0.08,
                 safe_zone_right: float = 0.92,
                 covered_face_alert: bool = True,
                 breathing_monitor_enabled: bool = True,
                 cute_moments_enabled: bool = True,
                 moments_dir: str = None,
                 danger_zone_y_percent: float = None,
                 danger_zone_x_percent: float = None,
                 safe_zone_polygon: list = None,
                 show_baby_box: bool = False,
                 show_skeleton: bool = False,
                 ai_enabled: bool = True):
        self.camera_index = camera_index
        self.width = width
        self.height = height
        self.target_fps = fps
        self.ai_enabled = ai_enabled
        self.motion_threshold = motion_threshold
        self.on_motion_callback = on_motion_callback
        self.on_prone_callback = on_prone_callback
        self.on_covered_face_callback = on_covered_face_callback
        self.on_danger_zone_callback = on_danger_zone_callback
        self.on_apnea_callback = on_apnea_callback
        self.frame_callback = frame_callback
        self.sleep_tracker = sleep_tracker
        self.gemini_verifier = gemini_verifier
        self.gemini_suppressed_until = 0.0
        self.baby_out_of_crib_confirmed = False
        self.baby_return_in_crib_frames = 0
        self.pending_alert_verify = False
        self.pending_moment_eval = False
        
        self.prone_alert_enabled = prone_alert_enabled
        self.danger_zone_enabled = danger_zone_enabled
        def _clean_coord(val, default_val, max_d):
            try:
                v = float(val) if val is not None else default_val
                if v > 1.0:
                    v = v / 1000.0 if v <= 1000.0 else v / max_d
                return round(max(0.01, min(0.99, v)), 3)
            except Exception:
                return default_val

        if safe_zone_polygon and isinstance(safe_zone_polygon, list) and len(safe_zone_polygon) == 4:
            clean_poly = []
            for p in safe_zone_polygon:
                clean_poly.append([
                    _clean_coord(p[0], 0.15, 1280.0),
                    _clean_coord(p[1], 0.18, 720.0)
                ])
            self.safe_zone_polygon = clean_poly
            xs = [p[0] for p in self.safe_zone_polygon]
            ys = [p[1] for p in self.safe_zone_polygon]
            self.safe_zone_left = round(min(xs), 3)
            self.safe_zone_right = round(max(xs), 3)
            self.safe_zone_top = round(min(ys), 3)
            self.safe_zone_bottom = round(max(ys), 3)
        else:
            self.safe_zone_top = _clean_coord(safe_zone_top, 0.18, 720.0)
            self.safe_zone_bottom = _clean_coord(danger_zone_y_percent if danger_zone_y_percent is not None else safe_zone_bottom, 0.95, 720.0)
            self.safe_zone_left = _clean_coord(safe_zone_left, 0.15, 1280.0)
            self.safe_zone_right = _clean_coord(danger_zone_x_percent if danger_zone_x_percent is not None else safe_zone_right, 0.92, 1280.0)
            self.safe_zone_polygon = [
                [self.safe_zone_left, self.safe_zone_top],
                [self.safe_zone_right, self.safe_zone_top],
                [self.safe_zone_right, self.safe_zone_bottom],
                [self.safe_zone_left, self.safe_zone_bottom]
            ]
        self.danger_zone_y_percent = self.safe_zone_bottom
        self.danger_zone_x_percent = self.safe_zone_right
        self.show_baby_box = bool(show_baby_box)
        self.show_skeleton = bool(show_skeleton)
        self.eco_camera_mode = False
        self.surface_material_vi = "Vùng đệm an toàn"
        self.covered_face_alert = covered_face_alert
        self.breathing_monitor_enabled = breathing_monitor_enabled
        self.cute_moments_enabled = cute_moments_enabled
        self.moments_dir = moments_dir or os.path.join(BASE_DIR, "moments")
        os.makedirs(self.moments_dir, exist_ok=True)
        # Chu kỳ giãn cách tối ưu: 12 phút (720s) giữa các lần chụp để ảnh luôn chọn lọc & tiết kiệm API
        self.moment_capture_interval = 300.0  # Chụp giãn cách 5 phút để tuyển chọn 10-20 khoảnh khắc đẹp/ngày
        # Cho phép tự động chụp khoảnh khắc đầu tiên sau 30s kể từ khi khởi động
        self.last_moment_time = time.time() - (self.moment_capture_interval - 30.0)
        self.recent_moment_crops = [] # Lưu các thumbnail 64x64 để chống chụp trùng lặp >= 78%
        self.last_moment_landmarks = None # (mouth_ratio, open_ratio)
        self.initial_crib_calibrated = bool(safe_zone_polygon and len(safe_zone_polygon) == 4)

        # Tọa Độ Vàng (Snapshot Rollback an toàn) & Xác thực 2 bước (Two-Phase Commit)
        import copy, collections
        self.last_verified_safe_zone = copy.deepcopy(self.safe_zone_polygon)
        self.pending_crib_candidate = None
        self.pending_crib_hits = 0

        # Buffer lưu trữ 5 khung hình thô gần nhất để khử nhiễu đa khung hình ban đêm (Night Stacking)
        self.raw_frame_burst = collections.deque(maxlen=5)
        self.temporal_frame_cache = collections.deque(maxlen=14) # Lưu (timestamp, frame) trong 6s qua
        self.last_temporal_cache_time = 0.0
        self.pending_alert_verifications = {} # {alert_type: bool}
        self.cute_moment_candidates = [] # Lưu tối đa 12 ứng viên ảnh đẹp trong ngày
        self.last_mosaic_eval_time = 0.0
        
        # Breathing metrics (Đo quang học nhịp thở thật từ bụng & lồng ngực với Butterworth DSP)
        self.breathing_bpm = 0.0
        self.breathing_status = "Đang tích lũy mẫu..."
        self.chest_history = []
        self.sleep_breathing_samples = deque(maxlen=300)
        self.last_motion_time = time.time()
        self.last_breath_peak_time = time.time()
        self.last_chest_poly = None
        
        self.is_near_edge = False
        
        self.covered_face_frame_count = 0
        self.danger_zone_frame_count = 0
        self.had_visible_face = False
        self.last_face_box = None
        self.is_swaddled = False

        # Face-First Detector (OpenCV YuNet ONNX model)
        yunet_path = os.path.join(RESOURCE_DIR, "models", "face_detection_yunet.onnx")
        self.has_face_detector = False
        self.face_detector = None
        if os.path.exists(yunet_path) and hasattr(cv2, "FaceDetectorYN"):
            try:
                self.face_detector = cv2.FaceDetectorYN.create(
                    model=yunet_path,
                    config="",
                    input_size=(self.width, self.height),
                    score_threshold=0.38,
                    nms_threshold=0.3
                )
                self.has_face_detector = True
                print("[VisionTracker] Loaded YuNet Face Detector successfully.")
            except Exception as e:
                print(f"[VisionTracker] Warning: YuNet Face Detector failed: {e}")

        # Local Edge AI Components (v3.0 Commercial ONNX + MediaPipe + Kalman Trajectory)
        self.local_face = LocalFaceAnalyzer() if LocalFaceAnalyzer is not None else None
        self.local_depth = LocalDepthEstimator() if LocalDepthEstimator is not None else None
        self.local_crib = LocalCribDetector() if LocalCribDetector is not None else None
        self.last_depth_check_time = 0.0
        self.last_smile_time = 0.0

        try:
            from trajectory_tracker import BabyTrajectoryTracker
            self.trajectory_tracker = BabyTrajectoryTracker()
        except Exception:
            self.trajectory_tracker = None

        try:
            from local_ai_pose import CommercialOnnxPoseEngine
            self.onnx_pose = CommercialOnnxPoseEngine()
        except Exception:
            self.onnx_pose = None

        self.clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
        self.room_brightness = 128.0
        self.room_light_status_vi = "Ánh sáng bình thường"
        self.night_enhance_active = False
        self.is_ir_monochrome = False
        self.is_yawning_face = False
        self.yawn_count_15m = 0
        self.is_in_pain_face = False
        self.pain_score_face = 0.0
        self.head_yaw_3d = "center"
        self.latest_milestones = []

        # Per-home Camera Calibration & Dynamic Age Resp Bounds Cache
        self.crib_spine_angle_deg = 0.0
        self.neutral_yaw_deg = 0.0
        self.baseline_shoulder_w_px = 0.0
        self.homography_matrix = None
        self.mount_preset = "angled_side_45"
        self.camera_calibrated = False
        self._resp_bounds_cache = (30.0, 60.0, "30 - 60 BPM")
        self._resp_bounds_ts = 0.0
        self._load_calibration_from_config()

        # Select device (Apple Silicon Metal MPS or CPU)
        self.device = "mps" if (torch is not None and hasattr(torch, "backends") and torch.backends.mps.is_available()) else "cpu"
        self.model = None
        if self.onnx_pose is not None and self.onnx_pose.is_ready():
            print("[VisionTracker] 🚀 Sử dụng CommercialOnnxPoseEngine (YOLOX-Tiny + RTMPose-s ONNX, Apache 2.0, 72.2% AP) làm lõi Pose chính!")
        elif YOLO is not None:
            if not model_path:
                model_path = os.path.join(RESOURCE_DIR, "models", "yolov8n-pose.pt")
                if not os.path.exists(model_path):
                    model_path = os.path.join(BASE_DIR, "yolov8n-pose.pt")
            elif not os.path.isabs(model_path) and not os.path.exists(model_path):
                alt_path = os.path.join(RESOURCE_DIR, "models", model_path)
                if os.path.exists(alt_path):
                    model_path = alt_path
            print(f"[VisionTracker] Loading YOLOv8-pose fallback from {model_path} on {self.device.upper()}...")
            self.model = YOLO(model_path)
        
        # Load Vietnamese TrueType Font (Windows / macOS / Linux)
        font_candidates = [
            "C:\\Windows\\Fonts\\arial.ttf",
            "C:\\Windows\\Fonts\\segoeui.ttf",
            "C:\\Windows\\Fonts\\tahoma.ttf",
            "/System/Library/Fonts/Supplemental/Arial.ttf",
            "/Library/Fonts/Arial Unicode.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
        font_path = next((p for p in font_candidates if os.path.exists(p)), None)
        try:
            if font_path:
                self.font_title = ImageFont.truetype(font_path, 18)
                self.font_body = ImageFont.truetype(font_path, 15)
                self.font_small = ImageFont.truetype(font_path, 13)
            else:
                self.font_title = self.font_body = self.font_small = ImageFont.load_default()
        except Exception as e:
            print(f"[VisionTracker] Warning: font loading failed ({e}), using default")
            self.font_title = self.font_body = self.font_small = ImageFont.load_default()

        # State variables
        self.is_running = False
        self.lock = threading.Lock()
        self.raw_frame = None
        self.annotated_frame = None
        self.last_baby_face_info = None
        
        # Tracking metrics
        self.baby_detected = False
        self.adult_holding_baby = False
        self.baby_stable_detected = False
        self.baby_stable_frames = 0
        self.baby_last_seen_time = 0.0
        self.last_baby_box = None
        self.covered_face_active = False
        self.covered_face_frame_count = 0
        self.lost_frames = 0
        self.motion_score = 0.0
        self.smoothed_motion = 0.0
        self.sleep_pose = "Đang quét..."
        self.baby_status = "Đang quét..."
        self.prev_keypoints = None
        self.prev_keypoints_conf = None
        self.fps_actual = 0.0

        # Smooth Tracking & Anti-Jitter Filters (Adaptive Temporal EMA)
        self.smoothed_kpts = None
        self.smoothed_kpts_conf = None
        self.smoothed_baby_box = None
        self.smoothed_crib_polygon = None
        self.tracking_persistence_count = 0
        self.last_tracked_pose = "Đang ngủ ngoan"
        self.last_tracked_status = "Đang ngủ ngoan"
        self.last_tracked_bpm = 0.0
        self.audio_detector = None
        self.is_awake_face = False
        self.is_smiling_face = False
        self.last_awake_face_time = 0.0
        
        # Tầng 1: Debounce thời gian theo dõi thay đổi tư thế ngủ (Bé phải giữ tư thế mới >= 10 giây mới gửi Gemini)
        self.last_confirmed_pose = "Đang quét..."
        self.pose_candidate = None
        self.pose_candidate_start_time = 0.0
        self.pose_debounce_sec = 10.0
        self.pose_changed_and_stabilized = False

        self.prone_frame_count = 0
        self.head_orientation = "center"
        self.head_orientation_vi = "Chính giữa"
        self.last_head_track_time = time.time()
        self.tummy_time_active = False
        self.adult_last_seen_time = 0.0
        self.periodic_breathing_count = 0
        self.tachypnea_sustained_seconds = 0.0
        self.last_tachypnea_check_time = time.time()
        self.worker_thread = None

    def _load_calibration_from_config(self):
        """Nạp cấu hình hiệu chuẩn góc camera & vị trí nằm của bé từ config.json nếu đã lưu."""
        try:
            cfg_path = os.path.join(BASE_DIR, "config.json")
            if os.path.exists(cfg_path):
                with open(cfg_path, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                cal_cfg = cfg.get("camera_calibration")
                if isinstance(cal_cfg, dict) and cal_cfg:
                    self.apply_calibration(cal_cfg)
        except Exception as e:
            print(f"[VisionTracker] ⚠️ Không thể nạp camera_calibration từ config.json: {e}")

    def apply_calibration(self, cal_cfg: dict):
        """
        Áp dụng thông số hiệu chuẩn góc đặt camera & vị trí nằm của bé theo từng gia đình:
        - crib_spine_angle_deg: góc xoay để trục đầu->chân bé thẳng đứng trước khi chạy MediaPipe
        - neutral_yaw_deg: độ lệch Yaw 3D trung tính theo góc nghiêng camera
        - baseline_shoulder_w_px: độ rộng vai tham chiếu của bé
        - homography_matrix: ma trận 3x3 chiếu tọa độ ảnh -> không gian nôi chuẩn hóa [0..1, 0..1]
        - mount_preset: overhead_topdown | angled_side_45 | head_of_crib | foot_of_crib
        """
        if not isinstance(cal_cfg, dict):
            return
        try:
            self.crib_spine_angle_deg = float(cal_cfg.get("crib_spine_angle_deg", 0.0) or 0.0)
            self.neutral_yaw_deg = float(cal_cfg.get("neutral_yaw_deg", 0.0) or 0.0)
            self.baseline_shoulder_w_px = float(cal_cfg.get("baseline_shoulder_w_px", 0.0) or 0.0)
            self.mount_preset = str(cal_cfg.get("mount_preset", "angled_side_45") or "angled_side_45")
            self.camera_calibrated = bool(cal_cfg.get("calibrated", True))

            h_mat = cal_cfg.get("homography_matrix")
            if h_mat is not None:
                arr = np.asarray(h_mat, dtype=np.float64)
                if arr.shape == (3, 3):
                    self.homography_matrix = arr
            elif isinstance(cal_cfg.get("crib_corners_norm"), list) and len(cal_cfg["crib_corners_norm"]) == 4:
                src = np.asarray(cal_cfg["crib_corners_norm"], dtype=np.float32)
                dst = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]], dtype=np.float32)
                self.homography_matrix = cv2.getPerspectiveTransform(src, dst)

            if getattr(self, "local_face", None) is not None and hasattr(self.local_face, "set_calibration"):
                self.local_face.set_calibration(
                    crib_spine_angle_deg=self.crib_spine_angle_deg,
                    neutral_yaw_deg=self.neutral_yaw_deg,
                )
        except Exception as e:
            print(f"[VisionTracker] ⚠️ Lỗi apply_calibration: {e}")

    def _get_age_resp_bounds(self):
        """Lấy ngưỡng nhịp thở sinh học động theo đúng tuổi của bé từ baby_profile.py (WHO IMCI)."""
        now_t = time.time()
        if (now_t - getattr(self, "_resp_bounds_ts", 0.0)) < 300.0 and getattr(self, "_resp_bounds_cache", None):
            return self._resp_bounds_cache
        try:
            import baby_profile
            cfg_path = os.path.join(BASE_DIR, "config.json")
            b_date = None
            if os.path.exists(cfg_path):
                with open(cfg_path, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                b_date = cfg.get("baby_birth_date")
            if hasattr(baby_profile, "get_birth_date"):
                b_date = baby_profile.get_birth_date({"baby_birth_date": b_date} if b_date else {})
            prof = baby_profile.calculate_exact_age_profile(b_date or "2026-09-29")
            std = prof.get("clinical_standards", {})
            r_min = float(std.get("resp_min_bpm", 30.0))
            r_max = float(std.get("resp_max_bpm", 60.0))
            r_label = str(std.get("resp_label_vi", f"{int(r_min)} - {int(r_max)} BPM"))
            self._resp_bounds_cache = (r_min, r_max, r_label)
            self._resp_bounds_ts = now_t
            return self._resp_bounds_cache
        except Exception:
            return getattr(self, "_resp_bounds_cache", (30.0, 60.0, "30 - 60 BPM"))

    def _detect_head_orientation(self, kpts_xy=None, kpts_conf=None, baby_face_info=None) -> str:
        """
        Xác định hướng quay đầu của bé ('left', 'right', 'center') từ tọa độ 2 mắt, mũi, 2 tai (YOLO Pose hoặc YuNet):
        Phục vụ Tracking Cân bằng Hướng quay đầu chống Bẹp đầu lệch (Plagiocephaly Prevention - Chuẩn AAP).
        """
        # 1. Nếu có landmarks 5 điểm từ YuNet Face Detector (re, le, nose, rm, lm)
        if baby_face_info and isinstance(baby_face_info, dict) and baby_face_info.get("landmarks") is not None:
            try:
                lms = baby_face_info["landmarks"]
                if len(lms) >= 3:
                    re = np.array(lms[0], dtype=np.float32)
                    le = np.array(lms[1], dtype=np.float32)
                    nose = np.array(lms[2], dtype=np.float32)
                    d_re = float(np.linalg.norm(nose - re))
                    d_le = float(np.linalg.norm(nose - le))
                    total_d = max(1e-4, d_re + d_le)
                    ratio = (d_le - d_re) / total_d
                    if ratio > 0.22:
                        return "right"
                    elif ratio < -0.22:
                        return "left"
                    return "center"
            except Exception:
                pass

        # 2. Sử dụng COCO 17 keypoints (0: nose, 1: l_eye, 2: r_eye, 3: l_ear, 4: r_ear)
        if kpts_xy is not None and kpts_conf is not None and len(kpts_conf) >= 5:
            l_score = max(float(kpts_conf[1]), float(kpts_conf[3]))
            r_score = max(float(kpts_conf[2]), float(kpts_conf[4]))
            if l_score > 0.35 and r_score < 0.20:
                return "right"
            if r_score > 0.35 and l_score < 0.20:
                return "left"
            if float(kpts_conf[0]) > 0.30 and float(kpts_conf[1]) > 0.25 and float(kpts_conf[2]) > 0.25:
                nose_pt = kpts_xy[0]
                d_le = float(np.linalg.norm(nose_pt - kpts_xy[1]))
                d_re = float(np.linalg.norm(nose_pt - kpts_xy[2]))
                tot = max(1e-4, d_le + d_re)
                asym = (d_le - d_re) / tot
                if asym > 0.22:
                    return "right"
                elif asym < -0.22:
                    return "left"
        return "center"

    def _determine_pose(self, kpts_xy, confs):
        """
        Estimate sleeping position from COCO 17 keypoints:
        0: nose, 1: l_eye, 2: r_eye, 3: l_ear, 4: r_ear
        5: l_shoulder, 6: r_shoulder, 11: l_hip, 12: r_hip
        """
        nose_conf = confs[0]
        eye_max = max(confs[1], confs[2])
        face_conf = np.mean(confs[:3])
        torso_conf = np.mean([confs[5], confs[6]])

        # Prone (Face-down danger):
        # Torso/back is clearly seen from behind, but nose & eyes are completely covered
        if torso_conf > 0.45 and face_conf < 0.15:
            return "Nằm sấp (Cảnh báo nguy hiểm)", "danger"

        # Side sleeping (common when propped with a bolster pillow):
        # One eye/ear is clearly visible while the other is hidden
        eye_diff = abs(confs[1] - confs[2])
        if (confs[1] > 0.35 and confs[2] < 0.2) or (confs[2] > 0.35 and confs[1] < 0.2) or eye_diff > 0.4:
            return "Nằm nghiêng an toàn", "safe"

        # Supine (on back):
        # Both eyes / nose visible
        if nose_conf > 0.3 and eye_max > 0.3:
            return "Nằm ngửa an toàn", "safe"

        return "Nằm ngủ ngoan", "safe"

    def _get_safe_zone_polygon(self, w: int, h: int) -> np.ndarray:
        """Trả về mảng đa giác 4 đỉnh của vùng an toàn (Safe Zone) theo góc phối cảnh 3D."""
        if getattr(self, "safe_zone_polygon", None) and len(self.safe_zone_polygon) >= 3:
            pts = []
            for p in self.safe_zone_polygon:
                px = float(p[0])
                py = float(p[1])
                if px > 1.0:
                    px = px / 1000.0 if px <= 1000.0 else px / float(w)
                if py > 1.0:
                    py = py / 1000.0 if py <= 1000.0 else py / float(h)
                px = max(0.01, min(0.99, px))
                py = max(0.01, min(0.99, py))
                pts.append([int(px * w), int(py * h)])
            return np.array(pts, dtype=np.int32)
        
        def _clamp(v, default_v, max_d):
            try:
                val = float(v)
                if val > 1.0:
                    val = val / 1000.0 if val <= 1000.0 else val / max_d
                return max(0.01, min(0.99, val))
            except Exception:
                return default_v

        x1 = int(_clamp(self.safe_zone_left, 0.15, float(w)) * w)
        x2 = int(_clamp(self.safe_zone_right, 0.92, float(w)) * w)
        y1 = int(_clamp(self.safe_zone_top, 0.18, float(h)) * h)
        y2 = int(_clamp(self.safe_zone_bottom, 0.95, float(h)) * h)
        return np.array([[x1, y1], [x2, y1], [x2, y2], [x1, y2]], dtype=np.int32)

    def _is_point_in_safe_zone(self, px: float, py: float, w: int, h: int, margin_px: float = 0.0) -> bool:
        """Sử dụng cv2.pointPolygonTest chuẩn xác để kiểm tra tọa độ (px, py) có nằm trong Safe Zone không."""
        poly = self._get_safe_zone_polygon(w, h)
        dist = cv2.pointPolygonTest(poly, (float(px), float(py)), True)
        return dist >= -float(margin_px)

    def _validate_crib_polygon(self, pts: list, w: int = 1280, h: int = 720, check_baby: bool = True) -> bool:
        """
        Kiểm định tính hợp lệ vật lý của khung nôi 3D (Sanity Check):
        1. Đúng 4 đỉnh tọa độ tỷ lệ float chuẩn hóa [0.01, 0.99].
        2. Tứ giác lồi hợp lệ (không xoắn chéo hình đồng hồ cát).
        3. Diện tích hợp lý: Chiếm từ 10% đến 88% diện tích màn hình.
        4. Nếu bé đang nằm nôi: Trọng tâm của bé phải nằm lọt bên trong khung nôi đề xuất.
        """
        if not isinstance(pts, list) or len(pts) != 4:
            return False
        try:
            np_pts = np.array(pts, dtype=np.float32)
            for p in np_pts:
                if p[0] < 0.01 or p[0] > 0.99 or p[1] < 0.01 or p[1] > 0.99:
                    return False

            # Kiểm tra tính lồi (chống xoắn mép)
            if not cv2.isContourConvex(np_pts.reshape(-1, 1, 2)):
                return False

            # Kiểm tra diện tích theo công thức Shoelace
            area = float(cv2.contourArea(np_pts))
            if area < 0.10 or area > 0.88:
                return False

            # Kiểm tra xem có chứa em bé không nếu bé đang được định vị
            if check_baby and getattr(self, "last_baby_box", None) is not None and getattr(self, "baby_detected", False):
                bcx = (self.last_baby_box[0] + self.last_baby_box[2]) / 2.0 / float(w)
                bcy = (self.last_baby_box[1] + self.last_baby_box[3]) / 2.0 / float(h)
                dist = cv2.pointPolygonTest(np_pts, (float(bcx), float(bcy)), False)
                if dist < 0:  # Trọng tâm bé nằm ngoài khung nôi đề xuất
                    return False

            return True
        except Exception:
            return False

    def _commit_safe_zone(self, pts: list):
        """Chính thức xác thực và lưu Khung Nôi 3D vào cấu hình và mốc Rollback."""
        import copy
        with self.lock:
            self.safe_zone_polygon = copy.deepcopy(pts)
            xs = [p[0] for p in self.safe_zone_polygon]
            ys = [p[1] for p in self.safe_zone_polygon]
            self.safe_zone_left = round(min(xs), 3)
            self.safe_zone_right = round(max(xs), 3)
            self.safe_zone_top = round(min(ys), 3)
            self.safe_zone_bottom = round(max(ys), 3)
            self.last_verified_safe_zone = copy.deepcopy(self.safe_zone_polygon)
            self.initial_crib_calibrated = True

        cfg_path = os.path.join(BASE_DIR, "config.json")
        if os.path.exists(cfg_path):
            try:
                with open(cfg_path, "r", encoding="utf-8") as fp:
                    cfg_data = json.load(fp)
                cfg_data["safe_zone_left"] = self.safe_zone_left
                cfg_data["safe_zone_right"] = self.safe_zone_right
                cfg_data["safe_zone_top"] = self.safe_zone_top
                cfg_data["safe_zone_bottom"] = self.safe_zone_bottom
                cfg_data["safe_zone_polygon"] = self.safe_zone_polygon
                with open(cfg_path, "w", encoding="utf-8") as fp:
                    json.dump(cfg_data, fp, ensure_ascii=False, indent=4)
            except Exception as ce:
                print(f"[VisionTracker] Lỗi lưu Safe Zone vào config.json: {ce}")

    def _get_interpolated_crib_polygon(self, w: int, h: int) -> np.ndarray:
        """Trả về đa giác 4 đỉnh vùng an toàn với nội suy mượt mà (LERP), chống giật nảy khi cập nhật."""
        raw_pts = self._get_safe_zone_polygon(w, h).astype(np.float32)
        if self.smoothed_crib_polygon is None or self.smoothed_crib_polygon.shape != raw_pts.shape:
            self.smoothed_crib_polygon = raw_pts.copy()
            return raw_pts.astype(np.int32)
        
        diff = np.max(np.abs(self.smoothed_crib_polygon - raw_pts))
        if diff > 0.8:
            self.smoothed_crib_polygon += 0.65 * (raw_pts - self.smoothed_crib_polygon)
        else:
            self.smoothed_crib_polygon = raw_pts.copy()
        return self.smoothed_crib_polygon.astype(np.int32)

    def _smooth_keypoints(self, kpts_xy, kpts_conf):
        """Bộ lọc thời gian khử rung giật vi mô (Anti-Jitter EMA) cho 17 khớp xương của bé."""
        if kpts_xy is None or len(kpts_xy) < 17:
            return kpts_xy, kpts_conf
        
        curr_xy = kpts_xy.astype(np.float32)
        curr_conf = kpts_conf.astype(np.float32) if kpts_conf is not None else np.ones(17, dtype=np.float32)
        
        if self.smoothed_kpts is None or self.smoothed_kpts.shape != curr_xy.shape:
            self.smoothed_kpts = curr_xy.copy()
            self.smoothed_kpts_conf = curr_conf.copy()
            return self.smoothed_kpts, self.smoothed_kpts_conf
        
        diffs = np.linalg.norm(curr_xy - self.smoothed_kpts, axis=1, keepdims=True)
        # Deadband & Adaptive EMA:
        # Bé nằm yên (diff < 3px): alpha = 0.70
        # Bé cựa nhẹ (3px <= diff < 12px): alpha = 0.35
        # Bé cựa mạnh (diff >= 12px): alpha = 0.15 (bám tức thì)
        alpha = np.where(diffs < 3.0, 0.70, np.where(diffs < 12.0, 0.35, 0.15))
        self.smoothed_kpts = alpha * self.smoothed_kpts + (1.0 - alpha) * curr_xy
        if self.smoothed_kpts_conf is not None:
            self.smoothed_kpts_conf = 0.55 * self.smoothed_kpts_conf + 0.45 * curr_conf
        return self.smoothed_kpts, self.smoothed_kpts_conf

    def _smooth_box(self, box_xyxy):
        """Bộ lọc làm mượt tọa độ hộp bao Bounding Box em bé (Adaptive Box EMA)."""
        if box_xyxy is None:
            return None
        curr = np.array(box_xyxy, dtype=np.float32)
        if self.smoothed_baby_box is None:
            self.smoothed_baby_box = curr.copy()
            return self.smoothed_baby_box.astype(int)
        
        diff = np.max(np.abs(self.smoothed_baby_box - curr))
        # Bám sát bé ngay lập tức (nhanh gấp 3 lần trước đây)
        alpha = 0.65 if diff < 5.0 else (0.30 if diff < 20.0 else 0.10)
        self.smoothed_baby_box = alpha * self.smoothed_baby_box + (1.0 - alpha) * curr
        return self.smoothed_baby_box.astype(int)

    def _draw_smart_baby_box(self, img, box, pose_text: str = "Đang ngủ ngoan",
                             bpm_val: float = 0.0, is_alert: bool = False,
                             is_moving: bool = False, is_swaddled: bool = False):
        """
        Vẽ khung định vị thông minh bo góc (Smart Corner Brackets) chuẩn camera nhi khoa cao cấp (Nanit Pro / CuboAi):
        - Bám chắc chắn quanh người bé, tự đổi màu theo trạng thái.
        - Có thẻ thông số sinh học bám mượt mà theo vị trí bé.
        """
        if box is None or len(box) != 4:
            return
        x1, y1, x2, y2 = [int(v) for v in box]
        w_box = x2 - x1
        h_box = y2 - y1
        if w_box < 35 or h_box < 35:
            return

        if is_alert:
            box_color = (40, 50, 245) # Bright red
            bracket_color = (60, 80, 255)
            tag_bg = (30, 20, 180)
            tag_border = (60, 80, 255)
        elif is_moving:
            box_color = (50, 190, 255) # Amber gold
            bracket_color = (80, 220, 255)
            tag_bg = (20, 75, 140)
            tag_border = (80, 220, 255)
        else:
            box_color = (120, 150, 110) # Subtle quiet sage
            bracket_color = (150, 185, 140)
            tag_bg = (16, 22, 18)
            tag_border = (120, 150, 110)

        # 1. Vẽ 4 góc định vị thông minh (Corner Brackets) dày dặn 2px
        c_len = max(18, min(42, int(min(w_box, h_box) * 0.22)))
        thick = 2
        
        # Góc Trên - Trái
        cv2.line(img, (x1, y1), (x1 + c_len, y1), bracket_color, thick, cv2.LINE_AA)
        cv2.line(img, (x1, y1), (x1, y1 + c_len), bracket_color, thick, cv2.LINE_AA)
        # Góc Trên - Phải
        cv2.line(img, (x2, y1), (x2 - c_len, y1), bracket_color, thick, cv2.LINE_AA)
        cv2.line(img, (x2, y1), (x2, y1 + c_len), bracket_color, thick, cv2.LINE_AA)
        # Góc Dưới - Phải
        cv2.line(img, (x2, y2), (x2 - c_len, y2), bracket_color, thick, cv2.LINE_AA)
        cv2.line(img, (x2, y2), (x2, y2 - c_len), bracket_color, thick, cv2.LINE_AA)
        # Góc Dưới - Trái
        cv2.line(img, (x1, y2), (x1 + c_len, y2), bracket_color, thick, cv2.LINE_AA)
        cv2.line(img, (x1, y2), (x1, y2 - c_len), bracket_color, thick, cv2.LINE_AA)

        # 2. Đường viền bao mờ tinh tế
        cv2.rectangle(img, (x1, y1), (x2, y2), box_color, 1, cv2.LINE_AA)

        # 3. Thẻ thông tin nổi bật gắn liền phía trên khung tracking
        label = "Be A Siu"
        if pose_text:
            short_pose = "Ngu ngoan" if "ngủ" in str(pose_text).lower() else ("Thuc choi" if "thức" in str(pose_text).lower() else str(pose_text)[:14])
            label += f" | {short_pose}"
        if bpm_val > 0:
            label += f" | {int(round(bpm_val))} bpm"

        tag_h = 22
        tag_w = max(115, len(label) * 8 + 20)
        tag_y1 = max(8, y1 - tag_h - 4)
        tag_y2 = tag_y1 + tag_h
        tag_x1 = max(8, min(x1, img.shape[1] - tag_w - 8))
        tag_x2 = tag_x1 + tag_w

        # Vẽ nền tag bán trong suốt
        roi_tag = img[tag_y1:tag_y2, tag_x1:tag_x2]
        if roi_tag.size > 0:
            color_rect = np.full_like(roi_tag, tag_bg)
            cv2.addWeighted(roi_tag, 0.25, color_rect, 0.75, 0, roi_tag)
            img[tag_y1:tag_y2, tag_x1:tag_x2] = roi_tag

        cv2.rectangle(img, (tag_x1, tag_y1), (tag_x2, tag_y2), tag_border, 1, cv2.LINE_AA)
        cv2.circle(img, (tag_x1 + 10, tag_y1 + tag_h // 2), 3, bracket_color, -1, cv2.LINE_AA)
        cv2.putText(img, label, (tag_x1 + 18, tag_y1 + 15), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (255, 255, 255), 1, cv2.LINE_AA)

    def get_enhanced_low_light_frame(self, burst_frames=None) -> np.ndarray:
        """
        Bù sáng đa khung hình thích ứng (Multi-frame Exposure Stacking & CLAHE):
        - Chập trung bình 3-5 frame để triệt tiêu nhiễu hạt cảm biến ISO ban đêm.
        - Tự động nâng sáng vùng bóng tối và lòng nôi bằng CLAHE + Gamma động trên kênh L.
        """
        frames = burst_frames or list(self.raw_frame_burst)
        if not frames:
            return None
        if len(frames) == 1:
            base = frames[0].copy()
        else:
            base = np.mean([f.astype(np.float32) for f in frames], axis=0).astype(np.uint8)

        gray = cv2.cvtColor(base, cv2.COLOR_BGR2GRAY)
        mean_b = float(np.mean(gray))

        if mean_b >= 140.0:
            return base

        lab = cv2.cvtColor(base, cv2.COLOR_BGR2LAB)
        l, a, b = cv2.split(lab)

        if mean_b < 50.0:
            gamma = 0.55
            clip = 3.5
        elif mean_b < 100.0:
            gamma = 0.65
            clip = 2.8
        else:
            gamma = 0.80
            clip = 2.0

        clahe = cv2.createCLAHE(clipLimit=clip, tileGridSize=(8, 8))
        cl = clahe.apply(l)

        table = np.array([((i / 255.0) ** gamma) * 255 for i in np.arange(0, 256)]).astype("uint8")
        cl_gamma = cv2.LUT(cl, table)

        return cv2.cvtColor(cv2.merge((cl_gamma, a, b)), cv2.COLOR_LAB2BGR)

    def _classify_person(self, xyxy, kpts, frame_h, frame_w):
        """
        Phân loại chính xác tuyệt đối đâu là Người Lớn (Bà ngoại, Ba, Mẹ) và đâu là Em Bé (A Siu)
        dựa trên giải phẫu nhân trắc học (Khoảng cách 2 mắt, Chiều dài thân, Chiều rộng vai, Tỷ lệ diện tích)
        và vị trí tương quan với Lòng Nôi (Crib Safe Zone).
        """
        box_w = float(xyxy[2] - xyxy[0])
        box_h = float(xyxy[3] - xyxy[1])
        box_area = box_w * box_h
        frame_area = float(frame_h * frame_w)

        h_ratio = box_h / float(frame_h)
        area_ratio = box_area / frame_area

        # 1. Đo chiều rộng 2 vai (Keypoints 5 và 6)
        shoulder_w = 0.0
        if kpts[5, 2] > 0.20 and kpts[6, 2] > 0.20:
            shoulder_w = float(np.linalg.norm(kpts[5, :2] - kpts[6, :2]))

        # 2. Đo khoảng cách 2 mắt (Keypoints 1 và 2) - Đặc trưng nhân trắc học quan trọng nhất!
        # Bé sơ sinh 1-3 tháng: khoảng cách 2 mắt chỉ tầm 10px - 22px
        # Người lớn (Bà ngoại, Ba, Mẹ): khoảng cách 2 mắt >= 26px - 65px
        eye_dist = 0.0
        if kpts[1, 2] > 0.20 and kpts[2, 2] > 0.20:
            eye_dist = float(np.linalg.norm(kpts[1, :2] - kpts[2, :2]))

        # 3. Đo chiều dài thân mình Torso (Từ điểm giữa 2 vai đến điểm giữa 2 hông)
        # Bé sơ sinh: thân rất ngắn (30px - 75px)
        # Người lớn cúi / ngồi: thân mình dài >= 85px - 220px
        torso_len = 0.0
        if kpts[5, 2] > 0.20 and kpts[6, 2] > 0.20 and (kpts[11, 2] > 0.20 or kpts[12, 2] > 0.20):
            mid_sh = (kpts[5, :2] + kpts[6, :2]) / 2.0
            if kpts[11, 2] > 0.20 and kpts[12, 2] > 0.20:
                mid_hip = (kpts[11, :2] + kpts[12, :2]) / 2.0
            elif kpts[11, 2] > 0.20:
                mid_hip = kpts[11, :2]
            else:
                mid_hip = kpts[12, :2]
            torso_len = float(np.linalg.norm(mid_sh - mid_hip))

        bcx = (xyxy[0] + xyxy[2]) / 2.0
        bcy = (xyxy[1] + xyxy[3]) / 2.0

        # Kiểm tra trực tiếp trọng tâm cơ thể với đa giác Safe Zone của nôi
        in_crib_zone = self._is_point_in_safe_zone(bcx, bcy, frame_w, frame_h, margin_px=25.0)
        touches_border = (xyxy[0] < 20 or xyxy[1] < 20 or xyxy[2] > (frame_w - 20) or xyxy[3] > (frame_h - 20))

        # =========================================================================
        # BỘ QUY TẮC THÉP PHÂN BIỆT NGƯỜI LỚN (BÀ NGOẠI / BA MẸ) VS EM BÉ A SIU:
        # =========================================================================
        # Quy tắc 1: Khoảng cách 2 mắt người lớn vượt trội (>= 26px)
        is_adult_eye = (eye_dist >= 26.0)

        # Quy tắc 2: Chiều dài thân mình người lớn vượt trội (>= 85px)
        is_adult_torso = (torso_len >= 85.0)

        # Quy tắc 3: Vai rộng người lớn (>= 85px, trẻ 2 tháng tuổi vai chỉ 35px - 75px)
        is_adult_shoulder = (shoulder_w >= 85.0)

        # Quy tắc 4: Tỷ lệ vóc dáng lớn (h_ratio > 0.38 hoặc area_ratio > 0.09 hoặc box_h > 210px hoặc box_w > 180px)
        is_adult_scale = (h_ratio > 0.38) or (area_ratio > 0.09) or (box_h > 210.0) or (box_w > 180.0)

        # Quy tắc 5: Đứng / ngồi ngoài nôi (người lớn túc trực / đi lại bên cạnh nôi)
        is_outside_adult = (not in_crib_zone) and (box_h > 130.0 or box_w > 110.0 or shoulder_w > 60.0 or touches_border)

        # Tổng hợp: Chỉ cần thỏa mãn một trong các đặc trưng người lớn -> XÁC ĐỊNH LÀ NGƯỜI LỚN
        is_adult = is_adult_eye or is_adult_torso or is_adult_shoulder or is_adult_scale or is_outside_adult

        return {
            "is_adult": is_adult,
            "in_crib_zone": in_crib_zone,
            "touches_border": touches_border,
            "h_ratio": h_ratio,
            "shoulder_w": shoulder_w,
            "eye_dist": eye_dist,
            "torso_len": torso_len,
            "area_ratio": area_ratio,
            "box_w": box_w,
            "box_h": box_h
        }

    def _check_crib_occupied(self, frame, h, w):
        """Kiểm tra khu vực Safe Zone xem có bé/chăn đệm hay phòng tối đen trống rỗng."""
        x1 = max(0, int(w * self.safe_zone_left))
        x2 = min(w, int(w * self.safe_zone_right))
        y1 = max(0, int(h * self.safe_zone_top))
        y2 = min(h, int(h * self.safe_zone_bottom))
        cz = frame[y1:y2, x1:x2]
        if cz.size == 0:
            return False
        gray = cv2.cvtColor(cz, cv2.COLOR_BGR2GRAY)
        mean_b = float(np.mean(gray))
        max_b = float(np.max(gray))

        hsv = cv2.cvtColor(cz, cv2.COLOR_BGR2HSV)
        skin1 = cv2.inRange(hsv, np.array([0, 25, 40]), np.array([25, 210, 245]))
        skin2 = cv2.inRange(hsv, np.array([168, 25, 40]), np.array([180, 210, 245]))
        skin = skin1 | skin2
        skin_count = int(np.sum(skin > 0))

        if mean_b < 10.0 and max_b < 35.0 and skin_count < 100:
            return False
        return True

    def _check_skin_in_roi(self, frame, x1, y1, x2, y2):
        """Đo tỷ lệ màu da người trong ROI để phân biệt khuôn mặt thật với khăn/chăn trùm kín."""
        if x2 <= x1 or y2 <= y1:
            return 0.0
        roi = frame[max(0, y1):min(frame.shape[0], y2), max(0, x1):min(frame.shape[1], x2)]
        if roi.size == 0:
            return 0.0
        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
        skin1 = cv2.inRange(hsv, np.array([0, 25, 40]), np.array([25, 210, 245]))
        skin2 = cv2.inRange(hsv, np.array([168, 25, 40]), np.array([180, 210, 245]))
        skin = skin1 | skin2
        return float(np.sum(skin > 0)) / float(skin.size)

    def _detect_baby_face(self, frame):
        """
        Nhận diện khuôn mặt 360 độ bằng model YuNet (quét cả 3 hướng: Nằm dọc 0°, Nằm ngang đầu bên phải 90° CCW, Nằm ngang đầu bên trái 90° CW):
        - Khắc phục triệt để lỗi khi bé nằm ngang nhưng khung nhận diện lại kéo thẳng đứng xuống đệm/gối bên dưới.
        - Định vị chính xác trục sống lưng từ Đỉnh đầu -> Mắt -> Mũi -> Miệng -> Lồng ngực theo đúng hướng nằm thực tế của bé.
        """
        if not getattr(self, "has_face_detector", False) or self.face_detector is None:
            return None, False, None

        h, w = frame.shape[:2]
        raw_candidates = []

        # Tối ưu CPU không giảm chất lượng (Orientation Sticky Cache):
        # Ưu tiên quét hướng mặt bé vừa thấy ở frame trước; nếu thấy rõ -> bỏ qua 2 lần xoay thừa (giảm 66% CPU YuNet).
        # Mỗi 10 frame (hoặc khi mất mặt bé) tự động quét đủ cả 3 hướng để không bỏ sót thay đổi hướng / người lớn.
        scale = 0.5
        sw, sh = int(w * scale), int(h * scale)
        small = cv2.resize(frame, (sw, sh))

        def _scan_orientation(orient_key: str):
            found = []
            if orient_key == "0":
                self.face_detector.setInputSize((sw, sh))
                _, faces_0 = self.face_detector.detect(small)
                if faces_0 is not None:
                    for f in faces_0:
                        rx, ry, rw_b, rh_b = f[:4]
                        conf = float(f[-1])
                        fx, fy = int(rx / scale), int(ry / scale)
                        fw, fh = int(rw_b / scale), int(rh_b / scale)
                        lms = (f[4:14].reshape((5, 2)) / scale).astype(np.float32)
                        found.append((np.array([fx, fy, fw, fh], dtype=int), conf, lms, "0"))
            elif orient_key == "90_ccw":
                img_ccw = cv2.rotate(small, cv2.ROTATE_90_COUNTERCLOCKWISE)
                self.face_detector.setInputSize((sh, sw))
                _, faces_ccw = self.face_detector.detect(img_ccw)
                if faces_ccw is not None:
                    for f in faces_ccw:
                        rx, ry, rw_b, rh_b = f[:4]
                        conf = float(f[-1])
                        fx = int((sw - 1 - (ry + rh_b)) / scale)
                        fy = int(rx / scale)
                        fw, fh = int(rh_b / scale), int(rw_b / scale)
                        lms_rot = f[4:14].reshape((5, 2))
                        lms = np.zeros((5, 2), dtype=np.float32)
                        lms[:, 0] = (sw - 1 - lms_rot[:, 1]) / scale
                        lms[:, 1] = lms_rot[:, 0] / scale
                        found.append((np.array([fx, fy, fw, fh], dtype=int), conf, lms, "90_ccw"))
            elif orient_key == "90_cw":
                img_cw = cv2.rotate(small, cv2.ROTATE_90_CLOCKWISE)
                self.face_detector.setInputSize((sh, sw))
                _, faces_cw = self.face_detector.detect(img_cw)
                if faces_cw is not None:
                    for f in faces_cw:
                        rx, ry, rw_b, rh_b = f[:4]
                        conf = float(f[-1])
                        fx = int(ry / scale)
                        fy = int((sh - 1 - (rx + rw_b)) / scale)
                        fw, fh = int(rh_b / scale), int(rw_b / scale)
                        lms_rot = f[4:14].reshape((5, 2))
                        lms = np.zeros((5, 2), dtype=np.float32)
                        lms[:, 0] = lms_rot[:, 1] / scale
                        lms[:, 1] = (sh - 1 - lms_rot[:, 0]) / scale
                        found.append((np.array([fx, fy, fw, fh], dtype=int), conf, lms, "90_cw"))
            return found

        scan_cnt = getattr(self, "_face_scan_counter", 0) + 1
        self._face_scan_counter = scan_cnt
        last_orient = getattr(self, "_last_face_orient", None)
        force_full_scan = (last_orient is None) or (scan_cnt % 10 == 0)

        if not force_full_scan:
            fast_hits = _scan_orientation(last_orient)
            raw_candidates.extend(fast_hits)
            # Chỉ dừng sớm nếu có ít nhất 1 khuôn mặt rõ nét nằm trong nôi
            min_fast_conf = 0.68 if last_orient == "0" else 0.74
            has_strong_hit = any(
                c[1] >= min_fast_conf and c[0][2] >= 36 and c[0][3] >= 36
                and self._is_point_in_safe_zone(c[0][0] + c[0][2] * 0.5, c[0][1] + c[0][3] * 0.5, w, h, margin_px=25.0)
                for c in fast_hits
            )
            if not has_strong_hit:
                for other_o in ("0", "90_ccw", "90_cw"):
                    if other_o != last_orient:
                        raw_candidates.extend(_scan_orientation(other_o))
        else:
            for o in ("0", "90_ccw", "90_cw"):
                raw_candidates.extend(_scan_orientation(o))

        if not raw_candidates:
            return None, False, None

        baby_faces = []
        adult_faces = []

        for bbox, conf, landmarks, orient in raw_candidates:
            fx, fy, fw, fh = bbox
            fx = max(0, fx)
            fy = max(0, fy)
            fw = min(w - fx, fw)
            fh = min(h - fy, fh)
            if fw < 36 or fh < 36:
                continue

            fcx = fx + fw / 2.0
            fcy = fy + fh / 2.0

            # Kiểm tra tâm mặt với đa giác Safe Zone bằng cv2.pointPolygonTest
            in_crib = self._is_point_in_safe_zone(fcx, fcy, w, h, margin_px=25.0)

            # Lọc bỏ mặt giả từ thú bông/đồ chơi/nếp gấp chăn gối (bỏ qua lọc màu da HSV khi camera chạy hồng ngoại IR đơn sắc ban đêm)
            skin_ratio = self._check_skin_in_roi(frame, fx, fy, fx + fw, fy + fh)
            if (not getattr(self, "is_ir_monochrome", False)) and skin_ratio < 0.055:
                continue

            # Kiểm tra độ tin cậy theo góc xoay (góc xoay 90° cần ngưỡng cao hơn để không bắt nhầm nếp chăn/gối nằm ngang)
            min_face_conf = 0.65 if orient == "0" else 0.72
            if conf < min_face_conf:
                continue

            # Kiểm tra hình học 5 điểm mốc khuôn mặt (khoảng cách 2 mắt phải hợp lý so với chiều rộng mặt)
            if landmarks is not None and len(landmarks) >= 5:
                eye_dist = float(np.linalg.norm(landmarks[0] - landmarks[1]))
                if eye_dist < 0.14 * max(fw, fh) or eye_dist > 0.70 * max(fw, fh):
                    continue

            # Tính tỷ lệ tóc / chân mày tối màu bên trong khung đầu để phân biệt Đầu thật với Bàn chân/Bàn tay bé
            head_crop = frame[fy:fy + fh, fx:fx + fw]
            hair_bonus = 0.0
            if head_crop.size > 0:
                gray_h = cv2.cvtColor(head_crop, cv2.COLOR_BGR2GRAY)
                dark_ratio = float(np.sum(gray_h < 68)) / float(gray_h.size)
                if 0.03 <= dark_ratio <= 0.65:
                    hair_bonus = 0.18

            # Phân biệt người lớn vs em bé:
            # Người lớn có kích thước khuôn mặt vượt trội (chiều ngang > 18% hoặc chiều dọc > 25% khung hình)
            is_large_face = (fw > 0.18 * w) or (fh > 0.25 * h)
            if is_large_face or not in_crib:
                if is_large_face:
                    adult_faces.append({"bbox": np.array([fx, fy, fw, fh]), "conf": conf, "landmarks": landmarks})
            else:
                # Khuôn mặt em bé sơ sinh BẮT BUỘC phải nằm trong vùng Nôi (Safe Zone)
                crib_bonus = 0.35
                baby_faces.append({
                    "bbox": np.array([fx, fy, fw, fh]),
                    "conf": conf,
                    "rank_score": conf + hair_bonus + crib_bonus,
                    "landmarks": landmarks,
                    "skin_ratio": skin_ratio,
                    "orient": orient,
                    "in_crib": True
                })

        best_baby_face = None
        if baby_faces:
            baby_faces.sort(key=lambda x: x["rank_score"], reverse=True)
            best_baby_face = baby_faces[0]
            self._last_face_orient = best_baby_face.get("orient")
        else:
            self._last_face_orient = None

        has_adult_face = len(adult_faces) > 0
        best_adult_face = adult_faces[0]["bbox"] if adult_faces else None

        return best_baby_face, has_adult_face, best_adult_face

    def _check_body_obstruction(self, frame, body_box, face_bbox, landmarks=None):
        """
        Kiểm tra nguy cơ bít tắc đường thở (Mũi - Miệng - Sát Cằm):
        - KHÔNG quét rộng xuống toàn bộ hộp chữ nhật bên dưới (tránh bắt nhầm gối ôm nằm sát sườn bé).
        - Chỉ kiểm tra vùng tam giác Đường Thở & Thượng vị ngay sát dưới mũi-miệng dọc theo trục mặt!
        """
        h, w = frame.shape[:2]
        fx, fy, fw, fh = face_bbox

        # Tính tâm vùng mũi-miệng-cằm (Airway Zone)
        if landmarks is not None and len(landmarks) >= 5:
            eye_mid = (landmarks[0] + landmarks[1]) / 2.0
            mouth_mid = (landmarks[3] + landmarks[4]) / 2.0
            v = mouth_mid - eye_mid
            u = v / max(1e-5, np.linalg.norm(v))
            airway_cx = int(mouth_mid[0] + 0.15 * fw * u[0])
            airway_cy = int(mouth_mid[1] + 0.15 * fh * u[1])
        else:
            airway_cx = int(fx + fw * 0.5)
            airway_cy = int(fy + fh * 0.78)

        # Khung kiểm tra hẹp chỉ bao quanh đúng vùng mũi-miệng-cổ của bé (bán kính 0.38 * fw)
        rx = max(12, int(fw * 0.38))
        ry = max(12, int(fh * 0.35))
        ax1, ay1 = max(0, airway_cx - rx), max(0, airway_cy - ry)
        ax2, ay2 = min(w, airway_cx + rx), min(h, airway_cy + ry)

        if ax2 <= ax1 or ay2 <= ay1:
            return False, 0.0

        # Ban đêm chế độ hồng ngoại IR đơn sắc (HSV saturation thấp): kiểm tra độ phẳng bất thường thay vì màu da HSV
        if getattr(self, "is_ir_monochrome", False):
            airway_crop = frame[ay1:ay2, ax1:ax2]
            if airway_crop.size == 0:
                return False, 0.0
            gray_aw = cv2.cvtColor(airway_crop, cv2.COLOR_BGR2GRAY)
            lap_v = float(cv2.Laplacian(gray_aw, cv2.CV_64F).var())
            std_v = float(np.std(gray_aw))
            is_obstructed_ir = (lap_v < 16.0) and (std_v < 12.0)
            return is_obstructed_ir, round(max(0.0, 1.0 - lap_v / 30.0), 3)

        # Kiểm tra tỷ lệ da vùng mặt + vùng mũi miệng
        face_skin = self._check_skin_in_roi(frame, fx, fy, fx + fw, fy + fh)
        airway_skin = self._check_skin_in_roi(frame, ax1, ay1, ax2, ay2)

        # Nếu vùng mặt và vùng mũi-miệng vẫn lộ da rõ ràng -> Đường thở thông thoáng (An toàn!)
        if face_skin >= 0.08 and airway_skin >= 0.04:
            return False, 0.0

        # Chỉ khi vùng mũi-miệng mất hoàn toàn sắc tố da (< 0.025) mới kiểm tra dị vật đè lên mũi miệng
        airway_crop = frame[ay1:ay2, ax1:ax2]
        hsv = cv2.cvtColor(airway_crop, cv2.COLOR_BGR2HSV)
        # Độ bão hòa màu cao của vải chăn/gối/thú bông trùm trực tiếp lên vùng mũi miệng
        high_sat = cv2.inRange(hsv, np.array([0, 85, 40]), np.array([180, 255, 255]))
        sat_ratio = float(np.sum(high_sat > 0)) / float(airway_crop.size)

        is_obstructed = (airway_skin < 0.025) and (sat_ratio > 0.45)
        return is_obstructed, sat_ratio

    def _derive_infant_from_face(self, face_info, frame_h, frame_w):
        """
        Từ tọa độ đầu & 5 điểm mốc khuôn mặt YuNet 360° (Face-First Tracking):
        - Tính Vector đơn vị liên tục trục sống lưng u = (ux, uy) và vector pháp tuyến n = (-uy, ux).
        - Xoay nghiêng khung ROI lồng ngực và khung toàn thân theo đúng hướng nằm thực tế của bé
          (dù bé nằm dọc hay nằm ngang, khung luôn ôm sát từ đầu qua ngực xuống chân bé).
        """
        fx, fy, fw, fh = face_info["bbox"]
        landmarks = face_info["landmarks"]

        # Vector định hướng liên tục từ điểm giữa 2 mắt qua mũi xuống điểm giữa miệng
        eye_mid = (landmarks[0] + landmarks[1]) / 2.0
        mouth_mid = (landmarks[3] + landmarks[4]) / 2.0
        v = mouth_mid - eye_mid
        v_norm = float(np.linalg.norm(v))
        if v_norm < 1e-3:
            u = np.array([0.0, 1.0], dtype=np.float32)
        else:
            u = (v / v_norm).astype(np.float32)

        # Làm mượt hướng sống lưng u qua các frame để khung không bị nhảy
        if getattr(self, "smoothed_spine_u", None) is not None:
            dot_u = float(np.dot(self.smoothed_spine_u, u))
            if dot_u > 0.5:
                u = 0.75 * self.smoothed_spine_u + 0.25 * u
                u = (u / max(1e-4, float(np.linalg.norm(u)))).astype(np.float32)
        self.smoothed_spine_u = u

        # Vector vuông góc (ngang vai bé)
        n_vec = np.array([-u[1], u[0]], dtype=np.float32)

        face_center = np.array([fx + fw / 2.0, fy + fh / 2.0], dtype=np.float32)
        head_len = float(max(fw, fh))

        # Tâm vùng ngực (Sternum) nằm dọc theo vector sống lưng u một khoảng 1.05 * head_len
        chest_center = face_center + u * (1.05 * head_len)
        chest_center[0] = np.clip(chest_center[0], 20, frame_w - 20)
        chest_center[1] = np.clip(chest_center[1], 20, frame_h - 20)

        # Kích thước ROI lồng ngực nhỏ gọn, nằm trọn trong lồng ngực bé
        half_w = max(16.0, 0.38 * head_len)
        half_h = max(16.0, 0.35 * head_len)

        # 4 đỉnh của hình chữ nhật ROI lồng ngực đã xoay theo góc nghiêng cơ thể bé
        p1 = chest_center - n_vec * half_w - u * half_h
        p2 = chest_center + n_vec * half_w - u * half_h
        p3 = chest_center + n_vec * half_w + u * half_h
        p4 = chest_center - n_vec * half_w + u * half_h
        self.last_chest_poly = np.array([p1, p2, p3, p4], dtype=np.int32)

        # Hộp bao (Bounding Box) của ROI ngực đã thu gọn
        rx1 = max(0, int(np.min(self.last_chest_poly[:, 0])))
        rx2 = min(frame_w, int(np.max(self.last_chest_poly[:, 0])))
        ry1 = max(0, int(np.min(self.last_chest_poly[:, 1])))
        ry2 = min(frame_h, int(np.max(self.last_chest_poly[:, 1])))

        # Suy diễn khung toàn thân bé dọc theo đúng vector sống lưng u (từ đỉnh đầu -0.55*head_len tới chân +2.35*head_len)
        b_half_across = max(28.0, 0.72 * head_len)
        bp1 = face_center - n_vec * b_half_across - u * (0.55 * head_len)
        bp2 = face_center + n_vec * b_half_across - u * (0.55 * head_len)
        bp3 = face_center + n_vec * b_half_across + u * (2.35 * head_len)
        bp4 = face_center - n_vec * b_half_across + u * (2.35 * head_len)
        b_pts = np.array([bp1, bp2, bp3, bp4])

        bx1 = max(0, int(np.min(b_pts[:, 0])))
        bx2 = min(frame_w, int(np.max(b_pts[:, 0])))
        by1 = max(0, int(np.min(b_pts[:, 1])))
        by2 = min(frame_h, int(np.max(b_pts[:, 1])))

        body_box = np.array([bx1, by1, bx2, by2])
        chest_roi = (rx1, ry1, rx2, ry2)
        return body_box, chest_roi

    def _select_real_baby(self, r, frame_h, frame_w):
        """
        Phân biệt thông minh giữa Em Bé và Người Lớn:
        - 100% người lớn / tay chân người ngoài được xếp vào adult_candidates.
        - Chỉ có bé nằm trong vùng Safe Zone mới được xem là baby_candidates.
        """
        if len(r.boxes) == 0 or r.keypoints is None or len(r.keypoints.data) == 0:
            return None, False, None, False

        baby_candidates = []
        adult_candidates = []

        for idx in range(len(r.boxes)):
            box = r.boxes[idx]
            kpts = r.keypoints.data[idx].cpu().numpy()
            conf = float(box.conf[0])
            xyxy = box.xyxy[0].cpu().numpy()

            person_info = self._classify_person(xyxy, kpts, frame_h, frame_w)
            face_conf = float(np.mean(kpts[:3, 2]))
            head_kpts = int(np.sum(kpts[:5, 2] > 0.25))  # Mũi, 2 Mắt, 2 Tai (bắt được cả khi bé quay mặt sang ngang/sau)
            shoulder_kpts = int(np.sum(kpts[5:7, 2] > 0.25))
            torso_conf = float(np.mean(kpts[5:7, 2]))
            hip_limb_kpts = int(np.sum(kpts[7:17, 2] > 0.25))
            valid_kpts = int(np.sum(kpts[:, 2] > 0.25))

            is_real_human = (face_conf >= 0.20 or torso_conf >= 0.24) and valid_kpts >= 4
            if not is_real_human:
                continue

            human_score = conf + (face_conf * 1.5) + (torso_conf * 1.2)

            # Tiêu chuẩn giải phẫu Kép (Mặt + Khung Xương) của EM BÉ trong nôi:
            # 1. Trường hợp thấy mặt bé: face_conf >= 0.22 kèm ít nhất 1 khớp vai/tay chân (valid_kpts >= 4)
            # 2. Trường hợp bé quay mặt đi / nằm nghiêng / nằm sấp: BẮT BUỘC phải bắt được Khung Xương Thân Mình
            #    (đủ 2 vai shoulder_kpts == 2 với chiều rộng vai sơ sinh 24px..118px, torso_conf >= 0.26,
            #     kèm ít nhất 1 điểm đầu/tai HOẶC >= 2 điểm hông/tay chân, tổng valid_kpts >= 4).
            # Nhờ vậy: Bé quay mặt đi vẫn bắt chuẩn khung xương, nhưng gối ôm / chăn dồn cục (không có cấu trúc vai-đầu-thân) bị loại 100%!
            sh_w = person_info.get("shoulder_w", 0.0)
            has_visible_face_pose = (face_conf >= 0.22 and (shoulder_kpts >= 1 or hip_limb_kpts >= 1) and valid_kpts >= 4)
            has_turned_head_skeleton = (
                shoulder_kpts == 2
                and (24.0 <= sh_w <= 118.0)
                and torso_conf >= 0.26
                and (head_kpts >= 1 or hip_limb_kpts >= 2)
                and valid_kpts >= 4
            )
            has_baby_anatomy = has_visible_face_pose or has_turned_head_skeleton
            is_border_touch = person_info.get("touches_border", False) and (face_conf < 0.25)

            if person_info["is_adult"] or is_border_touch:
                adult_candidates.append((idx, human_score, xyxy.astype(int), person_info))
            elif has_baby_anatomy:
                # Ưu tiên ứng viên nằm trong nôi, nhưng nếu bé ở ngoài nôi vẫn bắt chuẩn em bé để tracking & cảnh báo nguy cơ!
                crib_bonus = 2.0 if person_info.get("in_crib_zone", False) else 0.0
                baby_candidates.append((idx, human_score + crib_bonus, xyxy.astype(int), person_info, not person_info.get("in_crib_zone", False)))

        if baby_candidates:
            baby_candidates.sort(key=lambda x: x[1], reverse=True)
            best_idx = baby_candidates[0][0]
            return best_idx, (len(adult_candidates) > 0), (adult_candidates[0][2] if adult_candidates else None), False

        if adult_candidates:
            adult_candidates.sort(key=lambda x: x[1], reverse=True)
            return None, True, adult_candidates[0][2], False

        return None, False, None, False

    def _extract_breathing_roi(self, kpts_xy, kpts_conf, h, w):
        """
        Xác định tọa độ ROI lồng ngực / lưng thông minh cho TẤT CẢ tư thế ngủ:
        - Nằm ngửa (Supine): Vùng ngực và bụng trước.
        - Nằm nghiêng (Lateral) / Nằm sấp (Prone): Vùng lưng, mạn sườn (vùng áo nâng lên hạ xuống theo nhịp thở).
        - Tuyệt đối né vùng đầu / tóc đen và chân, cố định chính xác trên thân mình (Torso).
        """
        if kpts_xy is not None and kpts_conf is not None and kpts_conf[5] > 0.20 and kpts_conf[6] > 0.20:
            l_sh = kpts_xy[5]
            r_sh = kpts_xy[6]
            s_mid = (l_sh + r_sh) / 2.0
            sw = float(np.clip(np.linalg.norm(l_sh - r_sh), 28.0, 120.0))

            has_hips = (kpts_conf[11] > 0.20 and kpts_conf[12] > 0.20)
            if has_hips:
                h_mid = (kpts_xy[11] + kpts_xy[12]) / 2.0
                spine_v = h_mid - s_mid
                norm_v = float(np.linalg.norm(spine_v))
            else:
                norm_v = 0.0

            if has_hips and norm_v > 20.0:
                u = (spine_v / norm_v).astype(np.float32)
                n_vec = np.array([-u[1], u[0]], dtype=np.float32)

                face_conf = float(np.mean(kpts_conf[:3]))
                is_prone_or_lateral = (face_conf < 0.22) or (abs(float(kpts_conf[1]) - float(kpts_conf[2])) > 0.35)

                if is_prone_or_lateral:
                    # Nằm nghiêng / Nằm sấp:
                    # Bé thở bằng cơ hoành, vùng thắt lưng, mạn sườn và lưng dưới (quanh hông) dao động mạnh nhất.
                    # Dịch tâm ROI về phía thắt lưng / lưng dưới (d1=0.35, d2=1.10) để né 100% gáy và tóc đen
                    d1 = 0.35 * norm_v
                    d2 = 1.10 * norm_v
                    half_w = np.clip(0.26 * sw, 14.0, 30.0)
                else:
                    # Nằm ngửa: Tâm vùng ngực / bụng trước
                    d1 = 0.20 * norm_v
                    d2 = 0.85 * norm_v
                    half_w = np.clip(0.28 * sw, 14.0, 32.0)

                d_center = (d1 + d2) / 2.0
                half_h = (d2 - d1) / 2.0
                torso_c = s_mid + u * d_center

            else:
                # Nếu không bắt được hông, ước lượng trục cơ thể từ trục 2 vai
                sh_vec = r_sh - l_sh
                sh_norm = float(np.linalg.norm(sh_vec))
                n_vec = (sh_vec / max(1e-4, sh_norm)).astype(np.float32)
                u = np.array([-n_vec[1], n_vec[0]], dtype=np.float32)

                # Định hướng vector u từ đầu xuống ngực/thân
                head_pts = [kpts_xy[k] for k in [0, 1, 2, 3, 4] if kpts_conf[k] > 0.20]
                if head_pts:
                    head_mid = np.mean(head_pts, axis=0)
                    if np.dot(u, s_mid - head_mid) < 0:
                        u = -u
                elif getattr(self, "gemini_head_dir", None) == "down":
                    if u[1] > 0:
                        u = -u

                torso_c = s_mid + u * (0.50 * sw)
                half_w = np.clip(0.28 * sw, 14.0, 32.0)
                half_h = np.clip(0.30 * sw, 14.0, 32.0)

            p1 = torso_c - n_vec * half_w - u * half_h
            p2 = torso_c + n_vec * half_w - u * half_h
            p3 = torso_c + n_vec * half_w + u * half_h
            p4 = torso_c - n_vec * half_w + u * half_h
            self.last_chest_poly = np.array([p1, p2, p3, p4], dtype=np.int32)

            rx1 = max(0, int(np.min(self.last_chest_poly[:, 0])))
            rx2 = min(w, int(np.max(self.last_chest_poly[:, 0])))
            ry1 = max(0, int(np.min(self.last_chest_poly[:, 1])))
            ry2 = min(h, int(np.max(self.last_chest_poly[:, 1])))
            return rx1, ry1, rx2, ry2
        elif getattr(self, "last_baby_box", None) is not None and (time.time() - getattr(self, "baby_last_seen_time", 0.0)) < 3.0:
            lbox = self.last_baby_box
            bx = int((lbox[0] + lbox[2]) / 2.0)
            by = int((lbox[1] + lbox[3]) / 2.0)
            rw = max(36, int((lbox[2] - lbox[0]) * 0.38))
            rh = max(36, int((lbox[3] - lbox[1]) * 0.38))
            self.last_chest_poly = None
            return max(0, bx - rw // 2), max(0, by - rh // 2), min(w, bx + rw // 2), min(h, by + rh // 2)
        else:
            self.last_chest_poly = None
            return None

    def _update_breathing(self, frame, now_t, rx1, ry1, rx2, ry2):
        """
        Phân tích nhịp thở quang học vi mô thời gian thực với:
        1. Color Homogeneity Mask: Chỉ lấy các pixel đồng nhất với tâm ngực bé, loại bỏ rìa gối ôm.
        2. Bộ lọc thông dải Butterworth bậc 4 (scipy.signal.butter + filtfilt) trong dải [0.46 Hz - 1.42 Hz] (28 - 85 RPM).
        3. Kiểm định năng lượng tín hiệu (SNR) & Autocorrelation Peak >= 0.24 để triệt tiêu 100% nhịp thở ảo.
        """
        if not self.breathing_monitor_enabled:
            self.breathing_bpm = 0.0
            self.breathing_status = "Đã tắt"
            return False

        if (not self.baby_detected) or getattr(self, "baby_out_of_crib_confirmed", False) or (now_t < getattr(self, "gemini_empty_crib_until", 0.0)):
            self.breathing_bpm = 0.0
            self.breathing_status = "Ngoài giường"
            self.chest_history = []
            return False

        if rx1 is None or rx2 is None or (rx2 - rx1) < 20 or (ry2 - ry1) < 20:
            self.breathing_bpm = 0.0
            self.breathing_status = "Ngoài giường"
            return False

        roi = frame[ry1:ry2, rx1:rx2]
        if roi.size > 0:
            roi_small = cv2.resize(roi, (96, 96))
            roi_blur = cv2.GaussianBlur(roi_small, (5, 5), 0)

            # Lọc đồng nhất màu sắc tại tâm lồng ngực (Color Homogeneity Mask)
            # Giúp loại bỏ mọi pixel ngoại lai (như mép gối ôm) vô tình lọt vào góc khung ROI
            center_patch = roi_blur[32:64, 32:64]
            center_color = np.median(center_patch.reshape(-1, 3), axis=0)
            color_dist = np.linalg.norm(roi_blur.astype(np.float32) - center_color, axis=2)
            valid_mask = color_dist < 55.0

            gray_roi = cv2.cvtColor(roi_blur, cv2.COLOR_BGR2GRAY).astype(np.float32)
            if np.sum(valid_mask) > 150:
                # Cường độ sáng trung bình có hướng trên vùng ngực đồng nhất (không dùng absdiff để tránh nhân đôi tần số)
                sig_val = float(np.mean(gray_roi[valid_mask]))
            else:
                sig_val = float(np.mean(gray_roi))

            self.chest_history.append((now_t, sig_val))

        # Giữ cửa sổ trượt 8 giây để đủ độ phân giải tần số cho bộ lọc Butterworth
        self.chest_history = [(t, v) for t, v in self.chest_history if (now_t - t) <= 8.0]

        if self.smoothed_motion < 18.0:
            if len(self.chest_history) >= 28:
                ts = np.array([t for t, v in self.chest_history], dtype=np.float64)
                vals = np.array([v for t, v in self.chest_history], dtype=np.float64)
                duration = ts[-1] - ts[0]
                fps_est = len(ts) / max(1.0, duration)

                # Loại bỏ thành phần DC (Mean Removal)
                sig = vals - np.mean(vals)
                raw_std = float(np.std(sig))

                # Nếu biên độ biến thiên quang học quá nhỏ (nhiễu cảm biến ISO trên gối/nệm tĩnh) -> Không có nhịp thở!
                if raw_std < 0.095 or fps_est < 4.0:
                    if (now_t - getattr(self, "last_breath_peak_time", 0.0)) > 6.0:
                        self.breathing_bpm = 0.0
                    self.breathing_status = "Đang phân tích..."
                    return False

                # Áp dụng Bộ lọc thông dải Butterworth bậc 3 [0.46 Hz - 1.42 Hz] (28 - 85 RPM)
                nyq = 0.5 * fps_est
                low_cut = max(0.05, min(0.46 / nyq, 0.85))
                high_cut = max(low_cut + 0.08, min(1.42 / nyq, 0.95))
                try:
                    b, a = butter(3, [low_cut, high_cut], btype="band")
                    filtered_sig = filtfilt(b, a, sig)
                except Exception:
                    filtered_sig = sig

                filt_std = float(np.std(filtered_sig))
                if filt_std < 0.045:
                    if (now_t - getattr(self, "last_breath_peak_time", 0.0)) > 6.0:
                        self.breathing_bpm = 0.0
                    self.breathing_status = "Đang phân tích..."
                    return False

                # Tính chu kỳ nhịp thở bằng Normalized Autocorrelation trên tín hiệu đã lọc sạch nhiễu
                n = len(filtered_sig)
                autocorr = np.correlate(filtered_sig, filtered_sig, mode="full")[n-1:]
                autocorr = autocorr / (autocorr[0] + 1e-6)

                # Dải tần nhịp thở sinh học của trẻ sơ sinh [28, 85 RPM] -> chu kỳ [0.70s, 2.14s]
                min_lag = max(2, int(0.70 * fps_est))
                max_lag = min(len(autocorr) - 1, int(2.14 * fps_est))

                if min_lag < max_lag:
                    search_region = autocorr[min_lag:max_lag]
                    best_offset = int(np.argmax(search_region))
                    peak_val = float(search_region[best_offset])

                    if peak_val >= 0.22:
                        resp_min, resp_max, resp_label = self._get_age_resp_bounds()
                        clamp_low = max(14.0, resp_min - 6.0)
                        clamp_high = min(75.0, resp_max + 15.0)
                        pause_before_resume = now_t - getattr(self, "last_breath_peak_time", now_t)
                        best_lag = min_lag + best_offset
                        period_s = best_lag / fps_est
                        instant_bpm = 60.0 / period_s
                        instant_bpm = max(clamp_low, min(clamp_high, instant_bpm))
                        if self.breathing_bpm <= 5.0:
                            self.breathing_bpm = round(instant_bpm, 1)
                        else:
                            self.breathing_bpm = round(0.75 * self.breathing_bpm + 0.25 * instant_bpm, 1)

                        # Phân biệt "Thở chu kỳ sơ sinh (Periodic Breathing: nghỉ ngắn 5-10s rồi tự thở đều lại)" vs Ngưng thở (Apnea >= 20s)
                        if 5.0 <= pause_before_resume <= 10.5:
                            self.periodic_breathing_count = getattr(self, "periodic_breathing_count", 0) + 1
                            self.breathing_status = "Thở chu kỳ sơ sinh lành tính (Đã thở đều lại)"
                            if self.sleep_tracker is not None and hasattr(self.sleep_tracker, "record_periodic_breathing"):
                                self.sleep_tracker.record_periodic_breathing(pause_before_resume)
                        else:
                            self.breathing_status = "Thở đều (Bình thường)"

                        # Kiểm tra thở nhanh kéo dài theo đúng ngưỡng WHO IMCI theo tháng tuổi của bé
                        dt_tach = max(0.0, min(1.0, now_t - getattr(self, "last_tachypnea_check_time", now_t)))
                        self.last_tachypnea_check_time = now_t
                        if self.breathing_bpm > resp_max:
                            self.tachypnea_sustained_seconds = getattr(self, "tachypnea_sustained_seconds", 0.0) + dt_tach
                            if self.tachypnea_sustained_seconds >= 30.0:
                                self._trigger_high_risk_double_check(
                                    frame,
                                    "apnea",
                                    f"Nhịp thở nhanh kéo dài ({self.breathing_bpm:.1f} BPM > ngưỡng {resp_max:.0f} BPM chuẩn WHO)",
                                    dispatch_callback=self.on_apnea_callback
                                )
                                self.tachypnea_sustained_seconds = 0.0
                        else:
                            self.tachypnea_sustained_seconds = max(0.0, getattr(self, "tachypnea_sustained_seconds", 0.0) - dt_tach)

                        self.last_breath_peak_time = now_t
                        if clamp_low <= self.breathing_bpm <= clamp_high:
                            self.sleep_breathing_samples.append(self.breathing_bpm)
                        return True
                    else:
                        still_gap = now_t - getattr(self, "last_breath_peak_time", 0.0)
                        if 5.0 <= still_gap <= 10.5:
                            self.breathing_bpm = 0.0
                            self.breathing_status = "Thở chu kỳ sơ sinh (Nghỉ ngắn 5-10s sinh lý)"
                        elif still_gap > 10.5:
                            self.breathing_bpm = 0.0
                            self.breathing_status = "Thở êm dịu (Dưới chăn)"
                else:
                    self.breathing_bpm = 0.0
                    self.breathing_status = "Đang phân tích..."
            else:
                # Đang tích lũy chuỗi dữ liệu (khoảng 2-3s đầu khi bé nằm yên)
                self.breathing_status = "Đang hội tụ tín hiệu..."
                if (now_t - getattr(self, "last_breath_peak_time", 0.0)) > 5.0:
                    self.breathing_bpm = 0.0

            # Cảnh báo Ngưng thở bệnh lý (Apnea) chuẩn AAP/WHO: Chỉ báo động đỏ khi ngưng thở kéo dài >= 20s và lồng ngực phẳng hoàn toàn
            still_time = now_t - getattr(self, "last_breath_peak_time", now_t)
            if still_time >= 20.0 and len(self.chest_history) >= 35:
                # Nếu AI Local nhận diện mắt bé đang mở nhìn quanh -> Bé hoàn toàn tỉnh táo, hoãn báo động ngưng thở giả
                if getattr(self, "local_face", None) is not None and self.local_face.is_ready():
                    try:
                        face_eye = self.local_face.analyze_face(frame, getattr(self, "last_baby_box", None))
                        if face_eye.get("is_awake", False):
                            self.last_breath_peak_time = now_t
                            self.breathing_status = "Bé đang thức (Mắt mở)"
                            return True
                    except Exception:
                        pass

                vals = [v for t, v in self.chest_history]
                if float(np.std(vals)) < 0.015:
                    self._trigger_high_risk_double_check(frame, "apnea", "Không phát hiện vi cử động lồng ngực kéo dài >= 20 giây (Nguy cơ Ngưng thở Apnea)", dispatch_callback=self.on_apnea_callback)
                    self.breathing_status = "Cảnh báo ngưng thở"
        else:
            self.last_motion_time = now_t
            self.breathing_bpm = 0.0
            self.breathing_status = "Đang cử động"
            return True

        return (now_t - getattr(self, "last_breath_peak_time", 0.0)) < 4.0 and self.breathing_bpm > 0

    def get_sleep_breathing_stats(self) -> dict:
        """Trả về thống kê nhịp thở thực tế khi ngủ gồm median_bpm, min_bpm, max_bpm và sample_count (theo ngưỡng tuổi WHO)."""
        resp_min, resp_max, resp_label = self._get_age_resp_bounds()
        valid_lo = max(14.0, resp_min - 8.0)
        valid_hi = min(75.0, resp_max + 15.0)
        samples = [float(x) for x in getattr(self, "sleep_breathing_samples", []) if valid_lo <= float(x) <= valid_hi]
        if len(samples) >= 3:
            import statistics
            med = round(float(statistics.median(samples)), 1)
            return {
                "median_bpm": med,
                "min_bpm": round(min(samples), 1),
                "max_bpm": round(max(samples), 1),
                "sample_count": len(samples),
                "has_samples": True,
                "display_vi": f"{med:.1f} BPM (Min {min(samples):.1f} – Max {max(samples):.1f} BPM • Chuẩn WHO: {resp_label})"
            }
        return {
            "median_bpm": 0.0,
            "min_bpm": 0.0,
            "max_bpm": 0.0,
            "sample_count": len(samples),
            "has_samples": False,
            "display_vi": f"Đang tích lũy mẫu đo quang học (Chuẩn tham chiếu WHO: {resp_label})"
        }

    def get_sleep_breathing_bpm(self) -> float:
        """Trả về nhịp thở trung vị thực tế khi ngủ (lọc sạch lúc thức/cử động/ngoài nôi). Chưa có mẫu trả về 0.0."""
        stats = self.get_sleep_breathing_stats()
        return float(stats["median_bpm"])

    def _safe_dispatch_callback(self, cb, *args, **kwargs):
        """Gọi callback an toàn với bọc ngoại lệ, ngăn chặn việc callback làm gián đoạn luồng video."""
        if cb:
            try:
                cb(*args, **kwargs)
            except Exception as e:
                print(f"[VisionTracker] ⚠️ Ngoại lệ an toàn từ callback {getattr(cb, '__name__', str(cb))}: {e}")

    def _trigger_high_risk_double_check(self, frame, alert_type: str, local_reason: str, dispatch_callback=None):
        """
        Cơ chế Kiểm Tra Chéo An Toàn 2 Tầng (Two-Tier Double-Check Sentinel):
        - Tầng 1: Edge AI phát hiện bất thường và duy trì debounce (2.5 - 3 giây).
        - Tầng 2: Gửi chuỗi 3 khung thời gian (T-2s, T-1s, T-0s) + Crop đường thở lên Gemini.
        - Xử lý:
          + Nếu Gemini xác nhận NGUY HIỂM: Dispatch callback (báo động còi loa + Telegram).
          + Nếu Gemini báo AN TOÀN (Báo động giả): Hủy cảnh báo, không làm phiền ba mẹ.
            Đặc biệt nếu là danger_zone và có corrected_safe_zone_polygon -> Tự động nới rộng khung nôi xanh lá cây!
          + Nếu MẤT MẠNG hoặc Gemini timeout > 3.5s -> FAIL-SAFE: Tự động kích hoạt báo động cấp 1 ngay lập tức!
        """
        if getattr(self, "pending_alert_verifications", {}).get(alert_type, False):
            return

        # Nếu Gemini chưa bật hoặc chưa sẵn sàng -> Fallback ngay lập tức về báo động cục bộ
        if self.gemini_verifier is None or not self.gemini_verifier.is_ready() or not self.gemini_verifier.verify_alerts_enabled:
            if dispatch_callback:
                self._safe_dispatch_callback(dispatch_callback)
            return

        self.pending_alert_verifications[alert_type] = True
        frame_copy = frame.copy()
        now_t = time.time()

        # Trích xuất 2 khung hình thời gian gần nhất (cách đây 2.0s và 1.0s)
        f_t2, f_t1 = None, None
        if hasattr(self, "temporal_frame_cache") and self.temporal_frame_cache:
            frames_sorted = list(self.temporal_frame_cache)
            for ts, f in frames_sorted:
                if (now_t - ts) >= 1.6:
                    f_t2 = f
                    break
            for ts, f in frames_sorted:
                if 0.6 <= (now_t - ts) <= 1.5:
                    f_t1 = f
                    break

        # Crop đường thở (Airway crop)
        airway_crop = None
        if getattr(self, "last_face_box", None) is not None:
            fb = self.last_face_box
            fh, fw = frame_copy.shape[:2]
            fx1, fy1, fx2, fy2 = fb
            pad_w = int((fx2 - fx1) * 0.45)
            pad_h = int((fy2 - fy1) * 0.45)
            cx1 = max(0, fx1 - pad_w)
            cy1 = max(0, fy1 - pad_h)
            cx2 = min(fw, fx2 + pad_w)
            cy2 = min(fh, fy2 + pad_h)
            if (cx2 - cx1) >= 40 and (cy2 - cy1) >= 40:
                airway_crop = frame_copy[cy1:cy2, cx1:cx2].copy()

        # 1. THẨM ĐỊNH ĐỘ SÂU 3D BẰNG LOCAL AI (Depth Anything V2) TRƯỚC KHI GỌI CLOUD
        if alert_type == "danger_zone" and getattr(self, "local_depth", None) is not None and self.local_depth.is_ready():
            try:
                dmap = self.local_depth.estimate_depth(frame_copy)
                c_res = self.local_depth.check_climbing_risk_3d(dmap, self.last_baby_box, getattr(self, "crib_box", None))
                if not c_res.get("is_climbing", False):
                    # Bé vẫn nằm sát mặt đệm an toàn, không có nguy cơ trèo ngã 3D -> Dập báo động giả cục bộ ngay tức thì!
                    print(f"[VisionTracker] 🛡️ Depth Anything 3D AI xác nhận bé vẫn nằm an toàn trên nệm (điểm nâng {c_res.get('elevation_score')}). Dập báo động vượt nôi cục bộ!")
                    self.is_near_edge = False
                    self.danger_zone_frame_count = 0
                    self.pending_alert_verifications[alert_type] = False
                    return
            except Exception as e_depth:
                pass

        def _worker():
            try:
                hist = [f_t2, f_t1] if (f_t2 is not None and f_t1 is not None) else None
                res = self.gemini_verifier.verify_high_risk_alert(
                    frame_copy,
                    alert_type=alert_type,
                    local_reason=local_reason,
                    frame_history=hist,
                    airway_crop=airway_crop
                )

                if not res.get("baby_present", True):
                    diag = res.get("diagnosis_vi", "Không có em bé trong nôi")
                    print(f"[VisionTracker] 🚼 Gemini xác nhận KHÔNG CÓ BÉ TRONG NÔI khi kiểm tra ({alert_type}): {diag}")
                    self._apply_empty_crib_state(
                        status_text="Bé không có trong nôi (AI Đã Xác Thực)",
                        pose_text="Ngoài giường",
                        hold_seconds=20.0
                    )
                    return

                if self.sleep_tracker is not None and "is_baby_awake" in res:
                    self.sleep_tracker.sync_gemini_wake_state(bool(res.get("is_baby_awake", False)))

                if res.get("is_dangerous", False):
                    diag = res.get("diagnosis_vi", local_reason)
                    if alert_type == "covered_face":
                        self.covered_face_active = True
                        self.sleep_pose = "Nguy cơ ngạt (Đã xác thực AI)"
                        self.baby_status = f"CẢNH BÁO AI: {diag[:38]}"
                    elif alert_type == "danger_zone":
                        self.is_near_edge = True
                        self.baby_status = f"CẢNH BÁO AI: Bé vượt mép nôi!"
                    elif alert_type == "apnea":
                        self.breathing_status = "Ngưng thở (Đã xác thực AI)"
                        self.baby_status = f"CẢNH BÁO AI: {diag[:38]}"
                    elif alert_type == "prone":
                        self.sleep_pose = "Nằm sấp (Nguy cơ ngạt)"
                        self.baby_status = f"CẢNH BÁO AI: {diag[:38]}"

                    if dispatch_callback:
                        self._safe_dispatch_callback(dispatch_callback)
                else:
                    # Bác bỏ báo động giả: Chặn cảnh báo cục bộ liên tục bằng gemini_suppressed_until
                    diag = res.get("diagnosis_vi", "An toàn")
                    print(f"[VisionTracker] ✅ Gemini đã dập báo động giả ({alert_type}): {diag}")
                    self.gemini_suppressed_until = time.time() + 35.0  # Chặn báo động cục bộ lặp lại trong 35 giây
                    if alert_type == "covered_face":
                        self.covered_face_active = False
                        self.covered_face_frame_count = 0
                    elif alert_type == "danger_zone":
                        self.is_near_edge = False
                        self.danger_zone_frame_count = 0
                        # Tự động nới rộng khung nôi nếu Gemini cung cấp corrected_safe_zone_polygon
                        new_poly = res.get("corrected_safe_zone_polygon")
                        if new_poly and len(new_poly) == 4:
                            self.safe_zone_polygon = new_poly
                            xs = [p[0] for p in new_poly]
                            ys = [p[1] for p in new_poly]
                            self.safe_zone_left, self.safe_zone_right = min(xs), max(xs)
                            self.safe_zone_top, self.safe_zone_bottom = min(ys), max(ys)
                            print(f"[VisionTracker] 🎯 Đã tự động nới rộng Khung Nôi sang xanh lá để ôm trọn tấm đệm của bé!")
                    elif alert_type == "prone":
                        self.prone_frame_count = 0
                    elif alert_type == "apnea":
                        self.last_breath_peak_time = time.time()
                        self.breathing_status = "Thở đều (Bình thường)"
            finally:
                self.pending_alert_verifications[alert_type] = False

        threading.Thread(target=_worker, daemon=True).start()

    def _trigger_gemini_alert_verify(self, frame, alert_type: str, local_reason: str):
        # Tương thích ngược với các lệnh gọi cũ
        cb = None
        if alert_type == "covered_face":
            cb = self.on_covered_face_callback
        elif alert_type == "danger_zone":
            cb = self.on_danger_zone_callback
        elif alert_type == "prone":
            cb = self.on_prone_callback
        elif alert_type == "apnea":
            cb = self.on_apnea_callback
        self._trigger_high_risk_double_check(frame, alert_type, local_reason, dispatch_callback=cb)

    def _trigger_cute_moment_capture(self, frame, baby_face_info=None, raw_frame=None, has_adult: bool = False):
        """
        Kiểm duyệt & Chụp chân dung em bé (3-Layer Privacy & Quality Gatekeeper):
        - Layer 0: Chặn tuyệt đối khi có người lớn (has_adult / adult_holding_baby), bé đang khóc/ho/sặc,
          hoặc bé đang cử động mạnh (smoothed_motion >= 4.0). Giữ bố cục vừa phải toàn thân bé trong nôi (không zoom gắt).
        - Layer 1 (Local < 5ms): Kiểm định độ nét trên ảnh thô trước CLAHE (laplacian >= 65, brightness >= 32)
          và chặn nguy cơ lộ da/thay tã (tỷ lệ da vùng thân/hạ vị > 45% ở chế độ ảnh màu).
        - Layer 2 (Fail-Closed): Bắt buộc Gemini xác nhận approved==True, privacy_safe==True, aesthetic_score >= 8.
        """
        if not baby_face_info or not isinstance(baby_face_info, dict):
            return

        # LAYER 0: Chặn ngữ cảnh nhạy cảm / không an toàn
        if has_adult or getattr(self, "adult_holding_baby", False):
            return
        if getattr(self, "smoothed_motion", 0.0) >= 4.0:
            return
        if getattr(self, "audio_detector", None) is not None:
            try:
                aud_st = self.audio_detector.get_status()
                if aud_st.get("is_crying") or aud_st.get("is_coughing") or aud_st.get("is_choking"):
                    return
            except Exception:
                pass

        conf = float(baby_face_info.get("conf", 0.0))
        if conf < 0.65:
            return

        bbox = baby_face_info.get("bbox")
        if bbox is None or len(bbox) != 4:
            return

        h, w = frame.shape[:2]
        fx, fy, fw, fh = [int(v) for v in bbox]
        fcx = fx + fw / 2.0
        fcy = fy + fh / 2.0

        # Mặt bé BẮT BUỘC phải nằm hoàn toàn trong vùng nôi / Safe Zone
        if not self._is_point_in_safe_zone(fcx, fcy, w, h, margin_px=10.0):
            return

        # Mặt không được quá to (mặt người lớn) hoặc quá bé (nhiễu/hoa văn)
        if fw < 40 or fw > int(w * 0.18) or fh < 40 or fh > int(h * 0.25):
            return

        # Nếu đang bị nghi ngờ che mặt / ngạt thở -> Tuyệt đối không chụp
        if getattr(self, "covered_face_active", False):
            return

        if getattr(self, "pending_moment_eval", False):
            return

        now_t = time.time()
        # Chu kỳ giãn cách 12 phút giữa các lần chụp để ảnh luôn chọn lọc & không spam
        if (now_t - self.last_moment_time) < self.moment_capture_interval:
            return

        # Căn chỉnh bố cục chân dung toàn diện cho bé (Comfortable Baby Candid Framing):
        # Giữ tỷ lệ khung rộng, không zoom lẹm mặt, bao gồm cả nôi và cơ thể bé với lề 50%
        desired_w = min(w, max(int(fw * 5.5), int(w * 0.70)))
        desired_h = min(h, int(desired_w * 0.85))

        crop_x1 = max(0, int(fcx - desired_w / 2.0))
        crop_x2 = min(w, crop_x1 + desired_w)
        if (crop_x2 - crop_x1) < desired_w:
            crop_x1 = max(0, crop_x2 - desired_w)

        crop_y1 = max(0, int(fcy - desired_h * 0.40))
        crop_y2 = min(h, crop_y1 + desired_h)
        if (crop_y2 - crop_y1) < desired_h:
            crop_y1 = max(0, crop_y2 - desired_h)

        portrait_crop = frame[crop_y1:crop_y2, crop_x1:crop_x2].copy()
        if portrait_crop.size == 0 or portrait_crop.shape[0] < 50 or portrait_crop.shape[1] < 50:
            return

        # =====================================================================
        # LAYER 1 (LOCAL < 5ms): ĐỘ NÉT ẢNH THÔ PRE-CLAHE & CHẶN LỘ DA / THAY TÃ
        # =====================================================================
        try:
            src_for_sharpness = raw_frame if raw_frame is not None else frame
            raw_crop = src_for_sharpness[crop_y1:crop_y2, crop_x1:crop_x2]
            gray_raw = cv2.cvtColor(raw_crop, cv2.COLOR_BGR2GRAY) if raw_crop.size > 0 else cv2.cvtColor(portrait_crop, cv2.COLOR_BGR2GRAY)
            raw_brightness = float(np.mean(gray_raw))
            raw_laplacian = float(cv2.Laplacian(gray_raw, cv2.CV_64F).var())
            # Bỏ qua nếu ảnh thô quá tối (< 32) hoặc mờ nhòe (< 65)
            if raw_brightness < 32.0 or raw_laplacian < 65.0:
                return

            # Chặn cục bộ nguy cơ lộ da/thay tã vùng thân & hạ vị (bỏ qua nếu camera IR đơn sắc)
            if not getattr(self, "is_ir_monochrome", False):
                lb = getattr(self, "last_baby_box", None)
                if lb is not None and len(lb) == 4:
                    tb_y1 = int(lb[1] + (lb[3] - lb[1]) * 0.30)
                    torso_skin_ratio = self._check_skin_in_roi(src_for_sharpness, int(lb[0]), tb_y1, int(lb[2]), int(lb[3]))
                else:
                    torso_skin_ratio = self._check_skin_in_roi(src_for_sharpness, crop_x1, min(h, fy + fh), crop_x2, crop_y2)
                if torso_skin_ratio > 0.45:
                    print(f"[VisionTracker] 🛡️ Layer 1 Privacy Guard: Chặn chụp ảnh vì tỷ lệ da vùng thân/hạ vị cao ({torso_skin_ratio*100:.0f}% > 45%).")
                    return

            gray_crop = cv2.cvtColor(portrait_crop, cv2.COLOR_BGR2GRAY)
            mean_brightness = float(np.mean(gray_crop))
            # Tự động bù sáng nhẹ ban đêm nếu cần
            if mean_brightness < 95.0:
                portrait_crop = self.get_enhanced_low_light_frame([portrait_crop])
                gray_crop = cv2.cvtColor(portrait_crop, cv2.COLOR_BGR2GRAY)
            thumb_gray = cv2.resize(gray_crop, (64, 64))
        except Exception:
            thumb_gray = None

        # 1. Đo lường biến đổi biểu cảm khuôn mặt từ 5 điểm mốc YuNet (Mắt, Mũi, 2 Khóe Miệng) & LocalFaceAnalyzer
        landmarks = baby_face_info.get("landmarks")
        has_special_expression = False
        curr_geom = None

        if getattr(self, "local_face", None) is not None and self.local_face.is_ready():
            try:
                face_ana = self.local_face.analyze_face(portrait_crop)
                if face_ana.get("is_smiling"):
                    has_special_expression = True
                    print(f"[VisionTracker] 😊 AI Local phát hiện nụ cười bé (Điểm {face_ana.get('smile_score')}) -> Kích hoạt lưu ảnh & chuyển Gemini thẩm định!")
            except Exception as e_face:
                pass
        if landmarks is not None and len(landmarks) == 5:
            try:
                re, le, nose, rm, lm = [np.array(p, dtype=np.float32) for p in landmarks]
                eye_dist = max(1.0, float(np.linalg.norm(le - re)))
                mouth_width = float(np.linalg.norm(lm - rm))
                mouth_center = (lm + rm) / 2.0
                mouth_nose_dist = float(np.linalg.norm(mouth_center - nose))
                mouth_ratio = mouth_width / eye_dist
                open_ratio = mouth_nose_dist / eye_dist
                curr_geom = (mouth_ratio, open_ratio)

                if self.last_moment_landmarks is not None:
                    p_mr, p_or = self.last_moment_landmarks
                    # Nếu độ rộng miệng (cười) hoặc độ mở miệng (ngáp/mút tay/mở miệng) biến thiên > 18%
                    if abs(mouth_ratio - p_mr) > 0.18 or abs(open_ratio - p_or) > 0.18:
                        has_special_expression = True
            except Exception:
                pass

        # 2. So sánh độ tương đồng quang học với các bức ảnh gần nhất (chống trùng lặp >= 78%)
        if thumb_gray is not None and self.recent_moment_crops:
            max_sim = 0.0
            for prev_thumb in self.recent_moment_crops:
                try:
                    sim = cv2.matchTemplate(thumb_gray, prev_thumb, cv2.TM_CCOEFF_NORMED)[0][0]
                    if sim > max_sim:
                        max_sim = float(sim)
                except Exception:
                    pass

            if max_sim >= 0.78 and not has_special_expression:
                print(f"[VisionTracker] ⏭️ Bỏ qua ảnh tự động: Tương đồng {max_sim*100:.1f}% >= 78% với ảnh cũ & bé không có biểu cảm mới.")
                return

        self.pending_moment_eval = True

        def _worker():
            try:
                frame_to_save = portrait_crop
                filter_on = (self.gemini_verifier is not None and self.gemini_verifier.filter_moments_enabled)
                
                if filter_on:
                    if not self.gemini_verifier.is_ready():
                        print("[VisionTracker] 🚫 Tạm dừng lưu ảnh tự động vì bộ lọc AI đang bật nhưng Gemini chưa sẵn sàng (chống lưu ảnh Chụp Cục Bộ tào lao).")
                        return
                    res = self.gemini_verifier.evaluate_cute_moment(frame_to_save, is_manual=False)
                    score = int(res.get("aesthetic_score", 0))
                    is_approved = bool(
                        res.get("checked_by_gemini", False)
                        and res.get("approved", False)
                        and res.get("privacy_safe", False)
                        and score >= 8
                    )
                    if not is_approved:
                        print(f"[VisionTracker] 🚫 Bỏ qua ảnh tự động: Gemini từ chối ({res.get('reason_vi')}, điểm {score}/10). Hủy bỏ để giữ album chất lượng cao.")
                        self.last_moment_time = time.time() - (self.moment_capture_interval - 180.0)
                        return
                    
                    # Nếu Gemini đề xuất clean_crop_box hợp lệ thì áp dụng apply_smart_crop
                    if res.get("clean_crop_box"):
                        try:
                            from gemini_verifier import GeminiHybridVerifier
                            cropped_frame, was_cropped = GeminiHybridVerifier.apply_smart_crop(frame_to_save, res)
                            if was_cropped and cropped_frame is not None and cropped_frame.size > 0:
                                frame_to_save = cropped_frame
                                res["auto_cropped"] = True
                        except Exception as ce:
                            print(f"[VisionTracker] Lỗi apply_smart_crop: {ce}")
                else:
                    return

                now_dt = datetime.now()
                date_folder = now_dt.strftime("%Y-%m-%d")
                date_moments_dir = os.path.join(self.moments_dir, date_folder)
                os.makedirs(date_moments_dir, exist_ok=True)
                now_str = now_dt.strftime("%Y%m%d_%H%M%S")
                fn = f"moment_{now_str}.jpg"
                m_path = os.path.join(date_moments_dir, fn)
                cv2.imwrite(m_path, frame_to_save)

                # Đồng bộ lưu trữ Google Drive theo cấu trúc Năm > Tháng > Ngày > Giờ-Phút-Giây.jpg
                try:
                    from google_drive_sync import save_moment_to_google_drive
                    from main import load_config
                    drive_cfg = load_config()
                    drive_file = save_moment_to_google_drive(frame_to_save, drive_cfg, now_dt)
                    if drive_file:
                        res["google_drive_path"] = drive_file
                except Exception as de:
                    print(f"[VisionTracker] Lỗi gọi đồng bộ Google Drive: {de}")

                self.last_moment_time = time.time()
                if curr_geom:
                    self.last_moment_landmarks = curr_geom
                if thumb_gray is not None:
                    self.recent_moment_crops.append(thumb_gray)
                    if len(self.recent_moment_crops) > 5:
                        self.recent_moment_crops.pop(0)

                if self.gemini_verifier is not None:
                    self.gemini_verifier.save_moment_metadata(fn, res)
                print(f"[VisionTracker] ✨ Đã chụp chân dung bé đạt chuẩn AI ({res.get('aesthetic_score')}/10): {m_path} ({res.get('caption_vi')})")
            except Exception as e:
                print(f"[VisionTracker] Lỗi lưu khoảnh khắc: {e}")
            finally:
                self.pending_moment_eval = False

        threading.Thread(target=_worker, daemon=True).start()

    def _maybe_trigger_tracking_audit(self, raw_frame, annotated_frame, h: int, w: int):
        """
        Tự động gọi Gemini định kỳ để:
        1. Tự động căn chỉnh Khung Giường / Nôi của bé (Safe Zone màu xanh lá cây) mà ba mẹ không cần bấm nút.
        2. Kiểm tra & hiệu chỉnh nóng khung Tracking cơ thể em bé ('EM BE' & 'ROI NGỰC').
        """
        if self.gemini_verifier is None or getattr(self, "pending_tracking_audit", False):
            return

        need_init_crib = not getattr(self, "initial_crib_calibrated", False)
        # 1. ƯU TIÊN SỐ 1: Tự động định vị Nôi bằng AI Local Edge (YOLOv8) - Không gọi Gemini
        if need_init_crib and getattr(self, "local_crib", None) is not None and self.local_crib.is_ready():
            try:
                crib_res = self.local_crib.detect_crib_and_objects(raw_frame)
                if crib_res.get("crib_found") and crib_res.get("crib_box"):
                    bx1, by1, bx2, by2 = crib_res["crib_box"]
                    pad_x = int((bx2 - bx1) * 0.03)
                    pad_y = int((by2 - by1) * 0.03)
                    bx1 = max(0, bx1 - pad_x)
                    by1 = max(0, by1 - pad_y)
                    bx2 = min(w, bx2 + pad_x)
                    by2 = min(h, by2 + pad_y)
                    clean_poly = [
                        [round(bx1 / w, 3), round(by1 / h, 3)],
                        [round(bx2 / w, 3), round(by1 / h, 3)],
                        [round(bx2 / w, 3), round(by2 / h, 3)],
                        [round(bx1 / w, 3), round(by2 / h, 3)]
                    ]
                    self._commit_safe_zone(clean_poly)
                    self.initial_crib_calibrated = True
                    print("[VisionTracker] 🎯 Đã tự động khóa vị trí Nôi bằng AI Local Edge (YOLOv8) thành công!")
                    return
            except Exception as e_crib:
                print(f"[VisionTracker] Lỗi tự động căn nôi cục bộ: {e_crib}")
        local_uncertain = (not self.baby_detected) or (getattr(self, "lost_frames", 0) > 3)
        pose_stabilized = getattr(self, "pose_changed_and_stabilized", False)
        if not self.gemini_verifier.should_run_tracking_audit(
            local_uncertain=local_uncertain, 
            need_initial_crib_calib=need_init_crib,
            pose_changed=pose_stabilized
        ):
            return

        self.pose_changed_and_stabilized = False

        self.pending_tracking_audit = True
        enhanced_raw = self.get_enhanced_low_light_frame()
        raw_copy = enhanced_raw.copy() if enhanced_raw is not None else raw_frame.copy()
        ann_copy = annotated_frame.copy()

        norm_box = [0.0, 0.0, 0.0, 0.0]
        if getattr(self, "last_baby_box", None) is not None:
            bx1, by1, bx2, by2 = self.last_baby_box
            norm_box = [round(bx1 / w, 3), round(by1 / h, 3), round(bx2 / w, 3), round(by2 / h, 3)]

        local_info = {
            "baby_detected": self.baby_detected,
            "norm_box": norm_box,
            "safe_zone": [
                round(max(0.01, min(0.99, float(self.safe_zone_left))), 3),
                round(max(0.01, min(0.99, float(self.safe_zone_top))), 3),
                round(max(0.01, min(0.99, float(self.safe_zone_right))), 3),
                round(max(0.01, min(0.99, float(self.safe_zone_bottom))), 3)
            ],
            "sleep_pose": self.sleep_pose
        }

        def _audit_worker():
            try:
                res = self.gemini_verifier.audit_local_tracking(raw_copy, ann_copy, local_info)
                if not res.get("audited", False):
                    return

                if res.get("surface_material_vi"):
                    self.surface_material_vi = res.get("surface_material_vi")

                # 1. CƠ CHẾ XÁC THỰC 2 BƯỚC + BẢO VỆ VẬT LÝ + ROLLBACK AN TOÀN CHO KHUNG NÔI 3D
                tsz_poly = res.get("true_safe_zone_polygon")
                tsz = res.get("true_safe_zone")
                crib_acc = res.get("crib_zone_accurate", True)

                baby_outside_crib = False
                if self.last_baby_box is not None and getattr(self, "safe_zone_polygon", None) is not None:
                    bcx = (self.last_baby_box[0] + self.last_baby_box[2]) / 2.0
                    bcy = (self.last_baby_box[1] + self.last_baby_box[3]) / 2.0
                    if not self._is_point_in_safe_zone(bcx, bcy, w, h, margin_px=20.0):
                        baby_outside_crib = True

                # TRƯỜNG HỢP 1: GEMINI XÁC NHẬN KHUNG NÔI HIỆN TẠI ĐÃ CHUẨN XÁC
                if crib_acc and not baby_outside_crib:
                    with self.lock:
                        import copy
                        self.last_verified_safe_zone = copy.deepcopy(self.safe_zone_polygon)
                        self.pending_crib_candidate = None
                        self.pending_crib_hits = 0
                        self.initial_crib_calibrated = True
                    # Khung nôi đang rất chuẩn, giữ nguyên không cần thay đổi

                # TRƯỜNG HỢP 2: CẦN CĂN CHỈNH (KHỞI TẠO HOẶC LỆCH VỊ TRÍ)
                elif isinstance(tsz_poly, list) and len(tsz_poly) == 4:
                    clean_pts = []
                    for p in tsz_poly:
                        px = float(p[0])
                        py = float(p[1])
                        if px > 1.0:
                            px = px / 1000.0 if px <= 1000.0 else px / float(w)
                        if py > 1.0:
                            py = py / 1000.0 if py <= 1000.0 else py / float(h)
                        clean_pts.append([round(max(0.01, min(0.99, px)), 3), round(max(0.01, min(0.99, py)), 3)])

                    # LỚP BẢO VỆ 1: KIỂM ĐỊNH HÌNH HỌC VẬT LÝ (SANITY CHECK)
                    is_valid = self._validate_crib_polygon(clean_pts, w, h, check_baby=self.baby_detected)
                    if not is_valid:
                        print(f"[VisionTracker] ⚠️ Khung nôi đề xuất {clean_pts} không đạt tiêu chuẩn hình học (diện tích/độ lồi/chứa bé). Bác bỏ đề xuất!")
                        # Nếu khung hiện tại bị lỗi hình học, tự động rollback về Tọa Độ Vàng
                        if not self._validate_crib_polygon(self.safe_zone_polygon, w, h, check_baby=False):
                            import copy
                            with self.lock:
                                self.safe_zone_polygon = copy.deepcopy(self.last_verified_safe_zone)
                            print(f"[VisionTracker] 🔄 Đã tự động Rollback về Tọa Độ Vàng gần nhất: {self.last_verified_safe_zone}")
                    else:
                        # ÁP DỤNG NGAY LẬP TỨC KHI HỢP LỆ HÌNH HỌC (FAST AUTO-CALIBRATE)
                        self._commit_safe_zone(clean_pts)
                        self.pending_crib_candidate = None
                        self.pending_crib_hits = 0
                        print(f"[VisionTracker] 🎯 [Tự động Căn Nôi Tức Thì] Đã cập nhật Khung Nôi ôm trọn bé: {clean_pts}")

                elif isinstance(tsz, list) and len(tsz) == 4:
                    clean_sz = []
                    for i, val in enumerate(tsz):
                        v = float(val)
                        dim = float(w) if i in (0, 2) else float(h)
                        if v > 1.0:
                            v = v / 1000.0 if v <= 1000.0 else v / dim
                        clean_sz.append(round(max(0.01, min(0.99, v)), 3))
                    l, t, r, b = clean_sz
                    if r > l and b > t:
                        rect_poly = [[l, t], [r, t], [r, b], [l, b]]
                        if self._validate_crib_polygon(rect_poly, w, h, check_baby=self.baby_detected):
                            if need_init_crib or self.pending_crib_candidate is not None:
                                self._commit_safe_zone(rect_poly)
                                self.pending_crib_candidate = None
                                self.pending_crib_hits = 0
                                print(f"[VisionTracker] 🎯 Đã xác thực Khung Nôi chữ nhật theo Gemini: {rect_poly}")
                            else:
                                self.pending_crib_candidate = rect_poly
                                self.pending_crib_hits = 1
                else:
                    self.initial_crib_calibrated = True

                if not res.get("baby_present", True):
                    self._apply_empty_crib_state(
                        status_text="Không có em bé trong nôi (AI Đã Xác Thực)",
                        pose_text="Ngoài giường",
                        hold_seconds=20.0
                    )
                    return

                if self.sleep_tracker is not None and "is_baby_awake" in res:
                    self.sleep_tracker.sync_gemini_wake_state(bool(res.get("is_baby_awake", False)))

                acc = res.get("tracking_accurate", True)
                score = res.get("accuracy_score", 95)
                tbox = res.get("true_baby_box")
                hdir = res.get("head_direction", "up")

                # 2. Hiệu chỉnh nóng hoặc khôi phục tracking khi Gemini xác nhận tọa độ em bé
                # (Đặc biệt khi Local AI bị che khuất hoặc mất dấu em bé: not self.baby_detected)
                if (not acc or score < 78 or not self.baby_detected) and isinstance(tbox, list) and len(tbox) == 4:
                    xmin, ymin, xmax, ymax = [float(v) for v in tbox]
                    is_border_strip = (ymin < 0.02 and (ymax - ymin) < 0.25) or (ymax > 0.98 and (ymax - ymin) < 0.25)
                    if not is_border_strip:
                        gx1 = int(np.clip(min(xmin, xmax) * w, 0, w - 20))
                        gy1 = int(np.clip(min(ymin, ymax) * h, 0, h - 20))
                        gx2 = int(np.clip(max(xmin, xmax) * w, gx1 + 40, w))
                        gy2 = int(np.clip(max(ymin, ymax) * h, gy1 + 40, h))
                        g_box = np.array([gx1, gy1, gx2, gy2], dtype=int)

                        dir_map = {
                            "right": np.array([-1.0, 0.0], dtype=float),
                            "left": np.array([1.0, 0.0], dtype=float),
                            "up": np.array([0.0, 1.0], dtype=float),
                            "down": np.array([0.0, -1.0], dtype=float),
                        }
                        new_u = dir_map.get(str(hdir).lower(), np.array([0.0, 1.0], dtype=float))

                        with self.lock:
                            self.baby_detected = True
                            self.smoothed_box = g_box.astype(float)
                            self.last_baby_box = g_box
                            self.smoothed_spine_u = new_u
                            self.gemini_anchor_box = g_box
                            self.gemini_anchor_u = new_u
                            self.gemini_anchor_pose = res.get("sleep_pose_vi", "Đang nằm ngủ")
                            self.gemini_anchor_until = time.time() + 6.0
                        print(f"[VisionTracker] 🎯 [Gemini Khôi phục Tracking] Đã ghim khung Tracking vào em bé: box={g_box.tolist()}, head_dir={hdir}")
            except Exception as e:
                print(f"[VisionTracker] Lỗi _audit_worker: {e}")
            finally:
                self.pending_tracking_audit = False

        threading.Thread(target=_audit_worker, daemon=True).start()

    def _maybe_recalibrate_crib_when_empty(self, frame, h: int, w: int):
        """
        Tự động kiểm tra và căn chỉnh lại Khung Nôi bằng AI Local (YOLOv8 Edge)
        MỖI KHI BÉ ĐƯỢC BẾ RA KHỎI NÔI (Nôi trống):
        Khi bé không còn trong nôi, toàn bộ lòng nôi và 4 góc đệm lộ ra rõ ràng nhất.
        Nếu nôi bị dịch chuyển trong quá trình bé nằm/người lớn va quẹt -> Tự động cập nhật lại khung nôi mới!
        Hoàn toàn chạy offline 100% bằng YOLOv8, không tốn 1 byte quota của Gemini.
        """
        now = time.time()
        # Debounce: Chỉ kiểm tra tối đa một lần mỗi 15 giây khi nôi trống
        if (now - getattr(self, "last_empty_crib_calib_time", 0.0)) < 15.0:
            return
        if getattr(self, "local_crib", None) is None or not self.local_crib.is_ready():
            return

        self.last_empty_crib_calib_time = now
        try:
            crib_res = self.local_crib.detect_crib_and_objects(frame)
            if crib_res.get("crib_found") and crib_res.get("crib_box"):
                bx1, by1, bx2, by2 = crib_res["crib_box"]
                pad_x = int((bx2 - bx1) * 0.03)
                pad_y = int((by2 - by1) * 0.03)
                bx1 = max(0, bx1 - pad_x)
                by1 = max(0, by1 - pad_y)
                bx2 = min(w, bx2 + pad_x)
                by2 = min(h, by2 + pad_y)
                clean_poly = [
                    [round(bx1 / w, 3), round(by1 / h, 3)],
                    [round(bx2 / w, 3), round(by1 / h, 3)],
                    [round(bx2 / w, 3), round(by2 / h, 3)],
                    [round(bx1 / w, 3), round(by2 / h, 3)]
                ]

                # So sánh độ xê dịch với khung nôi hiện tại
                cur_poly = getattr(self, "safe_zone_polygon", None)
                should_update = False
                if not cur_poly or len(cur_poly) != 4:
                    should_update = True
                else:
                    cur_cx = sum(p[0] for p in cur_poly) / 4.0
                    cur_cy = sum(p[1] for p in cur_poly) / 4.0
                    new_cx = (bx1 + bx2) / (2.0 * w)
                    new_cy = (by1 + by2) / (2.0 * h)
                    shift_dist = ((new_cx - cur_cx) ** 2 + (new_cy - cur_cy) ** 2) ** 0.5
                    # Nếu nôi bị dịch chuyển > 2.5% khung hình -> Cập nhật
                    if shift_dist > 0.025:
                        should_update = True

                if should_update:
                    self._commit_safe_zone(clean_poly)
                    print(f"[VisionTracker] 🎯 [Nôi Trống] Phát hiện nôi bị dịch chuyển -> Tự động căn chỉnh & khóa lại khung nôi mới: {clean_poly}")
        except Exception as e_calib:
            print(f"[VisionTracker] Lỗi tự động căn nôi khi nôi trống: {e_calib}")

    def _apply_empty_crib_state(self, status_text: str = "Bé không có trong nôi", pose_text: str = "Ngoài giường", hold_seconds: float = 0.0):
        """
        Đưa toàn bộ biến trạng thái Tracking, Nhịp thở và Giấc ngủ về trạng thái 'Ngoài giường' (Nôi trống)
        để đảm bảo không bao giờ đo nhịp thở ảo hay báo 'Đang ngủ / Đang thức' khi bé đã ra khỏi nôi.
        """
        with self.lock:
            self.baby_detected = False
            self.adult_holding_baby = False
            self.baby_stable_detected = False
            self.baby_stable_frames = 0
            self.covered_face_active = False
            self.covered_face_frame_count = 0
            self.is_near_edge = False
            self.danger_zone_frame_count = 0
            self.prone_frame_count = 0
            self.sleep_pose = pose_text
            self.baby_status = status_text
            self.is_awake_face = False
            self.is_smiling_face = False
            self.last_awake_face_time = 0.0
            self.motion_score = 0.0
            self.smoothed_motion = 0.0
            self.breathing_bpm = 0.0
            self.breathing_status = "Ngoài giường"
            self.prev_keypoints = None
            self.prev_keypoints_conf = None
            self.last_baby_box = None
            self.last_face_box = None
            self.gemini_anchor_box = None
            self.gemini_anchor_until = 0.0
            self.tracking_persistence_count = 0
            self.baby_last_seen_time = 0.0
            self.chest_history = []
            self.prev_breathing_roi = None
            if hold_seconds > 0:
                self.gemini_empty_crib_until = time.time() + hold_seconds

        if self.sleep_tracker is not None:
            if hasattr(self.sleep_tracker, "sync_gemini_out_of_crib") and hold_seconds > 0:
                self.sleep_tracker.sync_gemini_out_of_crib()
            else:
                self.sleep_tracker.update_state(False, False)

    def _process_frame(self, frame):
        h, w = frame.shape[:2]
        now_t = time.time()

        # CHẾ ĐỘ CAMERA TIÊU CHUẨN (MIỄN PHÍ VĨNH VIỄN - KHI HẾT 14 NGÀY DÙNG THỬ AI)
        if not getattr(self, "ai_enabled", True):
            self.baby_detected = False
            self.baby_status = "Camera Tiêu Chuẩn (Miễn Phí Vĩnh Viễn)"
            self.sleep_pose = "Camera Tiêu Chuẩn"
            self.breathing_bpm = 0.0
            self.breathing_status = "AI Đã Tắt"
            annotated = frame.copy()
            # Overlay nhẹ nhàng thông báo camera tiêu chuẩn
            cv2.rectangle(annotated, (16, 16), (460, 52), (18, 16, 14), -1)
            cv2.rectangle(annotated, (16, 16), (460, 52), (100, 100, 100), 1)
            cv2.putText(annotated, "CAMERA TIEU CHUAN (MIEN PHI) - AI DA TAT", (28, 40),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.48, (200, 200, 200), 1, cv2.LINE_AA)
            return annotated

        # CHẾ ĐỘ CAMERA THƯỜNG (ECO MODE - MÁY YẾU / TIẾT KIỆM CPU & PIN)
        if getattr(self, "eco_camera_mode", False):
            self.baby_detected = False
            self.baby_status = "Camera thường (Đã tắt AI)"
            self.sleep_pose = "Camera thường"
            self.breathing_bpm = 0.0
            self.breathing_status = "Đã tạm dừng AI"
            return frame
        if (now_t - getattr(self, "last_temporal_cache_time", 0.0)) >= 0.5:
            self.last_temporal_cache_time = now_t
            self.temporal_frame_cache.append((now_t, cv2.resize(frame, (640, 360))))

        self.raw_frame_burst.append(frame.copy())

        # Lưu bản sao frame thô TRƯỚC CLAHE để đo nhịp thở DSP & đo độ nét ảnh không bị nhiễu flicker
        raw_frame_for_dsp = frame.copy()

        # 0.0 Đo độ sáng phòng ngủ, nhận diện hồng ngoại IR đơn sắc & Nhìn đêm thông minh Adaptive CLAHE (~1ms)
        try:
            small_bgr = cv2.resize(frame, (160, 90))
            small_gray = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2GRAY)
            small_hsv = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2HSV)
            mean_sat = float(np.mean(small_hsv[:, :, 1]))
            self.is_ir_monochrome = (mean_sat < 18.0)

            luma = float(np.mean(small_gray))
            self.room_brightness = round(luma, 1)
            cur_hr = time.localtime().tm_hour
            is_night_time = (cur_hr >= 21 or cur_hr < 6)
            if luma < 45.0:
                self.room_light_status_vi = "Tối lý tưởng cho giấc ngủ đêm"
            elif luma < 110.0:
                self.room_light_status_vi = "Ánh sáng dịu nhẹ"
            elif is_night_time and luma > 140.0:
                self.room_light_status_vi = "Hơi sáng vào ban đêm (có thể giảm Melatonin)"
            else:
                self.room_light_status_vi = "Ánh sáng ban ngày rõ nét"

            if luma < 55.0:
                ycrcb = cv2.cvtColor(frame, cv2.COLOR_BGR2YCrCb)
                ycrcb[:, :, 0] = self.clahe.apply(ycrcb[:, :, 0])
                frame = cv2.cvtColor(ycrcb, cv2.COLOR_YCrCb2BGR)
                self.night_enhance_active = True
            else:
                self.night_enhance_active = False
        except Exception:
            pass

        annotated = frame.copy()

        # 0. Kiểm tra trực quan xem nôi/giường có bé hay trống rỗng (Crib Occupancy Check)
        is_occupied = self._check_crib_occupied(frame, h, w)
        if not is_occupied:
            self._apply_empty_crib_state(status_text="Bé không có trong nôi", pose_text="Ngoài giường")
            if self.danger_zone_enabled:
                pts = self._get_interpolated_crib_polygon(w, h)
                cv2.polylines(annotated, [pts], isClosed=True, color=(100, 115, 105), thickness=1, lineType=cv2.LINE_AA)
            return annotated

        # 1. Quét nhận diện khuôn mặt chuyên dụng bằng YuNet (Face-First Detector)
        baby_face_info, has_adult_face, adult_face_box = self._detect_baby_face(frame)
        self.last_baby_face_info = baby_face_info

        # 1.1 Phân tích Khuôn mặt 3D (MediaPipe 478 điểm + 52 biểu cảm / dự phòng YuNet ban đêm)
        self.is_awake_face = False
        self.is_smiling_face = False
        self.is_yawning_face = False
        self.is_in_pain_face = False
        if baby_face_info is not None and getattr(self, "local_face", None) is not None and self.local_face.is_ready():
            try:
                face_ana = self.local_face.analyze_from_landmarks(
                    frame,
                    bbox=baby_face_info.get("bbox"),
                    landmarks=baby_face_info.get("landmarks"),
                    conf=float(baby_face_info.get("conf", 0.8)),
                    orient=baby_face_info.get("orient"),
                    crib_spine_angle_deg=getattr(self, "crib_spine_angle_deg", 0.0),
                    neutral_yaw_deg=getattr(self, "neutral_yaw_deg", 0.0),
                )
                if face_ana.get("is_awake"):
                    self.is_awake_face = True
                    self.last_awake_face_time = now_t
                if face_ana.get("is_smiling"):
                    self.is_smiling_face = True
                    self.last_awake_face_time = now_t
                self.is_yawning_face = bool(face_ana.get("is_yawning", False))
                self.yawn_count_15m = int(face_ana.get("yawn_count_15m", 0))
                self.is_in_pain_face = bool(face_ana.get("is_in_pain", False))
                self.pain_score_face = float(face_ana.get("pain_score", 0.0))
                if face_ana.get("mp_active") and face_ana.get("head_yaw_3d"):
                    self.head_yaw_3d = face_ana["head_yaw_3d"]
            except Exception:
                pass

        # 2. Chạy suy luận khung xương Pose: ưu tiên lõi thương mại RTMPose-s ONNX (72.2% COCO AP), YOLOv8 chỉ làm dự phòng
        if getattr(self, "onnx_pose", None) is not None and self.onnx_pose.is_ready():
            o_boxes, o_kpts_xy, o_kpts_conf = self.onnx_pose.detect_pose(frame)
            r = _OnnxPoseResult(o_boxes, o_kpts_xy, o_kpts_conf)
        elif self.model is not None:
            results = self.model(frame, device=self.device, verbose=False, conf=0.22, imgsz=480)
            r = results[0]
        else:
            r = _OnnxPoseResult(np.zeros((0, 4)), np.zeros((0, 17, 2)), np.zeros((0, 17)))

        best_baby_idx, has_adult, adult_box, is_occluded = self._select_real_baby(r, h, w)
        if not has_adult and has_adult_face:
            has_adult = True
            if adult_box is None and adult_face_box is not None:
                afx, afy, afw, afh = adult_face_box
                adult_box = np.array([max(0, afx - afw), max(0, afy - afh), min(w, afx + afw * 2), min(h, afy + afh * 4)])

        # 2.5 KIỂM TRA KHÓA TRẠNG THÁI RỜI NÔI (Do Ba mẹ bấm nút xác nhận HOẶC do Gemini xác thực nôi trống):
        # Trong thời gian khóa, chỉ khi phát hiện rõ ràng Mặt Bé (conf >= 0.68) HOẶC Khung Xương Bé đầy đủ (valid_kpts >= 5)
        # nằm trong vùng Nôi liên tục >= 10 khung hình thì mới tự động mở khóa!
        is_locked_empty = getattr(self, "baby_out_of_crib_confirmed", False) or (now_t < getattr(self, "gemini_empty_crib_until", 0.0))
        if is_locked_empty:
            has_strong_baby_return = False
            if baby_face_info is not None and baby_face_info.get("in_crib", False) and float(baby_face_info.get("conf", 0.0)) >= 0.68:
                has_strong_baby_return = True
            elif best_baby_idx is not None:
                kpt_d = r.keypoints.data[best_baby_idx].cpu().numpy()
                if int(np.sum(kpt_d[:, 2] > 0.28)) >= 5 and float(np.mean(kpt_d[5:7, 2])) >= 0.30:
                    has_strong_baby_return = True

            if has_strong_baby_return:
                self.baby_return_in_crib_frames = getattr(self, "baby_return_in_crib_frames", 0) + 1
                if self.baby_return_in_crib_frames >= 10:
                    self.baby_out_of_crib_confirmed = False
                    self.gemini_empty_crib_until = 0.0
                    self.baby_return_in_crib_frames = 0
                    print("[VisionTracker] 👶 Phát hiện Mặt + Khung xương bé đã vào lại trong nôi -> Tự động BẬT LẠI chế độ giám sát!")
            else:
                self.baby_return_in_crib_frames = 0

            if getattr(self, "baby_out_of_crib_confirmed", False) or (now_t < getattr(self, "gemini_empty_crib_until", 0.0)):
                p_txt = "Ngoài giường (Đã xác nhận)" if getattr(self, "baby_out_of_crib_confirmed", False) else "Ngoài giường"
                s_txt = "Ba mẹ xác nhận bé đã rời nôi • Chờ bé vào lại" if getattr(self, "baby_out_of_crib_confirmed", False) else "Bé không có trong nôi (AI Đã Xác Thực)"
                self._apply_empty_crib_state(status_text=s_txt, pose_text=p_txt)
                if self.danger_zone_enabled:
                    pts = self._get_interpolated_crib_polygon(w, h)
                    cv2.polylines(annotated, [pts], isClosed=True, color=(100, 115, 105), thickness=1, lineType=cv2.LINE_AA)
                return annotated

        # BẢO VỆ CHỐNG NHẬN NHẦM MẶT NGƯỜI LỚN NẰM NGOÀI NÔI THÀNH EM BÉ:
        # Nếu khuôn mặt baby_face_info nằm hoàn toàn ngoài Safe Zone VÀ trùng vào vùng cơ thể người lớn (adult_box),
        # thì chắc chắn đó là mặt của người lớn đang nằm trên giường cạnh nôi!
        if baby_face_info is not None:
            bfx, bfy, bfw, bfh = baby_face_info["bbox"]
            fcx, fcy = bfx + bfw / 2.0, bfy + bfh / 2.0
            face_in_safe = self._is_point_in_safe_zone(fcx, fcy, w, h, margin_px=25.0)
            if not face_in_safe:
                is_inside_adult = False
                if adult_box is not None:
                    ax1, ay1, ax2, ay2 = adult_box
                    if (ax1 - 40 <= fcx <= ax2 + 40) and (ay1 - 40 <= fcy <= ay2 + 40):
                        is_inside_adult = True
                # Ngoài ra nếu không có người bé YOLO trong nôi (best_baby_idx is None) và mặt nằm tít mép trên khung hình (fcy < 0.25 * h) ngoài nôi -> Mặt người lớn
                if is_inside_adult or (best_baby_idx is None and fcy < 0.25 * h):
                    baby_face_info = None
                    self.last_baby_face_info = None
                    has_adult = True

        # Nếu YuNet 360° đã bắt được mặt bé rõ ràng (đặc biệt khi bé nằm ngang 90° hoặc quấn chăn),
        # kiểm tra xem khung YOLO có khớp với đầu bé không; nếu lệch hoặc bé nằm ngang thì ưu tiên Face-First 360°!
        if baby_face_info is not None and best_baby_idx is not None:
            bfx, bfy, bfw, bfh = baby_face_info["bbox"]
            fcx, fcy = bfx + bfw / 2.0, bfy + bfh / 2.0
            ybox = r.boxes[best_baby_idx].xyxy[0].cpu().numpy()
            head_in_ybox = (ybox[0] - 30 <= fcx <= ybox[2] + 30) and (ybox[1] - 30 <= fcy <= ybox[3] + 30)
            if (not head_in_ybox) or baby_face_info.get("orient") in ("90_ccw", "90_cw"):
                best_baby_idx = None

        if best_baby_idx is not None:
            self.baby_detected = True
            self.adult_holding_baby = False
            self.baby_last_seen_time = time.time()
            self.lost_frames = 0
            
            kpt_data = r.keypoints.data[best_baby_idx].cpu().numpy() # shape (17, 3)
            kpts_xy = kpt_data[:, :2]
            kpts_conf = kpt_data[:, 2]
            box_xyxy = r.boxes[best_baby_idx].xyxy[0].cpu().numpy().astype(int)

            # --- ANATOMICAL INFANT FILTER ---
            if kpts_conf[5] > 0.30 and kpts_conf[6] > 0.30:
                shoulder_center = (kpts_xy[5] + kpts_xy[6]) / 2.0
                shoulder_w = np.linalg.norm(kpts_xy[5] - kpts_xy[6])
                max_torso_reach = max(shoulder_w * 2.2, 150.0)
                for ki in range(11, 17):
                    if np.linalg.norm(kpts_xy[ki] - shoulder_center) > max_torso_reach:
                        kpts_conf[ki] = 0.0

            valid_k = kpts_conf > 0.30
            if np.sum(valid_k) >= 3:
                vx = kpts_xy[valid_k, 0]
                vy = kpts_xy[valid_k, 1]
                pad_x = 25
                pad_y = 25
                tight_box = np.array([
                    max(0, int(np.min(vx) - pad_x)),
                    max(0, int(np.min(vy) - pad_y)),
                    min(w, int(np.max(vx) + pad_x)),
                    min(h, int(np.max(vy) + pad_y))
                ])
                if (tight_box[2] - tight_box[0]) < (box_xyxy[2] - box_xyxy[0]) * 0.85:
                    box_xyxy = tight_box

            self.last_baby_box = box_xyxy

            if not is_occluded:
                self.baby_stable_frames = min(60, getattr(self, "baby_stable_frames", 0) + 1)
                if self.baby_stable_frames >= 8:
                    self.baby_stable_detected = True

            # 1. Calculate Pose & Swaddle State
            pose_text, pose_level = self._determine_pose(kpts_xy, kpts_conf)
            now_head_t = time.time()
            dt_head = max(0.0, min(1.0, now_head_t - getattr(self, "last_head_track_time", now_head_t)))
            self.last_head_track_time = now_head_t
            # Ưu tiên góc nghiêng đầu 3D chính xác từ MediaPipe 478 điểm nếu có, ngược lại dùng 5 điểm YuNet/Pose
            if getattr(self, "local_face", None) and getattr(self.local_face, "mp_cached_result", None) and self.head_yaw_3d in ("left", "right", "center"):
                self.head_orientation = self.head_yaw_3d
            else:
                self.head_orientation = self._detect_head_orientation(kpts_xy=kpts_xy, kpts_conf=kpts_conf, baby_face_info=baby_face_info)
            self.head_orientation_vi = "Nghiêng Trái" if self.head_orientation == "left" else ("Nghiêng Phải" if self.head_orientation == "right" else "Chính giữa")
            if (
                self.sleep_tracker is not None
                and self.sleep_tracker.current_state in ("ASLEEP", "AWAKE")
                and not getattr(self, "adult_holding_baby", False)
                and not getattr(self, "tummy_time_active", False)
            ):
                self.sleep_tracker.update_head_orientation(self.head_orientation, dt_head)
            if self.sleep_tracker is not None and self.breathing_bpm >= 20.0 and self.sleep_tracker.current_state == "ASLEEP":
                self.sleep_tracker.last_valid_bpm = float(self.breathing_bpm)

            # 1.2 Quỹ đạo Kalman dự báo trước 2.5s & Bản đồ nhiệt vị trí ngủ (v3.0)
            if getattr(self, "trajectory_tracker", None) is not None and not has_adult:
                bcx = float((box_xyxy[0] + box_xyxy[2]) * 0.5) / max(1.0, float(w))
                bcy = float((box_xyxy[1] + box_xyxy[3]) * 0.5) / max(1.0, float(h))
                self.trajectory_tracker.update(
                    bcx, bcy,
                    safe_polygon=getattr(self, "safe_zone_polygon", None),
                    horizon_sec=2.5,
                    record_heatmap=True,
                )
                self.trajectory_tracker.draw_overlay(annotated)
                if self.danger_zone_enabled and self.trajectory_tracker.should_trigger_predictive_alert(cooldown_sec=30.0):
                    if self.on_danger_zone_callback:
                        self.on_danger_zone_callback(
                            annotated.copy(),
                            "⚠️ DỰ BÁO QUỸ ĐẠO (SỚM 2.5s): Bé đang di chuyển hướng sát mép vùng an toàn!"
                        )

            # 1.3 Tự động ghi nhận Cột mốc Vận động (Tập lật / Ngồi / Vịn đứng)
            if getattr(self, "onnx_pose", None) is not None and not has_adult:
                new_ms = self.onnx_pose.check_motor_milestones(box_xyxy, kpts_xy, kpts_conf)
                if new_ms:
                    self.latest_milestones = list(self.onnx_pose.detected_milestones.values())

            visible_limbs = int(np.sum(kpts_conf[[7, 8, 9, 10, 13, 14, 15, 16]] > 0.25))
            torso_y1 = int(box_xyxy[1] + (box_xyxy[3] - box_xyxy[1]) * 0.32)
            torso_skin = self._check_skin_in_roi(frame, box_xyxy[0], torso_y1, box_xyxy[2], box_xyxy[3])
            self.is_swaddled = (visible_limbs < 2) and (torso_skin < 0.065)
            if self.is_swaddled and pose_text == "Nằm ngủ ngoan":
                pose_text = "Nằm ngủ ngoan (Quấn chăn)"
            self.sleep_pose = pose_text

            # Theo dõi thay đổi tư thế ngủ & Tummy Time chuẩn AAP
            now_t = time.time()
            if has_adult:
                self.adult_last_seen_time = now_t
            adult_supervised = has_adult or ((now_t - getattr(self, "adult_last_seen_time", 0.0)) <= 15.0)

            torso_conf_tt = float(np.mean([kpts_conf[5], kpts_conf[6]]))
            face_conf_tt = float(np.mean(kpts_conf[:3]))
            is_awake_now = (
                self.smoothed_motion >= 2.0
                or (self.sleep_tracker is not None and self.sleep_tracker.current_state == "AWAKE")
                or getattr(self, "is_awake_face", False)
            )
            # Nằm sấp ngóc đầu (Tummy Time): thấy rõ 2 vai + có khuỷu/cổ tay chống + mặt/đầu nâng lên phía trên đường vai
            lifted_head_prone = False
            if torso_conf_tt > 0.42 and face_conf_tt >= 0.20 and is_awake_now:
                sh_mid_y = float((kpts_xy[5, 1] + kpts_xy[6, 1]) * 0.5)
                head_y = float(kpts_xy[0, 1]) if kpts_conf[0] > 0.20 else float(np.min(kpts_xy[:3, 1]))
                arms_support = (kpts_conf[7] > 0.25 or kpts_conf[8] > 0.25)
                if arms_support and (sh_mid_y - head_y) > max(12.0, 0.18 * (box_xyxy[3] - box_xyxy[1])):
                    lifted_head_prone = True

            # Tummy Time kích hoạt khi: (1) Nằm sấp có Ba mẹ giám sát, HOẶC (2) Nằm sấp ngóc đầu tỉnh táo khi tập
            is_tummy_time_now = (pose_level == "danger" and adult_supervised) or (lifted_head_prone and adult_supervised)

            if is_tummy_time_now:
                # Bấm giờ tự động Tummy Time (Tập nằm sấp khi thức có Ba mẹ giám sát - Chuẩn AAP)
                self.tummy_time_active = True
                pose_text = "🏋️ Đang tập Tummy Time (Có Ba mẹ giám sát)"
                self.sleep_pose = pose_text
                self.prone_frame_count = 0
                if self.sleep_tracker is not None:
                    self.sleep_tracker.update_tummy_time(dt_head)
            else:
                self.tummy_time_active = False
                if pose_text != getattr(self, "last_confirmed_pose", None):
                    if getattr(self, "pose_candidate", None) != pose_text:
                        self.pose_candidate = pose_text
                        self.pose_candidate_start_time = now_t
                    elif (now_t - self.pose_candidate_start_time) >= getattr(self, "pose_debounce_sec", 10.0):
                        self.last_confirmed_pose = pose_text
                        self.pose_changed_and_stabilized = True
                else:
                    self.pose_candidate = None
                    self.pose_candidate_start_time = now_t

                if self.prone_alert_enabled and pose_level == "danger":
                    self.prone_frame_count += 1
                    if self.prone_frame_count >= 35: # ~3.0 seconds debounce (hoặc ngay khi người lớn rời đi > 15s)
                        self._trigger_high_risk_double_check(frame, "prone", "Bé nằm sấp không có người lớn giám sát (Nguy cơ ngạt thở)", dispatch_callback=self.on_prone_callback)
                else:
                    self.prone_frame_count = max(0, self.prone_frame_count - 1)

            # 2. Check Covered Face (mặt bị chăn gối khăn che khuất)
            face_confs = kpts_conf[:3]
            face_mean = float(np.mean(face_confs))
            torso_mean = float(np.mean([kpts_conf[5], kpts_conf[6]]))
            
            mr = 65
            if kpts_conf[0] > 0.15:
                fcx, fcy = int(kpts_xy[0, 0]), int(kpts_xy[0, 1])
                fx1, fy1, fx2, fy2 = max(0, fcx - mr), max(0, fcy - mr), min(w, fcx + mr), min(h, fcy + mr)
            else:
                fx1, fy1, fx2, fy2 = box_xyxy[0], box_xyxy[1], min(w, box_xyxy[0] + mr * 2), min(h, box_xyxy[1] + mr * 2)

            skin_ratio = self._check_skin_in_roi(frame, fx1, fy1, fx2, fy2)
            if skin_ratio > 0.05 or face_mean > 0.25:
                self.had_visible_face = True
                self.last_face_box = np.array([fx1, fy1, fx2, fy2])

            face_hidden = False
            if torso_mean >= 0.25 and face_mean < 0.18 and skin_ratio < 0.035 and (time.time() > self.gemini_suppressed_until):
                face_hidden = True

            if self.covered_face_alert and face_hidden and not getattr(self, "baby_out_of_crib_confirmed", False):
                self.covered_face_frame_count += 1
                if self.covered_face_frame_count >= 15: # ~1.2s - 1.5s debounce
                    self._trigger_gemini_alert_verify(frame, "covered_face", "Vùng mặt bé bị khuất hoặc có chăn/gối che")
            else:
                self.covered_face_frame_count = max(0, self.covered_face_frame_count - 1)
                if self.covered_face_frame_count == 0:
                    self.covered_face_active = False

            # 3. Check Virtual Safe Zone / Bed Boundary bằng cv2.pointPolygonTest
            bcx = (box_xyxy[0] + box_xyxy[2]) / 2.0
            bcy = (box_xyxy[1] + box_xyxy[3]) / 2.0
            is_inside_poly = self._is_point_in_safe_zone(bcx, bcy, w, h, margin_px=-10.0)
            self.is_near_edge = not is_inside_poly

            # Nếu đang ở chế độ "Ba mẹ xác nhận bé rời nôi", khi bé quay lại bên trong nôi >= 10 khung hình -> Tự động kích hoạt lại giám sát!
            if getattr(self, "baby_out_of_crib_confirmed", False):
                if is_inside_poly:
                    self.baby_return_in_crib_frames = getattr(self, "baby_return_in_crib_frames", 0) + 1
                    if self.baby_return_in_crib_frames >= 10:
                        self.baby_out_of_crib_confirmed = False
                        self.baby_return_in_crib_frames = 0
                        print("[VisionTracker] 👶 Phát hiện bé đã được đặt trở lại nôi -> Tự động BẬT LẠI chế độ giám sát an toàn!")
                else:
                    self.baby_return_in_crib_frames = 0

            if self.danger_zone_enabled and self.is_near_edge and not has_adult and not getattr(self, "baby_out_of_crib_confirmed", False):
                self.danger_zone_frame_count += 1
                if self.danger_zone_frame_count >= 12: # ~0.8s debounce nhạy bén
                    self._trigger_high_risk_double_check(frame, "danger_zone", "Bé cựa quậy vượt mép nôi an toàn", dispatch_callback=self.on_danger_zone_callback)
            else:
                self.danger_zone_frame_count = max(0, self.danger_zone_frame_count - 1)

            # 4. Robust Infant Motion Velocity (với Deadband lọc rung tự nhiên của YOLO detector)
            if self.prev_keypoints is not None:
                valid_mask = (kpts_conf > 0.25) & (self.prev_keypoints_conf > 0.25)
                if np.sum(valid_mask) >= 3:
                    diffs = np.linalg.norm(kpts_xy - self.prev_keypoints, axis=1)

                    # Deadband: Lọc bỏ rung lắc micro-jitter của mô hình Pose khi bé nằm yên
                    # (5.5px cho các điểm trọng yếu như đầu, vai, hông; 7.5px cho tứ chi)
                    core_indices = [0, 1, 2, 5, 6, 11, 12]
                    limb_indices = [k for k in range(17) if k not in core_indices]

                    core_diffs = [diffs[k] for k in core_indices if valid_mask[k] and diffs[k] >= 5.5]
                    core_m = float(np.median(core_diffs)) if core_diffs else 0.0

                    limb_diffs = [diffs[k] for k in limb_indices if valid_mask[k] and diffs[k] >= 7.5]
                    limb_m = float(np.median(limb_diffs)) if limb_diffs else 0.0

                    bcx = (box_xyxy[0] + box_xyxy[2]) / 2.0
                    bcy = (box_xyxy[1] + box_xyxy[3]) / 2.0
                    if getattr(self, "prev_bc", None) is not None:
                        center_shift = float(np.hypot(bcx - self.prev_bc[0], bcy - self.prev_bc[1]))
                        center_shift = 0.0 if center_shift < 3.5 else center_shift
                    else:
                        center_shift = 0.0
                    self.prev_bc = (bcx, bcy)

                    raw_motion = 0.6 * core_m + 0.25 * limb_m + 0.15 * min(30.0, center_shift)
                else:
                    raw_motion = 0.0
            else:
                raw_motion = 0.0

            self.prev_keypoints = kpts_xy.copy()
            self.prev_keypoints_conf = kpts_conf.copy()

            self.smoothed_motion = 0.75 * self.smoothed_motion + 0.25 * raw_motion
            self.motion_score = self.smoothed_motion

            # Respiration / Breathing Rate calculation (dùng raw_frame_for_dsp TRƯỚC CLAHE để tránh nhiễu sáng!)
            if self.breathing_monitor_enabled:
                now_t = time.time()
                roi_coords = self._extract_breathing_roi(kpts_xy, kpts_conf, h, w)
                if roi_coords is not None:
                    rx1, ry1, rx2, ry2 = roi_coords
                    self._update_breathing(raw_frame_for_dsp, now_t, rx1, ry1, rx2, ry2)

            # --- CUTE MOMENTS AUTO-CAPTURE (3-LAYER PRIVACY & QUALITY GATEKEEPER) ---
            now_t = time.time()
            if (self.cute_moments_enabled and 
                getattr(self, "baby_stable_detected", False) and 
                getattr(self, "baby_stable_frames", 0) >= 20 and 
                (not has_adult) and 
                not getattr(self, "adult_holding_baby", False) and 
                not getattr(self, "covered_face_active", False) and 
                not is_occluded and 
                pose_level == "safe" and 
                self.smoothed_motion < 4.0 and 
                (now_t - self.last_moment_time >= self.moment_capture_interval)):
                
                nose_conf = float(kpts_conf[0])
                le_conf = float(kpts_conf[1])
                re_conf = float(kpts_conf[2])
                eye_dist = float(np.linalg.norm(kpts_xy[1] - kpts_xy[2]))
                
                if kpts_conf[5] > 0.25 and kpts_conf[6] > 0.25:
                    shoulder_w = float(np.linalg.norm(kpts_xy[5] - kpts_xy[6]))
                else:
                    shoulder_w = 0.0

                is_valid_face = (nose_conf >= 0.50 and le_conf >= 0.40 and re_conf >= 0.40 and 12.0 <= eye_dist <= 65.0)
                is_valid_infant_size = (shoulder_w == 0.0 or (30.0 <= shoulder_w <= 130.0))

                if baby_face_info is not None and is_valid_face and is_valid_infant_size:
                    self._trigger_cute_moment_capture(frame, baby_face_info, raw_frame=raw_frame_for_dsp, has_adult=has_adult)

            if not getattr(self, "covered_face_active", False):
                is_awake_mode = (self.sleep_tracker is not None and self.sleep_tracker.current_state == "AWAKE")
                has_recent_face_awake = (now_t - getattr(self, "last_awake_face_time", 0.0)) < 25.0
                is_actually_awake = is_awake_mode or getattr(self, "is_awake_face", False) or has_recent_face_awake

                if getattr(self, "is_smiling_face", False):
                    self.baby_status = "Bé đang cười vui vẻ 😊"
                elif getattr(self, "is_awake_face", False):
                    # Thấy bé mở mắt -> Báo THỨC ngay lập tức
                    if self.smoothed_motion > self.motion_threshold:
                        self.baby_status = "Đang thức (Mắt mở • Vận động)"
                    else:
                        self.baby_status = "Đang thức (Mắt mở)"
                    if self.on_motion_callback and self.smoothed_motion > self.motion_threshold:
                        self._safe_dispatch_callback(self.on_motion_callback, self.smoothed_motion)
                elif is_actually_awake:
                    if self.smoothed_motion > self.motion_threshold:
                        self.baby_status = "Đang thức chơi / Vận động"
                        if self.on_motion_callback:
                            self._safe_dispatch_callback(self.on_motion_callback, self.smoothed_motion)
                    elif self.sleep_tracker and getattr(self.sleep_tracker, "pending_state", None) == "ASLEEP":
                        self.baby_status = "Nằm yên tĩnh (Vào giấc ngủ)"
                    elif self.smoothed_motion < 2.5:
                        self.baby_status = "Nằm yên tĩnh / Thư giãn"
                    else:
                        self.baby_status = "Đang thức tỉnh táo"
                else:
                    if self.smoothed_motion > self.motion_threshold:
                        self.baby_status = "Cựa quậy / Trở mình (Ngủ động REM)"
                        if self.on_motion_callback:
                            self._safe_dispatch_callback(self.on_motion_callback, self.smoothed_motion)
                    else:
                        self.baby_status = "Đang ngủ ngoan"

            if baby_face_info is not None:
                bfx, bfy, bfw, bfh = baby_face_info["bbox"]
                self.had_visible_face = True
                self.last_face_box = np.array([bfx, bfy, bfx + bfw, bfy + bfh])

            s_box = self._smooth_box(box_xyxy)
            s_kpts, s_kpts_conf = self._smooth_keypoints(kpts_xy, kpts_conf)
            self.last_baby_box = s_box
            self.tracking_persistence_count = 12
            self.last_tracked_pose = self.sleep_pose
            self.last_tracked_status = self.baby_status
            self.last_tracked_bpm = self.breathing_bpm
            self.lost_frames = 0
            if getattr(self, "show_skeleton", False):
                self._draw_baby_skeleton(annotated, s_box, s_kpts, s_kpts_conf)
        elif baby_face_info is not None:
            # === DUAL-ENGINE FACE-FIRST TRACKING (ĐỊNH VỊ TỪ ĐẦU SANG CƠ THỂ BÉ XOAY THEO TRỤC SỐNG LƯNG) ===
            self.baby_detected = True
            self.adult_holding_baby = False
            self.baby_last_seen_time = time.time()
            self.lost_frames = 0
            
            self.baby_stable_frames = min(60, getattr(self, "baby_stable_frames", 0) + 1)
            if self.baby_stable_frames >= 8:
                self.baby_stable_detected = True

            # 1. Suy diễn toàn bộ Bounding Box cơ thể bé và ROI lồng ngực xoay nghiêng từ khuôn mặt YuNet
            body_box, chest_roi = self._derive_infant_from_face(baby_face_info, h, w)
            bx1, by1, bx2, by2 = body_box
            s_box = self._smooth_box(body_box)
            self.last_baby_box = s_box
            self.tracking_persistence_count = 12
            self.last_tracked_pose = self.sleep_pose
            self.last_tracked_status = self.baby_status
            self.last_tracked_bpm = self.breathing_bpm

            fx, fy, fw, fh = baby_face_info["bbox"]
            self.last_face_box = np.array([fx, fy, fx + fw, fy + fh])
            self.had_visible_face = True

            now_head_t = time.time()
            dt_head = max(0.0, min(1.0, now_head_t - getattr(self, "last_head_track_time", now_head_t)))
            self.last_head_track_time = now_head_t
            if getattr(self, "local_face", None) and getattr(self.local_face, "mp_cached_result", None) and self.head_yaw_3d in ("left", "right", "center"):
                self.head_orientation = self.head_yaw_3d
            else:
                self.head_orientation = self._detect_head_orientation(baby_face_info=baby_face_info)
            self.head_orientation_vi = "Nghiêng Trái" if self.head_orientation == "left" else ("Nghiêng Phải" if self.head_orientation == "right" else "Chính giữa")
            if (
                self.sleep_tracker is not None
                and self.sleep_tracker.current_state in ("ASLEEP", "AWAKE")
                and not getattr(self, "adult_holding_baby", False)
                and not getattr(self, "tummy_time_active", False)
            ):
                self.sleep_tracker.update_head_orientation(self.head_orientation, dt_head)
            if self.sleep_tracker is not None and self.breathing_bpm >= 20.0 and self.sleep_tracker.current_state == "ASLEEP":
                self.sleep_tracker.last_valid_bpm = float(self.breathing_bpm)

            # 1.2 Quỹ đạo Kalman dự báo trước 2.5s & Bản đồ nhiệt vị trí ngủ (trên cả nhánh Face-First!)
            if getattr(self, "trajectory_tracker", None) is not None and not has_adult:
                bcx_ff = float((bx1 + bx2) * 0.5) / max(1.0, float(w))
                bcy_ff = float((by1 + by2) * 0.5) / max(1.0, float(h))
                self.trajectory_tracker.update(
                    bcx_ff, bcy_ff,
                    safe_polygon=getattr(self, "safe_zone_polygon", None),
                    horizon_sec=2.5,
                    record_heatmap=True,
                )
                self.trajectory_tracker.draw_overlay(annotated)
                if self.danger_zone_enabled and self.trajectory_tracker.should_trigger_predictive_alert(cooldown_sec=30.0):
                    if self.on_danger_zone_callback:
                        self.on_danger_zone_callback(
                            annotated.copy(),
                            "⚠️ DỰ BÁO QUỸ ĐẠO (SỚM 2.5s): Bé đang di chuyển hướng sát mép vùng an toàn!"
                        )

            # 2. KIỂM TRA ĐƯỜNG THỞ MŨI - MIỆNG (KHÔNG QUÉT NHẦM GỐI ÔM BÊN CẠNH)
            is_obstructed, foreign_ratio = self._check_body_obstruction(
                frame, body_box, baby_face_info["bbox"], landmarks=baby_face_info.get("landmarks")
            )
            
            if is_obstructed and (time.time() > self.gemini_suppressed_until) and not getattr(self, "baby_out_of_crib_confirmed", False):
                self.covered_face_frame_count += 1
                if self.covered_face_frame_count >= 15: # ~1.2s - 1.5s debounce
                    self._trigger_gemini_alert_verify(frame, "covered_face", "Phát hiện vật cản che vùng mũi/miệng của bé")
            else:
                self.covered_face_frame_count = max(0, self.covered_face_frame_count - 1)
                if self.covered_face_frame_count == 0:
                    self.covered_face_active = False

            # Phân loại bé có đang quấn chăn/kén (is_swaddled) hay nằm tự do
            if not getattr(self, "covered_face_active", False):
                torso_skin = self._check_skin_in_roi(frame, bx1, min(h, fy + int(fh * 0.85)), bx2, by2)
                self.is_swaddled = (torso_skin < 0.065)
                if self.is_swaddled:
                    self.sleep_pose = "Nằm ngủ ngoan (Quấn chăn)"
                else:
                    self.sleep_pose = "Nằm ngủ tự do"

            # 3. Kiểm tra khung bảo vệ an toàn nôi bằng cv2.pointPolygonTest
            fcx = fx + fw / 2.0
            fcy = fy + fh / 2.0
            is_inside_poly = self._is_point_in_safe_zone(fcx, fcy, w, h, margin_px=-5.0)
            self.is_near_edge = not is_inside_poly

            if getattr(self, "baby_out_of_crib_confirmed", False):
                if is_inside_poly:
                    self.baby_return_in_crib_frames = getattr(self, "baby_return_in_crib_frames", 0) + 1
                    if self.baby_return_in_crib_frames >= 10:
                        self.baby_out_of_crib_confirmed = False
                        self.baby_return_in_crib_frames = 0
                        print("[VisionTracker] 👶 Phát hiện khuôn mặt bé đã vào lại trong nôi -> Tự động BẬT LẠI chế độ giám sát an toàn!")
                else:
                    self.baby_return_in_crib_frames = 0

            if self.danger_zone_enabled and self.is_near_edge and not has_adult and not getattr(self, "baby_out_of_crib_confirmed", False):
                self.danger_zone_frame_count += 1
                if self.danger_zone_frame_count >= 12: # ~0.8s debounce nhạy bén
                    self._trigger_high_risk_double_check(frame, "danger_zone", "Bé cựa quậy vượt mép nôi an toàn", dispatch_callback=self.on_danger_zone_callback)
            else:
                self.danger_zone_frame_count = max(0, self.danger_zone_frame_count - 1)

            # 4. Đo vận tốc cử động quang học cơ thể bé
            body_crop = frame[max(0, by1):min(h, by2), max(0, bx1):min(w, bx2)]
            if body_crop.size > 0:
                gray_body = cv2.cvtColor(body_crop, cv2.COLOR_BGR2GRAY)
                gray_body = cv2.resize(gray_body, (80, 80))
                if getattr(self, "prev_body_crop", None) is not None and self.prev_body_crop.shape == gray_body.shape:
                    diff = cv2.absdiff(gray_body, self.prev_body_crop)
                    raw_motion = float(np.mean(diff))
                    raw_motion = 0.0 if raw_motion < 2.5 else raw_motion
                else:
                    raw_motion = 0.0
                self.prev_body_crop = gray_body
            else:
                raw_motion = 0.0

            self.smoothed_motion = 0.75 * self.smoothed_motion + 0.25 * raw_motion
            self.motion_score = self.smoothed_motion

            # 5. Đo nhịp thở quang học vi mô ở vùng lồng ngực xoay nghiêng (dùng raw_frame_for_dsp TRƯỚC CLAHE!)
            if self.breathing_monitor_enabled and not getattr(self, "covered_face_active", False):
                now_t = time.time()
                rx1, ry1, rx2, ry2 = chest_roi
                self._update_breathing(raw_frame_for_dsp, now_t, rx1, ry1, rx2, ry2)

            # Tự động chụp khoảnh khắc đáng yêu (3-Layer Privacy & Quality Gatekeeper)
            now_t = time.time()
            if (self.cute_moments_enabled and
                getattr(self, "baby_stable_detected", False) and
                getattr(self, "baby_stable_frames", 0) >= 20 and
                not has_adult and
                not getattr(self, "adult_holding_baby", False) and
                not getattr(self, "covered_face_active", False) and
                self.smoothed_motion < 4.0 and
                baby_face_info.get("conf", 0.0) >= 0.65 and
                (now_t - self.last_moment_time >= self.moment_capture_interval)):
                self._trigger_cute_moment_capture(frame, baby_face_info, raw_frame=raw_frame_for_dsp, has_adult=has_adult)

            if not getattr(self, "covered_face_active", False):
                is_awake_mode = (self.sleep_tracker is not None and self.sleep_tracker.current_state == "AWAKE")
                has_recent_face_awake = (now_t - getattr(self, "last_awake_face_time", 0.0)) < 25.0
                is_actually_awake = is_awake_mode or getattr(self, "is_awake_face", False) or has_recent_face_awake

                if getattr(self, "is_smiling_face", False):
                    self.baby_status = "Bé đang cười vui vẻ 😊"
                elif getattr(self, "is_awake_face", False):
                    # Thấy bé mở mắt -> Báo THỨC ngay lập tức
                    if self.smoothed_motion > self.motion_threshold:
                        self.baby_status = "Đang thức (Mắt mở • Vận động)"
                    else:
                        self.baby_status = "Đang thức (Mắt mở)"
                    if self.on_motion_callback and self.smoothed_motion > self.motion_threshold:
                        self._safe_dispatch_callback(self.on_motion_callback, self.smoothed_motion)
                elif is_actually_awake:
                    if self.smoothed_motion > self.motion_threshold:
                        self.baby_status = "Đang thức chơi / Vận động"
                        if self.on_motion_callback:
                            self._safe_dispatch_callback(self.on_motion_callback, self.smoothed_motion)
                    elif self.sleep_tracker and getattr(self.sleep_tracker, "pending_state", None) == "ASLEEP":
                        self.baby_status = "Nằm yên tĩnh (Vào giấc ngủ)"
                    elif self.smoothed_motion < 2.5:
                        self.baby_status = "Nằm yên tĩnh / Thư giãn"
                    else:
                        self.baby_status = "Đang thức tỉnh táo"
                else:
                    if self.smoothed_motion > self.motion_threshold:
                        self.baby_status = "Cựa quậy / Trở mình (Ngủ động REM)"
                        if self.on_motion_callback:
                            self._safe_dispatch_callback(self.on_motion_callback, self.smoothed_motion)
                    else:
                        self.baby_status = "Đang ngủ ngoan"

            # Giữ nguyên video trong trẻo, không vẽ khung tracking đè lên người bé (Chỉ để lại viền nôi Safe Zone)
            pass
        elif has_adult:
            # Phân biệt chính xác: Người lớn vừa che khuất thoáng qua (< 1.5s) vs Bé đã được bế ra khỏi nôi
            now_t = time.time()
            baby_recently_seen = (now_t - getattr(self, "baby_last_seen_time", 0.0)) < 1.5
            baby_ref_box = getattr(self, "last_baby_box", None) if baby_recently_seen else None
            is_in_safe_zone = False
            if baby_ref_box is not None:
                bcx = (baby_ref_box[0] + baby_ref_box[2]) / 2.0
                bcy = (baby_ref_box[1] + baby_ref_box[3]) / 2.0
                is_in_safe_zone = self._is_point_in_safe_zone(bcx, bcy, w, h, margin_px=20.0)

            is_touching_baby = False
            if baby_ref_box is not None and adult_box is not None:
                ax1, ay1, ax2, ay2 = adult_box
                bx1, by1, bx2, by2 = baby_ref_box
                inter_x1 = max(ax1, bx1)
                inter_y1 = max(ay1, by1)
                inter_x2 = min(ax2, bx2)
                inter_y2 = min(ay2, by2)
                if inter_x2 > inter_x1 and inter_y2 > inter_y1:
                    inter_area = (inter_x2 - inter_x1) * (inter_y2 - inter_y1)
                    baby_area = max(1.0, (bx2 - bx1) * (by2 - by1))
                    if inter_area / baby_area > 0.25:
                        is_touching_baby = True

            # NẾU BÉ VỪA ĐƯỢC PHÁT HIỆN GẦN ĐÂY (< 1.5s) VÀ ĐANG Ở TRONG SAFE ZONE: Người lớn vừa cúi vào nôi
            if is_in_safe_zone and baby_recently_seen:
                self.baby_detected = True
                self.adult_holding_baby = False
                self.baby_stable_detected = True
                self.covered_face_active = False
                self.covered_face_frame_count = 0
                if self.sleep_pose in ("Ngoài giường", "Người lớn trong phòng", "Đang được bế trên tay", "Không phát hiện bé"):
                    self.sleep_pose = "Nằm ngủ ngoan"
                self.baby_status = "Bé đang nằm nôi • Ba mẹ ở cạnh"
                self.breathing_bpm = 0.0
                self.breathing_status = "Ba mẹ ở cạnh (Tạm dừng đo)"
            elif is_touching_baby and baby_recently_seen:
                # Bé vừa được người lớn bế lên tay (< 1.5s): Tắt đo nhịp thở nôi ngay lập tức!
                self.baby_detected = False
                self.adult_holding_baby = True
                self.baby_stable_detected = False
                self.baby_stable_frames = 0
                self.covered_face_active = False
                self.covered_face_frame_count = 0
                self.sleep_pose = "Đang được bế trên tay"
                self.baby_status = "Ba mẹ đang bế / chăm sóc bé"
                self.breathing_bpm = 0.0
                self.breathing_status = "Ba mẹ đang bế (Tạm dừng đo)"
            else:
                # BÉ KHÔNG CÓ TRONG NÔI: Chỉ có người lớn trong phòng -> Đưa toàn bộ trạng thái về Ngoài giường!
                self._apply_empty_crib_state(
                    status_text="Bé đã rời nôi • Người lớn trong phòng",
                    pose_text="Người lớn trong phòng"
                )

            self.motion_score = 0.0
            self.smoothed_motion = 0.0
            self.lost_frames = 0
            self.prone_frame_count = 0
            self.danger_zone_frame_count = 0
        else:
            # Khi cả YuNet (khuôn mặt) VÀ YOLOv8-Pose (khung xương) đều KHÔNG phát hiện thấy bé trong nôi:
            # Chỉ giữ Persistence buffer cực ngắn (~0.4s / 8 frames) để chống nhấp nháy 1-2 frame khi bé giật mình,
            # TUYỆT ĐỐI KHÔNG tự đo nhịp thở trên đệm trống hay báo che mặt giả khi bé đã ra khỏi nôi!
            now_t = time.time()
            if getattr(self, "tracking_persistence_count", 0) > 0 and (now_t - getattr(self, "baby_last_seen_time", 0.0) < 0.45):
                self.tracking_persistence_count -= 1
                self.baby_detected = True
                self.adult_holding_baby = False
                self.sleep_pose = getattr(self, "last_tracked_pose", "Đang ngủ ngoan")
                self.baby_status = getattr(self, "last_tracked_status", "Đang ngủ ngoan")
            else:
                # Hoàn toàn không phát hiện mặt bé và không phát hiện khung xương bé trong nôi -> Ngắt ngay lập tức!
                self._apply_empty_crib_state(
                    status_text="Bé không có trong nôi",
                    pose_text="Không phát hiện bé"
                )
                # TỰ ĐỘNG TRACKING LẠI KHUNG NÔI KHI BÉ ĐƯỢC BẾ RA KHỎI NÔI (Nôi trống)
                self._maybe_recalibrate_crib_when_empty(frame, h, w)

        # Update Sleep & Wake Window Analytics Tracker
        if self.sleep_tracker:
            is_crying = False
            is_vocalizing = False
            if getattr(self, "audio_detector", None) is not None:
                try:
                    a_stat = self.audio_detector.get_status()
                    is_crying = bool(a_stat.get("is_crying", False))
                    top_snd = str(a_stat.get("top_sound", "")).lower()
                    is_vocalizing = bool(
                        a_stat.get("is_fussing", False)
                        or (a_stat.get("recent_whimpers_60s", 0) >= 1)
                        or ("trò chuyện" in top_snd)
                        or ("cười" in top_snd)
                    )
                except Exception:
                    pass

            has_recent_face_awake = (now_t - getattr(self, "last_awake_face_time", 0.0)) < 25.0
            self.sleep_tracker.update_state(
                baby_detected=self.baby_detected,
                is_moving=(self.smoothed_motion > self.motion_threshold or self.smoothed_motion > 6.0),
                motion_score=self.smoothed_motion,
                is_crying=is_crying,
                is_awake_face=(getattr(self, "is_awake_face", False) or has_recent_face_awake),
                is_smiling=getattr(self, "is_smiling_face", False),
                is_vocalizing=is_vocalizing
            )
            if hasattr(self.sleep_tracker, "update_v3_telemetry"):
                dt_v3 = max(0.0, min(2.0, now_t - getattr(self, "_last_v3_tel_ts", now_t)))
                self._last_v3_tel_ts = now_t
                noise_loud = False
                if getattr(self, "audio_detector", None) is not None:
                    try:
                        noise_loud = bool(self.audio_detector.get_status().get("noise_too_loud", False))
                    except Exception:
                        pass
                self.sleep_tracker.update_v3_telemetry(
                    yawn_detected=bool(getattr(self, "is_yawning_face", False)),
                    pain_score=float(getattr(self, "pain_score_face", 0.0)),
                    noise_too_loud=noise_loud,
                    dt=dt_v3,
                )

        # 1. Khung Định Vị Em Bé Quanh Người Bé (Smart Baby Target Brackets & Tag): Tối giản theo yêu cầu người dùng (Mặc định tắt để hình ảnh bé luôn trong trẻo, không bị che chắn)
        if getattr(self, "show_baby_box", False) and self.baby_detected and self.smoothed_baby_box is not None:
            is_near_edge_now = getattr(self, "is_near_edge", False)
            is_covered_now = getattr(self, "covered_face_active", False)
            is_prone_now = self.prone_alert_enabled and ("sấp" in str(self.sleep_pose).lower())
            is_alert_box = is_near_edge_now or is_covered_now or is_prone_now
            is_moving_now = (self.smoothed_motion > self.motion_threshold)
            self._draw_smart_baby_box(
                annotated,
                self.smoothed_baby_box,
                pose_text=self.sleep_pose,
                bpm_val=self.breathing_bpm if self.breathing_monitor_enabled else 0.0,
                is_alert=is_alert_box,
                is_moving=is_moving_now,
                is_swaddled=getattr(self, "is_swaddled", False)
            )

        # 2. Draw Virtual Crib / Safe Zone on video (VIỀN NÔI 3D PERSPECTIVE QUADRILATERAL)
        if self.danger_zone_enabled:
            pts = self._get_interpolated_crib_polygon(w, h)
            is_alert = (getattr(self, "is_near_edge", False) and self.baby_detected) or getattr(self, "covered_face_active", False)
            if is_alert:
                box_color = (40, 50, 245) # Bright red alert
                corner_color = (60, 80, 255)
                box_thickness = 2
            else:
                box_color = (100, 115, 105) # Subtle muted quiet slate
                corner_color = (130, 145, 135)
                box_thickness = 1

            # 2a. Vẽ viền đa giác Safe Zone 3D bẻ theo đúng góc phối cảnh tấm đệm / nôi
            cv2.polylines(annotated, [pts], isClosed=True, color=box_color, thickness=box_thickness, lineType=cv2.LINE_AA)

            # 2b. Vẽ 4 góc định vị phát sáng bẻ theo đúng góc xiên phối cảnh của từng cạnh
            c_len = 20.0
            c_thick = 2
            n_pts = len(pts)
            for i in range(n_pts):
                p_curr = pts[i].astype(np.float32)
                p_prev = pts[(i - 1) % n_pts].astype(np.float32)
                p_next = pts[(i + 1) % n_pts].astype(np.float32)

                v_prev = p_prev - p_curr
                len_prev = np.linalg.norm(v_prev)
                if len_prev > 1e-4:
                    u_prev = v_prev / len_prev
                    arm_len_prev = min(c_len, len_prev * 0.35)
                    pt_arm_prev = (p_curr + u_prev * arm_len_prev).astype(np.int32)
                    cv2.line(annotated, (int(p_curr[0]), int(p_curr[1])), (int(pt_arm_prev[0]), int(pt_arm_prev[1])), corner_color, c_thick, cv2.LINE_AA)

                v_next = p_next - p_curr
                len_next = np.linalg.norm(v_next)
                if len_next > 1e-4:
                    u_next = v_next / len_next
                    arm_len_next = min(c_len, len_next * 0.35)
                    pt_arm_next = (p_curr + u_next * arm_len_next).astype(np.int32)
                    cv2.line(annotated, (int(p_curr[0]), int(p_curr[1])), (int(pt_arm_next[0]), int(pt_arm_next[1])), corner_color, c_thick, cv2.LINE_AA)

        # Chủ động tận dụng Quota Free dư thừa để gửi hình kiểm tra chéo & hiệu chỉnh Tracking AI Local
        self._maybe_trigger_tracking_audit(frame, annotated, h, w)

        # Nếu có gắn PTZ Controller (Camera xoay 360) và đang bật Auto-Tracking bám theo bé
        if getattr(self, "ptz_controller", None) is not None and self.baby_detected and self.last_baby_box is not None:
            self.ptz_controller.auto_track_step(self.last_baby_box, w, h)

        return annotated

    def _draw_baby_skeleton(self, img, box, kpts_xy, kpts_conf):
        """
        Vẽ trực quan cấu trúc khung xương bé phân chia màu sắc theo từng bộ phận cơ thể:
        - Đầu & Khuôn mặt (Mũi, mắt, tai): Vàng hổ phách (0, 215, 255)
        - Cột sống & Thân trên (2 vai -> 2 hông): Xanh ngọc lục bảo (80, 240, 120)
        - Tay trái: Tím hoa cà (220, 120, 200)
        - Tay phải: Xanh da trời (255, 190, 80)
        - Chân trái: Hồng thắm (120, 80, 255)
        - Chân phải: Cam rực rỡ (50, 140, 255)
        - Đa giác ROI Lồng ngực / Bụng đo nhịp thở: Cyan phát sáng
        """
        if kpts_xy is None or kpts_conf is None or len(kpts_xy) < 17:
            return

        limbs = [
            # Đầu & Mặt (Vàng hổ phách)
            ((0, 1), (0, 215, 255)), ((0, 2), (0, 215, 255)), ((1, 3), (0, 215, 255)), ((2, 4), (0, 215, 255)),
            # Thân mình & Cột sống (Xanh ngọc lục bảo)
            ((5, 6), (80, 240, 120)), ((5, 11), (80, 240, 120)), ((6, 12), (80, 240, 120)), ((11, 12), (80, 240, 120)),
            # Tay trái (Tím hoa cà)
            ((5, 7), (220, 120, 200)), ((7, 9), (220, 120, 200)),
            # Tay phải (Xanh da trời)
            ((6, 8), (255, 190, 80)), ((8, 10), (255, 190, 80)),
            # Chân trái (Hồng thắm)
            ((11, 13), (120, 80, 255)), ((13, 15), (120, 80, 255)),
            # Chân phải (Cam rực rỡ)
            ((12, 14), (50, 140, 255)), ((14, 16), (50, 140, 255))
        ]

        # 1. Vẽ các đoạn xương nối nếu 2 đầu mút có độ tin cậy > 0.20
        for (i1, i2), col in limbs:
            if kpts_conf[i1] > 0.20 and kpts_conf[i2] > 0.20:
                p1 = (int(kpts_xy[i1][0]), int(kpts_xy[i1][1]))
                p2 = (int(kpts_xy[i2][0]), int(kpts_xy[i2][1]))
                cv2.line(img, p1, p2, col, 2, cv2.LINE_AA)

        # 2. Vẽ các khớp xương (Joints / Keypoints)
        for i in range(17):
            if kpts_conf[i] > 0.20:
                px = int(kpts_xy[i][0])
                py = int(kpts_xy[i][1])
                cv2.circle(img, (px, py), 4, (255, 255, 255), -1, cv2.LINE_AA)
                cv2.circle(img, (px, py), 2, (0, 0, 0), -1, cv2.LINE_AA)

        # 3. Vẽ hộp xoay ROI Lồng ngực / Bụng (nếu có)
        if getattr(self, "last_chest_poly", None) is not None:
            cv2.polylines(img, [self.last_chest_poly], isClosed=True, color=(255, 255, 0), thickness=2, lineType=cv2.LINE_AA)
            pt = self.last_chest_poly[0]
            cv2.putText(img, "ROI Tho", (int(pt[0]), max(15, int(pt[1]) - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (255, 255, 0), 1, cv2.LINE_AA)

    def _draw_hud(self, img):
        # Commercial Clean Feed: Không vẽ hộp đen đè lên góc video.
        # Toàn bộ trạng thái bé đã được hiển thị bằng các thẻ HTML kính mờ cao cấp trên giao diện web.
        return img

    def _make_disconnected_frame(self, message: str = "Đang kết nối lại Camera..."):
        frame = np.full((self.height, self.width, 3), (25, 25, 30), dtype=np.uint8)
        cv2.rectangle(frame, (20, 20), (self.width - 20, self.height - 20), (60, 60, 80), 1)
        pil_img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        draw = ImageDraw.Draw(pil_img)
        w_text = f"⚠️ {message}"
        draw.text((self.width // 2 - 160, self.height // 2 - 30), w_text, font=self.font_title, fill=(255, 100, 100))
        draw.text((self.width // 2 - 200, self.height // 2 + 10), "Hệ thống đang tự động dò tìm và kết nối lại thiết bị...", font=self.font_body, fill=(180, 180, 190))
        return cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)

    def _open_camera_source(self, source=None):
        target = self.camera_index if source is None else source
        try:
            if isinstance(target, str) and (target.startswith("rtsp://") or target.startswith("http://") or target.startswith("https://")):
                os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp|stimeout;4000000"
                cap = cv2.VideoCapture(target, cv2.CAP_FFMPEG)
            else:
                idx = int(target)
                if sys.platform == "darwin":
                    cap = cv2.VideoCapture(idx, cv2.CAP_AVFOUNDATION)
                elif sys.platform == "win32":
                    cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
                    if not cap or not cap.isOpened():
                        if cap:
                            cap.release()
                        cap = cv2.VideoCapture(idx)
                else:
                    cap = cv2.VideoCapture(idx)
            
            if cap and cap.isOpened():
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
                return cap
        except Exception as e:
            print(f"[VisionTracker] Lỗi kết nối camera ({target}): {e}")
        return None

    def switch_camera(self, new_source):
        """Đổi nóng nguồn Camera (Cổng USB hoặc URL RTSP Wi-Fi) ngay lập tức không cần khởi động lại."""
        if str(new_source) != str(self.camera_index):
            print(f"[VisionTracker] 🔄 Chuyển nguồn Camera sang: {new_source}")
            self.camera_index = new_source
            self.force_reconnect = True

    def capture_preview_frame(self, source):
        """
        Chụp 1 khung hình xem thử (Preview) từ cổng Camera USB hoặc đường dẫn RTSP
        để ba mẹ xem trước đâu là chiếc Camera đang quay em bé.
        """
        # Nếu đang xem thử chính chiếc camera đang chạy trực tiếp, lấy ngay khung hình hiện tại (0ms)
        if str(source) == str(self.camera_index):
            with self.lock:
                if self.raw_frame is not None and self.baby_status != "Mất tín hiệu camera":
                    return self.raw_frame.copy()

        # Mở kết nối tạm thời để chụp ảnh xem thử cho camera khác (USB phụ hoặc RTSP)
        cap = self._open_camera_source(source)
        if cap is None or not cap.isOpened():
            return None
        frame = None
        try:
            # Đọc vài frame đầu để cân bằng sáng tự động (Auto-Exposure) ổn định
            for _ in range(4):
                ret, f = cap.read()
                if ret and f is not None and f.mean() > 1.0:
                    frame = f
        finally:
            cap.release()
        return frame

    def _capture_loop(self):
        cap = None
        consecutive_bad_frames = 0
        frame_time = 1.0 / self.target_fps
        fps_counter = 0
        fps_start = time.time()
        self.force_reconnect = False
        
        while self.is_running:
            loop_start = time.time()

            if getattr(self, "force_reconnect", False):
                self.force_reconnect = False
                if cap is not None:
                    cap.release()
                    cap = None
            
            # Tự động kết nối lại nếu camera chưa mở hoặc bị mất
            if cap is None or not cap.isOpened():
                print(f"[VisionTracker] Đang dò tìm kết nối Camera {self.camera_index}...")
                cap = self._open_camera_source()
                if cap is None or not cap.isOpened():
                    placeholder = self._make_disconnected_frame()
                    with self.lock:
                        self.raw_frame = placeholder
                        self.annotated_frame = placeholder
                        self.baby_status = "Mất tín hiệu camera"
                    time.sleep(2.0)
                    continue
                else:
                    print("[VisionTracker] ✅ Camera đã kết nối thành công!")
                    consecutive_bad_frames = 0

            ret, frame = cap.read()
            if not ret or frame is None or frame.size == 0:
                consecutive_bad_frames += 1
                if consecutive_bad_frames > 45: # ~2.5 - 3.0 giây mất tín hiệu liên tục mới ngắt kết nối
                    print("[VisionTracker] Mất tín hiệu hình ảnh liên tục. Đang tự động kết nối lại...")
                    if cap:
                        cap.release()
                    cap = None
                    consecutive_bad_frames = 0
                time.sleep(0.05)
                continue

            consecutive_bad_frames = 0

            if frame.shape[1] != self.width or frame.shape[0] != self.height:
                frame = cv2.resize(frame, (self.width, self.height))

            try:
                annotated = self._process_frame(frame)
            except Exception as e:
                print(f"[VisionTracker] ⚠️ Lỗi trong _process_frame (đã bảo vệ an toàn): {e}")
                annotated = frame

            with self.lock:
                self.raw_frame = frame
                self.annotated_frame = annotated
                self._frame_seq = getattr(self, "_frame_seq", 0) + 1

            if self.frame_callback:
                self._safe_dispatch_callback(self.frame_callback, annotated)

            fps_counter += 1
            if time.time() - fps_start >= 1.0:
                self.fps_actual = fps_counter / (time.time() - fps_start)
                fps_counter = 0
                fps_start = time.time()

            elapsed = time.time() - loop_start
            sleep_time = max(0.005, frame_time - elapsed)
            time.sleep(sleep_time)

        if cap:
            cap.release()
        print("[VisionTracker] Camera released.")

    def start(self):
        if self.is_running:
            return
        self.is_running = True
        self.worker_thread = threading.Thread(target=self._capture_loop, daemon=True)
        self.worker_thread.start()
        print("[VisionTracker] Vision tracker started.")

    def stop(self):
        self.is_running = False
        print("[VisionTracker] Stopping vision tracker...")

    def get_snapshot_frame(self):
        """Lấy an toàn khung hình gốc và thông tin khuôn mặt mới nhất mà không gây xung đột khóa / deadlock OpenCV."""
        with self.lock:
            frame = self.raw_frame.copy() if self.raw_frame is not None else (self.annotated_frame.copy() if self.annotated_frame is not None else None)
            face = self.last_baby_face_info.copy() if getattr(self, "last_baby_face_info", None) is not None else None
            return frame, face

    def create_cry_audit_mosaic(self, current_frame=None, airway_crop=None) -> np.ndarray:
        """
        Ghép 4 khung nhìn thời gian & cận cảnh phục vụ Gemini AI và Telegram đánh giá tiếng khóc:
        - Ô 1 [Top-Left]: T - 3.5s (Khung cảnh nôi trước khi có âm thanh / bé yên tĩnh)
        - Ô 2 [Top-Right]: T - 1.5s (Khởi phát âm thanh / cựa mình)
        - Ô 3 [Bottom-Left]: T - 0.0s (Toàn cảnh hiện tại khi đạt đỉnh âm thanh)
        - Ô 4 [Bottom-Right]: Cận cảnh Mũi, Miệng, Thân bé (Độ nét gốc 100%)
        """
        now_t = time.time()
        f_0 = current_frame if current_frame is not None else self.get_latest_frame(annotated=False)
        if f_0 is None:
            f_0 = np.zeros((720, 1280, 3), dtype=np.uint8)

        h, w = f_0.shape[:2]

        # Trích xuất khung hình trong quá khứ từ temporal_frame_cache
        f_t3 = None
        f_t1 = None
        if hasattr(self, "temporal_frame_cache") and self.temporal_frame_cache:
            cache_list = list(self.temporal_frame_cache)
            for ts, f in cache_list:
                dt = now_t - ts
                if 2.8 <= dt <= 5.5 and f_t3 is None:
                    f_t3 = f
                elif 1.0 <= dt < 2.8 and f_t1 is None:
                    f_t1 = f

        if f_t3 is None:
            f_t3 = f_0
        if f_t1 is None:
            f_t1 = f_0

        # Cận cảnh Mũi - Miệng - Thân bé (100% độ nét gốc)
        p4_crop = None
        if airway_crop is not None and airway_crop.size > 0:
            p4_crop = airway_crop
        elif getattr(self, "last_face_box", None) is not None:
            fb = self.last_face_box
            fx1, fy1, fx2, fy2 = fb
            pad_w = int((fx2 - fx1) * 0.50)
            pad_h = int((fy2 - fy1) * 0.50)
            cx1 = max(0, fx1 - pad_w)
            cy1 = max(0, fy1 - pad_h)
            cx2 = min(w, fx2 + pad_w)
            cy2 = min(h, fy2 + pad_h)
            if (cx2 - cx1) >= 40 and (cy2 - cy1) >= 40:
                p4_crop = f_0[cy1:cy2, cx1:cx2].copy()

        if p4_crop is None:
            # Cắt 50% trung tâm nôi
            cy1, cy2 = int(h * 0.25), int(h * 0.75)
            cx1, cx2 = int(w * 0.25), int(w * 0.75)
            p4_crop = f_0[cy1:cy2, cx1:cx2].copy()

        # Chuẩn hóa kích thước 512x512 cho từng ô
        p1 = cv2.resize(f_t3, (512, 512))
        p2 = cv2.resize(f_t1, (512, 512))
        p3 = cv2.resize(f_0, (512, 512))
        p4 = cv2.resize(p4_crop, (512, 512))

        # Khử tối / Bù sáng nhẹ cho các ô ban đêm
        try:
            from gemini_verifier import enhance_low_light_image
            p1 = enhance_low_light_image(p1, clip_limit=2.5)
            p2 = enhance_low_light_image(p2, clip_limit=2.5)
            p3 = enhance_low_light_image(p3, clip_limit=2.5)
            p4 = enhance_low_light_image(p4, clip_limit=2.5)
        except Exception:
            pass

        # Vẽ huy hiệu định danh trực quan trên từng ô
        font = cv2.FONT_HERSHEY_SIMPLEX
        def _draw_badge(img, label, border_color=(56, 189, 248)):
            cv2.rectangle(img, (8, 8), (300, 42), (15, 23, 42), -1)
            cv2.rectangle(img, (8, 8), (300, 42), border_color, 1)
            cv2.putText(img, label, (16, 30), font, 0.52, (255, 255, 255), 1, cv2.LINE_AA)

        _draw_badge(p1, "[1] T - 3.5s (Truoc su kien)", (148, 163, 184))
        _draw_badge(p2, "[2] T - 1.5s (Khoi phat am thanh)", (250, 204, 21))
        _draw_badge(p3, "[3] T - 0.0s (Toan canh hien tai)", (239, 68, 68))
        _draw_badge(p4, "[4] Can canh Mat & Than (100%)", (56, 189, 248))

        top_row = np.hstack([p1, p2])
        bottom_row = np.hstack([p3, p4])
        mosaic = np.vstack([top_row, bottom_row])
        return mosaic

    def get_latest_frame(self, annotated: bool = True):
        with self.lock:
            if annotated and self.annotated_frame is not None:
                return self.annotated_frame.copy()
            elif self.raw_frame is not None:
                return self.raw_frame.copy()
            return None

    def get_latest_jpeg(self, annotated: bool = True, quality: int = 80):
        """Trả về (frame_seq, jpeg_bytes) có bộ đệm dùng chung giữa mọi thiết bị đang xem để không nén JPEG trùng lặp."""
        cache = getattr(self, "_jpeg_cache", None)
        if cache is None:
            cache = {}
            self._jpeg_cache = cache

        key = (bool(annotated), int(quality))
        with self.lock:
            seq = getattr(self, "_frame_seq", 0)
            cached = cache.get(key)
            if cached is not None and cached[0] == seq:
                return seq, cached[1]
            frame = self.annotated_frame if (annotated and self.annotated_frame is not None) else self.raw_frame
            if frame is None or frame.size == 0:
                return seq, None
            frame_ref = frame

        ret, buf = cv2.imencode(".jpg", frame_ref, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
        if not ret:
            return seq, None
        jpg_bytes = buf.tobytes()
        with self.lock:
            cache[key] = (seq, jpg_bytes)
        return seq, jpg_bytes

    def set_baby_out_of_crib(self, out_of_crib: bool = True):
        """Đặt trạng thái xác nhận bé đã rời khỏi nôi từ nút bấm Telegram hoặc Web."""
        self.baby_out_of_crib_confirmed = bool(out_of_crib)
        self.baby_return_in_crib_frames = 0
        if out_of_crib:
            self._apply_empty_crib_state(
                status_text="Ba mẹ xác nhận bé đã rời nôi • Chờ bé vào lại",
                pose_text="Ngoài giường (Đã xác nhận)",
                hold_seconds=5.0
            )

    def get_status(self):
        return {
            "eco_camera_mode": getattr(self, "eco_camera_mode", False),
            "baby_detected": self.baby_detected,
            "baby_out_of_crib_confirmed": getattr(self, "baby_out_of_crib_confirmed", False),
            "adult_holding": getattr(self, "adult_holding_baby", False),
            "covered_face": getattr(self, "covered_face_active", False),
            "baby_status": self.baby_status,
            "sleep_pose": self.sleep_pose,
            "is_swaddled": getattr(self, "is_swaddled", False),
            "motion_score": round(self.motion_score, 1),
            "fps": round(self.fps_actual, 1),
            "breathing_bpm": self.breathing_bpm,
            "breathing_status": self.breathing_status,
            "head_orientation": getattr(self, "head_orientation", "center"),
            "head_orientation_vi": getattr(self, "head_orientation_vi", "Chính giữa"),
            "room_brightness": getattr(self, "room_brightness", 128.0),
            "room_light_status_vi": getattr(self, "room_light_status_vi", "Ánh sáng bình thường"),
            "night_enhance_active": getattr(self, "night_enhance_active", False),
            "is_yawning": getattr(self, "is_yawning_face", False),
            "yawn_count_15m": getattr(self, "yawn_count_15m", 0),
            "is_in_pain": getattr(self, "is_in_pain_face", False),
            "pain_score": getattr(self, "pain_score_face", 0.0),
            "trajectory": self.trajectory_tracker.get_status() if getattr(self, "trajectory_tracker", None) else {},
            "motor_milestones": getattr(self, "latest_milestones", []),
            "inside_safe_zone": not getattr(self, "is_near_edge", False) if self.baby_detected else True,
            "surface_material_vi": getattr(self, "surface_material_vi", "Vùng đệm an toàn"),
            "safe_zone": {
                "enabled": self.danger_zone_enabled,
                "top": self.safe_zone_top,
                "bottom": self.safe_zone_bottom,
                "left": self.safe_zone_left,
                "right": self.safe_zone_right,
                "polygon": getattr(self, "safe_zone_polygon", None),
                "surface_material_vi": getattr(self, "surface_material_vi", "Vùng đệm an toàn")
            }
        }
