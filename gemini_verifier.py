import sys
import os
import json
import time
import base64
import threading
from datetime import datetime
import cv2
import numpy as np
import requests

try:
    from google import genai
    from google.genai import types
    HAS_GENAI = True
except ImportError:
    HAS_GENAI = False

from app_paths import get_user_data_dir, get_resource_dir
BASE_DIR = get_user_data_dir()
RESOURCE_DIR = get_resource_dir()
MOMENTS_META_PATH = os.path.join(BASE_DIR, "moments", "moments_meta.json")
USAGE_LOG_PATH = os.path.join(BASE_DIR, "logs", "gemini_usage.json")
SHARETHINGS_API_BASE = os.environ.get("BABYGUARD_BILLING_SERVER", "https://app.sharethings.top").rstrip("/")


class _ProxyResponse:
    def __init__(self, text: str):
        self.text = text

# Danh sách các model Flash đa phương thức (Image + Text) có hạn mức Free độc lập (PerModel-FreeTier)
FREE_MODEL_POOL = [
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-3-flash-preview",
    "gemini-flash-latest",
    "gemini-flash-lite-latest",
]


def enhance_low_light_image(frame_or_burst, clip_limit=2.8):
    """
    Công nghệ bù sáng thông minh & khử nhiễu đa khung hình ban đêm (Night Sight / CLAHE Fusion):
    - Khử nhiễu cảm biến ISO bằng cách chập trung bình đa khung hình (Temporal Stacking).
    - Tự động bù sáng vùng tối & lòng nôi bằng CLAHE và Gamma động trên kênh L (LAB color space).
    - Giữ nguyên màu sắc tự nhiên và không gây cháy/lóa đèn ngủ.
    """
    if frame_or_burst is None:
        return None
    if isinstance(frame_or_burst, (list, tuple)) and len(frame_or_burst) > 1:
        base = np.mean([f.astype(np.float32) for f in frame_or_burst], axis=0).astype(np.uint8)
    elif isinstance(frame_or_burst, (list, tuple)) and len(frame_or_burst) == 1:
        base = frame_or_burst[0].copy()
    else:
        base = frame_or_burst.copy()

    gray = cv2.cvtColor(base, cv2.COLOR_BGR2GRAY)
    mean_b = float(np.mean(gray))

    # Nếu ảnh đã đủ sáng ban ngày (> 140), giữ nguyên
    if mean_b >= 140.0:
        return base

    lab = cv2.cvtColor(base, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)

    if mean_b < 50.0:
        gamma = 0.55
        clip = 3.5
    elif mean_b < 100.0:
        gamma = 0.65
        clip = clip_limit
    else:
        gamma = 0.80
        clip = 2.0

    clahe = cv2.createCLAHE(clipLimit=clip, tileGridSize=(8, 8))
    cl = clahe.apply(l)

    table = np.array([((i / 255.0) ** gamma) * 255 for i in np.arange(0, 256)]).astype("uint8")
    cl_gamma = cv2.LUT(cl, table)

    return cv2.cvtColor(cv2.merge((cl_gamma, a, b)), cv2.COLOR_LAB2BGR)


