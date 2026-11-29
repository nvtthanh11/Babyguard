"""
local_ai_pose.py - Lõi Nhận Diện Tư Thế & Cột Mốc Vận Động Thương Mại (BabyGuard AI v3.0)
100% Apache 2.0 / MIT — Chạy thuần ONNX Runtime (Không phụ thuộc PyTorch / Ultralytics AGPL-3.0).

Mô hình:
  - Detector: YOLOX-Tiny ONNX (Apache 2.0, 19MB)
  - Pose:     RTMPose-s SimCC ONNX (Apache 2.0, 21MB — đạt 72.2% COCO AP, cao hơn +21% so với YOLOv8n-pose!)

Chức năng:
  1. Trả về chính xác [boxes_xyxy, kpts_xy (N,17,2), kpts_conf (N,17)] chuẩn 17 điểm COCO.
  2. Tự động nhận diện Cột mốc phát triển vận động (Milestone Auto-Logger):
     - Tập nghiêng / Lật người (Rolling Attempt)
     - Ngồi dậy trong nôi (Sitting Up)
     - Vịn thành nôi đứng lên (Pulling to Stand — cảnh báo hạ đáy nôi chống ngã!)
"""

import os
import sys
import time
import numpy as np
from typing import Tuple, List, Dict, Any

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))


