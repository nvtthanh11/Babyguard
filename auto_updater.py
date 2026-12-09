"""
auto_updater.py - Bộ Kiểm Tra & Tải Bản Cập Nhật Thương Mại (BabyGuard AI v3.1)
Hỗ trợ chuẩn bộ cài .dmg (macOS) và .exe (Windows) từ version.json chính thức:
  - Đọc phiên bản hiện tại từ RESOURCE_DIR/version.json.
  - Khi có phiên bản mới trên https://babyguard.site/version.json:
    + Ghi nhận trạng thái update_available + link bộ cài đúng hệ điều hành.
    + Gửi thông báo Telegram 1 lần duy nhất cho mỗi phiên bản mới (không spam).
    + Khi người dùng bấm Cập nhật trên bản đóng gói (.app/.exe), tải sẵn bộ cài mới nhất vào ~/Downloads/.
    + Khi chạy từ Git repo dev, hỗ trợ git pull an toàn.
"""

import os
import sys
import json
import time
import threading
import requests
from app_paths import get_user_data_dir, get_resource_dir

PRIMARY_VERSION_URL = "https://babyguard.site/version.json"
FALLBACK_VERSION_URL = "https://cam.babyguard.site/version.json"
GITHUB_VERSION_URL = "https://raw.githubusercontent.com/nvtthanh11/Babyguard/main/version.json"


def parse_version(v_str):
    try:
        clean = str(v_str).strip().lower().lstrip("v")
        parts = [int(x) for x in clean.split(".") if x.isdigit()]
        return tuple(parts) if parts else (0, 0, 0)
    except Exception:
        return (0, 0, 0)


def select_platform_installer_url(remote_info: dict) -> str:
    if not isinstance(remote_info, dict):
        return "https://babyguard.site/#download"
    pkgs = remote_info.get("packages") or {}
    if sys.platform == "darwin":
        return pkgs.get("mac_dmg") or pkgs.get("universal") or remote_info.get("download_url") or "https://babyguard.site/#download"
    if sys.platform == "win32":
        return pkgs.get("windows") or pkgs.get("universal") or remote_info.get("download_url") or "https://babyguard.site/#download"
    return pkgs.get("universal") or remote_info.get("download_url") or "https://babyguard.site/#download"


