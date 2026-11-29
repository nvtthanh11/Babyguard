"""
BabyGuard AI v3.0 - Predictive Trajectory Tracker (2D Kalman Filter) & Sleep Heatmap
100% Pure NumPy / OpenCV (MIT/Apache 2.0) • < 0.2ms/frame trên CPU phổ thông.

Chức năng:
1. Bám sát tâm cơ thể bé bằng Bộ lọc Kalman 4 trạng thái [x, y, vx, vy] (giảm nhiễu khung hình).
2. Dự đoán vị trí của bé trước 2.0 - 3.0 giây theo vector vận tốc thực tế.
3. Cảnh báo SỚM (Predictive Escape Alert) TRƯỚC KHI bé lăn/bò ra khỏi vùng an toàn (safe_zone_polygon).
4. Tích lũy Bản đồ nhiệt vị trí ngủ 24h (Sleep Heatmap 48x27) để ba mẹ xem bé ngủ yên hay lăn khắp nôi.
"""

import time
import numpy as np
import cv2
from collections import deque


class BabyTrajectoryTracker:
    def __init__(self, heatmap_w: int = 48, heatmap_h: int = 27):
        # Trạng thái Kalman: [x, y, vx, vy] trong hệ tọa độ chuẩn hóa [0..1, 0..1]
        self.state = None  # np.array([x, y, vx, vy], dtype=np.float64)
        self.P = np.eye(4, dtype=np.float64) * 0.05
        self.Q_base = np.diag([1e-4, 1e-4, 5e-3, 5e-3])
        self.R = np.diag([2e-3, 2e-3])
        self.H = np.array([[1, 0, 0, 0], [0, 1, 0, 0]], dtype=np.float64)

        self.last_ts = 0.0
        self.trail = deque(maxlen=40)  # Lịch sử quỹ đạo gần nhất (normalized x, y)
        self.approaching_danger = False
        self.predicted_point = None  # (px, py) normalized
        self.speed_norm_per_sec = 0.0
        self.consecutive_approach_frames = 0
        self.last_predictive_alert_ts = 0.0

        # Bản đồ nhiệt vị trí ngủ 24h
        self.hm_w = heatmap_w
        self.hm_h = heatmap_h
        self.heatmap = np.zeros((heatmap_h, heatmap_w), dtype=np.float32)
        self.heatmap_samples = 0

    def reset_heatmap(self):
        self.heatmap.fill(0.0)
        self.heatmap_samples = 0

    @staticmethod
    def _point_in_polygon(px: float, py: float, polygon: list) -> bool:
        """Kiểm tra điểm (px, py) chuẩn hóa [0..1] có nằm trong đa giác safe_zone_polygon không."""
        if not polygon or len(polygon) < 3:
            return True
        poly_np = np.array(polygon, dtype=np.float32).reshape((-1, 1, 2))
        return cv2.pointPolygonTest(poly_np, (float(px), float(py)), False) >= 0

    def update(
        self,
        cx_norm: float,
        cy_norm: float,
        safe_polygon: list = None,
        horizon_sec: float = 2.5,
        record_heatmap: bool = True,
    ) -> dict:
        """
        Cập nhật vị trí chuẩn hóa [0..1] của bé và dự đoán quỹ đạo trong `horizon_sec` giây tới.
        """
        now = time.time()
        cx = float(np.clip(cx_norm, 0.0, 1.0))
        cy = float(np.clip(cy_norm, 0.0, 1.0))

        # Cập nhật bản đồ nhiệt giấc ngủ
        if record_heatmap:
            gx = min(self.hm_w - 1, max(0, int(cx * self.hm_w)))
            gy = min(self.hm_h - 1, max(0, int(cy * self.hm_h)))
            self.heatmap[gy, gx] += 1.0
            self.heatmap_samples += 1

        if self.state is None or (now - self.last_ts) > 5.0:
            self.state = np.array([cx, cy, 0.0, 0.0], dtype=np.float64)
            self.P = np.eye(4, dtype=np.float64) * 0.05
            self.last_ts = now
            self.trail.clear()
            self.trail.append((cx, cy))
            self.approaching_danger = False
            self.predicted_point = (cx, cy)
            self.speed_norm_per_sec = 0.0
            self.consecutive_approach_frames = 0
            return self.get_status()

        dt = max(0.02, min(1.5, now - self.last_ts))
        self.last_ts = now

        # 1. Kalman Predict
        F = np.array([
            [1, 0, dt, 0],
            [0, 1, 0, dt],
            [0, 0, 0.92, 0],  # Damping nhẹ vận tốc tránh vọt lố khi bé dừng đột ngột
            [0, 0, 0, 0.92],
        ], dtype=np.float64)
        self.state = F @ self.state
        self.P = F @ self.P @ F.T + self.Q_base * dt

        # 2. Kalman Update
        z = np.array([cx, cy], dtype=np.float64)
        y_res = z - (self.H @ self.state)
        S = self.H @ self.P @ self.H.T + self.R
        K = self.P @ self.H.T @ np.linalg.inv(S)
        self.state = self.state + K @ y_res
        self.P = (np.eye(4) - K @ self.H) @ self.P

        sx, sy, vx, vy = self.state
        self.trail.append((float(sx), float(sy)))
        self.speed_norm_per_sec = float(np.hypot(vx, vy))

        # 3. Dự đoán vị trí trong `horizon_sec` giây tới
        px = float(np.clip(sx + vx * horizon_sec, 0.0, 1.0))
        py = float(np.clip(sy + vy * horizon_sec, 0.0, 1.0))
        self.predicted_point = (px, py)

        # 4. Kiểm tra xu hướng tiến ra ngoài vùng an toàn (chỉ kích hoạt khi bé thực sự đang di chuyển rõ rệt)
        currently_inside = self._point_in_polygon(sx, sy, safe_polygon)
        future_outside = not self._point_in_polygon(px, py, safe_polygon)
        is_moving_fast_enough = self.speed_norm_per_sec >= 0.025  # >= 2.5% chiều rộng khung hình/giây

        if currently_inside and future_outside and is_moving_fast_enough:
            self.consecutive_approach_frames += 1
        else:
            self.consecutive_approach_frames = max(0, self.consecutive_approach_frames - 2)

        self.approaching_danger = self.consecutive_approach_frames >= 5
        return self.get_status()

    def should_trigger_predictive_alert(self, cooldown_sec: float = 25.0) -> bool:
        now = time.time()
        if self.approaching_danger and (now - self.last_predictive_alert_ts) >= cooldown_sec:
            self.last_predictive_alert_ts = now
            return True
        return False

    def draw_overlay(self, frame: np.ndarray):
        """Vẽ đường quỹ đạo mượt & mũi tên dự báo 2.5 giây tới lên khung hình camera."""
        if self.state is None or len(self.trail) < 3:
            return
        h, w = frame.shape[:2]
        # Vẽ vệt đuôi quỹ đạo gần nhất (mờ dần)
        pts = list(self.trail)[-15:]
        for i in range(1, len(pts)):
            p1 = (int(pts[i - 1][0] * w), int(pts[i - 1][1] * h))
            p2 = (int(pts[i][0] * w), int(pts[i][1] * h))
            color = (0, 165, 255) if self.approaching_danger else (248, 189, 56)  # Cam cảnh báo / Xanh Apple
            cv2.line(frame, p1, p2, color, 2, cv2.LINE_AA)

        # Vẽ mũi tên dự đoán nếu đang di chuyển rõ rệt
        if self.speed_norm_per_sec >= 0.02 and self.predicted_point is not None:
            cur_pt = (int(self.state[0] * w), int(self.state[1] * h))
            pred_pt = (int(self.predicted_point[0] * w), int(self.predicted_point[1] * h))
            arrow_col = (60, 80, 255) if self.approaching_danger else (153, 211, 52)
            cv2.arrowedLine(frame, cur_pt, pred_pt, arrow_col, 2, cv2.LINE_AA, tipLength=0.25)

    def get_heatmap_summary(self) -> dict:
        """Trả về tóm tắt bản đồ nhiệt vị trí ngủ (3 vùng Trái/Giữa/Phải + độ ổn định giấc ngủ)."""
        if self.heatmap_samples < 30:
            return {"has_data": False, "samples": self.heatmap_samples}
        total = float(np.sum(self.heatmap))
        if total <= 0:
            return {"has_data": False, "samples": 0}
        third = self.hm_w // 3
        left_pct = int(round(np.sum(self.heatmap[:, :third]) / total * 100))
        mid_pct = int(round(np.sum(self.heatmap[:, third:2 * third]) / total * 100))
        right_pct = max(0, 100 - left_pct - mid_pct)
        # Độ phân tán (số ô bé từng nằm qua > 1% thời gian) -> đánh giá bé ngủ yên hay lăn nhiều
        active_cells = int(np.sum(self.heatmap > (total * 0.01)))
        restlessness = "Ngủ rất yên" if active_cells <= 12 else ("Lăn trở vừa phải" if active_cells <= 35 else "Lăn di chuyển nhiều")
        return {
            "has_data": True,
            "samples": self.heatmap_samples,
            "zone_left_pct": left_pct,
            "zone_center_pct": mid_pct,
            "zone_right_pct": right_pct,
            "active_cells": active_cells,
            "restlessness_vi": restlessness,
            "grid": np.round((self.heatmap / max(1.0, float(np.max(self.heatmap)))) * 100).astype(int).tolist(),
        }

    def get_status(self) -> dict:
        return {
            "approaching_danger": bool(self.approaching_danger),
            "speed_norm_per_sec": round(self.speed_norm_per_sec, 4),
            "predicted_point": [round(self.predicted_point[0], 3), round(self.predicted_point[1], 3)] if self.predicted_point else None,
            "heatmap_samples": self.heatmap_samples,
        }
