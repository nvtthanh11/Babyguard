"""
app_paths.py - Quản lý đường dẫn tài nguyên đóng gói (RESOURCE_DIR) và dữ liệu người dùng bền vững (USER_DATA_DIR).
Khi chạy bản đóng gói thương mại (.app trên macOS / .exe trên Windows):
  - macOS:   ~/Library/Application Support/BabyGuardAI
  - Windows: %LOCALAPPDATA%\BabyGuardAI
  - Tự động di chuyển (migrate) dữ liệu cũ từ thư mục chứa file thực thi sang thư mục chuẩn hệ điều hành
    để khi người dùng cài đè bản mới không bao giờ mất cấu hình, bản quyền hay nhật ký sức khỏe của bé.
"""

import os
import sys
import shutil

_MIGRATED = False

LEGACY_USER_FILES = (
    "config.json",
    ".babyguard_license_state",
    "sleep_data.json",
    "health_events.json",
    "daily_delta_log.json",
    "baby_growth.json",
    "baby_growth_ai.json",
    "baby_vaccines.json",
    "baby_daily_stories.json",
    "story_buffer.json",
)

LEGACY_USER_DIRS = (
    "recordings",
    "moments",
    "snapshots",
    "logs",
)


def get_resource_dir() -> str:
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def _compute_os_user_data_dir() -> str:
    override = os.environ.get("BABYGUARD_DATA_DIR", "").strip()
    if override:
        os.makedirs(override, exist_ok=True)
        return override

    if not getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(__file__))

    home = os.path.expanduser("~")
    if sys.platform == "darwin":
        target = os.path.join(home, "Library", "Application Support", "BabyGuardAI")
    elif sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or home
        target = os.path.join(local_app, "BabyGuardAI")
    else:
        xdg = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
        target = os.path.join(xdg, "BabyGuardAI")

    try:
        os.makedirs(target, exist_ok=True)
        return target
    except Exception:
        return os.path.dirname(sys.executable)


def _migrate_legacy_data_once(target_dir: str) -> None:
    global _MIGRATED
    if _MIGRATED or not getattr(sys, "frozen", False):
        return
    _MIGRATED = True

    exe_dir = os.path.dirname(sys.executable)
    try:
        if os.path.realpath(exe_dir) == os.path.realpath(target_dir):
            return
    except Exception:
        return

    for fname in LEGACY_USER_FILES:
        src = os.path.join(exe_dir, fname)
        dst = os.path.join(target_dir, fname)
        if os.path.isfile(src) and not os.path.exists(dst):
            try:
                shutil.copy2(src, dst)
            except Exception:
                pass

    for dname in LEGACY_USER_DIRS:
        src_d = os.path.join(exe_dir, dname)
        dst_d = os.path.join(target_dir, dname)
        if os.path.isdir(src_d) and not os.path.exists(dst_d):
            try:
                shutil.copytree(src_d, dst_d, dirs_exist_ok=True)
            except Exception:
                pass


def get_user_data_dir() -> str:
    d = _compute_os_user_data_dir()
    _migrate_legacy_data_once(d)
    return d