class AutoUpdateWorker(threading.Thread):
    def __init__(self, base_dir=None, alert_manager=None, check_interval_seconds=14400, initial_delay_seconds=30):
        super().__init__(daemon=True)
        self.base_dir = base_dir or get_user_data_dir()
        self.resource_dir = get_resource_dir()
        self.alert_manager = alert_manager
        self.check_interval = check_interval_seconds
        self.initial_delay = initial_delay_seconds
        self._stop_event = threading.Event()
        self.latest_remote_info = None
        self.update_available = False
        self.installer_url = ""

    def stop(self):
        self._stop_event.set()

    def get_local_version_info(self):
        for candidate in (
            os.path.join(self.resource_dir, "version.json"),
            os.path.join(self.base_dir, "version.json"),
        ):
            if os.path.exists(candidate):
                try:
                    with open(candidate, "r", encoding="utf-8") as f:
                        return json.load(f)
                except Exception:
                    continue
        return {"version": "3.1.0"}

    def fetch_remote_manifest(self):
        for url in (PRIMARY_VERSION_URL, FALLBACK_VERSION_URL, GITHUB_VERSION_URL):
            try:
                r = requests.get(url, timeout=8)
                if r.status_code == 200:
                    data = r.json()
                    if isinstance(data, dict) and "version" in data:
                        return data
            except Exception:
                continue
        return None

    def run(self):
        if self._stop_event.wait(self.initial_delay):
            return
        while not self._stop_event.is_set():
            try:
                self.check_and_apply_update()
            except Exception as e:
                print(f"[AutoUpdate] Check error: {e}")
            if self._stop_event.wait(self.check_interval):
                break

    def _has_notified_version(self, ver: str) -> bool:
        marker = os.path.join(self.base_dir, ".last_notified_update")
        try:
            if os.path.exists(marker):
                return open(marker, "r", encoding="utf-8").read().strip() == str(ver).strip()
        except Exception:
            pass
        return False

    def _mark_notified_version(self, ver: str) -> None:
        marker = os.path.join(self.base_dir, ".last_notified_update")
        try:
            with open(marker, "w", encoding="utf-8") as f:
                f.write(str(ver).strip())
        except Exception:
            pass

    def check_and_apply_update(self):
        local_info = self.get_local_version_info()
        local_v_str = local_info.get("version", "3.1.0")
        remote_info = self.fetch_remote_manifest()
        if not remote_info:
            return False

        remote_v_str = remote_info.get("version", local_v_str)
        if parse_version(remote_v_str) <= parse_version(local_v_str):
            self.update_available = False
            return False

        self.latest_remote_info = remote_info
        self.update_available = True
        self.installer_url = select_platform_installer_url(remote_info)

        # Trên bản đóng gói thương mại (.app / .exe): thông báo nhẹ nhàng 1 lần kèm link tải bộ cài chuẩn
        if getattr(sys, "frozen", False):
            if self.alert_manager and not self._has_notified_version(remote_v_str):
                feats = remote_info.get("features") or []
                feat_lines = "\n".join(f"• {x}" for x in feats[:4])
                tele_msg = (
                    f"✨ <b>BabyGuard AI đã có phiên bản mới v{remote_v_str}!</b>\n\n"
                    f"{feat_lines}\n\n"
                    f"📥 Tải bộ cài chính thức: {self.installer_url}\n"
                    f"🔒 <i>Cài đè trực tiếp — 100% dữ liệu sức khỏe & bản quyền của gia đình được giữ nguyên tự động.</i>"
                )
                try:
                    self.alert_manager.send_telegram_text(tele_msg)
                    self._mark_notified_version(remote_v_str)
                except Exception:
                    pass
            return True

        # Trên môi trường Git dev: hỗ trợ git pull tự động
        ok, _ = self.apply_update(remote_info)
        return ok

    def apply_update(self, remote_info=None):
        remote_info = remote_info or self.fetch_remote_manifest() or {}
        git_dir = os.path.join(self.resource_dir, ".git")
        if not getattr(sys, "frozen", False) and os.path.exists(git_dir):
            try:
                import subprocess
                proc = subprocess.run(
                    ["git", "pull", "origin", "main"],
                    cwd=self.resource_dir,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if proc.returncode == 0:
                    return True, "Đã cập nhật thành công qua Git! Khởi động lại ứng dụng để áp dụng."
            except Exception:
                pass

        pkg_url = select_platform_installer_url(remote_info)
        if not pkg_url or not pkg_url.startswith("http"):
            return False, "Chưa tìm thấy đường dẫn bộ cài mới."

        downloads_dir = os.path.join(os.path.expanduser("~"), "Downloads")
        os.makedirs(downloads_dir, exist_ok=True)
        fname = os.path.basename(pkg_url.split("?")[0]) or (
            "BabyGuard_AI_Update.dmg" if sys.platform == "darwin" else "BabyGuard_AI_Update.exe"
        )
        real_dl = os.path.realpath(downloads_dir)
        dest_path = os.path.realpath(os.path.join(real_dl, os.path.basename(fname)))
        if os.path.commonpath([real_dl, dest_path]) != real_dl:
            return False, "Đường dẫn tệp tải về không hợp lệ (Path Traversal blocked)."

        try:
            with requests.get(pkg_url, timeout=180, stream=True) as r:
                r.raise_for_status()
                with open(dest_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=131072):
                        if chunk:
                            f.write(chunk)
            return True, f"Đã tải bộ cài mới nhất vào thư mục Downloads ({fname}). Hãy mở tệp để hoàn tất nâng cấp (dữ liệu bé được giữ nguyên 100%)."
        except Exception as e:
            return False, f"Không thể tải tự động ({e}). Vui lòng tải trực tiếp tại: {pkg_url}"
