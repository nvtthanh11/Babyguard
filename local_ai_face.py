"""
local_ai_face.py - Bộ nhận diện Khuôn mặt 3D & Biểu cảm Nhi khoa (BabyGuard AI v3.0)
Kết hợp:
1. MediaPipe FaceLandmarker (Apache 2.0 — 478 điểm 3D + 52 ARKit Blendshapes):
   - Đóng/mở mắt chính xác (eyeBlinkLeft/Right) -> Phân biệt Thức/Ngủ chuẩn xác
   - Phát hiện Ngáp buồn ngủ sớm (jawOpen) -> Gợi ý đặt ngủ đúng Cửa sổ vàng
   - Thang điểm Nét mặt Đau / Khó chịu Nhi khoa (PIPP/FLACC: browDown + eyeSquint + noseSneer + jawOpen)
   - Góc nghiêng đầu 3D (Yaw) -> Đo Plagiocephaly chống bẹp đầu chính xác cao
   - Bắt nụ cười (mouthSmileLeft/Right) -> Chụp khoảnh khắc kỷ niệm
2. OpenCV YuNet ONNX (MIT) làm lớp dự phòng tự động ban đêm khi phòng tối / thiếu sáng.
"""

import os
import sys
import cv2
import time
import numpy as np
from collections import deque
from typing import Optional, Dict, Any, List

if getattr(sys, "frozen", False):
    BASE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))