class CommercialOnnxPoseEngine:
    """Lõi Pose ONNX thương mại (YOLOX-Tiny + RTMPose-s, Apache 2.0)."""

    def __init__(self, det_path: str = None, pose_path: str = None, device: str = "cpu"):
        self.det_path = det_path or os.path.join(BASE_DIR, "models", "yolox_tiny.onnx")
        self.pose_path = pose_path or os.path.join(BASE_DIR, "models", "rtmpose_s.onnx")
        self.det_model = None
        self.pose_model = None
        self.ready = False

        # Theo dõi Cột mốc Vận động (Milestone Auto-Logger)
        self.detected_milestones: Dict[str, dict] = {}
        self._milestone_hold_sec: Dict[str, float] = {"rolling": 0.0, "sitting": 0.0, "standing": 0.0}
        self._last_ms_ts = time.time()

        if os.path.exists(self.det_path) and os.path.exists(self.pose_path):
            try:
                from rtmlib import YOLOX, RTMPose
                self.det_model = YOLOX(
                    self.det_path,
                    model_input_size=(416, 416),
                    backend="onnxruntime",
                    device=device,
                )
                self.pose_model = RTMPose(
                    self.pose_path,
                    model_input_size=(192, 256),
                    backend="onnxruntime",
                    device=device,
                )
                self.ready = True
                print("[CommercialOnnxPoseEngine] ✅ Đã khởi chạy YOLOX-Tiny + RTMPose-s ONNX (Apache 2.0, 72.2% COCO AP)!")
            except Exception as e:
                print(f"[CommercialOnnxPoseEngine] ⚠️ Lỗi nạp RTMPose ONNX: {e}")

    def is_ready(self) -> bool:
        return self.ready

    def detect_pose(self, frame: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """
        Chạy 1 lượt YOLOX-Tiny + RTMPose-s trên frame BGR.
        Trả về:
          - boxes_xyxy: np.ndarray shape (N, 4)
          - kpts_xy:    np.ndarray shape (N, 17, 2)
          - kpts_conf:  np.ndarray shape (N, 17)
        """
        if not self.ready or frame is None:
            return np.zeros((0, 4)), np.zeros((0, 17, 2)), np.zeros((0, 17))
        try:
            bboxes = self.det_model(frame)
            if bboxes is None or len(bboxes) == 0:
                return np.zeros((0, 4)), np.zeros((0, 17, 2)), np.zeros((0, 17))
            bboxes_arr = np.asarray(bboxes, dtype=np.float32)
            if bboxes_arr.ndim == 1:
                bboxes_arr = bboxes_arr[None, :]
            boxes_xyxy = bboxes_arr[:, :4]
            kpts_xy, kpts_conf = self.pose_model(frame, bboxes=boxes_xyxy)
            return (
                boxes_xyxy,
                np.asarray(kpts_xy, dtype=np.float32),
                np.asarray(kpts_conf, dtype=np.float32),
            )
        except Exception:
            return np.zeros((0, 4)), np.zeros((0, 17, 2)), np.zeros((0, 17))

    def check_motor_milestones(self, box_xyxy: np.ndarray, kpts_xy: np.ndarray, kpts_conf: np.ndarray) -> List[dict]:
        """
        Phát hiện các Cột mốc Vận động tự động từ 17 điểm khớp COCO của bé:
        - Tập nghiêng / Lật người (Rolling Attempt)
        - Tự ngồi dậy (Sitting Up)
        - Vịn đứng trong nôi (Pulling to Stand — cần hạ đáy nôi chống ngã)
        """
        now = time.time()
        dt = max(0.0, min(1.0, now - self._last_ms_ts))
        self._last_ms_ts = now
        newly_unlocked = []

        if kpts_xy is None or len(kpts_xy) < 17:
            return newly_unlocked

        # 5: L-Shoulder, 6: R-Shoulder, 11: L-Hip, 12: R-Hip, 15: L-Ankle, 16: R-Ankle
        l_sh_c, r_sh_c = float(kpts_conf[5]), float(kpts_conf[6])
        l_hp_c, r_hp_c = float(kpts_conf[11]), float(kpts_conf[12])
        l_an_c, r_an_c = float(kpts_conf[15]), float(kpts_conf[16])

        bw = max(1.0, float(box_xyxy[2] - box_xyxy[0]))
        bh = max(1.0, float(box_xyxy[3] - box_xyxy[1]))
        aspect = bh / bw  # > 1.35 là dáng đứng/ngồi thẳng đứng

        # 1. Vịn đứng (Standing): khung dọc cao + vai cao hơn hông rõ + thấy mắt cá chân thấp hơn hông
        is_standing = False
        if (l_sh_c > 0.35 or r_sh_c > 0.35) and (l_hp_c > 0.35 or r_hp_c > 0.35) and (l_an_c > 0.3 or r_an_c > 0.3):
            sh_y = float(np.mean([kpts_xy[i][1] for i in (5, 6) if kpts_conf[i] > 0.35]))
            hp_y = float(np.mean([kpts_xy[i][1] for i in (11, 12) if kpts_conf[i] > 0.35]))
            an_y = float(np.mean([kpts_xy[i][1] for i in (15, 16) if kpts_conf[i] > 0.3]))
            if aspect > 1.45 and (hp_y - sh_y) > bh * 0.25 and (an_y - hp_y) > bh * 0.25:
                is_standing = True

        # 2. Tự ngồi dậy (Sitting): vai cao hơn hông rõ nhưng không duỗi chân đứng thẳng
        is_sitting = False
        if not is_standing and (l_sh_c > 0.35 or r_sh_c > 0.35) and (l_hp_c > 0.35 or r_hp_c > 0.35):
            sh_y = float(np.mean([kpts_xy[i][1] for i in (5, 6) if kpts_conf[i] > 0.35]))
            hp_y = float(np.mean([kpts_xy[i][1] for i in (11, 12) if kpts_conf[i] > 0.35]))
            if 1.05 <= aspect <= 1.45 and (hp_y - sh_y) > bh * 0.28:
                is_sitting = True

        # 3. Tập nghiêng / Lật (Rolling): vai nghiêng dọc chéo mạnh (1 vai cao hơn vai kia rõ rệt)
        is_rolling = False
        if not is_standing and not is_sitting and l_sh_c > 0.35 and r_sh_c > 0.35:
            sh_dx = abs(float(kpts_xy[5][0] - kpts_xy[6][0]))
            sh_dy = abs(float(kpts_xy[5][1] - kpts_xy[6][1]))
            if sh_dy > max(12.0, sh_dx * 1.15):
                is_rolling = True

        checks = [
            ("rolling", is_rolling, 3.0, "🔄 Bé đang tập nghiêng / lật người", "Lưu ý SIDS (AAP): Nếu bé bắt đầu tập lật, hãy ngừng quấn chũn bó tay ngay!"),
            ("sitting", is_sitting, 4.0, "🪑 Bé tự ngồi dậy trong nôi", "Cột mốc vận động tuyệt vời! Ba mẹ chú ý độ cao thành nôi an toàn."),
            ("standing", is_standing, 3.0, "🧍 Bé vịn đứng trong nôi!", "Cảnh báo an toàn: Hạ đáy nôi xuống mức thấp nhất để chống bé trèo/ngã!"),
        ]

        for key, active, threshold_s, title_vi, advice_vi in checks:
            if active:
                self._milestone_hold_sec[key] = self._milestone_hold_sec.get(key, 0.0) + dt
                if self._milestone_hold_sec[key] >= threshold_s:
                    last_rec = self.detected_milestones.get(key)
                    if last_rec is None or (now - last_rec.get("last_ts", 0.0)) >= 3600.0:
                        item = {
                            "id": key,
                            "title_vi": title_vi,
                            "advice_vi": advice_vi,
                            "detected_at": time.strftime("%H:%M - %d/%m/%Y"),
                            "last_ts": now,
                        }
                        self.detected_milestones[key] = item
                        newly_unlocked.append(item)
            else:
                self._milestone_hold_sec[key] = max(0.0, self._milestone_hold_sec.get(key, 0.0) - dt * 1.5)

        return newly_unlocked
