"""
build_clean_release.py - Bộ đóng gói phát hành thương mại sạch 100% (BabyGuard AI v3.0)
Loại bỏ tuyệt đối toàn bộ dữ liệu cá nhân, secrets (config.json, sepay_config.json,
paid_licenses.json, dữ liệu sức khỏe/ảnh/video bé) và file AGPL (.pt) khỏi bản cài đặt khách hàng.
"""

import os
import zipfile
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

EXCLUDED_FILES = {
    "config.json",
    "sepay_config.json",
    "sepay_transactions.json",
    "paid_licenses.json",
    "sleep_data.json",
    "health_events.json",
    "daily_delta_log.json",
    "baby_growth.json",
    "baby_growth_ai.json",
    "baby_vaccines.json",
    "baby_daily_stories.json",
    "story_buffer.json",
    ".babyguard_license_state",
    "babyguard_crash.log",
    "yolov8n-pose.pt",
    "yolov8n.pt",
    "AI_CONTEXT.md",
    "UPGRADE_PROGRESS.md",
    "UPGRADE_ROADMAP_V3.md",
    "BABYGUARD_AI_V3_FULL_SPEC_SECURITY_PRIVACY_LICENSES.md",
    "build_clean_release.py",
    "export_excel_spec.py",
    "Dong_Goi_Windows_EXE.bat",
    "BabyGuard AI.spec",
    "CNAME",
}

EXCLUDED_DIRS = {
    ".git",
    ".agent",
    ".agents",
    ".gemini",
    "__pycache__",
    "build",
    "dist",
    "recordings",
    "moments",
    "snapshots",
    "logs",
    "docs",
    "download",
    "android_project",
    "venv",
    ".venv",
}

EXCLUDED_EXTS = {
    ".pt", ".pyc", ".log", ".zip", ".mp4", ".xlsx",
    ".dmg", ".pkg", ".apk", ".aab", ".bak",
}


def build_clean_zip(output_path: str = None) -> str:
    if not output_path:
        os.makedirs(os.path.join(BASE_DIR, "dist"), exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d")
        output_path = os.path.join(BASE_DIR, "dist", f"BabyGuard_AI_v3.0_Commercial_Clean_{stamp}.zip")

    included_count = 0
    with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(BASE_DIR):
            dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRS and not d.startswith(".")]
            for fname in files:
                if (
                    fname in EXCLUDED_FILES
                    or fname.startswith(".")
                    or fname.startswith("~$")
                    or fname.startswith("demo_")
                    or ".bak_" in fname
                ):
                    continue
                ext = os.path.splitext(fname)[1].lower()
                if ext in EXCLUDED_EXTS:
                    continue
                full_path = os.path.join(root, fname)
                rel_path = os.path.relpath(full_path, BASE_DIR)
                zf.write(full_path, arcname=os.path.join("BabyGuard_AI_v3.0", rel_path))
                included_count += 1

    size_mb = os.path.getsize(output_path) / (1024.0 * 1024.0)
    print(f"✅ Đã đóng gói bản thương mại SẠCH: {output_path} ({included_count} files, {size_mb:.1f} MB)")
    return output_path


if __name__ == "__main__":
    build_clean_zip()