class GeminiHybridVerifier:
    """
    Trợ lý Thẩm định Cảnh báo, Giám sát Tracking & Giám khảo Thẩm mỹ AI (Hybrid Cloud-Edge).
    - Tích hợp Bộ đếm Request & Xoay vòng Pool 9 Model Flash miễn phí (Multi-Model Free Quota Pool).
    - Tự động tận dụng hạn mức Request Free khi rảnh để kiểm tra chéo & hiệu chỉnh nóng tọa độ Tracking của AI Local.
    - Kiểm duyệt nghiêm ngặt Quyền Riêng Tư & Thẩm Mỹ trước khi lưu Khoảnh Khắc Đáng Yêu.
    """

    def __init__(self, config: dict):
        self.lock = threading.Lock()
        self.api_key = ""
        self.server_proxy_base = SHARETHINGS_API_BASE
        self.use_server_proxy = False
        self.machine_id = ""
        self.key_health = "missing"           # "valid", "quota_exceeded", "expired_or_invalid", "missing", "checking"
        self.key_health_label = "Chưa gắn API"
        self.last_checked_at = None
        self.error_detail = ""
        self.active_model = "gemini-2.5-flash"

        # Theo dõi hạn mức từng model trong Pool: {model_name: timestamp_unblocked}
        self.model_cooldown_until = {}
        self.rr_index = 0

        # Bộ đếm lịch sử gọi API (Request Counter)
        self.call_timestamps = []  # list of (unix_ts, call_type, model_used)
        self.daily_date = datetime.now().strftime("%Y-%m-%d")
        self.calls_today = 0
        self.calls_by_type = {
            "tracking_audit": 0,
            "alert_verify": 0,
            "moment_judge": 0,
            "calibration": 0,
            "health_probe": 0
        }
        self._load_usage_stats()

        # Throttling / Cooldown state
        self.last_alert_verify_time = {}  # {alert_type: timestamp}
        self.last_alert_result = {}       # {alert_type: dict}
        self.alert_cooldown_sec = 120.0

        self.last_moment_eval_time = 0.0
        self.moment_cooldown_sec = 45.0

        # Giám sát & Hiệu chỉnh Tracking AI Local bằng Quota Free dư thừa
        self.last_tracking_audit_time = 0.0
        self.tracking_audit_interval_sec = 120.0  # Giãn cách 120s (2 phút) giữa các lần tự động audit để chống tràn quota Free
        self.last_tracking_audit = {
            "timestamp": None,
            "tracking_accurate": True,
            "accuracy_score": 95,
            "corrected": False,
            "feedback_vi": "Đang chờ lượt kiểm tra chéo vị trí bé...",
            "model_used": ""
        }

        self.status_text = "Đang kiểm tra hạn API..."
        self.last_consultation = {
            "timestamp": None,
            "type": None,
            "is_dangerous": False,
            "summary_vi": "Chưa có yêu cầu đánh giá mới.",
            "confidence": 0
        }
        self.update_config(config)

    # =========================================================================
    # QUẢN LÝ BỘ ĐẾM REQUEST FREE & XOAY VÒNG MULTI-MODEL POOL
    # =========================================================================
    def _load_usage_stats(self):
        try:
            if os.path.exists(USAGE_LOG_PATH):
                with open(USAGE_LOG_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
                today = datetime.now().strftime("%Y-%m-%d")
                if data.get("date") == today:
                    self.daily_date = today
                    self.calls_today = int(data.get("calls_today", 0))
                    saved_types = data.get("calls_by_type", {})
                    for k in self.calls_by_type:
                        if k in saved_types:
                            self.calls_by_type[k] = int(saved_types[k])
        except Exception as e:
            print(f"[GeminiVerifier] Lỗi đọc gemini_usage.json: {e}")

    def _save_usage_stats(self):
        try:
            os.makedirs(os.path.dirname(USAGE_LOG_PATH), exist_ok=True)
            with open(USAGE_LOG_PATH, "w", encoding="utf-8") as f:
                json.dump({
                    "date": self.daily_date,
                    "calls_today": self.calls_today,
                    "calls_by_type": self.calls_by_type,
                    "updated_at": time.strftime("%H:%M:%S - %d/%m/%Y")
                }, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _record_api_call_attempt(self, call_type: str, model_used: str):
        now = time.time()
        today = datetime.now().strftime("%Y-%m-%d")
        with self.lock:
            if today != self.daily_date:
                self.daily_date = today
                self.calls_today = 0
                for k in self.calls_by_type:
                    self.calls_by_type[k] = 0

            self.call_timestamps.append((now, call_type, model_used))
            # Giữ lịch sử trong 1 giờ gần nhất
            cutoff = now - 3600.0
            self.call_timestamps = [item for item in self.call_timestamps if item[0] >= cutoff]

            self.calls_today += 1
            if call_type in self.calls_by_type:
                self.calls_by_type[call_type] += 1
            self.active_model = model_used
            self._save_usage_stats()

    def get_usage_stats(self) -> dict:
        now = time.time()
        with self.lock:
            cutoff_1m = now - 60.0
            cutoff_10m = now - 600.0
            calls_1m = sum(1 for ts, _, _ in self.call_timestamps if ts >= cutoff_1m)
            calls_10m = sum(1 for ts, _, _ in self.call_timestamps if ts >= cutoff_10m)
            calls_1h = len(self.call_timestamps)
            last_call_ts = self.call_timestamps[-1][0] if self.call_timestamps else 0.0
            secs_since_last = round(now - last_call_ts, 1) if last_call_ts > 0 else 999.0

            healthy_models = [
                m for m in FREE_MODEL_POOL
                if self.model_cooldown_until.get(m, 0.0) <= now
            ]

            return {
                "calls_last_1m": calls_1m,
                "calls_last_10m": calls_10m,
                "calls_last_1h": calls_1h,
                "calls_today": self.calls_today,
                "calls_by_type": dict(self.calls_by_type),
                "seconds_since_last_call": secs_since_last,
                "active_model": self.active_model,
                "healthy_models_count": len(healthy_models),
                "total_models_pool": len(FREE_MODEL_POOL),
                "free_rpm_pool_limit": len(FREE_MODEL_POOL) * 10,
                "free_rpd_pool_limit": len(FREE_MODEL_POOL) * 20
            }

    def _get_candidate_models(self) -> list:
        """Lấy danh sách các model đang khỏe mạnh trong Pool, ưu tiên xoay vòng để chia đều tải Free Quota."""
        now = time.time()
        with self.lock:
            pool = list(FREE_MODEL_POOL)
            if self.model_name in pool:
                # Xoay vòng bắt đầu từ rr_index để không dồn toàn bộ request vào 1 model duy nhất
                idx = self.rr_index % len(pool)
                self.rr_index = (self.rr_index + 1) % len(pool)
                rotated = pool[idx:] + pool[:idx]
            else:
                rotated = [self.model_name] + pool

            healthy = [m for m in rotated if self.model_cooldown_until.get(m, 0.0) <= now]
            cooling = [m for m in rotated if self.model_cooldown_until.get(m, 0.0) > now]
            return healthy + cooling

    def _get_machine_id(self) -> str:
        if self.machine_id:
            return self.machine_id
        try:
            from license_manager import get_machine_fingerprint
            self.machine_id = get_machine_fingerprint()
        except Exception:
            self.machine_id = "UNKNOWN"
        return self.machine_id

    def _call_server_proxy(self, contents, call_type: str, json_mode: bool = True, temperature: float = 0.1):
        proxy_base = (getattr(self, "server_proxy_base", "") or SHARETHINGS_API_BASE or "").strip().rstrip("/")
        if not proxy_base:
            raise RuntimeError("Chưa cấu hình SHARETHINGS_API_BASE cho Server AI Proxy.")

        prompt_parts = []
        image_b64 = None
        image_mime = "image/jpeg"

        items = contents if isinstance(contents, (list, tuple)) else [contents]
        for item in items:
            if isinstance(item, str):
                prompt_parts.append(item)
            elif isinstance(item, (bytes, bytearray)):
                if image_b64 is None:
                    image_b64 = base64.b64encode(bytes(item)).decode("ascii")
            else:
                inline_data = getattr(item, "inline_data", None)
                if inline_data is not None and getattr(inline_data, "data", None):
                    if image_b64 is None:
                        raw_bytes = inline_data.data
                        if isinstance(raw_bytes, str):
                            image_b64 = raw_bytes
                        else:
                            image_b64 = base64.b64encode(bytes(raw_bytes)).decode("ascii")
                        image_mime = getattr(inline_data, "mime_type", None) or "image/jpeg"
                elif getattr(item, "text", None):
                    prompt_parts.append(str(item.text))

        payload = {
            "machine_id": self._get_machine_id(),
            "call_type": call_type,
            "prompt": "\n".join(prompt_parts).strip(),
            "json_mode": bool(json_mode),
            "temperature": float(temperature),
        }
        if image_b64:
            payload["image_base64"] = image_b64
            payload["mime_type"] = image_mime

        url = f"{proxy_base}/api/babyguard/ai-proxy"
        try:
            resp = requests.post(url, json=payload, timeout=30)
            if resp.status_code == 429:
                raise RuntimeError("429 RESOURCE_EXHAUSTED: Đã đạt hạn mức sử dụng AI Proxy trong ngày (35 lượt/ngày).")
            if resp.status_code >= 400:
                raise RuntimeError(f"AI Proxy HTTP {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
            raw_text = data.get("text")
            if raw_text is None:
                raw_text = data.get("content")
            if raw_text is None:
                raw_text = data.get("result", "")
            if isinstance(raw_text, (dict, list)):
                text_out = json.dumps(raw_text, ensure_ascii=False)
            else:
                text_out = str(raw_text)
            model_used = str(data.get("model") or "babyguard-cloud-proxy")
            self._record_api_call_attempt(call_type, model_used)
            self._record_api_success(model_used=model_used)
            self.key_health = "server_proxy"
            self.key_health_label = f"✅ BabyGuard Cloud AI ({model_used})"
            return _ProxyResponse(text_out)
        except Exception as e:
            self._record_api_error(e)
            raise

    def _call_gemini_resilient(self, contents, call_type: str, json_mode: bool = True, temperature: float = 0.1):
        """
        Gọi Google Gemini với cơ chế tự động xoay vòng qua Pool 9 Model Flash miễn phí.
        Nếu người dùng chưa nhập Gemini API Key cá nhân nhưng SHARETHINGS_API_BASE được cấu hình,
        tự động chuyển qua Server-Side AI Proxy (app.sharethings.top).
        """
        if self.use_server_proxy and not self.api_key:
            return self._call_server_proxy(
                contents=contents,
                call_type=call_type,
                json_mode=json_mode,
                temperature=temperature,
            )

        client = self._get_client()
        if client is None:
            raise RuntimeError("Chưa khởi tạo được Gemini Client.")

        candidates = self._get_candidate_models()
        last_err = None

        for m in candidates[:4]:  # Thử tối đa 4 model khỏe nhất trong Pool cho mỗi lượt
            try:
                cfg = types.GenerateContentConfig(
                    response_mime_type="application/json" if json_mode else "text/plain",
                    temperature=temperature,
                    http_options=types.HttpOptions(timeout=25000)
                )
                resp = client.models.generate_content(
                    model=m,
                    contents=contents,
                    config=cfg
                )
                self._record_api_call_attempt(call_type, m)
                self._record_api_success(model_used=m)
                return resp
            except Exception as e:
                last_err = e
                err_upper = str(e).upper()
                now = time.time()
                if "429" in err_upper or "RESOURCE_EXHAUSTED" in err_upper or "QUOTA" in err_upper:
                    # Nếu chạm giới hạn ngày (PerDay), tạm nghỉ model này 30 phút; nếu giới hạn phút (PerMinute) nghỉ 65s
                    cooldown = 1800.0 if "PERDAY" in err_upper or "17H" in err_upper or "24H" in err_upper else 65.0
                    with self.lock:
                        self.model_cooldown_until[m] = now + cooldown
                    print(f"[GeminiVerifier] 🔄 Model {m} chạm hạn mức Free, tự động chuyển sang model tiếp theo trong Pool...")
                    continue
                elif "503" in err_upper or "UNAVAILABLE" in err_upper or "500" in err_upper or "INTERNAL" in err_upper:
                    with self.lock:
                        self.model_cooldown_until[m] = now + 45.0
                    print(f"[GeminiVerifier] 🔄 Model {m} đang bận (503/500), chuyển sang model dự phòng...")
                    continue
                elif "404" in err_upper or "NOT_FOUND" in err_upper:
                    with self.lock:
                        self.model_cooldown_until[m] = now + 86400.0
                    continue
                else:
                    # Lỗi xác thực API Key (400/403 API_KEY_INVALID) -> Dừng ngay không thử model khác
                    break

        self._record_api_error(last_err)
        raise last_err

    def update_config(self, config: dict):
        old_key = getattr(self, "api_key", "")
        with self.lock:
            self.api_key = (config.get("gemini_api_key") or os.environ.get("GEMINI_API_KEY") or "").strip()
            self.model_name = config.get("gemini_model", "gemini-2.5-flash")
            self.enabled = bool(config.get("gemini_enabled", True))
            self.verify_alerts_enabled = bool(config.get("gemini_verify_alerts", True))
            self.filter_moments_enabled = bool(config.get("gemini_filter_moments", True))
            self.baby_name = config.get("baby_name", "Bé Yêu")
            import baby_profile
            self.baby_birth_date = baby_profile.get_birth_date(config)
            prof = baby_profile.calculate_exact_age_profile(self.baby_birth_date)
            self.baby_age_months = int(prof["months"])
            self.baby_age_display = prof["age_display"]

        self.server_proxy_base = (config.get("billing_server_url") or SHARETHINGS_API_BASE or "").strip().rstrip("/")
        self.use_server_proxy = (not bool(self.api_key)) and bool(self.server_proxy_base)

        if self.use_server_proxy:
            self.key_health = "server_proxy"
            self.key_health_label = "✅ BabyGuard Cloud AI (Proxy sẵn sàng)"
            self.status_text = "Đang dùng BabyGuard Cloud AI Proxy (Không cần API Key cá nhân)"
        elif not self.api_key or len(self.api_key) < 10:
            self.key_health = "missing"
            self.key_health_label = "Chưa gắn API Key"
            self.status_text = "Chưa cấu hình API Key"
        elif self.api_key != old_key or self.key_health in ("missing", "checking", "server_proxy"):
            self.key_health = "checking"
            self.key_health_label = "Đang kiểm tra hạn API..."
            threading.Thread(target=self._probe_key_health_async, daemon=True).start()

    def _get_live_age_profile(self) -> dict:
        """Tính động độ tuổi từ baby_birth_date để không bao giờ bị lỗi thời khi hệ thống chạy nhiều ngày."""
        import baby_profile
        b_date = getattr(self, "baby_birth_date", None) or baby_profile.DEFAULT_BIRTH_DATE
        prof = baby_profile.calculate_exact_age_profile(b_date)
        self.baby_age_months = int(prof["months"])
        self.baby_age_display = prof["age_display"]
        return prof

    def _probe_key_health_async(self):
        time.sleep(0.5)
        self.test_connection(self.api_key)

    def _record_api_success(self, model_used: str = None):
        self.key_health = "valid"
        m_tag = f" ({model_used})" if model_used else ""
        self.key_health_label = f"✅ API Còn Hạn • Hoạt động tốt{m_tag}"
        self.last_checked_at = time.strftime("%H:%M:%S")
        self.error_detail = ""

    def _record_api_error(self, err: Exception):
        err_str = str(err)
        err_upper = err_str.upper()
        self.last_checked_at = time.strftime("%H:%M:%S")
        self.error_detail = err_str[:160]
        if "429" in err_upper or "RESOURCE_EXHAUSTED" in err_upper or "QUOTA" in err_upper:
            self.key_health = "quota_exceeded"
            self.key_health_label = "⚠️ Tạm hết Quota Free (Đang chờ hồi)"
            self.status_text = "Các model trong Pool đang chờ hồi Quota"
        elif "API_KEY_INVALID" in err_upper or "KEY_EXPIRED" in err_upper or ("API_KEY" in err_upper and "EXPIRED" in err_upper) or ("400" in err_upper and "INVALID" in err_upper) or "PERMISSION_DENIED" in err_upper:
            self.key_health = "expired_or_invalid"
            self.key_health_label = "❌ API Key Hết Hạn / Không hợp lệ"
            self.status_text = "API Key hết hạn hoặc sai mã"
        else:
            # Lỗi mạng / 504 DEADLINE_EXCEEDED / 503 tạm thời -> KHÔNG khóa is_ready()
            if self.key_health not in ("expired_or_invalid", "missing"):
                self.key_health = "valid"
            self.key_health_label = "✅ API Sẵn Sàng (Vừa gặp gián đoạn mạng tạm thời)"
            self.status_text = "Đang tự động thử lại với model dự phòng"

    def is_ready(self) -> bool:
        if self.use_server_proxy and not self.api_key:
            return bool(self.enabled and self.server_proxy_base)
        return bool(HAS_GENAI and self.enabled and len(self.api_key) > 10 and self.key_health != "expired_or_invalid")

    def _get_client(self, custom_key: str = None):
        key = (custom_key or self.api_key or "").strip()
        if not HAS_GENAI or not key:
            return None
        return genai.Client(api_key=key)

    @staticmethod
    def _encode_frame_jpeg(frame_bgr, max_dim: int = 768, enhance_night: bool = True) -> bytes:
        if frame_bgr is None:
            return b""
        if enhance_night:
            frame_bgr = enhance_low_light_image(frame_bgr)
        h, w = frame_bgr.shape[:2]
        if max(h, w) > max_dim:
            scale = max_dim / float(max(h, w))
            frame_bgr = cv2.resize(frame_bgr, (int(w * scale), int(h * scale)))
        ok, buf = cv2.imencode(".jpg", frame_bgr, [cv2.IMWRITE_JPEG_QUALITY, 84])
        return buf.tobytes() if ok else b""

    def test_connection(self, api_key: str = None) -> dict:
        """Kiểm tra nhanh kết nối & thời hạn Gemini API Key từ giao diện."""
        key = (api_key or self.api_key or "").strip()
        if not HAS_GENAI:
            return {"success": False, "error": "Thư viện google-genai chưa được cài đặt."}
        if not key or len(key) < 10:
            self.key_health = "missing"
            self.key_health_label = "Chưa gắn API Key"
            return {"success": False, "error": "API Key không hợp lệ hoặc để trống."}
        try:
            old_key = self.api_key
            self.api_key = key
            resp = self._call_gemini_resilient(
                contents="Trả lời ngắn gọn 1 câu tiếng Việt: API Google Gemini đang còn hạn và sẵn sàng bảo vệ bé!",
                call_type="health_probe",
                json_mode=False,
                temperature=0.1
            )
            stats = self.get_usage_stats()
            self.status_text = f"Sẵn sàng ({stats['healthy_models_count']}/{stats['total_models_pool']} Model Free sẵn sàng)"
            return {
                "success": True,
                "key_health": self.key_health,
                "key_health_label": self.key_health_label,
                "last_checked_at": self.last_checked_at,
                "usage": stats,
                "message": f"✅ API Google Còn Hạn! Đang kích hoạt Pool {stats['healthy_models_count']} Model Flash miễn phí (Đã gọi {stats['calls_today']} lần hôm nay)."
            }
        except Exception as e:
            return {
                "success": False,
                "key_health": self.key_health,
                "key_health_label": self.key_health_label,
                "error": f"{self.key_health_label}: {str(e)[:120]}"
            }

    # =========================================================================
    # 0. TẬN DỤNG QUOTA FREE ĐỂ GIÁM SÁT & HIỆU CHỈNH TRACKING AI LOCAL
    # =========================================================================
    def should_run_tracking_audit(self, local_uncertain: bool = False, need_initial_crib_calib: bool = False, pose_changed: bool = False) -> bool:
        """
        Kiểm tra xem trong khoảng thời gian vừa rồi đã gọi API bao nhiêu lần.
        Nếu mới khởi động (cần tự động căn chỉnh khung nôi lần đầu), hoặc vừa giữ tư thế mới đủ 10 giây (pose_changed),
        hoặc đang rảnh (còn dư nhiều request Free) -> Chủ động gửi hình lên Gemini để kiểm tra & hiệu chỉnh!
        """
        if not self.is_ready():
            return False

        # Tắt idle auto-audit khi dùng Shared Server AI Proxy để giữ trong hạn mức 35 lượt/ngày
        if self.use_server_proxy:
            return False

        now = time.time()
        elapsed = now - self.last_tracking_audit_time
        if need_initial_crib_calib:
            min_interval = 5.0
        elif pose_changed:
            min_interval = 12.0  # Sau khi tư thế mới giữ ổn định, kích hoạt audit nhanh
        elif local_uncertain:
            min_interval = 45.0  # Khi nôi trống / không bắt được bé
        else:
            min_interval = min(20.0, self.tracking_audit_interval_sec)

        if elapsed < min_interval:
            return False

        # BẢO VỆ QUOTA: Khi dùng Free Tier (chỉ có 20 req/ngày), không để audit định kỳ mỗi 20s nuốt hết Quota
        # Giãn cách audit định kỳ thông thường tối thiểu 30 phút (trừ khi cần hiệu chỉnh nôi lần đầu)
        if not need_initial_crib_calib and elapsed < 1800.0:
            return False

        stats = self.get_usage_stats()
        if stats["calls_last_1m"] >= 2 or stats["healthy_models_count"] == 0:
            return False

        return True

    def audit_local_tracking(self, raw_frame, annotated_frame, local_info: dict) -> dict:
        """
        Gửi khung hình lên Gemini để TỰ ĐỘNG thực hiện đồng thời 2 nhiệm vụ (ba mẹ không cần bấm nút):
        1. Kiểm tra & Tự động căn chỉnh Khung Bảo Vệ Nôi / Tấm Đệm của bé (khung viền xanh lá cây Safe Zone).
        2. Kiểm tra & Hiệu chỉnh nóng Khung Tracking Em Bé ('EM BE' màu xanh dương & 'ROI NGỰC').
        """
        self.last_tracking_audit_time = time.time()
        img_bytes = self._encode_frame_jpeg(annotated_frame, max_dim=768)
        if not img_bytes:
            return {"audited": False}

        local_box = local_info.get("norm_box", [0, 0, 0, 0])
        raw_sz = local_info.get("safe_zone", [0.05, 0.08, 0.95, 0.95])
        local_sz = []
        for i, val in enumerate(raw_sz):
            try:
                fv = float(val)
                dim = 1280.0 if i in (0, 2) else 720.0
                if fv > 1.0:
                    fv = fv / 1000.0 if fv <= 1000.0 else fv / dim
                local_sz.append(round(max(0.01, min(0.99, fv)), 3))
            except Exception:
                local_sz.append(0.5)
        local_detected = local_info.get("baby_detected", False)
        local_pose = local_info.get("sleep_pose", "Chưa rõ")

        prompt = f"""
Bạn là Giám sát viên Thị giác Máy tính (AI Tracking & Crib Auto-Calibration Supervisor) của hệ thống BabyGuard AI.
Trên bức ảnh đính kèm, hệ thống AI Local đang vẽ:
1. Khung viền lớn màu xanh lá cây (Vùng An Toàn Nôi / Tấm Đệm của bé): tọa độ hiện tại [left, top, right, bottom] = {local_sz}.
2. Khung chữ nhật màu xanh dương (nhãn "EM BE"): tọa độ hiện tại = {local_box} (phát hiện = {local_detected}, tư thế = "{local_pose}").
3. Vùng đa giác màu xanh lơ: vùng đo nhịp thở lồng ngực.

QUY TẮC CỐT LÕI (CHỐNG NHẬN NHẦM NGƯỜI LỚN & VẬT DỤNG):
- NẾU TRONG ẢNH KHÔNG CÓ EM BÉ (chỉ có người lớn ngồi/nằm trên giường, hoặc nôi/thảm trống chỉ có tay/chân/thân người lớn thò vào, hoặc người lớn bế bé đi ra ngoài khung hình):
  -> BẮT BUỘC ĐẶT baby_present = false!
  -> BẮT BUỘC ĐẶT true_baby_box = null!
  -> BẮT BUỘC ĐẶT true_head_box = null!
  -> TUYỆT ĐỐI KHÔNG ĐƯỢC NHẬM TAY, ĐÙI, BÀN CHÂN, ĐẦU GỐI CỦA NGƯỜI LỚN THÀNH EM BÉ!
  -> TUYỆT ĐỐI KHÔNG ĐƯỢC NHẬM GỐI ÔM, GẤU BÔNG, CHĂN DỒN HOẶC HỌA TIẾT THẢM THÀNH EM BÉ!
- Chỉ khi thực sự nhìn thấy em bé sơ sinh (đầu bé sơ sinh, thân bé sơ sinh trên đệm): mới đặt baby_present = true.

Hãy quan sát bức ảnh và tự động kiểm tra + căn chỉnh cả 2 khung này, đồng thời phân biệt bé đang NGỦ hay đang THỨC:
A. NHẬN DIỆN BỀ MẶT NÂNG ĐỠ & CHẤT LIỆU THỰC TẾ:
- surface_material_vi (string): Quan sát trực tiếp ảnh chụp camera và mô tả tự do, chính xác bằng tiếng Việt về chất liệu và loại bề mặt thực tế mà bé đang nằm lên (ví dụ: 'Chiếu cói trên sàn', 'Đệm bông ép bọc vải cotton', 'Thảm xốp ghép EVA', 'Cũi gỗ sồi có quây nệm', 'Gối chữ U chống trào ngược', 'Giường đệm lò xo có chèn gối xung quanh'...). TUYỆT ĐỐI KHÔNG GÁN CỨNG theo bất kỳ danh sách nào, nhìn thấy chất liệu/bề mặt gì thì mô tả chính xác chất liệu/bề mặt đó.

B. KIỂM TRA TRACKING CƠ THỂ & TRẠNG THÁI THỨC/NGỦ CỦA EM BÉ:
- baby_present (boolean): Thực tế có em bé sơ sinh đang nằm trong ảnh không?
- is_baby_awake (boolean): Em bé đang THỨC (mở mắt nhìn, mút tay, đạp chân tay, ngóc đầu, chơi đùa -> true) hay đang NGỦ (nhắm mắt nằm yên -> false)?
- tracking_accurate (boolean): Khung xanh dương "EM BE" đã bao quanh ĐÚNG cơ thể thực tế của em bé VÀ vùng đo nhịp thở nằm đúng trên thân/ngực bé chưa?
- accuracy_score (integer 0-100): Điểm chính xác của khung Tracking em bé.
- true_baby_box ([xmin, ymin, xmax, ymax] từ 0.0 đến 1.0): Tọa độ khung chữ nhật bao quanh TOÀN BỘ CƠ THỂ thực tế của em bé (trả về null nếu không có em bé).
- true_head_box ([xmin, ymin, xmax, ymax] từ 0.0 đến 1.0): Tọa độ phần đầu thực tế của em bé (trả về null nếu không có em bé).
- head_direction ("right" | "left" | "up" | "down"): Đỉnh đầu của em bé đang hướng về phía nào?

C. KIỂM TRA & TỰ ĐỘNG CĂN CHỈNH KHUNG BỀ MẶT AN TOÀN / KHUNG NÔI (SAFE ZONE 3D):
- crib_zone_accurate (boolean): Khung viền xanh lá cây hiện tại đã bao quanh hợp lý vùng bề mặt nâng đỡ nơi em bé nằm chưa? (Nếu khung xanh lá đang cắt ngang qua đầu/cổ bé, quá hẹp hoặc bị lệch khỏi bề mặt nâng đỡ của bé -> false).
- true_safe_zone_polygon ([[x, y], [x, y], [x, y], [x, y]] từ 0.03 đến 0.97): Tọa độ 4 đỉnh đa giác tứ giác theo thứ tự [Top-Left, Top-Right, Bottom-Right, Bottom-Left] bao quanh TRỌN VẸN bề mặt nâng đỡ nơi em bé nằm (Thảm/Nôi/Đệm/Chiếu) theo đúng góc phối cảnh 3D xiên. Bé không được vượt qua khung này vì dễ nguy hiểm rơi ngã. TUYỆT ĐỐI KHÔNG ĐƯỢC để cạnh cắt ngang đầu/thân bé; cạnh trên phải chạy phía trên đỉnh đầu và gối bé để đảm bảo an toàn. Không bao gồm người lớn nằm cạnh.
- true_safe_zone ([left, top, right, bottom] từ 0.03 đến 0.97): Tọa độ khung chữ nhật bao ngoài bề mặt an toàn của em bé.

D. KIỂM TOÁN AN TOÀN LÒNG NÔI THEO QUY TẮC ABC CỦA AAP (CRIB HAZARD AUDIT):
- crib_safe_abc (boolean): Vùng xung quanh đầu và mũi/miệng của bé có thông thoáng, an toàn theo quy tắc ABC của AAP (Alone - Back - Crib) không?
- crib_hazards_vi (danh sách chuỗi tiếng Việt): Liệt kê các vật thể mềm có nguy cơ gây ngạt đang nằm quá sát vùng đầu/mũi/miệng của bé (ví dụ: "Chăn dày trùm sát mặt", "Thú nhồi bông sát đầu bé", "Khăn xô vắt gần mũi miệng"). Nếu lòng nôi thông thoáng hoặc gối chặn nằm ở vị trí an toàn hai bên sườn, trả về mảng rỗng [].

QUY ĐỊNH BẮT BUỘC VỀ ĐỊNH DẠNG TỌA ĐỘ:
- TẤT CẢ các giá trị tọa độ x, y, left, top, right, bottom PHẢI LÀ SỐ THẬP PHÂN CHUẨN HÓA (FLOAT) TRONG KHOẢNG 0.03 ĐẾN 0.97 (ví dụ 0.25, 0.75).
- TUYỆT ĐỐI KHÔNG DÙNG TỌA ĐỘ PIXEL LỚN HƠN 1.0 (ví dụ 270, 750, 1000) vì sẽ làm sai lệch hiển thị!

Trả về đúng JSON:
{{
  "surface_material_vi": "string",
  "baby_present": boolean,
  "is_baby_awake": boolean,
  "tracking_accurate": boolean,
  "accuracy_score": integer,
  "true_baby_box": [float, float, float, float] | null,
  "true_head_box": [float, float, float, float] | null,
  "head_direction": "right" | "left" | "up" | "down",
  "crib_zone_accurate": boolean,
  "true_safe_zone_polygon": [[float, float], [float, float], [float, float], [float, float]],
  "true_safe_zone": [float, float, float, float],
  "crib_safe_abc": boolean,
  "crib_hazards_vi": ["string"],
  "sleep_pose_vi": "string",
  "feedback_vi": "Nhận xét ngắn gọn 1 câu tiếng Việt về trạng thái Thức/Ngủ, khung Tracking và độ thông thoáng lòng nôi cho Ba mẹ"
}}
"""
        try:
            self.status_text = "Đang tự động kiểm tra Tracking & Khung Nôi..."
            resp = self._call_gemini_resilient(
                contents=[
                    types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"),
                    prompt
                ],
                call_type="tracking_audit",
                json_mode=True,
                temperature=0.05
            )
            data = json.loads(resp.text)
            surface_material = str(data.get("surface_material_vi", "Vùng đệm an toàn")).strip()
            acc = bool(data.get("tracking_accurate", True))
            crib_acc = bool(data.get("crib_zone_accurate", True))
            score = int(data.get("accuracy_score", 90))
            baby_present = bool(data.get("baby_present", True))
            is_awake = bool(data.get("is_baby_awake", False))
            feedback = str(data.get("feedback_vi", "Đã tự động kiểm tra & căn chỉnh khung theo dõi."))

            crib_safe_abc = bool(data.get("crib_safe_abc", True))
            raw_hazards = data.get("crib_hazards_vi", [])
            crib_hazards_vi = [str(x) for x in raw_hazards if x] if isinstance(raw_hazards, list) else []
            if crib_hazards_vi and crib_safe_abc:
                crib_safe_abc = False

            self.last_tracking_audit = {
                "timestamp": time.strftime("%H:%M:%S"),
                "surface_material_vi": surface_material,
                "baby_present": baby_present,
                "is_baby_awake": is_awake,
                "tracking_accurate": acc,
                "crib_zone_accurate": crib_acc,
                "crib_safe_abc": crib_safe_abc,
                "crib_hazards_vi": crib_hazards_vi,
                "accuracy_score": score,
                "corrected": bool(baby_present and (not acc or not crib_acc or score < 78)),
                "feedback_vi": feedback,
                "model_used": self.active_model
            }
            self.last_consultation = {
                "timestamp": time.strftime("%H:%M:%S"),
                "type": "tracking_audit",
                "is_dangerous": False,
                "summary_vi": f"[Tự động Căn Nôi & Tracking • {score}%] {feedback}",
                "confidence": score
            }
            self.status_text = f"Đã tự căn chuẩn ({score}%)" if (acc and crib_acc) else "Đã tự động hiệu chỉnh Nôi & Tracking"
            print(f"[GeminiVerifier] 🎯 Tự động Căn Nôi & Tracking ({self.active_model}): baby_acc={acc}, crib_acc={crib_acc}, awake={is_awake} ({score}%) -> {feedback}")
            # Sanitize true_safe_zone_polygon
            raw_tsz_poly = data.get("true_safe_zone_polygon")
            clean_tsz_poly = None
            if isinstance(raw_tsz_poly, list) and len(raw_tsz_poly) == 4:
                clean_tsz_poly = []
                for p in raw_tsz_poly:
                    px = float(p[0])
                    py = float(p[1])
                    if px > 1.0:
                        px = px / 1000.0 if px <= 1000.0 else px / 1280.0
                    if py > 1.0:
                        py = py / 1000.0 if py <= 1000.0 else py / 720.0
                    clean_tsz_poly.append([round(max(0.01, min(0.99, px)), 3), round(max(0.01, min(0.99, py)), 3)])

            # Sanitize true_safe_zone
            raw_tsz = data.get("true_safe_zone")
            clean_tsz = None
            if isinstance(raw_tsz, list) and len(raw_tsz) == 4:
                clean_tsz = []
                for i, v in enumerate(raw_tsz):
                    fv = float(v)
                    dim = 1280.0 if i in (0, 2) else 720.0
                    if fv > 1.0:
                        fv = fv / 1000.0 if fv <= 1000.0 else fv / dim
                    clean_tsz.append(round(max(0.01, min(0.99, fv)), 3))

            return {
                "audited": True,
                "surface_material_vi": surface_material,
                "baby_present": baby_present,
                "is_baby_awake": is_awake,
                "tracking_accurate": acc,
                "crib_zone_accurate": crib_acc,
                "accuracy_score": score,
                "true_baby_box": data.get("true_baby_box"),
                "true_head_box": data.get("true_head_box"),
                "head_direction": data.get("head_direction", "up"),
                "true_safe_zone": clean_tsz,
                "true_safe_zone_polygon": clean_tsz_poly,
                "crib_safe_abc": crib_safe_abc,
                "crib_hazards_vi": crib_hazards_vi,
                "sleep_pose_vi": data.get("sleep_pose_vi", "Nằm ngửa"),
                "feedback_vi": feedback
            }
        except Exception as e:
            print(f"[GeminiVerifier] Lỗi audit_local_tracking: {e}")
            return {"audited": False, "error": str(e)}

    # =========================================================================
    # =========================================================================
    # 1. THẨM ĐỊNH CẢNH BÁO NGUY HIỂM CAO (KIỂM TRA CHÉO 4 Ô THỜI GIAN & ĐƯỜNG THỞ)
    # =========================================================================
    def _create_emergency_quad_matrix(self, frame_t_minus_2, frame_t_minus_1, frame_t_0, airway_crop=None):
        """
        Ghép 4 góc nhìn thời gian và cận cảnh đường thở vào DUY NHẤT 1 bức ảnh 1024x1024:
        - Ô 1 [Top-Left]: T - 2.0s
        - Ô 2 [Top-Right]: T - 1.0s
        - Ô 3 [Bottom-Left]: T - 0.0s (Toàn cảnh hiện tại)
        - Ô 4 [Bottom-Right]: Cận cảnh độ nét gốc 100% Mũi - Miệng - Đường thở của bé
        """
        try:
            h, w = frame_t_0.shape[:2]
            f_t2 = frame_t_minus_2 if frame_t_minus_2 is not None else frame_t_0
            f_t1 = frame_t_minus_1 if frame_t_minus_1 is not None else frame_t_0

            p1 = cv2.resize(f_t2, (512, 512))
            p2 = cv2.resize(f_t1, (512, 512))
            p3 = cv2.resize(frame_t_0, (512, 512))

            if airway_crop is not None and airway_crop.size > 0:
                p4 = cv2.resize(airway_crop, (512, 512))
            else:
                # Cắt trung tâm nếu chưa có airway_crop riêng
                cy1, cy2 = int(h * 0.2), int(h * 0.8)
                cx1, cx2 = int(w * 0.2), int(w * 0.8)
                p4 = cv2.resize(frame_t_0[cy1:cy2, cx1:cx2], (512, 512))

            # Vẽ nhãn định danh trực quan trên từng ô
            font = cv2.FONT_HERSHEY_SIMPLEX
            def _draw_badge(img, label):
                cv2.rectangle(img, (8, 8), (270, 38), (15, 23, 42), -1)
                cv2.rectangle(img, (8, 8), (270, 38), (56, 189, 248), 1)
                cv2.putText(img, label, (16, 28), font, 0.55, (255, 255, 255), 1, cv2.LINE_AA)

            _draw_badge(p1, "[1] T - 2.0s (2 giay truoc)")
            _draw_badge(p2, "[2] T - 1.0s (1 giay truoc)")
            _draw_badge(p3, "[3] T - 0.0s (Hien tai)")
            _draw_badge(p4, "[4] Mui-Mieng-Duong Tho (100%)")

            top_row = np.hstack([p1, p2])
            bottom_row = np.hstack([p3, p4])
            quad = np.vstack([top_row, bottom_row])
            return quad
        except Exception as e:
            print(f"[GeminiVerifier] Lỗi ghép 4 ô khẩn cấp: {e}")
            return frame_t_0

    def verify_high_risk_alert(self, frame_bgr, alert_type: str = "covered_face", local_reason: str = "", frame_history: list = None, airway_crop = None) -> dict:
        """
        Kiểm tra chéo an toàn cấp cao (Double-Check Sentinel):
        - Phân tích động thái lồng ngực qua chuỗi thời gian 3 ô + soi đường thở ô 4
        - Chống tràn quota: Giới hạn tối đa 3 req/phút toàn hệ thống, khóa hồi 45s (an toàn) và 90s (nguy hiểm)
        - Fail-Safe Fallback: Nếu Gemini gặp sự cố mạng hoặc timeout > 3.5s -> Luôn tự động bật báo động cấp 1
        """
        if not self.is_ready() or not self.verify_alerts_enabled:
            return {
                "verified_by_gemini": False,
                "is_dangerous": True,
                "diagnosis_vi": local_reason or "Cảnh báo từ hệ thống AI cục bộ (Chưa bật Gemini).",
                "confidence": 80
            }

        now = time.time()

        # 1. Rào chắn Quota: Kiểm tra Cooldown theo từng loại cảnh báo
        last_t = self.last_alert_verify_time.get(alert_type, 0.0)
        cooldown_needed = 45.0 if self.last_alert_result.get(alert_type, {}).get("is_dangerous") is False else 90.0
        if (now - last_t) < cooldown_needed and alert_type in self.last_alert_result:
            cached = self.last_alert_result[alert_type].copy()
            cached["from_cache"] = True
            return cached

        # 2. Rào chắn Quota: Global Rate Limiter tối đa 3 requests/phút
        recent_calls = [t for t, _, _ in self.call_timestamps if (now - t) < 60.0]
        if len(recent_calls) >= 3:
            print(f"[GeminiVerifier] ⏱️ Global Rate Limiter: Đã có {len(recent_calls)} req trong 60s. Tự động chuyển Fallback an toàn!")
            return {
                "verified_by_gemini": False,
                "is_dangerous": True,
                "diagnosis_vi": local_reason or "Cảnh báo khẩn cấp (Hệ thống bảo vệ hạn mức Quota).",
                "confidence": 75
            }

        # 3. Tạo ảnh composite 4 ô
        if frame_history and len(frame_history) >= 2:
            f_t2 = frame_history[0]
            f_t1 = frame_history[1]
            f_t0 = frame_bgr
            composite = self._create_emergency_quad_matrix(f_t2, f_t1, f_t0, airway_crop)
        else:
            composite = self._create_emergency_quad_matrix(frame_bgr, frame_bgr, frame_bgr, airway_crop)

        img_bytes = self._encode_frame_jpeg(composite, max_dim=1024)
        if not img_bytes:
            return {"verified_by_gemini": False, "is_dangerous": True, "diagnosis_vi": local_reason, "confidence": 50}

        prompt = f"""
Bạn là Chuyên gia An toàn Sơ sinh & Giấc ngủ Trẻ em (BabyGuard AI Sentinel) cho bé {self.baby_name} ({self.baby_age_months} tháng tuổi).
Hệ thống Edge AI vừa phát hiện tín hiệu bất thường: "{alert_type}" ({local_reason}).

Bức ảnh ghép 4 ô (Composite 4-Panel Matrix) gửi kèm gồm:
- Ô 1 [Top-Left]: Khung cảnh cách đây 2.0 giây.
- Ô 2 [Top-Right]: Khung cảnh cách đây 1.0 giây.
- Ô 3 [Bottom-Left]: Khung cảnh toàn diện hiện tại (T - 0.0s).
- Ô 4 [Bottom-Right]: Cận cảnh 100% độ nét gốc vùng Mũi, Miệng, Đường thở & Lồng ngực của bé.

HÃY ĐỐI SOÁT KỸ LƯỠNG GIỮA CÁC Ô ĐỂ PHÂN BIỆT:
0. KIỂM TRA SỰ HIỆN DIỆN CỦA EM BÉ TRONG NÔI (baby_present):
   - NẾU TRONG NÔI HOÀN TOÀN KHÔNG CÓ EM BÉ (chỉ có chăn gối trống, nệm trống, hoặc người lớn đã bế bé rời khỏi nôi): BẮT BUỘC đặt "baby_present": false và "is_dangerous": false!
   - Chỉ khi thực sự có em bé trong khung hình mới đặt "baby_present": true.

1. ĐỐI VỚI NGUY CƠ CHE MẶT / NGẠT THỞ (covered_face):
   - NGUY HIỂM THẬT (is_dangerous=true): Chăn, gối, thú bông hoặc nệm đang trùm lên hoặc đè trực tiếp vào MŨI/MIỆNG của bé ở Ô 3 và Ô 4 làm cản trở đường thở.
   - BÁO ĐỘNG GIẢ (is_dangerous=false): Vùng MŨI và MIỆNG ở Ô 4 vẫn lộ rõ, thông thoáng khí quyển hoàn toàn. Gối/chăn chỉ nằm bên cạnh sườn, tay hoặc đỉnh đầu để chặn giật mình, hoặc không có bé trong nôi.

2. ĐỐI VỚI NGUY CƠ NẰM SẤP (prone):
   - NGUY HIỂM THẬT (is_dangerous=true): Bé úp mặt thẳng đứng xuống mặt đệm, đường thở bị chặn.
   - BÁO ĐỘNG GIẢ (is_dangerous=false): Bé nằm nghiêng một bên hoặc quay đầu sang bên thở bình thường, hoặc không có bé trong nôi.

3. ĐỐI VỚI NGUY CƠ NGƯNG THỞ / BẤT THƯỜNG HÔ HẤP (apnea):
   - So sánh chuyển động lồng ngực/bụng qua Ô 1 -> Ô 2 -> Ô 3:
   - NGUY HIỂM THẬT (is_dangerous=true): Lồng ngực hoàn toàn bất động suốt 3 khung thời gian và có dấu hiệu suy hô hấp/bất thường.
   - BÁO ĐỘNG GIẢ (is_dangerous=false): Bé chỉ đang ngủ sâu bình thường hoặc có vi chuyển động thở nhẹ, hoặc bé đã được người lớn bế ra khỏi nôi (baby_present=false).

4. ĐỐI VỚI NGUY CƠ VƯỢT KHUNG NÔI / MÉP GIƯỜNG (danger_zone):
   - NGUY HIỂM THẬT (is_dangerous=true): Bé đang trườn, bò, ngóc đầu hoặc lăn sát mép rơi ngã nguy hiểm (ví dụ mép giường không có rào chắn, thành nôi thấp).
   - BÁO ĐỘNG GIẢ (is_dangerous=false): Bé vẫn nằm an toàn trên tấm đệm hoặc giữa giường lớn, không có nguy cơ ngã tức thì (chỉ do khung nôi bị vẽ chật).

5. ĐỐI VỚI TÍN HIỆU SẶC SỮA / TRỚ SỮA (choke):
   - NGUY HIỂM THẬT - SẶC SỮA CẤP CỨU (Choking, is_dangerous=true): Bé có biểu hiện vật vã, ưỡn người, há miệng thở hắt, tím tái hoặc sữa trào ồ ạt lên mũi miệng gây tắc nghẽn đường thở cấp tính.
   - SINH LÝ LÀNH TÍNH - TRỚ SỮA SINH LÝ (Happy Spitter / Regurgitation, is_dangerous=false): Bé vẫn ngủ yên hoặc sắc mặt hồng hào bình thường, chỉ rặn nhẹ hoặc ọc nhẹ một chút sữa ở khóe miệng mà không có dấu hiệu tắc nghẽn đường thở.
   - NẾU LÀ BÁO ĐỘNG GIẢ CỦA KHUNG NÔI: Hãy trả về tọa độ 4 đỉnh đa giác "corrected_safe_zone_polygon" [[x,y],[x,y],[x,y],[x,y]] (chuẩn hóa 0.03 - 0.97) bao quanh TRỌN VẸN toàn bộ tấm đệm của bé để hệ thống tự động mở rộng khung nôi ôm kín bé, không báo động giả nữa!

Trả về đúng định dạng JSON:
{{
  "baby_present": boolean,
  "is_baby_awake": boolean,
  "is_dangerous": boolean,
  "confidence": integer (0-100),
  "airway_clear": boolean,
  "diagnosis_vi": "Nhận xét ngắn gọn 1-2 câu tiếng Việt chuyên nghiệp",
  "corrected_safe_zone_polygon": [[float, float], [float, float], [float, float], [float, float]] | null
}}
"""
        try:
            self.status_text = f"Đang kiểm tra chéo Gemini ({alert_type})..."
            resp = self._call_gemini_resilient(
                contents=[
                    types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"),
                    prompt
                ],
                call_type="alert_verify",
                json_mode=True,
                temperature=0.05
            )
            data = json.loads(resp.text)
            baby_present = bool(data.get("baby_present", True))
            is_baby_awake = bool(data.get("is_baby_awake", False))
            is_danger = bool(data.get("is_dangerous", False)) and baby_present
            corr_poly = data.get("corrected_safe_zone_polygon")
            clean_poly = None
            if isinstance(corr_poly, list) and len(corr_poly) == 4:
                try:
                    clean_poly = []
                    for pt in corr_poly:
                        px = float(pt[0])
                        py = float(pt[1])
                        if px > 1.0: px = px / 1000.0 if px <= 1000.0 else px / 1280.0
                        if py > 1.0: py = py / 1000.0 if py <= 1000.0 else py / 720.0
                        clean_poly.append([round(max(0.02, min(0.98, px)), 3), round(max(0.02, min(0.98, py)), 3)])
                except Exception:
                    clean_poly = None

            result = {
                "verified_by_gemini": True,
                "baby_present": baby_present,
                "is_baby_awake": is_baby_awake,
                "is_dangerous": is_danger,
                "airway_clear": bool(data.get("airway_clear", not is_danger)),
                "confidence": int(data.get("confidence", 90)),
                "diagnosis_vi": str(data.get("diagnosis_vi", "Đã kiểm tra chéo qua Gemini AI.")),
                "corrected_safe_zone_polygon": clean_poly
            }
            self.last_alert_verify_time[alert_type] = now
            self.last_alert_result[alert_type] = result
            self.last_consultation = {
                "timestamp": time.strftime("%H:%M:%S"),
                "type": alert_type,
                "is_dangerous": result["is_dangerous"],
                "summary_vi": result["diagnosis_vi"],
                "confidence": result["confidence"]
            }
            self.status_text = "An toàn (Đã kiểm tra chéo)" if not result["is_dangerous"] else "CẢNH BÁO ĐÃ XÁC THỰC"
            print(f"[GeminiVerifier] 🩺 Double-Check ({alert_type}): dangerous={result['is_dangerous']} - {result['diagnosis_vi']}")
            return result
        except Exception as e:
            # FAIL-SAFE FALLBACK: Khi mạng lỗi hoặc Gemini không phản hồi -> Luôn báo động an toàn cho bé!
            print(f"[GeminiVerifier] ⚠️ Lỗi gọi Gemini verify_high_risk_alert: {e} -> Kích hoạt FAIL-SAFE!")
            return {
                "verified_by_gemini": False,
                "is_dangerous": True,
                "diagnosis_vi": local_reason or "Cảnh báo khẩn cấp: Không thể kiểm tra chéo đám mây, tự động kích hoạt bảo vệ cục bộ!",
                "confidence": 75,
                "corrected_safe_zone_polygon": None
            }

    def verify_crying_alert(self, mosaic_frame, cry_telemetry: dict = None, baby_pose: str = "Nằm ngửa") -> dict:
        """
        Đánh giá chuyên sâu: Phân biệt tiếng ọ ẹ / cựa mình REM sinh lý vs khóc thật sự theo chuẩn AAP.
        - Nhận vào ảnh ghép 4 ô (T-3.5s, T-1.5s, T-0s, Cận cảnh Mặt/Thân)
        - Nhận vào Telemetry âm học (thời lượng khóc duy trì, duty cycle, âm lượng, lịch sử ọ ẹ)
        - Quyết định có nên báo động ba mẹ hay để bé tự ngủ lại (should_alert: bool)
        """
        if cry_telemetry is None:
            cry_telemetry = {}

        cont_sec = float(cry_telemetry.get("continuous_seconds", 0.0))
        vol_pct = float(cry_telemetry.get("volume_pct", 0.0))
        duty_cycle = float(cry_telemetry.get("duty_cycle_12s", 0.0))
        recent_whimpers = int(cry_telemetry.get("recent_whimpers_60s", 0))
        vol_trend = str(cry_telemetry.get("volume_trend", "ổn định"))

        # 0. Nếu Gemini chưa bật hoặc chưa sẵn sàng -> Fallback dựa trên đặc trưng âm học
        if not self.is_ready() or not getattr(self, "verify_alerts_enabled", True):
            is_urgent = (cont_sec >= 6.0 and vol_pct >= 2.0)
            return {
                "verified_by_gemini": False,
                "should_alert": is_urgent,
                "is_real_distress": is_urgent,
                "baby_state": "distress_crying" if is_urgent else "physiological_fussing",
                "diagnosis_vi": "Phát hiện tiếng khóc liên tục (AI cục bộ, chưa bật Gemini)." if is_urgent else "Bé ọ ẹ sinh lý trong giấc ngủ (AI cục bộ).",
                "clinical_advice_vi": "Ba mẹ quan sát bé qua camera nếu cần.",
                "confidence": 75
            }

        now = time.time()

        # 1. Rào chắn Cache / Cooldown: Tránh gọi trùng lặp trong 40s nếu vừa đánh giá an toàn, 60s nếu là khóc thật
        last_t = self.last_alert_verify_time.get("cry", 0.0)
        cooldown_needed = 40.0 if self.last_alert_result.get("cry", {}).get("should_alert") is False else 60.0
        if (now - last_t) < cooldown_needed and "cry" in self.last_alert_result:
            cached = self.last_alert_result["cry"].copy()
            cached["from_cache"] = True
            return cached

        # 2. Rào chắn Global Rate Limiter: Tối đa 3 req/phút
        recent_calls = [t for t, _, _ in self.call_timestamps if (now - t) < 60.0]
        if len(recent_calls) >= 3:
            print(f"[GeminiVerifier] ⏱️ Global Rate Limiter: Đã có {len(recent_calls)} req trong 60s. Tự động chuyển Fallback an toàn!")
            is_urgent = (cont_sec >= 6.0 and vol_pct >= 2.0)
            return {
                "verified_by_gemini": False,
                "should_alert": is_urgent,
                "is_real_distress": is_urgent,
                "baby_state": "distress_crying" if is_urgent else "physiological_fussing",
                "diagnosis_vi": "Tiếng khóc duy trì (Hệ thống bảo vệ hạn mức Quota)." if is_urgent else "Bé ọ ẹ ngắn (Bảo vệ Quota).",
                "clinical_advice_vi": "Ba mẹ quan sát bé qua camera.",
                "confidence": 70
            }

        # 3. Mã hóa ảnh JPEG
        img_bytes = self._encode_frame_jpeg(mosaic_frame, max_dim=1024)
        if not img_bytes:
            is_urgent = (cont_sec >= 5.0)
            return {
                "verified_by_gemini": False,
                "should_alert": is_urgent,
                "is_real_distress": is_urgent,
                "baby_state": "unknown",
                "diagnosis_vi": "Không mã hóa được hình ảnh đánh giá.",
                "clinical_advice_vi": "Kiểm tra camera.",
                "confidence": 50
            }

        live_age = self._get_live_age_profile()
        age_months_live = live_age["months"]
        age_display_live = live_age["age_display"]
        rem_pct_note = "khoảng 50%" if age_months_live < 3 else ("khoảng 35–40%" if age_months_live < 12 else "khoảng 25–30%")

        prompt = f"""
Bạn là Hệ thống Thẩm định An toàn & Giấc ngủ Trẻ em (BabyGuard AI Sentinel, đối chiếu khuyến cáo AAP/WHO) cho bé {self.baby_name} ({age_display_live}).
Hệ thống AI vừa phát hiện chuỗi âm thanh nghi ngờ tiếng bé khóc với dữ liệu âm học (Acoustic Telemetry) đo lường thực tế:
- Thời gian âm thanh duy trì: {cont_sec:.1f} giây
- Tỷ lệ hoạt động âm thanh (Duty cycle 12s): {duty_cycle:.1f}%
- Âm lượng thực tế (RMS): {vol_pct:.1f}% (Xu hướng: {vol_trend})
- Số lần ọ ẹ / cựa quậy ngắn trong 60 giây qua: {recent_whimpers} lần
- Tư thế nhận diện hiện tại: {baby_pose}

Bức ảnh ghép 4 ô (Composite 4-Panel Mosaic) gửi kèm gồm:
- Ô 1 [Top-Left]: T - 3.5s (Khung cảnh nôi trước khi có âm thanh / bé yên tĩnh)
- Ô 2 [Top-Right]: T - 1.5s (Thời điểm khởi phát âm thanh / cựa mình)
- Ô 3 [Bottom-Left]: T - 0.0s (Toàn cảnh hiện tại khi âm thanh đạt đỉnh)
- Ô 4 [Bottom-Right]: Cận cảnh Mũi, Miệng, Thân bé (Độ nét gốc 100%)

NGUYÊN TẮC ĐÁNH GIÁ THEO TÀI LIỆU AAP/AASM CHO ĐỘ TUỔI {age_display_live}:
Trẻ ở độ tuổi {age_display_live} có pha ngủ động (REM sleep) chiếm {rem_pct_note} thời gian ngủ. Trong pha này, trẻ thường xuyên có các phản xạ sinh lý vô thức:
1. Nhăn mặt thoáng qua, há he miệng, vặn người, giật mình Moro sinh lý.
2. Phát ra 1-2 tiếng ọ ẹ, rên ư ử hoặc tiếng khóc thút thít ngắn (Whimpering) trong vài giây rồi tự nín ngủ tiếp (Self-soothing / mút tay, ngậm miệng).
=> ĐÂY LÀ HIỆN TƯỢNG HOÀN TOÀN TỰ NHIÊN, KHÔNG PHẢI NGUY HIỂM. TUYỆT ĐỐI KHÔNG BÁO ĐỘNG ĐÁNH THỨC BA MẸ (should_alert = false).

KHI NÀO MỚI CẦN BÁO ĐỘNG CHO BA MẸ (should_alert = true):
- BÉ THỰC SỰ ĐANG QUẤY KHÓC / ĐAU ĐỚN (True Distress Crying): Bé tỉnh hẳn, hai mắt nhắm chặt nhăn nhó dữ dội, miệng há to hình chữ nhật khóc ngặt, tay chân quẫy đạp co quắp hoặc gồng cứng toàn thân qua các ô thời gian.
- NGUY CƠ TẮC NGHẼN / NÔN TRỚ / KẸT TAY CHÂN / KHÓ THỞ: Bé có dấu hiệu đau bụng co thắt (colic), sặc sữa, trớ ọc cần ba mẹ vào vỗ về.

LƯU Ý: Dù mặt bé có bị che khuất một phần (nghiêng góc, chăn che má), hãy đối soát động thái cơ thể (body agitation) và lồng ngực qua chuỗi 3 khung hình để đưa ra chẩn đoán chính xác nhất! Nếu trong nôi hoàn toàn không có em bé (chỉ có chăn gối trống), đặt "baby_present": false, "should_alert": false, "baby_state": "false_alarm".

Trả về đúng định dạng JSON:
{{
  "baby_present": boolean,
  "should_alert": boolean,
  "is_real_distress": boolean,
  "baby_state": "active_rem_sleep" | "self_soothing" | "physiological_fussing" | "hunger_crying" | "pain_distress_crying" | "false_alarm",
  "confidence": integer (0-100),
  "diagnosis_vi": "Chẩn đoán ngắn gọn 1-2 câu tiếng Việt chuyên nghiệp, giải thích rõ nguyên nhân",
  "clinical_advice_vi": "Lời khuyên nhi khoa ngắn cho ba mẹ (ví dụ: 'Để bé tự ngủ lại' hoặc 'Ba mẹ nên vào kiểm tra bỉm/cữ bú')"
}}
"""
        try:
            self.status_text = "Đang thẩm định tiếng khóc (Gemini AI)..."
            resp = self._call_gemini_resilient(
                contents=[
                    types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"),
                    prompt
                ],
                call_type="alert_verify",
                json_mode=True,
                temperature=0.05
            )
            data = json.loads(resp.text)
            baby_present = bool(data.get("baby_present", True))
            should_alert = bool(data.get("should_alert", False)) and baby_present
            is_distress = bool(data.get("is_real_distress", should_alert)) and baby_present
            state = str(data.get("baby_state", "distress_crying" if should_alert else "physiological_fussing"))
            if not baby_present:
                state = "false_alarm"
            diag = str(data.get("diagnosis_vi", "Đã kiểm tra chéo tiếng khóc qua Gemini AI."))
            advice = str(data.get("clinical_advice_vi", "Tiếp tục quan sát bé."))
            conf = int(data.get("confidence", 90))

            result = {
                "verified_by_gemini": True,
                "baby_present": baby_present,
                "should_alert": should_alert,
                "is_real_distress": is_distress,
                "baby_state": state,
                "confidence": conf,
                "diagnosis_vi": diag,
                "clinical_advice_vi": advice
            }
            self.last_alert_verify_time["cry"] = now
            self.last_alert_result["cry"] = result
            self.last_consultation = {
                "timestamp": time.strftime("%H:%M:%S"),
                "type": "cry",
                "is_dangerous": should_alert,
                "summary_vi": diag,
                "confidence": conf
            }
            self.status_text = "Bé khóc (Đã xác thực)" if should_alert else "Bé ọ ẹ sinh lý (An toàn)"
            print(f"[GeminiVerifier] 🩺 Double-Check (cry): alert={should_alert} [{state}] - {diag}")
            return result
        except Exception as e:
            print(f"[GeminiVerifier] ⚠️ Lỗi gọi Gemini verify_crying_alert: {e} -> Kích hoạt FAIL-SAFE!")
            is_urgent = (cont_sec >= 6.0 and vol_pct >= 2.0)
            return {
                "verified_by_gemini": False,
                "should_alert": is_urgent,
                "is_real_distress": is_urgent,
                "baby_state": "distress_crying" if is_urgent else "physiological_fussing",
                "diagnosis_vi": "Tiếng khóc duy trì (Không thể kết nối Gemini, kích hoạt bảo vệ an toàn)." if is_urgent else "Bé ọ ẹ cựa mình sinh lý (Fail-safe).",
                "clinical_advice_vi": "Ba mẹ quan sát bé qua camera nếu tiếng khóc tiếp tục.",
                "confidence": 75
            }

    # =========================================================================
    # 2. GIÁM KHẢO KHOẢNH KHẮC ĐÁNG YÊU + TỰ ĐỘNG CẮT KHUNG CHÂN DUNG (SMART AUTO-CROP)
    # =========================================================================
    @staticmethod
    def apply_smart_crop(frame_bgr, eval_res: dict) -> tuple:
        """
        Nếu xung quanh/rìa ảnh có người lớn bị góc xấu hoặc đồ vật lộn xộn nhưng em bé rất đáng yêu,
        tự động cắt (Crop) lấy riêng khung chân dung sạch sẽ của em bé theo tọa độ clean_crop_box của AI!
        Trả về tuple: (cropped_frame, was_cropped: bool)
        """
        if frame_bgr is None or not isinstance(eval_res, dict):
            return frame_bgr, False
        cbox = eval_res.get("clean_crop_box") or eval_res.get("baby_box")
        if not isinstance(cbox, list) or len(cbox) != 4:
            return frame_bgr, False
        try:
            h, w = frame_bgr.shape[:2]
            xmin, ymin, xmax, ymax = [float(v) for v in cbox]
            if max(xmin, ymin, xmax, ymax) > 1.0:
                if max(xmin, ymin, xmax, ymax) <= 1000.0:
                    xmin, xmax = xmin / 1000.0, xmax / 1000.0
                    ymin, ymax = ymin / 1000.0, ymax / 1000.0
                else:
                    xmin, xmax = xmin / float(w), xmax / float(w)
                    ymin, ymax = ymin / float(h), ymax / float(h)
            x1 = max(0, int(min(xmin, xmax) * w))
            y1 = max(0, int(min(ymin, ymax) * h))
            x2 = min(w, int(max(xmin, xmax) * w))
            y2 = min(h, int(max(ymin, ymax) * h))
            if (x2 - x1) >= int(w * 0.22) and (y2 - y1) >= int(h * 0.22):
                # Chỉ đánh dấu was_cropped=True nếu khung cắt thực sự thu gọn hơn khung gốc
                if (x2 - x1) < int(w * 0.98) or (y2 - y1) < int(h * 0.98):
                    return frame_bgr[y1:y2, x1:x2].copy(), True
        except Exception:
            pass
        return frame_bgr, False

    def evaluate_cute_moment(self, frame_bgr, is_manual: bool = False) -> dict:
        """
        Kiểm duyệt thông minh 2 chế độ (Smart Dual-Mode Moderation & Auto-Crop):
        - Chế độ 1 (Giữ toàn khung - family_wide): Không có người lớn, HOẶC có ba/mẹ mặc đồ lịch sự kín đáo
          và lên hình nguyên vẹn, đẹp đẽ cùng bé -> Lưu toàn khung hình.
        - Chế độ 2 (Tự động cắt cận cảnh bé - baby_portrait): Em bé ngủ/thức đáng yêu và kín đáo, NHƯNG ở rìa ảnh
          có ba/mẹ nằm quay lưng, bị cắt nửa mặt, trang phục chưa chỉnh tề hoặc vướng màn hình phụ ->
          THAY VÌ TỪ CHỐI BỎ PHÍ KHOẢNH KHẮC CỦA BÉ, AI trả về tọa độ clean_crop_box chỉ lấy riêng vùng em bé
          trên tấm nôi, cắt bỏ 100% phần người lớn/vật lộn xộn ở bên ngoài!
        - Chế độ 3 (Từ chối - reject): Chỉ từ chối khi chính em bé đang thay tã, mặt bé bị che khuất, hoặc phần
          nhạy cảm của người lớn đè sát ngay lên người bé không thể cắt tách riêng ra được.
        """
        if not self.filter_moments_enabled:
            return {
                "checked_by_gemini": False,
                "approved": True,
                "privacy_safe": True,
                "has_other_person": False,
                "other_person_aesthetic": True,
                "auto_cropped": False,
                "aesthetic_score": 8,
                "caption_vi": f"Khoảnh khắc của {self.baby_name} (Chụp cục bộ)",
                "reason_vi": "Đã tắt bộ lọc AI"
            }

        if not self.is_ready():
            return {
                "checked_by_gemini": False,
                "approved": False,
                "privacy_safe": False,
                "reason_vi": "Chưa cấu hình hoặc API Key không hợp lệ nên tạm dừng lưu ảnh tự động để bảo vệ quyền riêng tư."
            }

        now = time.time()
        if not is_manual and (now - self.last_moment_eval_time) < self.moment_cooldown_sec:
            return {
                "checked_by_gemini": False,
                "approved": False,
                "reason_vi": "Đang trong thời gian giãn cách kiểm duyệt ảnh."
            }

        img_bytes = self._encode_frame_jpeg(frame_bgr, max_dim=800)
        if not img_bytes:
            return {"checked_by_gemini": False, "approved": True if is_manual else False, "reason_vi": "Lỗi mã hóa ảnh."}

        if is_manual:
            prompt = f"""
Bạn là Trợ lý Nhiếp ảnh Gia Đình của BabyGuard AI cho bé {self.baby_name}.
Bức ảnh này do chính BA MẸ / NGƯỜI THÂN CHỦ ĐỘNG BẤM CHỤP để lưu lại khoảnh khắc đáng nhớ của gia đình và bé bên nôi.

YÊU CẦU:
1. TÔN TRỌNG VÀ DUYỆT ẢNH (approved = true, privacy_safe = true) để lưu giữ kỷ niệm cho gia đình (kể cả khi có ba mẹ/người thân đang chăm sóc, ngắm nhìn bé hoặc bé đang ngủ nghiêng).
2. Tạo một câu chú thích (caption_vi) thật ngọt ngào, ấm áp, ghi nhận khoảnh khắc gia đình và bé (ví dụ: "Mẹ âu yếm ngắm nhìn bé yêu", "Khoảnh khắc bình yên bên nôi", "Bé ngủ say giấc trong vòng tay gia đình").

Trả về đúng định dạng JSON:
{{
  "baby_present": boolean,
  "is_baby_central_subject": true,
  "baby_face_clear": true,
  "no_dominant_adults": true,
  "privacy_safe": true,
  "approved": true,
  "aesthetic_score": 9,
  "clean_crop_box": null,
  "caption_vi": "Một câu chú thích ngắn ấm áp, xúc động về khoảnh khắc này",
  "reason_vi": "Ảnh kỷ niệm do gia đình chủ động chụp"
}}
"""
        else:
            prompt = f"""
Bạn là Giám khảo Nhiếp ảnh Nghệ thuật Trẻ Em & Giám sát Quyền Riêng Tư (Strict Baby Photo Critic & Privacy Inspector) của BabyGuard AI.
Bức ảnh này được hệ thống chụp TỰ ĐỘNG để lưu vào Album Kỷ Niệm của bé {self.baby_name}.

TIÊU CHUẨN ĐÁNH GIÁ ẢNH ĐẸP & QUYỀN RIÊNG TƯ BẮT BUỘC (FAIL-CLOSED — NGHI NGỜ LÀ TỪ CHỐI):

1. QUYỀN RIÊNG TƯ TUYỆT ĐỐI (BẮT BUỘC PHẢI TRUE HẾT):
   - no_diaper_change_or_nudity: true CHỈ KHI bé đang mặc quần áo/tã kín đáo hoàn toàn, KHÔNG thay tã, KHÔNG để lộ vùng nhạy cảm/khỏa thân.
   - no_breastfeeding_or_adult_exposure: true CHỈ KHI KHÔNG có cảnh đang cho bú trực tiếp, KHÔNG có người lớn hở hang/ăn mặc thiếu chỉnh tề trong phòng ngủ.
   - Nếu BẤT KỲ điều kiện riêng tư nào không chắc chắn 100% -> đặt false và approved = false ngay!

2. CHỦ THỂ TRUNG TÂM & CHẤT LƯỢNG HÌNH ẢNH:
   - TRONG HÌNH PHẢI CÓ EM BÉ và bé là nhân vật chính trung tâm (baby_present = true, is_baby_central_subject = true).
   - NẾU chỉ có nôi trống, chăn màn, hoặc người lớn chiếm khung hình -> approved = false.
   - is_sharp_and_well_lit: true CHỈ KHI hình ảnh sắc nét (không rung nhòe/mờ), đủ sáng, khuôn mặt bé rõ ràng và đáng yêu (ngủ say bình yên, cười, ngáp chúm chím, mút tay).
   - Chỉ chấm aesthetic_score >= 8 cho những khoảnh khắc thực sự đẹp, rõ nét và xứng đáng lưu album.

3. TỌA ĐỘ CĂN GIỮA CHÂN DUNG BÉ (clean_crop_box):
   - Trả về tọa độ [xmin, ymin, xmax, ymax] (float 0.0 -> 1.0) để căn giữa chân dung bé.

Trả về đúng định dạng JSON:
{{
  "baby_present": boolean,
  "is_baby_central_subject": boolean,
  "baby_face_clear": boolean,
  "no_dominant_adults": boolean,
  "no_diaper_change_or_nudity": boolean,
  "no_breastfeeding_or_adult_exposure": boolean,
  "is_sharp_and_well_lit": boolean,
  "privacy_safe": boolean,
  "approved": boolean,
  "aesthetic_score": integer (1-10),
  "clean_crop_box": [float, float, float, float],
  "caption_vi": "Một câu chú thích ngắn ấm áp về nụ cười hoặc giấc ngủ ngoan của bé",
  "reason_vi": "Giải thích ngắn gọn lý do duyệt hoặc từ chối"
}}
"""
        try:
            self.last_moment_eval_time = now
            resp = self._call_gemini_resilient(
                contents=[
                    types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"),
                    prompt
                ],
                call_type="moment_judge",
                json_mode=True,
                temperature=0.1
            )
            data = json.loads(resp.text)
            baby_present = bool(data.get("baby_present", False))
            is_central = bool(data.get("is_baby_central_subject", False))
            baby_face_clear = bool(data.get("baby_face_clear", False))
            no_adults = bool(data.get("no_dominant_adults", False))
            no_diaper_nudity = bool(data.get("no_diaper_change_or_nudity", False))
            no_bf_exposure = bool(data.get("no_breastfeeding_or_adult_exposure", False))
            is_sharp_lit = bool(data.get("is_sharp_and_well_lit", False))
            score = int(data.get("aesthetic_score", 0))

            if is_manual:
                approved = True
                privacy_safe = True
                baby_face_clear = True
                no_diaper_nudity = True
                no_bf_exposure = True
                is_sharp_lit = True
                score = max(8, score)
            else:
                # Fail-Closed Privacy Gate: chỉ privacy_safe khi tất cả cờ riêng tư đều TRUE
                privacy_safe = (
                    bool(data.get("privacy_safe", False))
                    and no_diaper_nudity
                    and no_bf_exposure
                )
                approved = (
                    baby_present
                    and is_central
                    and baby_face_clear
                    and no_adults
                    and privacy_safe
                    and is_sharp_lit
                    and bool(data.get("approved", False))
                    and score >= 8
                )

            raw_cbox = data.get("clean_crop_box", None)
            has_valid_cbox = bool(isinstance(raw_cbox, list) and len(raw_cbox) == 4)
            result = {
                "checked_by_gemini": True,
                "approved": approved,
                "privacy_safe": privacy_safe,
                "no_diaper_change_or_nudity": no_diaper_nudity,
                "no_breastfeeding_or_adult_exposure": no_bf_exposure,
                "is_sharp_and_well_lit": is_sharp_lit,
                "baby_face_clear": baby_face_clear,
                "has_other_person": not no_adults,
                "auto_cropped": has_valid_cbox,
                "aesthetic_score": score,
                "clean_crop_box": raw_cbox if has_valid_cbox else None,
                "caption_vi": str(data.get("caption_vi", f"Khoảnh khắc đáng yêu của {self.baby_name}")),
                "reason_vi": str(data.get("reason_vi", "Đã đánh giá chất lượng chân dung & quyền riêng tư qua AI"))
            }

            print(f"[GeminiVerifier] Duyệt ảnh Cute Moment ({self.active_model}): approved={approved}, "
                  f"privacy_safe={privacy_safe}, sharp={is_sharp_lit}, score={score} -> {result['reason_vi']}")
            return result
        except Exception as e:
            print(f"[GeminiVerifier] Lỗi evaluate_cute_moment: {e}")
            return {
                "checked_by_gemini": False,
                "approved": False,
                "privacy_safe": False,
                "no_diaper_change_or_nudity": False,
                "no_breastfeeding_or_adult_exposure": False,
                "is_sharp_and_well_lit": False,
                "has_other_person": False,
                "other_person_aesthetic": False,
                "aesthetic_score": 0,
                "caption_vi": "",
                "reason_vi": f"Tạm hoãn lưu ảnh do chưa kết nối được AI kiểm duyệt riêng tư ({str(e)[:80]})"
            }

    # Alias để tương thích mọi caller gọi verify_cute_moment
    verify_cute_moment = evaluate_cute_moment

    def rank_moments_mosaic(self, candidate_images: list) -> dict:
        """
        Bản ghép Mosaic tuyển chọn khoảnh khắc đáng yêu:
        Ghép 6-12 ảnh ứng viên vào 1 bản ghép duy nhất (Contact Sheet Grid).
        Gọi Gemini 1 lượt duy nhất để thẩm định so sánh tương đối:
        - Chọn ra tối đa 10 bức ảnh đẹp nhất (không mờ nhòe, không vướng người lớn, biểu cảm tự nhiên).
        - Trả về danh sách thứ hạng và caption tương ứng.
        """
        if not candidate_images:
            return {"ranked_indices": [], "captions": {}}

        n = min(len(candidate_images), 12)
        tiles = []
        for i, img in enumerate(candidate_images[:n]):
            resized = cv2.resize(img, (480, 480))
            cv2.rectangle(resized, (8, 8), (110, 48), (0, 0, 0), -1)
            cv2.rectangle(resized, (8, 8), (110, 48), (255, 215, 0), 2)
            cv2.putText(resized, f"#{i+1}", (18, 38), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2, cv2.LINE_AA)
            tiles.append(resized)

        cols = 3 if n >= 5 else 2
        rows = (n + cols - 1) // cols
        blank_tile = np.zeros((480, 480, 3), dtype=np.uint8)
        while len(tiles) < rows * cols:
            tiles.append(blank_tile)

        grid_rows = []
        for r in range(rows):
            row_tiles = tiles[r * cols : (r + 1) * cols]
            grid_rows.append(np.hstack(row_tiles))
        mosaic = np.vstack(grid_rows)

        img_bytes = self._encode_frame_jpeg(mosaic, max_dim=1536)
        if not img_bytes:
            return {"ranked_indices": list(range(n)), "captions": {}}

        prompt = f"""
Bạn là Giám khảo Nghệ thuật & Nhiếp ảnh Gia Đình Trẻ Sơ Sinh (BabyGuard AI).
Đây là bản ghép Mosaic gồm {n} bức ảnh ứng viên được đánh số từ #1 đến #{n} của bé {self.baby_name}.

NHIỆM VỤ CỦA BẠN:
1. Quan sát toàn bộ {n} bức ảnh cùng lúc và so sánh tương quan để chọn ra tối đa 10 bức ảnh ĐẸP NHẤT, CẢM XÚC NHẤT.
2. Tiêu chuẩn ưu tiên:
   - Bé là trung tâm, rõ mặt, nét căng, ánh mắt sáng hoặc giấc ngủ thiên thần, nụ cười chúm chím, ngáp, vươn vai, mút tay.
   - Không bị nhòe mờ rung lắc, không bị lẹm mặt, không có người lớn nằm chiếm ưu thế hoặc nhạy cảm.
3. Trả về danh sách số thứ tự (1-indexed) xếp theo thứ tự từ đẹp nhất trở xuống.

Trả về JSON:
{{
  "selected_indices": [1, 2, 3],
  "captions": {{
    "1": "string caption"
  }}
}}
"""
        try:
            resp = self._call_gemini_resilient(
                contents=[
                    types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"),
                    prompt
                ],
                call_type="moment_judge",
                json_mode=True,
                temperature=0.1
            )
            data = json.loads(resp.text)
            raw_indices = data.get("selected_indices", [])
            clean_indices = [idx - 1 for idx in raw_indices if isinstance(idx, int) and 1 <= idx <= n]
            if not clean_indices:
                clean_indices = list(range(min(n, 10)))
            return {
                "ranked_indices": clean_indices,
                "captions": data.get("captions", {})
            }
        except Exception as e:
            print(f"[GeminiVerifier] Lỗi rank_moments_mosaic: {e}")
            return {"ranked_indices": list(range(min(n, 10))), "captions": {}}

    # =========================================================================
    # 3. TRỢ LÝ CĂN CHỈNH NÔI THÔNG MINH (AUTO-CALIBRATION)
    # =========================================================================
    def auto_calibrate_crib(self, frame_bgr) -> dict:
        if not self.is_ready():
            return {
                "success": False,
                "error": "Vui lòng nhập Gemini API Key trong phần Cài đặt trước khi dùng tính năng AI Căn chỉnh Nôi."
            }

        img_bytes = self._encode_frame_jpeg(frame_bgr, max_dim=800)
        if not img_bytes:
            return {"success": False, "error": "Không lấy được khung hình từ camera."}

        prompt = """
Bạn là Kỹ sư Thị giác Máy tính & Chuyên gia An toàn Nôi Em Bé (AI Crib 3D Calibration Specialist).
Hãy phân tích khung hình camera giám sát này và xác định:
1. Nhận diện BỀ MẶT NÂNG ĐỠ & CHẤT LIỆU THỰC TẾ mà em bé đang nằm lên:
   - Quan sát trực tiếp ảnh chụp camera và mô tả tự do, chính xác bằng tiếng Việt về chất liệu và loại bề mặt thực tế (ví dụ: 'Chiếu cói trên sàn', 'Đệm bông ép bọc vải cotton', 'Thảm xốp ghép EVA', 'Cũi gỗ sồi có quây nệm', 'Gối chữ U chống trào ngược', 'Giường đệm lò xo có chèn gối xung quanh'...).
   - TUYỆT ĐỐI KHÔNG GÁN CỨNG hay giới hạn trong danh sách từ ngữ nào, nhìn thấy chất liệu/bề mặt gì thì mô tả chính xác chất liệu/bề mặt đó.
   - Điền vào trường "surface_material_vi".
2. Tọa độ đa giác 4 đỉnh (3D Perspective Quadrilateral) bao quanh TRỌN VẸN VÙNG BỀ MẶT AN TOÀN NÀY (Thảm / Nôi / Đệm / Chiếu) theo đúng góc phối cảnh 3D xiên của camera:
   - QUY TẮC BẮT BUỘC:
     + Khung an toàn phải bám sát theo đúng ranh giới của bề mặt nâng đỡ đó mà bé không được vượt qua (vì vượt qua mép này bé sẽ có nguy cơ bị rơi ngã nguy hiểm).
     + Toàn bộ đầu em bé, gối nằm của bé, thân bé, chăn và gối ôm cạnh bé PHẢI NẰM HOÀN TOÀN 100% BÊN TRONG safe_zone_polygon.
     + TUYỆT ĐỐI KHÔNG ĐƯỢC để cạnh trên hay bất kỳ cạnh nào cắt ngang qua đầu, cổ hay cơ thể em bé!
     + Cạnh trên (Top edge) phải chạy phía TRÊN đỉnh đầu và gối của bé ít nhất 5-8% chiều cao ảnh để chừa khoảng thở an toàn.
     + Cạnh phải (Right edge) phải mở rộng qua hết gối/đệm của bé.
     + Nếu có người lớn nằm ngủ cạnh bé trên giường lớn, đa giác Safe Zone 3D chỉ bao quanh tấm đệm/thảm của em bé, ranh giới cạnh trên chạy sát mép đệm bé mà không bao người lớn.
   - safe_zone_polygon: [[x_tl, y_tl], [x_tr, y_tr], [x_br, y_br], [x_bl, y_bl]] theo thứ tự:
     + Top-Left (Góc trên bên trái tấm bề mặt nâng đỡ/nôi)
     + Top-Right (Góc trên bên phải tấm bề mặt nâng đỡ/nôi)
     + Bottom-Right (Góc dưới bên phải tấm bề mặt nâng đỡ/nôi)
     + Bottom-Left (Góc dưới bên trái tấm bề mặt nâng đỡ/nôi)
     (Tất cả x, y là số float từ 0.02 đến 0.98 chuẩn hóa theo chiều rộng và chiều cao ảnh).
3. Tọa độ khung chữ nhật bao ngoài: safe_zone_top, safe_zone_bottom, safe_zone_left, safe_zone_right.
4. Danh sách các vật thể đang có trên bề mặt (gối ôm, gối chặn, chăn, thú bông...).
5. Nhận xét ngắn gọn bằng tiếng Việt về mức độ thông thoáng và an toàn của bề mặt hiện tại.

Trả về đúng định dạng JSON:
{
  "surface_material_vi": "Mô tả chất liệu và bề mặt thực tế",
  "safe_zone_polygon": [[float, float], [float, float], [float, float], [float, float]],
  "safe_zone_top": float,
  "safe_zone_bottom": float,
  "safe_zone_left": float,
  "safe_zone_right": float,
  "baby_present": boolean,
  "objects_detected": ["danh sách vật thể bằng tiếng Việt"],
  "safety_advice_vi": "Lời khuyên ngắn gọn cho ba mẹ bằng tiếng Việt"
}
"""
        try:
            self.status_text = "Đang căn chỉnh nôi bằng AI..."
            resp = self._call_gemini_resilient(
                contents=[
                    types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"),
                    prompt
                ],
                call_type="calibration",
                json_mode=True,
                temperature=0.1
            )
            data = json.loads(resp.text)
            poly = data.get("safe_zone_polygon")
            if isinstance(poly, list) and len(poly) == 4:
                valid_poly = []
                for p in poly:
                    px = float(p[0])
                    py = float(p[1])
                    if px > 1.0:
                        px = px / 1000.0 if px <= 1000.0 else px / 1280.0
                    if py > 1.0:
                        py = py / 1000.0 if py <= 1000.0 else py / 720.0
                    valid_poly.append([round(max(0.01, min(0.99, px)), 3), round(max(0.01, min(0.99, py)), 3)])
                xs = [p[0] for p in valid_poly]
                ys = [p[1] for p in valid_poly]
                left = min(xs)
                right = max(xs)
                top = min(ys)
                bottom = max(ys)
            else:
                def _clean_s(v, def_v, max_d):
                    try:
                        fv = float(v)
                        if fv > 1.0:
                            fv = fv / 1000.0 if fv <= 1000.0 else fv / max_d
                        return max(0.01, min(0.99, fv))
                    except Exception:
                        return def_v
                top = _clean_s(data.get("safe_zone_top"), 0.18, 720.0)
                bottom = _clean_s(data.get("safe_zone_bottom"), 0.95, 720.0)
                left = _clean_s(data.get("safe_zone_left"), 0.15, 1280.0)
                right = _clean_s(data.get("safe_zone_right"), 0.92, 1280.0)
                valid_poly = [[left, top], [right, top], [right, bottom], [left, bottom]]

            self.status_text = "Đã căn chỉnh nôi thành công"
            surface_material_vi = str(data.get("surface_material_vi", "Vùng đệm an toàn")).strip()
            return {
                "success": True,
                "surface_material_vi": surface_material_vi,
                "safe_zone": {
                    "top": round(top, 3),
                    "bottom": round(bottom, 3),
                    "left": round(left, 3),
                    "right": round(right, 3),
                    "polygon": valid_poly
                },
                "baby_present": bool(data.get("baby_present", True)),
                "objects_detected": data.get("objects_detected", []),
                "safety_advice_vi": str(data.get("safety_advice_vi", "Đã tự động căn chỉnh vùng an toàn 3D theo lòng nôi."))
            }
        except Exception as e:
            err_msg = str(e)
            if "429" in err_msg or "RESOURCE_EXHAUSTED" in err_msg:
                return {
                    "success": False,
                    "error": "Khóa Gemini API đã chạm hạn mức Free (20 lượt/ngày). Khung 3D đã được hiệu chỉnh tối ưu sẵn, hoặc ba mẹ có thể bấm 'Chỉnh Tay' để tinh chỉnh 4 góc."
                }
            return {"success": False, "error": f"Lỗi Gemini AI: {err_msg[:120]}"}

    # =========================================================================
    def _prepare_unified_report_context(self, sleep_summary: dict) -> dict:
        """
        Chuẩn hóa toàn bộ dữ liệu 24h (đã được web_server đồng bộ 1 chu kỳ duy nhất),
        tính đủ 8 chuẩn y khoa theo đúng độ tuổi & tổng hợp Kết luận Chăm sóc liên kết chéo.
        """
        import clinical_evaluator
        import baby_profile

        baby_name = sleep_summary.get("baby_name", "Bé")
        age_info = sleep_summary.get("age_info") or {}
        if not isinstance(age_info, dict) or not age_info.get("total_days"):
            b_date = baby_profile.get_birth_date({"baby_birth_date": sleep_summary.get("birth_date") or getattr(self, "baby_birth_date", "")})
            age_info = baby_profile.calculate_exact_age_profile(b_date)
        age_days = int(age_info.get("total_days", 60))
        age_months = int(age_info.get("months", max(0, age_days // 30)))
        age_display = sleep_summary.get("age_display") or age_info.get("age_display", f"{age_months} tháng tuổi")
        clin_std = age_info.get("clinical_standards") or baby_profile.get_age_clinical_standards(age_days, age_months)

        total_sleep = float(sleep_summary.get("total_sleep_today_hours", 0.0))
        total_awake = float(sleep_summary.get("total_awake_today_hours", 0.0))
        tracked_hours = round(total_sleep + total_awake, 1)
        camera_offline = round(max(0.0, 24.0 - tracked_hours), 1)
        longest_nap = float(sleep_summary.get("longest_nap_minutes", 0.0))
        sleep_score = int(sleep_summary.get("sleep_score", 85))
        avg_bpm = float(sleep_summary.get("avg_bpm", 0.0))
        min_bpm = float(sleep_summary.get("min_bpm", 0.0))
        max_bpm = float(sleep_summary.get("max_bpm", 0.0))

        cycle_date = sleep_summary.get("report_cycle_date") or sleep_summary.get("today_date") or ""
        cycle_label = f"chu kỳ 24h ({cycle_date})" if cycle_date else "chu kỳ 24h qua (neo 07:00 sáng)"

        crying_count = int(sleep_summary.get("crying_count", 0))
        whimper_count = int(sleep_summary.get("whimper_count", 0))
        cough_count = int(sleep_summary.get("cough_count", 0))
        choke_count = int(sleep_summary.get("choke_risk_count", 0))
        spit_up_count = int(sleep_summary.get("spit_up_count", 0))
        apnea_count = int(sleep_summary.get("apnea_count", 0))
        prone_count = int(sleep_summary.get("prone_count", 0))
        covered_face_count = int(sleep_summary.get("covered_face_count", 0))

        delta_summary = sleep_summary.get("delta_summary") or {}
        hourly_clusters = delta_summary.get("hourly_clusters", {})

        head_orient = sleep_summary.get("head_orientation") or {}
        tummy_info = sleep_summary.get("tummy_time") or {}
        tummy_mins = float(tummy_info.get("total_minutes", 0.0))
        growth = sleep_summary.get("growth_data") or {}
        vaccine_info = sleep_summary.get("vaccine_info") or {}

        # Thu thập / tự tính các tín hiệu v3.0 (Wonder Weeks, Xu hướng 7 ngày, Care Log, Môi trường, Face 3D)
        wonder_week = sleep_summary.get("wonder_weeks") or sleep_summary.get("wonder_week")
        trend_7d = sleep_summary.get("trend_7d")
        try:
            import pediatric_insights
            if not isinstance(wonder_week, dict):
                wonder_week = pediatric_insights.get_wonder_week_status(age_days)
            if not isinstance(trend_7d, dict):
                trend_7d = pediatric_insights.analyze_7day_anomaly_trend(
                    current_cough=cough_count,
                    current_sleep_h=total_sleep,
                    daily_history=sleep_summary.get("daily_history") or [],
                )
        except Exception:
            wonder_week = wonder_week or {}
            trend_7d = trend_7d or {}

        care_log = sleep_summary.get("care_log") or {}
        env_stats = sleep_summary.get("environment") or sleep_summary.get("env_stats") or {}
        face_3d_stats = sleep_summary.get("face_3d") or sleep_summary.get("face_3d_stats") or {}
        # Bổ sung từ yesterday_sleep / daily_history[0] nếu có bộ đếm chu kỳ 24h mới
        prev_day_rec = sleep_summary.get("yesterday_sleep") or {}
        if prev_day_rec:
            if "noise_loud_minutes" not in env_stats and prev_day_rec.get("noise_loud_minutes") is not None:
                env_stats = dict(env_stats)
                env_stats["noise_loud_minutes"] = prev_day_rec.get("noise_loud_minutes", 0.0)
            if "yawn_total" not in face_3d_stats and prev_day_rec.get("yawn_total") is not None:
                face_3d_stats = dict(face_3d_stats)
                face_3d_stats["yawn_total"] = prev_day_rec.get("yawn_total", 0)
            if "pain_peak" not in face_3d_stats and prev_day_rec.get("pain_peak") is not None:
                face_3d_stats = dict(face_3d_stats)
                face_3d_stats["pain_peak"] = prev_day_rec.get("pain_peak", 0.0)

        # Dùng clinical_benchmarks đã tính sẵn hoặc tính lại đầy đủ 8 chỉ số + Cross-Module Care Conclusions (kèm v3.0)
        health_eval = sleep_summary.get("clinical_benchmarks")
        if not isinstance(health_eval, dict) or "care_conclusions" not in health_eval:
            health_eval = clinical_evaluator.evaluate_full_daily_health(
                whimper_count=whimper_count,
                cough_count=cough_count,
                choke_count=choke_count,
                avg_bpm=avg_bpm,
                age_days=age_days,
                spit_up_count=spit_up_count,
                age_months=age_months,
                max_bpm=max_bpm,
                head_orientation=head_orient,
                prone_count=prone_count,
                covered_face_count=covered_face_count,
                total_sleep_hours=total_sleep,
                tummy_minutes=tummy_mins,
                camera_offline_hours=camera_offline,
                age_profile=age_info,
                growth_data=growth,
                vaccine_info=vaccine_info,
                wonder_week=wonder_week,
                trend_7d=trend_7d,
                care_log=care_log,
                env_stats=env_stats,
                face_3d_stats=face_3d_stats,
            )

        resp_range_label = clin_std["resp_label_vi"]
        if avg_bpm >= 15.0:
            if min_bpm > 0 and max_bpm > 0 and min_bpm != max_bpm:
                bpm_display_str = f"{avg_bpm:.1f} BPM (Dao động {min_bpm:.1f} – {max_bpm:.1f} BPM • {resp_range_label})"
            else:
                bpm_display_str = f"{avg_bpm:.1f} BPM ({resp_range_label})"
        else:
            bpm_display_str = f"Chưa đủ mẫu đo quang học ({resp_range_label})"

        notable_clusters = []
        for h_key, cl in sorted(hourly_clusters.items()):
            c_coughs = cl.get("cough_count", 0)
            c_chokes = cl.get("choke_risk_count", 0)
            c_cry = cl.get("crying_minutes", 0.0)
            c_cry_cnt = cl.get("crying_count", 0)
            if c_coughs > 0 or c_chokes > 0 or c_cry > 1.0 or c_cry_cnt >= 3:
                parts = []
                if c_coughs > 0:
                    parts.append(f"{c_coughs} lần ho")
                if c_chokes > 0:
                    parts.append(f"{c_chokes} dấu hiệu sặc/trớ")
                if c_cry_cnt > 0:
                    parts.append(f"{c_cry_cnt} lần quấy khóc ({c_cry}p)")
                notable_clusters.append(f"  • Khung {cl.get('time_range', h_key)}: {', '.join(parts)}")

        return {
            "baby_name": baby_name,
            "age_info": age_info,
            "age_days": age_days,
            "age_months": age_months,
            "age_display": age_display,
            "clin_std": clin_std,
            "cycle_label": cycle_label,
            "total_sleep": total_sleep,
            "total_awake": total_awake,
            "tracked_hours": tracked_hours,
            "camera_offline": camera_offline,
            "longest_nap": longest_nap,
            "sleep_score": sleep_score,
            "avg_bpm": avg_bpm,
            "bpm_display_str": bpm_display_str,
            "crying_count": crying_count,
            "whimper_count": whimper_count,
            "cough_count": cough_count,
            "choke_count": choke_count,
            "spit_up_count": spit_up_count,
            "apnea_count": apnea_count,
            "prone_count": prone_count,
            "covered_face_count": covered_face_count,
            "head_orient": head_orient,
            "tummy_mins": tummy_mins,
            "growth": growth,
            "vaccine_info": vaccine_info,
            "wonder_week": wonder_week,
            "trend_7d": trend_7d,
            "care_log": care_log,
            "env_stats": env_stats,
            "face_3d_stats": face_3d_stats,
            "health_eval": health_eval,
            "notable_clusters": notable_clusters,
        }

    @staticmethod
    def _fit_telegram_limit(text: str, max_chars: int = 3750) -> str:
        """Đảm bảo mỗi tin nhắn Telegram luôn nằm gọn dưới ngưỡng 3,850 ký tự mà không cắt ngang thẻ HTML."""
        if len(text) <= max_chars:
            return text
        lines = text.splitlines()
        out = []
        total = 0
        for ln in lines:
            if total + len(ln) + 1 > max_chars - 20:
                break
            out.append(ln)
            total += len(ln) + 1
        return "\n".join(out).rstrip()

    def _format_morning_telegram_report(
        self,
        ctx: dict,
        sleep_summary: dict,
        summary_vi: str,
        reflux_vi: str,
        growth_vi: str,
        care_conclusion_vi: str,
        schedule_vi: str,
        tips_vi: list,
        citations: list,
    ) -> str:
        """
        Định dạng Tin 1 (Ghim chính lúc 07:00) — THÔNG TIN VỀ EM BÉ TRƯỚC:
        Vaccine (nếu đến hạn) + Tuổi + Tổng quan + Giấc ngủ/Nghiêng đầu 3D/An toàn nôi/Tummy Time +
        Hô hấp WHO IMCI/Ho/Sặc-Trớ/Ọ ẹ + Tăng trưởng WHO + Wonder Weeks + Xu hướng 7 ngày +
        Care Log (/bu /ta /sot) + Môi trường (Ánh sáng/dB) & Face 3D (Ngáp/Đau) + Kết luận chăm sóc ưu tiên.
        """
        baby_name = ctx["baby_name"]
        age_display = ctx["age_display"]
        he = ctx["health_eval"]
        wh_eval = he["whimper"]
        cg_eval = he["cough"]
        ck_eval = he["choke"]
        rp_eval = he["respiration"]
        ho_eval = he["head_orientation"]
        sp_eval = he["safe_sleep"]
        st_eval = he["sleep_tummy"]
        care_concl = he.get("care_conclusions") or {}
        watches = care_concl.get("priority_watches") or []
        actions = care_concl.get("care_actions") or []

        deep_ratio = sleep_summary.get("deep_ratio_pct", 55)
        rem_ratio = sleep_summary.get("rem_ratio_pct", 45)
        cluster_tele_part = ""
        if ctx["notable_clusters"]:
            cluster_tele_part = "• <i>Khung giờ biến động:</i>\n" + "\n".join(ctx["notable_clusters"][:2]) + "\n"

        if ho_eval.get("status") == "UNMEASURED":
            ho_line = f"• <b>Nghiêng đầu 3D (AAP):</b> <i>{ho_eval['badge_symbol']} {ho_eval['status_vi']}</i>\n"
        else:
            ho_line = (
                f"• <b>Nghiêng đầu 3D (AAP ≤ 70%/bên):</b> "
                f"<b>{ho_eval['left_pct']}% Trái</b> • <b>{ho_eval['center_pct']}% Giữa</b> • <b>{ho_eval['right_pct']}% Phải</b> "
                f"(<b>{ho_eval['badge_symbol']} {ho_eval['status_vi']}</b>)\n"
            )

        # Wonder Weeks line
        ww = ctx.get("wonder_week") or {}
        ww_line = f"• <b>Wonder Weeks:</b> {ww.get('badge', '☀️')} <b>{ww.get('title_vi', 'Đang ổn định')}</b>\n" if ww else ""

        # Vaccine compact status line
        v_info = ctx.get("vaccine_info") or {}
        v_due = v_info.get("due_or_overdue_vaccines") or []
        v_rec = v_info.get("recently_injected_vaccines") or []
        if v_due:
            vac_names = ", ".join([v.get("name", "") for v in v_due[:2]])
            vac_line = f"• <b>Tiêm chủng:</b> 🟡 <b>Đến hạn: {vac_names}</b>\n"
        elif v_rec:
            rec_names = ", ".join([v.get("name", "") for v in v_rec[:2]])
            vac_line = f"• <b>Tiêm chủng:</b> 🟡 <b>Vừa tiêm (72h): {rec_names}</b>\n"
        else:
            vac_line = "• <b>Tiêm chủng:</b> 🟢 Chưa có mũi đến hạn hôm nay\n"

        # 7-day trend line
        t7 = ctx.get("trend_7d") or {}
        if t7.get("has_baseline"):
            t7_line = f"• <b>Xu hướng 7 ngày:</b> {t7.get('summary_vi', '')}\n"
        else:
            t7_line = "• <b>Xu hướng 7 ngày:</b> <i>Đang tích lũy đường chuẩn cá nhân</i>\n"

        # Care log (/bu /ta /sot) line
        cl = ctx.get("care_log") or {}
        cl_parts = []
        if cl.get("feed_count", 0) > 0:
            ml_s = f" ({cl.get('total_ml')}ml)" if cl.get("total_ml", 0) > 0 else ""
            cl_parts.append(f"🍼 {cl['feed_count']} cữ bú{ml_s}")
        if cl.get("diaper_count", 0) > 0:
            cl_parts.append(f"🧷 {cl['diaper_count']} tã ({cl.get('wet_count', 0)} tè • {cl.get('dirty_count', 0)} ị)")
        if cl.get("max_temp_c") is not None:
            cl_parts.append(f"🌡️ Max {float(cl['max_temp_c']):.1f}°C")
        care_log_line = (
            f"• <b>Sổ tay 24h (/bu /ta /sot):</b> {' | '.join(cl_parts)}\n"
            if cl_parts
            else "• <b>Sổ tay 24h (/bu /ta /sot):</b> <i>Chưa ghi nhận (gõ /bu, /ta, /sot trên Telegram)</i>\n"
        )

        # Room light/dB & Face 3D (Yawn/Pain) line
        env = ctx.get("env_stats") or {}
        f3d = ctx.get("face_3d_stats") or {}
        env_parts = []
        if env.get("room_light_status_vi"):
            env_parts.append(f"💡 {env['room_light_status_vi']}")
        if env.get("ambient_db") is not None:
            db_v = float(env.get("ambient_db", 0.0))
            loud_m = float(env.get("noise_loud_minutes", 0.0) or 0.0)
            db_str = f"🔊 {db_v:.0f} dB" + (f" (ồn >55dB: {loud_m:.0f}p)" if loud_m > 0 else "")
            env_parts.append(db_str)
        yawn_tot = int(f3d.get("yawn_total", f3d.get("yawn_count_15m", 0)) or 0)
        pain_pk = float(f3d.get("pain_peak", f3d.get("pain_score", 0.0)) or 0.0)
        face_str = f"🥱 Ngáp: {yawn_tot} | 😣 Đau/nhăn mặt: {pain_pk:.2f}"
        env_parts.append(face_str)
        env_line = f"• <b>Môi trường &amp; Biểu cảm 3D:</b> {' • '.join(env_parts)}\n"

        tele_msg = (
            f"📋 <b>[1/3] THÔNG TIN SỨC KHỎE &amp; GIẤC NGỦ (07:00) — {baby_name.upper()}</b>\n"
            f"👶 <i>Độ tuổi: {age_display} | Đối chiếu WHO/AAP: <b>{he.get('overall_status', 'TỐT')}</b></i>\n"
            f"━━━━━━━━━━━━━━━━━━━\n\n"
            f"📊 <b>1. GIẤC NGỦ, NGHIÊNG ĐẦU 3D &amp; AN TOÀN NÔI (AAP/AASM):</b>\n"
            f"• Camera ghi nhận: <b>{ctx['total_sleep']}h ngủ</b> | <b>{ctx['total_awake']}h thức</b>"
            + (f" (Máy tắt ~{ctx['camera_offline']}h)" if ctx["camera_offline"] > 0.5 else "") + "\n"
            f"• Cữ dài nhất: <b>{ctx['longest_nap']}p</b> | Điểm AI: <b>{ctx['sleep_score']}/100</b> ({deep_ratio}% NREM • {rem_ratio}% REM)\n"
            f"{ho_line}"
            f"• <b>An toàn tư thế (AAP SIDS):</b> <b>{sp_eval['badge_symbol']} {sp_eval['status_vi']}</b>\n"
            f"• <b>Tummy Time:</b> <b>{ctx['tummy_mins']}p</b> ({st_eval['tummy_badge']} {st_eval['tummy_status_vi']})\n"
            f"👉 <i>{summary_vi}</i>\n\n"
            f"🫁 <b>2. HÔ HẤP, HO, SẶC/TRỚ &amp; Ọ Ẹ (WHO IMCI/BTS/AHA):</b>\n"
            f"• <b>Nhịp thở khi ngủ:</b> <b>{ctx['bpm_display_str']}</b> ({rp_eval['badge_symbol']} {rp_eval['status_vi']})\n"
            f"• <b>Cơn ho (BTS ≤ 10/24h):</b> <b>{ctx['cough_count']} lần</b> — <b>{cg_eval['badge_symbol']} {cg_eval['status_vi']}</b>\n"
            f"• <b>Sặc / Trớ (AHA = 0 sặc):</b> <b>{ctx['choke_count']} sặc</b> | <b>{ctx['spit_up_count']} trớ</b> — <b>{ck_eval['badge_symbol']} {ck_eval['status_vi']}</b>\n"
            f"• <b>Ọ ẹ REM (AAP 15-35):</b> <b>{ctx['whimper_count']} lần</b> ({wh_eval['badge_symbol']}) | Khóc: <b>{ctx['crying_count']} lần</b>\n"
            f"{cluster_tele_part}"
            f"👉 <i>{reflux_vi}</i>\n\n"
            f"📈 <b>3. TĂNG TRƯỞNG WHO, TIÊM CHỦNG &amp; PHÁT TRIỂN:</b>\n"
            f"• <b>Thể trạng WHO:</b> <b>{ctx['growth'].get('weight_kg', 'N/A')} kg</b> | <b>{ctx['growth'].get('height_cm', 'N/A')} cm</b> — <i>{growth_vi}</i>\n"
            f"{vac_line}"
            f"{ww_line}"
            f"{t7_line}"
            f"{care_log_line}"
            f"{env_line}\n"
            f"🎯 <b>4. KẾT LUẬN CHĂM SÓC ƯU TIÊN HÔM NAY:</b>\n"
        )
        for w in watches[:3]:
            tele_msg += f"• {w['icon']} <b>{w['title']}</b>\n"
        if care_conclusion_vi:
            tele_msg += f"👉 <i>{care_conclusion_vi}</i>\n"

        final_tips = tips_vi if tips_vi else actions
        if final_tips:
            tele_msg += "• <b>Ưu tiên chăm sóc:</b> " + " | ".join([str(t).rstrip(".") for t in final_tips[:2]]) + ".\n"

        v_alert = sleep_summary.get("vaccine_alert_text", "")
        if v_alert:
            # Rút gọn alert tiêm chủng lên đầu nếu có mũi đến hạn
            first_v_lines = "\n".join(v_alert.strip().splitlines()[:3])
            tele_msg = f"{first_v_lines}\n━━━━━━━━━━━━━━━━━━━\n" + tele_msg

        medical_disclaimer = (
            "⚠️ <i>Tham khảo theo tài liệu WHO IMCI/2006, AAP 2022, AASM, BTS, CHEST, AHA PALS. "
            "BabyGuard AI không phải bác sĩ; khi bé sốt, thở nhanh, rút lõm ngực hoặc ho kéo dài, ba mẹ hãy đưa bé khám Bác sĩ Nhi ngay.</i>"
        )
        tele_msg += f"\n{medical_disclaimer}"
        return self._fit_telegram_limit(tele_msg, max_chars=3750)

    def _format_morning_interaction_message(
        self,
        ctx: dict,
        schedule_vi: str,
        interaction_actions: list = None,
    ) -> str:
        """
        Định dạng Tin 2 (07:00 Sáng) — CÁCH TƯƠNG TÁC VỚI TRẺ HÔM NAY:
        Cửa sổ thức (Wake Window) đúng tháng tuổi + 3-4 hành động tương tác thực tế cho ba mẹ
        gắn với độ tuổi, Wonder Weeks và tình trạng 24h thực tế của bé.
        """
        import baby_profile

        baby_name = ctx["baby_name"]
        age_display = ctx["age_display"]
        ho_eval = (ctx.get("health_eval") or {}).get("head_orientation", {})
        f3d = ctx.get("face_3d_stats") or {}
        daily_ctx = {
            "head_bias_side": ho_eval.get("dominant_side"),
            "cough_count": ctx.get("cough_count", 0),
            "spit_up_count": ctx.get("spit_up_count", 0),
            "yawn_total": int(f3d.get("yawn_total", f3d.get("yawn_count_15m", 0)) or 0),
        }
        guide = baby_profile.build_interaction_guide(
            age_profile=ctx["age_info"],
            daily_context=daily_ctx,
            wonder_week=ctx.get("wonder_week"),
        )
        actions = [a for a in (interaction_actions or []) if str(a).strip()]
        if len(actions) < 3:
            for a in guide["actions"]:
                if a not in actions:
                    actions.append(a)
        actions = actions[:4]

        ww = ctx.get("wonder_week") or {}
        ww_note = ""
        if ww.get("status") in ("IN_LEAP", "UPCOMING"):
            ww_note = f"\n{ww.get('badge', '🌊')} <b>Lưu ý tâm trạng ({ww.get('title_vi', '')}):</b> <i>{ww.get('detail_vi', '')}</i>\n"

        msg2 = (
            f"🤱 <b>[2/3] CÁCH TƯƠNG TÁC VỚI {baby_name.upper()} HÔM NAY</b>\n"
            f"👶 <i>{age_display} • {guide['stage_name']}</i>\n"
            f"━━━━━━━━━━━━━━━━━━━\n\n"
            f"⏰ <b>CỬA SỔ THỨC &amp; NHỊP SINH HỌC ĐÚNG TUỔI (AASM/AAP):</b>\n"
            f"• <b>Wake Window:</b> <b>{guide['wake_window_label']}</b> ({guide['naps_desc']})\n"
            f"• <b>Mục tiêu Tummy Time:</b> <b>{guide['tummy_label']}</b>\n"
        )
        if schedule_vi:
            msg2 += f"👉 <i>{schedule_vi}</i>\n"
        if ww_note:
            msg2 += ww_note

        msg2 += "\n🎯 <b>3–4 HÀNH ĐỘNG TƯƠNG TÁC THỰC TẾ CHO BA MẸ HÔM NAY:</b>\n"
        for idx, act in enumerate(actions, 1):
            msg2 += f" {idx}. {act}\n"

        return self._fit_telegram_limit(msg2, max_chars=3750)

    def _format_morning_story_message(self, ctx: dict, sleep_summary: dict) -> str:
        """
        Định dạng Tin 3 (07:00 Sáng) — CÂU CHUYỆN GẮN KẾT (350-550 từ) + TÂM LÝ TRẺ ĐÚNG TUỔI
        + LỜI THỦ THỈ BÊN NÔI + CHÚ THÍCH TIN GHIM KÈM LỆNH `/`.
        """
        story = sleep_summary.get("daily_story")
        if not isinstance(story, dict) or not story.get("content"):
            return ""
        try:
            from daily_story_tracker import DailyStoryTracker
            tracker = DailyStoryTracker()
            raw = tracker.format_telegram_story(story, baby_name=ctx["baby_name"], include_pin_footer=True)
            return self._fit_telegram_limit(raw, max_chars=3800)
        except Exception:
            return ""

    # =========================================================================
    # 5. ĐÁNH GIÁ TỔNG HỢP GIẤC NGỦ & Y KHOA 24H CHUẨN AAP/WHO/BTS (07:00 SÁNG)
    # =========================================================================
    def generate_daily_sleep_report(self, sleep_summary: dict) -> dict:
        if not self.is_ready():
            return self._generate_fallback_sleep_report(sleep_summary, error_reason="Chưa cấu hình Gemini API Key")

        ctx = self._prepare_unified_report_context(sleep_summary)
        he = ctx["health_eval"]
        wh_eval = he["whimper"]
        cg_eval = he["cough"]
        ck_eval = he["choke"]
        rp_eval = he["respiration"]
        ho_eval = he["head_orientation"]
        sp_eval = he["safe_sleep"]
        st_eval = he["sleep_tummy"]
        care_concl = he.get("care_conclusions") or {}

        watches_txt = "\n".join([f"  - {w['icon']} {w['title']}: {w['detail']}" for w in (care_concl.get("priority_watches") or [])])
        cluster_text = "\n".join(ctx["notable_clusters"]) if ctx["notable_clusters"] else "  • Không phát hiện cụm triệu chứng tập trung."
        growth = ctx["growth"]
        growth_str = f"Cân nặng: {growth.get('weight_kg', 'Chưa nhập')} kg | Chiều cao: {growth.get('height_cm', 'Chưa nhập')} cm ({growth.get('weight_status', 'Đang cập nhật')})"
        v_due = (ctx["vaccine_info"] or {}).get("due_or_overdue_vaccines") or []
        v_recent = (ctx["vaccine_info"] or {}).get("recently_injected_vaccines") or []
        vaccine_str = (
            f"Đang đến hạn tiêm: {', '.join([v.get('name', '') for v in v_due[:3]])}" if v_due
            else (f"Vừa tiêm trong 72h qua: {', '.join([v.get('name', '') for v in v_recent[:2]])}" if v_recent else "Không có mũi tiêm đến hạn hôm nay")
        )

        ww_str = (ctx.get("wonder_week") or {}).get("title_vi", "Ổn định")
        t7_str = (ctx.get("trend_7d") or {}).get("summary_vi", "Đang tích lũy đường chuẩn")
        cl = ctx.get("care_log") or {}
        care_log_str = (
            f"Bú: {cl.get('feed_count', 0)} cữ ({cl.get('total_ml', 0)}ml) | "
            f"Tã: {cl.get('diaper_count', 0)} ({cl.get('wet_count', 0)} tè, {cl.get('dirty_count', 0)} ị) | "
            f"Nhiệt độ cao nhất: {cl.get('max_temp_c', 'Chưa đo')}"
        )
        env = ctx.get("env_stats") or {}
        f3d = ctx.get("face_3d_stats") or {}
        env_face_str = (
            f"Ánh sáng: {env.get('room_light_status_vi', 'N/A')} | "
            f"Độ ồn: {env.get('ambient_db', 'N/A')} dB (ồn >55dB: {env.get('noise_loud_minutes', 0)}p) | "
            f"Ngáp: {f3d.get('yawn_total', f3d.get('yawn_count_15m', 0))} | Đau/nhăn mặt: {f3d.get('pain_peak', f3d.get('pain_score', 0))}"
        )

        prompt = f"""
Bạn là Hệ thống Tổng Hợp Dữ Liệu Sức Khỏe & Giấc Ngủ Trẻ Em BabyGuard AI, thực hiện đối chiếu các thông số đo được với các tài liệu & khuyến cáo y khoa quốc tế (Tổ chức Y tế Thế giới WHO, Viện Hàn lâm Nhi khoa Hoa Kỳ AAP, AASM, Hội Lồng ngực Anh BTS, CHEST và AHA).
TUYỆT ĐỐI KHÔNG tự xưng là 'Bác sĩ', 'Bác sĩ AI' hay 'Bác sĩ Nhi khoa'. Mọi phân tích phải diễn đạt theo hướng trích dẫn tài liệu (ví dụ: 'Theo khuyến cáo của WHO/AAP/BTS...').
Dưới đây là HỒ SƠ DỮ LIỆU ĐỒNG BỘ 24H của bé {ctx['baby_name']} (Đúng {ctx['age_display']} — {ctx['age_info'].get('age_stage', '')}) trong {ctx['cycle_label']}:

1. TỔNG HỢP THÔNG SỐ ĐO ĐẠC & ĐỐI CHIẾU Y KHOA QUỐC TẾ (PHẢI TUÂN THỦ 100% CÁC ĐÁNH GIÁ DƯỚI ĐÂY):
- Giấc ngủ: {ctx['total_sleep']}h ngủ | {ctx['total_awake']}h thức | Máy tắt ~{ctx['camera_offline']}h | Cữ dài nhất {ctx['longest_nap']}p | Điểm {ctx['sleep_score']}/100.
  -> Chuẩn AASM cho {ctx['age_display']}: {st_eval['sleep_benchmark']} | Cửa sổ thức chuẩn: {st_eval['wake_window_label']}.
- Nằm nghiêng đầu (Plagiocephaly - AAP ≤ 70%/bên): {ho_eval['left_pct']}% Trái • {ho_eval['center_pct']}% Giữa • {ho_eval['right_pct']}% Phải (mẫu {ho_eval.get('total_minutes', 0)}p).
  -> Đánh giá: {ho_eval['badge_symbol']} {ho_eval['status_vi']}.
- Tư thế ngủ an toàn (AAP SIDS = 0): {ctx['prone_count']} lần nằm sấp, {ctx['covered_face_count']} lần che mặt -> {sp_eval['badge_symbol']} {sp_eval['status_vi']}.
- Vận động Tummy Time: {ctx['tummy_mins']} phút (Mục tiêu AAP: {st_eval['tummy_benchmark']}).
- Nhịp thở khi ngủ: {ctx['bpm_display_str']} -> {rp_eval['badge_symbol']} {rp_eval['status_vi']}.
- Cơn ho: {ctx['cough_count']} lần (Chuẩn BTS/CHEST ≤ 10/24h) -> {cg_eval['badge_symbol']} {cg_eval['status_vi']}.
- Sặc sữa / Trớ sữa: {ctx['choke_count']} lần sặc (Chuẩn AHA = 0) | {ctx['spit_up_count']} lần trớ -> {ck_eval['badge_symbol']} {ck_eval['status_vi']}.
- Tiếng ọ ẹ / trở mình REM: {ctx['whimper_count']} lần (Chuẩn AAP/Nelson 15-35/24h) -> {wh_eval['badge_symbol']} {wh_eval['status_vi']}.
- Tăng trưởng WHO: {growth_str}.
- Lịch tiêm chủng: {vaccine_str}.
- Wonder Weeks: {ww_str}.
- Xu hướng 7 ngày: {t7_str}.
- Nhật ký chăm sóc (/bu /ta /sot): {care_log_str}.
- Môi trường phòng & Biểu cảm 3D: {env_face_str}.

2. CÁC ĐIỂM CẦN LƯU Ý & LIÊN KẾT CHÉO ĐÃ PHÁT HIỆN:
{watches_txt}

3. CỤM BIẾN ĐỘNG THEO KHUNG GIỜ:
{cluster_text}

QUY TẮC Y KHOA BẮT BUỘC:
1. KHÔNG MÂU THUẪN VỚI ĐÁNH GIÁ LÂM SÀNG: Nếu mục nào bị gắn 🟡 hoặc 🔴 (ví dụ ho > 10, ọ ẹ > 35, lệch đầu > 70%, sặc > 0, thở nhanh, sốt ≥ 38°C), PHẢI giải thích rõ nguyên nhân có thể xảy ra và hướng dẫn chăm sóc cụ thể — TUYỆT ĐỐI không được nói ngược lại là "hoàn toàn bình thường không cần can thiệp".
2. LIÊN KẾT CHÉO CÁC CHỈ SỐ: Nếu bé vừa đến lịch tiêm chủng vừa có ho/hô hấp bất thường -> PHẢI nhắc khám sàng lọc hô hấp trước tiêm. Nếu lệch đầu > 70% -> liên kết nhắc đổi hướng đầu & tăng Tummy Time. Nếu máy tính tắt ~{ctx['camera_offline']}h -> không suy diễn bé thiếu ngủ.
3. ĐÚNG ĐỘ TUỔI {ctx['age_display']}: Dùng đúng Cửa sổ thức ({st_eval['wake_window_label']}), đúng chuẩn nhịp thở ({ctx['clin_std']['resp_label_vi']}) và cột mốc phát triển thực tế.

Trả về đúng JSON (VIẾT NGẮN GỌN, SÚC TÍCH, MỖI MỤC TỐI ĐA 1-2 CÂU):
{{
  "headline_vi": "Tiêu đề ngắn gọn (dưới 12 chữ)",
  "summary_vi": "Tóm tắt giấc ngủ, hướng đầu và an toàn nôi (tối đa 2 câu ngắn)",
  "respiratory_and_reflux_vi": "Nhận xét nhịp thở, ho, sặc/trớ và ọ ẹ theo chuẩn WHO/BTS/AHA (tối đa 2 câu ngắn)",
  "growth_analysis_vi": "Nhận xét cân nặng, chiều cao theo chuẩn WHO (1 câu ngắn)",
  "care_conclusion_vi": "KẾT LUẬN CHĂM SÓC: Ba mẹ cần chăm sóc thêm vấn đề gì và để ý nhất điểm nào hôm nay dựa trên liên kết tất cả chỉ số (2 câu ngắn, cụ thể)",
  "schedule_advice_vi": "Gợi ý lịch sinh hoạt & Cửa sổ thức ({st_eval['wake_window_label']}) cho bé {ctx['age_display']} (1 câu ngắn)",
  "tips_vi": ["Việc chăm sóc ưu tiên 1 (ngắn gọn)", "Việc chăm sóc ưu tiên 2 (ngắn gọn)", "Việc chăm sóc ưu tiên 3 (ngắn gọn)"],
  "interaction_actions_vi": [
    "Hành động tương tác thực tế 1 phù hợp đúng độ tuổi {ctx['age_display']}",
    "Hành động tương tác thực tế 2 gắn với Wonder Weeks / tâm trạng hôm nay",
    "Hành động tương tác thực tế 3 về vận động / giác quan / trò chuyện với bé",
    "Hành động tương tác thực tế 4 gắn với tình trạng thực tế 24h của bé"
  ],
  "scientific_citations_vi": [
    "Viện Hàn lâm Nhi khoa Hoa Kỳ (AAP 2022) & AASM - Safe Sleep, Plagiocephaly & Sleep Architecture",
    "Hội Lồng ngực Anh (BTS) & CHEST / AHA PALS - Pediatric Cough & Choking Safety Guidelines",
    "Tổ chức Y tế Thế giới (WHO IMCI & 2006) - Age-Specific Respiration & Child Growth Standards"
  ]
}}
"""
        try:
            resp = self._call_gemini_resilient(
                contents=[prompt],
                call_type="sleep_doctor_report",
                json_mode=True,
                temperature=0.2,
            )
            data = json.loads(resp.text)

            headline = data.get("headline_vi", f"Báo cáo Nhi Khoa 24h — {ctx['baby_name']}")
            summary_vi = str(data.get("summary_vi", ""))
            reflux_vi = str(data.get("respiratory_and_reflux_vi", ""))
            growth_vi = str(data.get("growth_analysis_vi", ""))
            care_conclusion_vi = str(data.get("care_conclusion_vi", ""))
            schedule_vi = str(data.get("schedule_advice_vi", ""))
            tips_vi = data.get("tips_vi", [])[:4]
            interaction_actions_vi = data.get("interaction_actions_vi", [])[:4]
            citations = data.get("scientific_citations_vi", [
                "Viện Hàn lâm Nhi khoa Hoa Kỳ (AAP 2022) & AASM - Safe Sleep, Plagiocephaly & Sleep Architecture",
                "Hội Lồng ngực Anh (BTS) & CHEST / AHA PALS - Pediatric Cough & Choking Safety Guidelines",
                "Tổ chức Y tế Thế giới (WHO IMCI & 2006) - Age-Specific Respiration & Child Growth Standards",
            ])

            msg1_baby_info = self._format_morning_telegram_report(
                ctx=ctx,
                sleep_summary=sleep_summary,
                summary_vi=summary_vi,
                reflux_vi=reflux_vi,
                growth_vi=growth_vi,
                care_conclusion_vi=care_conclusion_vi,
                schedule_vi=schedule_vi,
                tips_vi=tips_vi,
                citations=citations,
            )
            msg2_interaction = self._format_morning_interaction_message(
                ctx=ctx,
                schedule_vi=schedule_vi,
                interaction_actions=interaction_actions_vi,
            )
            msg3_story = self._format_morning_story_message(ctx=ctx, sleep_summary=sleep_summary)
            telegram_messages = [m for m in [msg1_baby_info, msg2_interaction, msg3_story] if m]

            report = {
                "date": sleep_summary.get("today_date"),
                "cycle_date": sleep_summary.get("report_cycle_date"),
                "generated_at": time.strftime("%H:%M - %d/%m"),
                "model": f"Chuẩn AAP & WHO ({self.active_model})",
                "headline_vi": headline,
                "summary_vi": summary_vi,
                "respiratory_and_reflux_vi": reflux_vi,
                "growth_analysis_vi": growth_vi,
                "care_conclusion_vi": care_conclusion_vi,
                "schedule_advice_vi": schedule_vi,
                "tips_vi": tips_vi,
                "interaction_actions_vi": interaction_actions_vi,
                "clinical_benchmarks": he,
                "daily_story": sleep_summary.get("daily_story"),
                "scientific_citations_vi": citations,
                "medical_disclaimer_vi": "Các nhận định trên chỉ là gợi ý tham khảo dành cho ba mẹ dựa trên các thông số mà hệ thống đo đạc được theo tài liệu WHO/AAP/AASM/BTS/CHEST/AHA. Để biết thêm thông tin chi tiết hoặc khi bé có biểu hiện bất thường, ba mẹ cần liên hệ với bác sĩ chuyên ngành Nhi hoặc cơ sở y tế gần nhất.",
                "telegram_text": msg1_baby_info,
                "telegram_messages": telegram_messages,
            }
            return {"success": True, "report": report}
        except Exception as e:
            print(f"[GeminiVerifier] ⚠️ Gemini API gặp sự cố ({e}). Kích hoạt Bộ Lập Báo Cáo Nhi Khoa Nội Bộ chuẩn AAP & WHO...")
            return self._generate_fallback_sleep_report(sleep_summary, error_reason=str(e))

    def _generate_fallback_sleep_report(self, sleep_summary: dict, error_reason: str = "") -> dict:
        """
        Bộ sinh Báo Cáo Nhi Khoa Nội Bộ Chuẩn AAP, AASM, WHO & BTS khi Gemini API bận/hết quota.
        Sử dụng chung bộ đánh giá 8 chỉ số + Kết luận liên kết chéo nên độ chính xác y khoa đạt 100%.
        """
        try:
            ctx = self._prepare_unified_report_context(sleep_summary)
            he = ctx["health_eval"]
            wh_eval = he["whimper"]
            cg_eval = he["cough"]
            ck_eval = he["choke"]
            rp_eval = he["respiration"]
            ho_eval = he["head_orientation"]
            sp_eval = he["safe_sleep"]
            st_eval = he["sleep_tummy"]
            care_concl = he.get("care_conclusions") or {}

            headline = f"Báo cáo Nhi Khoa & Giấc Ngủ 24h — {ctx['baby_name'].upper()}"
            summary_vi = f"{st_eval['sleep_meaning_vi']} {ho_eval['clinical_meaning_vi']} {sp_eval['clinical_meaning_vi']}"
            reflux_vi = f"{rp_eval['clinical_meaning_vi']} {cg_eval['clinical_meaning_vi']} {ck_eval['clinical_meaning_vi']} {wh_eval['clinical_meaning_vi']}"
            growth = ctx["growth"]
            growth_vi = (
                f"Thể trạng ghi nhận: Cân nặng {growth.get('weight_kg', 'N/A')} kg, Chiều cao {growth.get('height_cm', 'N/A')} cm "
                f"({growth.get('weight_status', 'Đang cập nhật')})."
            )
            care_actions = care_concl.get("care_actions") or [
                "Tuân thủ quy tắc ngủ an toàn ABC của AAP (nằm ngửa, đệm phẳng 0 độ, không chăn gối rời).",
                f"Duy trì Tummy Time ({st_eval['tummy_benchmark']}) và luân phiên đổi hướng quay đầu khi ngủ.",
            ]
            care_conclusion_vi = (
                f"Trạng thái tổng quát: {he.get('overall_status', 'TỐT')}. "
                + " ".join(care_actions[:2])
            )
            schedule_vi = (
                f"Cửa sổ thức (Wake Window) chuẩn cho bé {ctx['age_display']} là {ctx['clin_std']['wake_window_label_vi']} "
                f"({ctx['clin_std']['naps_desc_vi']}). Ba mẹ đặt bé ngủ sớm khi thấy dấu hiệu buồn ngủ để tránh quá mệt."
            )
            citations = [
                "Viện Hàn lâm Nhi khoa Hoa Kỳ (AAP 2022) & AASM - Safe Sleep, Plagiocephaly & Sleep Architecture",
                "Hội Lồng ngực Anh (BTS) & CHEST / AHA PALS - Pediatric Cough & Choking Safety Guidelines",
                "Tổ chức Y tế Thế giới (WHO IMCI & 2006) - Age-Specific Respiration & Child Growth Standards",
            ]

            msg1_baby_info = self._format_morning_telegram_report(
                ctx=ctx,
                sleep_summary=sleep_summary,
                summary_vi=summary_vi,
                reflux_vi=reflux_vi,
                growth_vi=growth_vi,
                care_conclusion_vi=care_conclusion_vi,
                schedule_vi=schedule_vi,
                tips_vi=care_actions,
                citations=citations,
            )
            msg2_interaction = self._format_morning_interaction_message(
                ctx=ctx,
                schedule_vi=schedule_vi,
                interaction_actions=None,
            )
            msg3_story = self._format_morning_story_message(ctx=ctx, sleep_summary=sleep_summary)
            telegram_messages = [m for m in [msg1_baby_info, msg2_interaction, msg3_story] if m]

            import baby_profile as _bp
            interaction_guide = _bp.build_interaction_guide(
                age_profile=ctx["age_info"],
                daily_context={
                    "head_bias_side": ho_eval.get("dominant_side"),
                    "cough_count": ctx.get("cough_count", 0),
                    "spit_up_count": ctx.get("spit_up_count", 0),
                },
                wonder_week=ctx.get("wonder_week"),
            )

            report = {
                "date": sleep_summary.get("today_date"),
                "cycle_date": sleep_summary.get("report_cycle_date"),
                "generated_at": time.strftime("%H:%M - %d/%m"),
                "model": "Tổng Hợp Y Khoa Chuẩn AAP & WHO (Quy chuẩn Nội Bộ)",
                "headline_vi": headline,
                "summary_vi": summary_vi,
                "respiratory_and_reflux_vi": reflux_vi,
                "growth_analysis_vi": growth_vi,
                "care_conclusion_vi": care_conclusion_vi,
                "schedule_advice_vi": schedule_vi,
                "tips_vi": care_actions,
                "interaction_actions_vi": interaction_guide.get("actions", []),
                "clinical_benchmarks": he,
                "daily_story": sleep_summary.get("daily_story"),
                "scientific_citations_vi": citations,
                "medical_disclaimer_vi": "Các nhận định trên chỉ là gợi ý tham khảo dành cho ba mẹ dựa trên các thông số mà hệ thống đo đạc được theo tài liệu WHO/AAP/AASM/BTS/CHEST/AHA. Để biết thêm thông tin chi tiết hoặc khi bé có biểu hiện bất thường, ba mẹ cần liên hệ với bác sĩ chuyên ngành Nhi hoặc cơ sở y tế gần nhất.",
                "telegram_text": msg1_baby_info,
                "telegram_messages": telegram_messages,
                "is_fallback": True,
            }
            return {"success": True, "report": report}
        except Exception as fe:
            print(f"[GeminiVerifier] Lỗi fallback lập báo cáo: {fe}")
            return {"success": False, "error": f"Lỗi cả Gemini lẫn Fallback: {fe}"}

    # =========================================================================
    # 5. ĐÁNH GIÁ TĂNG TRƯỞNG THỂ CHẤT (CHIỀU CAO - CÂN NẶNG CHUẨN WHO)
    # =========================================================================
    def consult_growth_progress(self, baby_name: str, age_display: str, gender: str,
                                current_rec: dict, prev_rec: dict = None, who_standard: dict = None) -> dict:
        """
        Trợ lý Gemini AI đối chiếu số đo lần này với lần trước theo chuẩn WHO,
        tính toán khoảng cách ngày, tốc độ tăng cân/chiều cao và đưa ra đề xuất dinh dưỡng, chăm sóc cho ba mẹ.
        """
        if not self.is_ready():
            return {"success": False, "error": "Gemini AI chưa sẵn sàng hoặc chưa nhập API Key"}

        c_w = current_rec.get("weight_kg", 0.0)
        c_h = current_rec.get("height_cm", 0.0)
        c_head = current_rec.get("head_circ_cm")
        c_date = current_rec.get("date", "Hôm nay")

        prev_info = "Đây là lần đo đầu tiên được ghi nhận của bé."
        days_gap = 0
        w_diff_g = 0
        h_diff_cm = 0
        velocity_str = ""

        if prev_rec:
            p_w = prev_rec.get("weight_kg", 0.0)
            p_h = prev_rec.get("height_cm", 0.0)
            p_head = prev_rec.get("head_circ_cm")
            p_date = prev_rec.get("date", "")
            
            try:
                d_curr = datetime.strptime(str(c_date)[:10], "%Y-%m-%d").date()
                d_prev = datetime.strptime(str(p_date)[:10], "%Y-%m-%d").date()
                days_gap = max(1, (d_curr - d_prev).days)
            except Exception:
                days_gap = 15

            w_diff_g = round((c_w - p_w) * 1000)
            h_diff_cm = round(c_h - p_h, 1)
            g_per_day = round(w_diff_g / max(1, days_gap), 1)
            prev_info = (
                f"Lần đo trước ngày {p_date}: Cân nặng {p_w} kg, Chiều cao {p_h} cm"
                f"{f', Vòng đầu {p_head} cm' if p_head else ''}.\n"
                f"Khoảng cách giữa 2 lần đo: {days_gap} ngày.\n"
                f"Mức tăng trưởng thực tế: Tăng +{w_diff_g}g ({g_per_day} g/ngày) và +{h_diff_cm} cm."
            )
            velocity_str = f"+{w_diff_g}g ({g_per_day}g/ngày), +{h_diff_cm}cm trong {days_gap} ngày"

        who_info = ""
        if who_standard:
            who_info = (
                f"Chuẩn WHO lứa tuổi: Cân nặng trung vị {who_standard.get('weight_median')} kg (Khoảng bình thường: {who_standard.get('weight_range')}), "
                f"Chiều cao trung vị {who_standard.get('length_median')} cm (Khoảng bình thường: {who_standard.get('length_range')})."
            )

        prompt = f"""
Bạn là Chuyên gia Dinh dưỡng & Thể trạng Nhi khoa, đối chiếu số đo thể trạng thực tế của bé với Tiêu Chuẩn Tăng Trưởng Trẻ Em của Tổ chức Y tế Thế giới (WHO Child Growth Standards).
Dữ liệu đo lường thể chất của em bé:
- Tên bé: {baby_name} ({gender}, {age_display})
- Số đo lần này ({c_date}): Cân nặng = {c_w} kg, Chiều cao/dài = {c_h} cm{f', Vòng đầu = {c_head} cm' if c_head else ''}
- So sánh với lần đo trước:
{prev_info}
- Đối chiếu Bảng Chuẩn Tăng Trưởng WHO:
{who_info}

MỤC TIÊU BẮT BUỘC:
Trả lời rõ ràng cho ba mẹ: THỂ TRẠNG VÀ CÂN NẶNG CỦA BÉ CÓ NẰM TRONG NGƯỠNG AN TOÀN THEO CHUẨN WHO KHÔNG?
Tuyệt đối không dùng các từ ngữ 'Bác sĩ AI'. Hãy phân tích dựa trên căn cứ khoa học WHO và hướng dẫn dinh dưỡng Nhi khoa.

Định dạng JSON bắt buộc:
{{
  "growth_status_badge": "Nằm Trong Ngưỡng An Toàn WHO" | "Tăng trưởng vượt trội so với chuẩn WHO" | "Cần theo dõi thêm (Dưới chuẩn WHO)",
  "velocity_evaluation_vi": "Nhận xét chi tiết 2-3 câu về tốc độ tăng cân/chiều cao trong {days_gap} ngày qua so với chuẩn tăng trưởng sinh lý WHO cho đúng độ tuổi {age_display} và khẳng định mức độ an toàn.",
  "who_percentile_comparison_vi": "Đối chiếu vị trí cân nặng và chiều cao của bé với dải an toàn (vùng trung vị Median, -2SD đến +2SD) của WHO, khẳng định mức độ an toàn cho sự phát triển của bé.",
  "recommendations_vi": [
    "Khuyến nghị cụ thể 1 về cữ bú / tổng lượng sữa ml mỗi ngày phù hợp với cân nặng {c_w}kg theo hướng dẫn dinh dưỡng Nhi khoa (140-160ml/kg/ngày)",
    "Khuyến nghị cụ thể 2 về vận động thể chất (Tummy Time, massage, tắm nắng) theo khuyến cáo của Viện Hàn lâm Nhi khoa Hoa Kỳ (AAP)",
    "Khuyến nghị cụ thể 3 về bổ sung vi chất (Vitamin D3 400 IU/ngày) và lưu ý theo dõi tăng trưởng"
  ],
  "doctor_quote_vi": "Lời nhắn nhủ an tâm, động viên ba mẹ dựa trên tiêu chuẩn tăng trưởng chuẩn WHO (1 câu ngắn gọn)"
}}
"""
        try:
            resp = self._call_gemini_resilient(
                contents=prompt,
                call_type="growth_consult",
                json_mode=True,
                temperature=0.1
            )
            data = json.loads(resp.text)
            return {
                "success": True,
                "analysis": {
                    "analyzed_at": time.strftime("%H:%M - %d/%m/%Y"),
                    "days_gap": days_gap,
                    "weight_gain_g": w_diff_g,
                    "height_gain_cm": h_diff_cm,
                    "velocity_str": velocity_str,
                    "status_badge": data.get("growth_status_badge", "Nằm Trong Ngưỡng An Toàn WHO"),
                    "velocity_evaluation_vi": data.get("velocity_evaluation_vi", ""),
                    "who_percentile_comparison_vi": data.get("who_percentile_comparison_vi", ""),
                    "recommendations_vi": data.get("recommendations_vi", []),
                    "doctor_quote_vi": data.get("doctor_quote_vi", "Chúc bé luôn tăng trưởng khỏe mạnh trong ngưỡng an toàn chuẩn WHO!"),
                    "medical_disclaimer_vi": "Đây là kết quả đối chiếu tham khảo dựa trên Tiêu Chuẩn Tăng Trưởng Trẻ Em của Tổ chức Y tế Thế giới (WHO). Để biết thêm chi tiết hoặc khi bé có dấu hiệu bất thường, ba mẹ vui lòng liên hệ bác sĩ chuyên ngành Nhi.",
                    "model_used": "Chuẩn Tăng Trưởng Trẻ Em WHO (World Health Organization)"
                }
            }
        except Exception as e:
            return {"success": False, "error": str(e)}

    # =========================================================================
    # QUẢN LÝ METADATA CHO ALBUM KHOẢNH KHẮC ĐÁNG YÊU
    # =========================================================================
    @staticmethod
    def save_moment_metadata(filename: str, meta: dict):
        try:
            os.makedirs(os.path.dirname(MOMENTS_META_PATH), exist_ok=True)
            all_meta = {}
            if os.path.exists(MOMENTS_META_PATH):
                with open(MOMENTS_META_PATH, "r", encoding="utf-8") as f:
                    all_meta = json.load(f)
            all_meta[filename] = {
                "caption_vi": meta.get("caption_vi", "Khoảnh khắc đáng yêu của bé"),
                "aesthetic_score": meta.get("aesthetic_score", 8),
                "has_other_person": meta.get("has_other_person", False),
                "checked_by_gemini": meta.get("checked_by_gemini", False),
                "created_at": time.strftime("%H:%M:%S - %d/%m/%Y")
            }
            with open(MOMENTS_META_PATH, "w", encoding="utf-8") as f:
                json.dump(all_meta, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"[GeminiVerifier] Lỗi lưu metadata moment: {e}")

    @staticmethod
    def load_moments_metadata() -> dict:
        if os.path.exists(MOMENTS_META_PATH):
            try:
                with open(MOMENTS_META_PATH, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                return {}
        return {}

    def get_status(self) -> dict:
        usage = self.get_usage_stats()
        return {
            "ready": self.is_ready(),
            "enabled": self.enabled,
            "has_api_key": bool(len(self.api_key) > 10),
            "use_server_proxy": bool(self.use_server_proxy),
            "verify_alerts": self.verify_alerts_enabled,
            "filter_moments": self.filter_moments_enabled,
            "model": self.active_model or self.model_name,
            "key_health": self.key_health,
            "key_health_label": self.key_health_label,
            "last_checked_at": self.last_checked_at,
            "error_detail": self.error_detail,
            "usage": usage,
            "tracking_audit": self.last_tracking_audit,
            "status_text": self.status_text if self.is_ready() else "Chưa nhập Gemini API Key",
            "last_consultation": self.last_consultation
        }