class LocalFaceAnalyzer:
    """Phân tích khuôn mặt 3D: Mắt mở/ngủ, Ngáp sớm, Nét mặt đau PIPP, Nụ cười & Góc nghiêng đầu 3D."""

    def __init__(self, model_path: Optional[str] = None):
        if not model_path:
            model_path = os.path.join(BASE_DIR, "models", "face_detection_yunet.onnx")

        self.model_path = model_path
        self.detector = None
        self.last_smile_time = 0.0
        self.smile_hold_seconds = 4.0
        self.current_smile_detected = False

        # MediaPipe FaceLandmarker (478 3D Landmarks + 52 Blendshapes)
        self.mp_landmarker = None
        self.mp_last_run_ts = 0.0
        self.mp_cached_result = None
        self.yawn_timestamps = deque(maxlen=20)
        self.last_yawn_ts = 0.0
        self.last_pain_score = 0.0
        self.last_yawn_score = 0.0
        self.last_head_yaw_3d = "center"
        self.last_head_yaw_deg = 0.0
        self.last_raw_yaw_deg = 0.0

        # Per-home camera calibration (crib_spine_angle_deg: angle to rotate crop so baby's head is upright)
        self.crib_spine_angle_deg = 0.0
        self.neutral_yaw_deg = 0.0

        # 1. Khởi tạo YuNet (nhẹ, dùng để crop mặt & dự phòng ban đêm)
        if os.path.exists(self.model_path) and hasattr(cv2, "FaceDetectorYN"):
            try:
                self.detector = cv2.FaceDetectorYN.create(
                    model=self.model_path,
                    config="",
                    input_size=(640, 480),
                    score_threshold=0.35,
                    nms_threshold=0.3,
                )
                print(f"[LocalFaceAnalyzer] ✅ Đã tải YuNet ONNX từ {self.model_path}")
            except Exception as e:
                print(f"[LocalFaceAnalyzer] Lỗi khởi tạo YuNet: {e}")

        # 2. Khởi tạo MediaPipe FaceLandmarker (Apache 2.0, ~3.6MB)
        mp_task_path = os.path.join(BASE_DIR, "models", "face_landmarker.task")
        if os.path.exists(mp_task_path):
            try:
                import mediapipe as mp
                from mediapipe.tasks import python as mp_python
                from mediapipe.tasks.python import vision as mp_vision

                with open(mp_task_path, "rb") as _mf:
                    _mp_model_bytes = _mf.read()
                base_opts = mp_python.BaseOptions(model_asset_buffer=_mp_model_bytes)
                opts = mp_vision.FaceLandmarkerOptions(
                    base_options=base_opts,
                    output_face_blendshapes=True,
                    output_facial_transformation_matrixes=True,
                    num_faces=1,
                    min_face_detection_confidence=0.35,
                    min_face_presence_confidence=0.35,
                )
                self.mp_landmarker = mp_vision.FaceLandmarker.create_from_options(opts)
                self._mp_module = mp
                print(f"[LocalFaceAnalyzer] ✅ Đã kích hoạt MediaPipe FaceLandmarker 3D (478 điểm + 52 biểu cảm)")
            except Exception as e:
                print(f"[LocalFaceAnalyzer] ⚠️ Không thể nạp MediaPipe FaceLandmarker (sẽ dùng YuNet dự phòng): {e}")

    def is_ready(self) -> bool:
        return (self.detector is not None) or (self.mp_landmarker is not None)

    def set_calibration(self, crib_spine_angle_deg: float = 0.0, neutral_yaw_deg: float = 0.0):
        """Áp dụng góc xoay trục cơ thể bé và độ lệch Yaw trung tính từ bước hiệu chuẩn camera."""
        try:
            self.crib_spine_angle_deg = float(crib_spine_angle_deg or 0.0)
        except Exception:
            self.crib_spine_angle_deg = 0.0
        try:
            self.neutral_yaw_deg = float(neutral_yaw_deg or 0.0)
        except Exception:
            self.neutral_yaw_deg = 0.0

    @staticmethod
    def _rotate_crop_upright(crop: np.ndarray, angle_deg: float) -> np.ndarray:
        """Xoay vùng cắt khuôn mặt về tư thế thẳng đứng trước khi đưa vào MediaPipe FaceLandmarker."""
        a = float(angle_deg) % 360.0
        if a < 5.0 or a > 355.0:
            return crop
        if 85.0 <= a <= 95.0:
            return cv2.rotate(crop, cv2.ROTATE_90_COUNTERCLOCKWISE)
        if 175.0 <= a <= 185.0:
            return cv2.rotate(crop, cv2.ROTATE_180)
        if 265.0 <= a <= 275.0:
            return cv2.rotate(crop, cv2.ROTATE_90_CLOCKWISE)
        ch, cw = crop.shape[:2]
        M = cv2.getRotationMatrix2D((cw * 0.5, ch * 0.5), a, 1.0)
        return cv2.warpAffine(crop, M, (cw, ch), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    def _run_mediapipe_on_crop(
        self,
        frame: np.ndarray,
        fx: int,
        fy: int,
        fw: int,
        fh: int,
        orient: Optional[str] = None,
        crib_spine_angle_deg: Optional[float] = None,
        neutral_yaw_deg: Optional[float] = None,
    ) -> Optional[dict]:
        """Chạy MediaPipe FaceLandmarker trên vùng cắt mở rộng quanh mặt bé (tối đa 4 FPS -> cực nhẹ CPU)."""
        if self.mp_landmarker is None or frame is None:
            return None
        now = time.time()
        if (now - self.mp_last_run_ts) < 0.25 and self.mp_cached_result is not None:
            return self.mp_cached_result

        try:
            h, w = frame.shape[:2]
            pad_x = int(max(30, fw * 0.55))
            pad_y = int(max(30, fh * 0.55))
            x1 = max(0, fx - pad_x)
            y1 = max(0, fy - pad_y)
            x2 = min(w, fx + fw + pad_x)
            y2 = min(h, fy + fh + pad_y)
            crop = frame[y1:y2, x1:x2]
            if crop.size == 0 or crop.shape[0] < 32 or crop.shape[1] < 32:
                return None

            # Xoay crop về thẳng đứng dựa theo hiệu chuẩn góc nôi hoặc hướng YuNet 90°
            rot_deg = float(self.crib_spine_angle_deg if crib_spine_angle_deg is None else crib_spine_angle_deg)
            if abs(rot_deg) < 5.0 and orient in ("90_ccw", "90_cw"):
                rot_deg = 90.0 if orient == "90_ccw" else 270.0
            if abs(rot_deg) >= 5.0:
                crop = self._rotate_crop_upright(crop, rot_deg)

            rgb_crop = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
            mp_img = self._mp_module.Image(image_format=self._mp_module.ImageFormat.SRGB, data=rgb_crop)
            res = self.mp_landmarker.detect(mp_img)
            self.mp_last_run_ts = now

            if not res.face_blendshapes or len(res.face_blendshapes) == 0:
                self.mp_cached_result = None
                return None

            bs_map = {b.category_name: float(b.score) for b in res.face_blendshapes[0]}

            # 1. Đóng / Mở mắt (eyeBlink thấp = mắt mở!)
            blink_l = bs_map.get("eyeBlinkLeft", 0.0)
            blink_r = bs_map.get("eyeBlinkRight", 0.0)
            eyes_open_score = round(1.0 - min(blink_l, blink_r), 3)  # Chỉ cần 1 mắt mở rõ là thức
            eyes_open = eyes_open_score >= 0.55

            # 2. Nụ cười (mouthSmile)
            smile_score = round((bs_map.get("mouthSmileLeft", 0.0) + bs_map.get("mouthSmileRight", 0.0)) / 2.0, 3)
            is_smiling = smile_score >= 0.42

            # 3. Ngáp buồn ngủ sớm (jawOpen cao mà không phải đang nhăn mặt khóc/đau)
            jaw_open = bs_map.get("jawOpen", 0.0)
            brow_down = (bs_map.get("browDownLeft", 0.0) + bs_map.get("browDownRight", 0.0)) / 2.0
            eye_squint = (bs_map.get("eyeSquintLeft", 0.0) + bs_map.get("eyeSquintRight", 0.0)) / 2.0
            nose_sneer = (bs_map.get("noseSneerLeft", 0.0) + bs_map.get("noseSneerRight", 0.0)) / 2.0

            # Thang điểm Nét mặt Đau / Khó chịu Nhi khoa (PIPP / FLACC heuristic)
            pain_score = round(
                (brow_down * 0.30) + (eye_squint * 0.30) + (nose_sneer * 0.20) + (jaw_open * 0.20), 3
            )
            is_in_pain = pain_score >= 0.42

            yawn_score = round(jaw_open, 3)
            is_yawning = (jaw_open >= 0.52) and (brow_down < 0.35)
            if is_yawning and (now - self.last_yawn_ts) >= 8.0:
                self.last_yawn_ts = now
                self.yawn_timestamps.append(now)

            # Đếm số lần ngáp trong 15 phút gần nhất (Early Sleepy Cue)
            cutoff_15m = now - 900.0
            while self.yawn_timestamps and self.yawn_timestamps[0] < cutoff_15m:
                self.yawn_timestamps.popleft()

            # 4. Góc nghiêng đầu 3D chuẩn Euler Yaw từ facial_transformation_matrixes (có bù neutral_yaw_deg)
            yaw_offset = float(self.neutral_yaw_deg if neutral_yaw_deg is None else neutral_yaw_deg)
            raw_yaw_deg = None
            head_yaw_3d = "center"
            mats = getattr(res, "facial_transformation_matrixes", None)
            if mats and len(mats) > 0:
                try:
                    mat = np.asarray(mats[0], dtype=np.float64).reshape((4, 4))
                    # Euler Yaw quanh trục Y (độ) trong hệ tọa độ camera 3D của MediaPipe
                    raw_yaw_deg = float(np.degrees(np.arctan2(mat[0, 2], mat[2, 2])))
                except Exception:
                    raw_yaw_deg = None

            if raw_yaw_deg is not None:
                true_yaw_deg = raw_yaw_deg - yaw_offset
                if true_yaw_deg > 16.0:
                    head_yaw_3d = "right"
                elif true_yaw_deg < -16.0:
                    head_yaw_3d = "left"
                self.last_raw_yaw_deg = round(raw_yaw_deg, 1)
                self.last_head_yaw_deg = round(true_yaw_deg, 1)
            elif res.face_landmarks and len(res.face_landmarks) > 0:
                # Dự phòng 2D bằng khoảng cách mũi tới má trái / má phải trên lưới 478 điểm
                lms = res.face_landmarks[0]
                if len(lms) > 454:
                    nose_x = lms[1].x
                    left_cheek_x = lms[234].x
                    right_cheek_x = lms[454].x
                    d_left = abs(nose_x - left_cheek_x)
                    d_right = abs(right_cheek_x - nose_x)
                    denom = max(1e-4, d_left + d_right)
                    yaw_ratio = (d_left - d_right) / denom
                    est_raw_deg = yaw_ratio * 65.0
                    true_yaw_deg = est_raw_deg - yaw_offset
                    if true_yaw_deg > 14.5:
                        head_yaw_3d = "right"
                    elif true_yaw_deg < -14.5:
                        head_yaw_3d = "left"
                    self.last_raw_yaw_deg = round(est_raw_deg, 1)
                    self.last_head_yaw_deg = round(true_yaw_deg, 1)

            self.last_pain_score = pain_score
            self.last_yawn_score = yawn_score
            self.last_head_yaw_3d = head_yaw_3d

            parsed = {
                "eyes_open": eyes_open,
                "eyes_open_score": eyes_open_score,
                "is_smiling": is_smiling,
                "smile_score": smile_score,
                "is_yawning": is_yawning,
                "yawn_score": yawn_score,
                "yawn_count_15m": len(self.yawn_timestamps),
                "is_in_pain": is_in_pain,
                "pain_score": pain_score,
                "head_yaw_3d": head_yaw_3d,
                "head_yaw_deg": self.last_head_yaw_deg,
                "raw_yaw_deg": self.last_raw_yaw_deg,
                "mp_active": True,
            }
            self.mp_cached_result = parsed
            return parsed
        except Exception:
            return None

    def analyze_from_landmarks(
        self,
        frame: np.ndarray,
        bbox: Any = None,
        landmarks: Any = None,
        conf: float = 0.8,
        orient: Optional[str] = None,
        crib_spine_angle_deg: Optional[float] = None,
        neutral_yaw_deg: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Phân tích kết hợp MediaPipe 478 điểm 3D (ưu tiên) + YuNet 5 điểm (dự phòng ban đêm).
        """
        default_res = {
            "face_detected": True,
            "is_smiling": False,
            "smile_score": 0.0,
            "eye_status": "Không rõ",
            "is_awake": False,
            "is_yawning": False,
            "yawn_score": 0.0,
            "yawn_count_15m": len(self.yawn_timestamps),
            "is_in_pain": False,
            "pain_score": 0.0,
            "head_yaw_3d": "center",
            "head_yaw_deg": 0.0,
            "raw_yaw_deg": 0.0,
            "mp_active": False,
            "face_box": None,
            "landmarks": None,
        }
        if frame is None or landmarks is None:
            return default_res

        try:
            h, w = frame.shape[:2]
            if len(landmarks) >= 5:
                re = np.array(landmarks[0], dtype=np.float32)
                le = np.array(landmarks[1], dtype=np.float32)
                nt = np.array(landmarks[2], dtype=np.float32)
                rc = np.array(landmarks[3], dtype=np.float32)
                lc = np.array(landmarks[4], dtype=np.float32)
            else:
                return default_res

            if bbox is not None and len(bbox) == 4:
                if bbox[2] > bbox[0] and bbox[3] > bbox[1] and bbox[2] > 100:
                    fx, fy, fw, fh = int(bbox[0]), int(bbox[1]), int(bbox[2] - bbox[0]), int(bbox[3] - bbox[1])
                else:
                    fx, fy, fw, fh = int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3])
            else:
                fx, fy, fw, fh = int(min(re[0], le[0]) - 20), int(min(re[1], le[1]) - 20), 80, 80

            # 1. Thử phân tích 3D bằng MediaPipe FaceLandmarker trước (chính xác nhất!)
            mp_res = self._run_mediapipe_on_crop(
                frame, fx, fy, fw, fh,
                orient=orient,
                crib_spine_angle_deg=crib_spine_angle_deg,
                neutral_yaw_deg=neutral_yaw_deg,
            )
            if mp_res is not None:
                is_smiling = mp_res["is_smiling"]
                smile_score = mp_res["smile_score"]
                if is_smiling:
                    self.last_smile_time = time.time()
                if is_smiling:
                    eye_status = "Bé đang cười 😊"
                    is_awake = True
                elif mp_res["is_yawning"]:
                    eye_status = "Bé đang ngáp (Buồn ngủ sớm 🥱)"
                    is_awake = True
                elif mp_res["is_in_pain"]:
                    eye_status = "Nét mặt khó chịu / nhăn đau 😣"
                    is_awake = True
                elif mp_res["eyes_open"]:
                    eye_status = "Mở mắt (Đang thức)"
                    is_awake = True
                else:
                    eye_status = "Nhắm mắt (Đang ngủ)"
                    is_awake = False

                return {
                    "face_detected": True,
                    "is_smiling": is_smiling,
                    "smile_score": smile_score,
                    "eye_status": eye_status,
                    "is_awake": is_awake,
                    "is_yawning": mp_res["is_yawning"],
                    "yawn_score": mp_res["yawn_score"],
                    "yawn_count_15m": mp_res["yawn_count_15m"],
                    "is_in_pain": mp_res["is_in_pain"],
                    "pain_score": mp_res["pain_score"],
                    "head_yaw_3d": mp_res["head_yaw_3d"],
                    "head_yaw_deg": mp_res.get("head_yaw_deg", 0.0),
                    "raw_yaw_deg": mp_res.get("raw_yaw_deg", 0.0),
                    "mp_active": True,
                    "face_box": [fx, fy, fx + fw, fy + fh],
                    "landmarks": {
                        "right_eye": [float(re[0]), float(re[1])],
                        "left_eye": [float(le[0]), float(le[1])],
                        "nose_tip": [float(nt[0]), float(nt[1])],
                        "right_mouth": [float(rc[0]), float(rc[1])],
                        "left_mouth": [float(lc[0]), float(lc[1])],
                    },
                }

            # 2. Dự phòng tự động ban đêm (YuNet 5 điểm + độ sắc nét vùng mắt)
            eye_dist = float(np.linalg.norm(re - le))
            mouth_width = float(np.linalg.norm(rc - lc))
            smile_score = 0.0
            is_smiling = False

            if eye_dist > 8.0:
                ratio = mouth_width / eye_dist
                mouth_center_y = (rc[1] + lc[1]) / 2.0
                nose_mouth_dist = mouth_center_y - nt[1]
                if ratio > 0.68 and nose_mouth_dist > 4.0:
                    smile_score = min(1.0, (ratio - 0.65) / 0.25)
                    if smile_score > 0.40:
                        is_smiling = True
                        self.last_smile_time = time.time()

            eye_status = "Nhắm mắt (Đang ngủ)"
            is_awake = False

            if is_smiling:
                is_awake = True
                eye_status = "Bé đang cười 😊"
            else:
                rad = max(8, int(eye_dist * 0.35))
                rx1, rx2 = max(0, int(re[0] - rad)), min(w, int(re[0] + rad))
                ry1, ry2 = max(0, int(re[1] - rad)), min(h, int(re[1] + rad))
                r_crop = frame[ry1:ry2, rx1:rx2]
                r_lap = float(cv2.Laplacian(cv2.cvtColor(r_crop, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()) if r_crop.size > 0 else 0.0

                lx1, lx2 = max(0, int(le[0] - rad)), min(w, int(le[0] + rad))
                ly1, ly2 = max(0, int(le[1] - rad)), min(h, int(le[1] + rad))
                l_crop = frame[ly1:ly2, lx1:lx2]
                l_lap = float(cv2.Laplacian(cv2.cvtColor(l_crop, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()) if l_crop.size > 0 else 0.0

                if max(r_lap, l_lap) > 45.0 and conf > 0.35:
                    eye_status = "Mở mắt (Đang thức)"
                    is_awake = True

            return {
                "face_detected": True,
                "is_smiling": is_smiling,
                "smile_score": round(smile_score, 3),
                "eye_status": eye_status,
                "is_awake": is_awake,
                "is_yawning": False,
                "yawn_score": 0.0,
                "yawn_count_15m": len(self.yawn_timestamps),
                "is_in_pain": False,
                "pain_score": 0.0,
                "head_yaw_3d": "center",
                "mp_active": False,
                "face_box": [fx, fy, fx + fw, fy + fh],
                "landmarks": {
                    "right_eye": [float(re[0]), float(re[1])],
                    "left_eye": [float(le[0]), float(le[1])],
                    "nose_tip": [float(nt[0]), float(nt[1])],
                    "right_mouth": [float(rc[0]), float(rc[1])],
                    "left_mouth": [float(lc[0]), float(lc[1])],
                },
            }
        except Exception:
            return default_res

    def analyze_face(self, frame: np.ndarray, baby_box: Optional[List[int]] = None) -> Dict[str, Any]:
        """Quét khuôn mặt bé trong frame hình hoặc trong vùng baby_box."""
        default_res = {
            "face_detected": False,
            "is_smiling": False,
            "smile_score": 0.0,
            "eye_status": "Không rõ",
            "is_awake": False,
            "is_yawning": False,
            "yawn_score": 0.0,
            "yawn_count_15m": len(self.yawn_timestamps),
            "is_in_pain": False,
            "pain_score": 0.0,
            "head_yaw_3d": "center",
            "mp_active": False,
            "face_box": None,
            "landmarks": None,
        }

        if not self.is_ready() or frame is None or self.detector is None:
            return default_res

        try:
            h, w = frame.shape[:2]
            self.detector.setInputSize((w, h))

            _, faces = self.detector.detect(frame)
            if faces is None or len(faces) == 0:
                return default_res

            best_face = None
            if baby_box:
                bx1, by1, bx2, by2 = baby_box
                for face in faces:
                    fx, fy, fw, fh = face[0:4]
                    fcx, fcy = fx + fw / 2, fy + fh / 2
                    if bx1 <= fcx <= bx2 and by1 <= fcy <= by2:
                        best_face = face
                        break
            if best_face is None:
                best_face = faces[0]

            fx, fy, fw, fh = [int(v) for v in best_face[0:4]]
            lms_list = [
                [float(best_face[4]), float(best_face[5])],
                [float(best_face[6]), float(best_face[7])],
                [float(best_face[8]), float(best_face[9])],
                [float(best_face[10]), float(best_face[11])],
                [float(best_face[12]), float(best_face[13])],
            ]
            conf = float(best_face[14])
            return self.analyze_from_landmarks(frame, bbox=[fx, fy, fw, fh], landmarks=lms_list, conf=conf)
        except Exception as e:
            print(f"[LocalFaceAnalyzer] Lỗi phân tích mặt: {e}")
            return default_res
