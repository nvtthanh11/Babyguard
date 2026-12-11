"""
announcement_manager.py - Quản lý thông báo sự kiện & cập nhật từ xa (Remote Announcements)
cho BabyGuard AI.
- Tự động tải danh sách thông báo từ https://babyguard.site/announcements.json (có thể ghi đè qua BABYGUARD_ANNOUNCEMENTS_URL).
- Hỗ trợ hiển thị Banner trong ứng dụng (In-App Banner) và đẩy tự động 1 lần duy nhất tới Telegram của ba mẹ.
- Fail-silent hoàn toàn khi mất mạng hoặc server bảo trì.
"""

import json
import os
import threading
from datetime import datetime, timezone
from typing import Callable, Optional

import requests

from app_paths import get_user_data_dir

DEFAULT_ANNOUNCEMENTS_URL = "https://babyguard.site/announcements.json"
DEFAULT_TIMEOUT_SEC = 8


class AnnouncementManager:
    def __init__(
        self,
        state_path: Optional[str] = None,
        announcements_url: Optional[str] = None,
        timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    ):
        self._state_path = state_path or os.path.join(
            get_user_data_dir(), "announcements_state.json"
        )
        self._explicit_url = announcements_url
        self._timeout_sec = timeout_sec
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._poller_thread: Optional[threading.Thread] = None

        self.seen_telegram_ids: list[str] = []
        self.dismissed_ids: list[str] = []
        self.cached_announcements: list[dict] = []
        self.last_checked: Optional[str] = None

        self._load_state()

    @property
    def announcements_url(self) -> str:
        if self._explicit_url:
            return self._explicit_url
        return (
            os.environ.get("BABYGUARD_ANNOUNCEMENTS_URL", "").strip()
            or DEFAULT_ANNOUNCEMENTS_URL
        )

    def _load_state(self) -> None:
        if not os.path.exists(self._state_path):
            return
        try:
            with open(self._state_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self.seen_telegram_ids = [
                    str(x) for x in data.get("seen_telegram_ids", []) if x
                ]
                self.dismissed_ids = [
                    str(x) for x in data.get("dismissed_ids", []) if x
                ]
                cached = data.get("cached_announcements", [])
                self.cached_announcements = cached if isinstance(cached, list) else []
                self.last_checked = data.get("last_checked")
        except Exception as e:
            print(f"[AnnouncementManager] Failed to load state: {e}")

    def _save_state(self) -> None:
        try:
            parent = os.path.dirname(self._state_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            payload = {
                "seen_telegram_ids": self.seen_telegram_ids,
                "dismissed_ids": self.dismissed_ids,
                "cached_announcements": self.cached_announcements,
                "last_checked": self.last_checked,
            }
            tmp_path = self._state_path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
            os.replace(tmp_path, self._state_path)
        except Exception as e:
            print(f"[AnnouncementManager] Failed to save state: {e}")

    @staticmethod
    def _is_english(config: Optional[dict]) -> bool:
        if not isinstance(config, dict):
            return False
        lang = config.get("language")
        if isinstance(lang, bool):
            return lang
        if isinstance(lang, str):
            val = lang.strip().lower()
            if val in ("vi", "vn", "vietnamese", ""):
                return False
            return val.startswith("en") or bool(val)
        return bool(lang)

    @staticmethod
    def _normalize_items(raw_payload) -> list[dict]:
        if isinstance(raw_payload, list):
            items = raw_payload
        elif isinstance(raw_payload, dict):
            items = raw_payload.get("announcements", [])
        else:
            items = []
        if not isinstance(items, list):
            return []
        result = []
        for item in items:
            if isinstance(item, dict) and item.get("id"):
                result.append(item)
        return result

    @staticmethod
    def _is_active(item: dict) -> bool:
        if item.get("active") is not True:
            return False
        expires_at = item.get("expires_at")
        if expires_at and isinstance(expires_at, str):
            try:
                exp_str = expires_at.strip()
                if exp_str.endswith("Z"):
                    exp_str = exp_str[:-1] + "+00:00"
                exp_dt = datetime.fromisoformat(exp_str)
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) > exp_dt:
                    return False
            except Exception:
                pass
        return True

    @classmethod
    def _format_telegram_message(cls, item: dict, config: Optional[dict]) -> str:
        is_en = cls._is_english(config)
        if is_en:
            title = (
                item.get("title_en")
                or item.get("title_vi")
                or item.get("title")
                or "Announcement"
            )
            message = (
                item.get("message_en")
                or item.get("message_vi")
                or item.get("message")
                or ""
            )
        else:
            title = (
                item.get("title_vi")
                or item.get("title_en")
                or item.get("title")
                or "Thông báo"
            )
            message = (
                item.get("message_vi")
                or item.get("message_en")
                or item.get("message")
                or ""
            )
        cta_url = str(item.get("cta_url") or "").strip()
        text = f"📢 BabyGuard: {title}\n\n{message}"
        if cta_url:
            text += f"\n🔗 {cta_url}"
        return text

    def _fetch_remote(self) -> Optional[list[dict]]:
        url = self.announcements_url
        try:
            resp = requests.get(url, timeout=self._timeout_sec)
            if resp.status_code != 200:
                return None
            payload = resp.json()
            return self._normalize_items(payload)
        except Exception:
            return None

    def check_and_broadcast(
        self, config: Optional[dict], alert_manager=None
    ) -> list[dict]:
        """
        Tải thông báo mới từ remote JSON, tự động đẩy Telegram (chỉ 1 lần / id)
        nếu send_telegram == True và Telegram đã được cấu hình, rồi trả về danh sách
        thông báo đang hoạt động chưa bị người dùng ẩn.
        """
        fetched = self._fetch_remote()
        with self._lock:
            state_dirty = False
            if fetched is not None:
                self.cached_announcements = fetched
                self.last_checked = datetime.now(timezone.utc).isoformat()
                state_dirty = True

            active_items = [
                item for item in self.cached_announcements if self._is_active(item)
            ]

            for item in active_items:
                ann_id = str(item.get("id", "")).strip()
                if not ann_id:
                    continue
                if item.get("send_telegram") is not True:
                    continue
                if ann_id in self.seen_telegram_ids:
                    continue
                if alert_manager is None or not callable(
                    getattr(alert_manager, "send_telegram_text", None)
                ):
                    continue

                try:
                    msg = self._format_telegram_message(item, config)
                    sent = alert_manager.send_telegram_text(msg)
                    if sent:
                        self.seen_telegram_ids.append(ann_id)
                        state_dirty = True
                except Exception as e:
                    print(f"[AnnouncementManager] Telegram push error for {ann_id}: {e}")

            if state_dirty:
                self._save_state()

            visible = [
                item
                for item in active_items
                if str(item.get("id", "")).strip() not in self.dismissed_ids
            ]
            return visible

    def get_visible_announcements(self) -> list[dict]:
        with self._lock:
            return [
                item
                for item in self.cached_announcements
                if self._is_active(item)
                and str(item.get("id", "")).strip() not in self.dismissed_ids
            ]

    def dismiss(self, ann_id: str) -> bool:
        clean_id = str(ann_id or "").strip()
        if not clean_id:
            return False
        with self._lock:
            if clean_id not in self.dismissed_ids:
                self.dismissed_ids.append(clean_id)
                self._save_state()
        return True

    def start_background_poller(
        self,
        get_config_fn: Callable[[], dict],
        alert_manager=None,
        interval_sec: int = 1800,
        renewal_check_fn: Optional[Callable[[], None]] = None,
    ) -> None:
        with self._lock:
            if self._poller_thread is not None and self._poller_thread.is_alive():
                return
            self._stop_event.clear()

            def _loop():
                # Chờ 12 giây sau khởi động để tránh nghẽn startup
                if self._stop_event.wait(12):
                    return
                while not self._stop_event.is_set():
                    try:
                        cfg = get_config_fn() if callable(get_config_fn) else {}
                        self.check_and_broadcast(cfg, alert_manager=alert_manager)
                    except Exception as e:
                        print(f"[AnnouncementManager] Poller error: {e}")
                    if callable(renewal_check_fn):
                        try:
                            renewal_check_fn()
                        except Exception as e:
                            print(f"[RenewalReminder] Poller error: {e}")
                    if self._stop_event.wait(max(60, int(interval_sec))):
                        break

            self._poller_thread = threading.Thread(
                target=_loop, name="AnnouncementPoller", daemon=True
            )
            self._poller_thread.start()

    def stop_background_poller(self) -> None:
        self._stop_event.set()


class RenewalReminderManager:
    """
    Kiểm tra hạn dùng thử / bản quyền định kỳ và gửi tối đa 1 tin nhắn Telegram lịch sự
    tại mỗi mốc còn lại (3 ngày, 1 ngày, 0 ngày). Lưu lịch sử mốc đã gửi vào renewal_reminders.json.
    """

    MILESTONES = (3, 1, 0)

    def __init__(self, state_path: Optional[str] = None):
        self._state_path = state_path or os.path.join(
            get_user_data_dir(), "renewal_reminders.json"
        )
        self._lock = threading.Lock()
        self.sent_milestones: list[str] = []
        self._load_state()

    def _load_state(self) -> None:
        if not os.path.exists(self._state_path):
            return
        try:
            with open(self._state_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self.sent_milestones = [
                    str(x) for x in data.get("sent_milestones", []) if x
                ]
        except Exception as e:
            print(f"[RenewalReminder] Failed to load state: {e}")

    def _save_state(self) -> None:
        try:
            parent = os.path.dirname(self._state_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            payload = {
                "sent_milestones": self.sent_milestones,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            tmp_path = self._state_path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
            os.replace(tmp_path, self._state_path)
        except Exception as e:
            print(f"[RenewalReminder] Failed to save state: {e}")

    @staticmethod
    def _extract_days_left(status: dict) -> Optional[int]:
        if not isinstance(status, dict):
            return None
        if status.get("is_lifetime"):
            return None
        raw_days = status.get("days_left")
        if raw_days is not None:
            try:
                return max(0, int(raw_days))
            except Exception:
                return None
        expires_at = str(status.get("expires_at") or "").strip()
        if expires_at and len(expires_at) >= 10:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
                try:
                    dt = datetime.strptime(expires_at[:19], fmt)
                    delta = (dt - datetime.now()).total_seconds() / 86400.0
                    return max(0, int(delta))
                except Exception:
                    continue
        return None

    def check_and_notify(self, license_manager, alert_manager=None) -> bool:
        if license_manager is None or alert_manager is None:
            return False
        if not callable(getattr(alert_manager, "send_telegram_text", None)):
            return False

        try:
            status = license_manager.get_status()
        except Exception as e:
            print(f"[RenewalReminder] get_status error: {e}")
            return False

        if not isinstance(status, dict) or status.get("is_lifetime"):
            return False

        days_left = self._extract_days_left(status)
        if days_left is None or days_left > 3 or days_left not in self.MILESTONES:
            return False

        tier = str(status.get("tier") or status.get("mode") or "TRIAL").strip().upper()
        exp_raw = str(status.get("expires_at") or "").strip()
        exp_tag = exp_raw[:10] if len(exp_raw) >= 10 and exp_raw[4:5] == "-" else "cycle"
        milestone_key = f"{tier}:{exp_tag}:d{days_left}"

        with self._lock:
            if milestone_key in self.sent_milestones:
                return False

            msg = (
                f"⏰ BabyGuard: Gói trải nghiệm/Pro của bé còn {days_left} ngày. "
                "Mở BabyGuard trên máy tính để hiện mã VietQR gia hạn 29.000đ/tháng "
                "hoặc 199.000đ/năm (Tiết kiệm 43%), tự động mở khóa sau 5 giây. "
                "Sau khi hết hạn bạn vẫn xem được camera thường miễn phí!"
            )
            try:
                sent = alert_manager.send_telegram_text(msg)
            except Exception as e:
                print(f"[RenewalReminder] Telegram send error: {e}")
                return False

            if sent:
                self.sent_milestones.append(milestone_key)
                self._save_state()
                return True
            return False
