from typing import Optional
import sys
import os
import io
import re
import glob
import zipfile
import shutil
import json
import time
import base64
import socket
import hmac
import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import subprocess
import threading
import cv2
import requests
import sounddevice as sd
import secrets
from fastapi import FastAPI, Request, UploadFile, File
from fastapi.responses import HTMLResponse, StreamingResponse, FileResponse, JSONResponse, RedirectResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel


from app_paths import get_user_data_dir, get_resource_dir
BASE_DIR = get_user_data_dir()
RESOURCE_DIR = get_resource_dir()
SHARETHINGS_API_BASE = os.environ.get("BABYGUARD_BILLING_SERVER", "https://app.sharethings.top").rstrip("/")
try:
    from local_ai_crib import LocalCribDetector
    _local_crib_detector = LocalCribDetector()
except Exception as _ce:
    print(f"[WebServer] LocalCribDetector init: {_ce}")
    _local_crib_detector = None



def _sync_cloud_story_vault_bg(cfg_snapshot: dict):
    """Sync customer's Telegram bot to the 24/7 Cloudflare Cloud Story Vault (non-blocking)."""
    try:
        if not cfg_snapshot.get("telegram_enabled"):
            return
        bot_token = str(cfg_snapshot.get("telegram_bot_token") or "").strip()
        chat_id = str(cfg_snapshot.get("telegram_chat_id") or "").strip()
        if not bot_token or not chat_id:
            return
        cloud_url = str(
            cfg_snapshot.get("cloud_story_url")
            or os.environ.get("BABYGUARD_CLOUD_STORY_URL")
            or "https://stories.babyguard.site/api/subscribe"
        ).strip()
        if not cloud_url.startswith("http"):
            return
        payload = {
            "bot_token": bot_token,
            "chat_id": chat_id,
            "baby_name": str(cfg_snapshot.get("baby_name") or "").strip(),
            "lang": str(cfg_snapshot.get("ui_language") or "vi").strip(),
            "bedtime_hour": str(cfg_snapshot.get("story_bedtime_hour") or "20:30").strip(),
            "auto_daily": bool(cfg_snapshot.get("cloud_story_auto_daily", True)),
            "send_story_now": True,
        }
        import requests
        requests.post(cloud_url, json=payload, timeout=8)
    except Exception:
        pass

def create_app(vision_tracker, audio_detector, alert_manager, video_recorder, music_player, sleep_tracker, config_path: str, gemini_verifier=None, tunnel_manager=None):
    app = FastAPI(title="BabyGuard AI")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def add_owasp_security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Permissions-Policy"] = "geolocation=(), camera=(self), microphone=(self)"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self' https: data: blob: 'unsafe-inline' 'unsafe-eval'; "
            "img-src 'self' https: data: blob:; "
            "media-src 'self' https: data: blob:; "
            "connect-src 'self' https: wss: ws:;"
        )
        response.headers["Server"] = "BabyGuard-Secure"
        return response
    templates = Jinja2Templates(directory=os.path.join(RESOURCE_DIR, "templates"))
    snapshots_dir = os.path.join(BASE_DIR, "snapshots")
    recordings_dir = os.path.join(BASE_DIR, "recordings")
    music_dir = os.path.join(RESOURCE_DIR, "music")
    static_dir = os.path.join(RESOURCE_DIR, "static")
    os.makedirs(static_dir, exist_ok=True)
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    docs_assets_dir = os.path.join(BASE_DIR, "docs", "assets")
    if os.path.exists(docs_assets_dir):
        app.mount("/assets", StaticFiles(directory=docs_assets_dir), name="assets")

    config_file_lock = threading.Lock()

    def load_config():
        with config_file_lock:
            for _ in range(3):
                try:
                    if os.path.exists(config_path):
                        with open(config_path, "r", encoding="utf-8") as f:
                            content = f.read().strip()
                            if content:
                                return json.loads(content)
                    time.sleep(0.05)
                except Exception:
                    time.sleep(0.05)
            return {}

    def save_config(cfg):
        with config_file_lock:
            try:
                tmp_path = config_path + ".tmp"
                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump(cfg, f, indent=2, ensure_ascii=False)
                os.replace(tmp_path, config_path)
            except Exception as e:
                print(f"[Config] Lỗi lưu cấu hình: {e}")

    from growth_tracker import GrowthTracker, calculate_exact_age
    from vaccine_tracker import VaccineTracker
    from daily_story_tracker import DailyStoryTracker
    from license_manager import LicenseManager, get_machine_fingerprint, generate_license_key, MASTER_SECRET
    from ptz_controller import PTZController
    from announcement_manager import AnnouncementManager, RenewalReminderManager
    growth_tracker = GrowthTracker()
    vaccine_tracker = VaccineTracker()
    daily_story_tracker = DailyStoryTracker()
    license_manager = LicenseManager(load_config())
    announcement_manager = AnnouncementManager()
    renewal_reminder = RenewalReminderManager()
    app.state.license_manager = license_manager
    app.state.announcement_manager = announcement_manager
    app.state.renewal_reminder = renewal_reminder
    if os.environ.get("BABYGUARD_DISABLE_BG_POLLERS") != "1":
        announcement_manager.start_background_poller(
            load_config,
            alert_manager,
            interval_sec=1800,
            renewal_check_fn=lambda: renewal_reminder.check_and_notify(
                LicenseManager(load_config()), alert_manager=alert_manager
            ),
        )

    def _sync_license_and_ai_state(cfg: dict = None):
        if cfg is None:
            cfg = load_config()
        lm = LicenseManager(cfg)
        ai_ok = bool(lm.is_ai_enabled())
        st = lm.get_status()
        if not ai_ok:
            st["ai_enabled"] = False
            st.setdefault("mode", "FREE_STANDARD_CAMERA")
        if vision_tracker is not None:
            vision_tracker.ai_enabled = ai_ok
        if audio_detector is not None:
            audio_detector.ai_enabled = ai_ok
        return ai_ok, st

    def _require_pro_license(feature: str, cfg: dict = None):
        ai_ok, st = _sync_license_and_ai_state(cfg)
        if ai_ok:
            return None
        return JSONResponse(
            {
                "status": "pro_required",
                "mode": st.get("mode") or "FREE_STANDARD_CAMERA",
                "feature": feature,
                "error": (
                    "Đã kết thúc 14 ngày trải nghiệm đầy đủ. BabyGuard đang chạy Chế độ Camera Thường (Miễn phí vĩnh viễn). "
                    "Vui lòng nâng cấp BabyGuard AI Pro để sử dụng tính năng này."
                ),
                "error_en": (
                    "Your 14-day full experience has ended. BabyGuard is running in Free Standard Camera Mode (free forever). "
                    "Upgrade to BabyGuard AI Pro to unlock this feature."
                ),
            },
            status_code=403,
        )

    def _render_doctor_report_locked_html(is_en: bool = False) -> str:
        if is_en:
            title = "Free Standard Camera Mode — BabyGuard"
            heading = "14-Day Full Experience Has Ended"
            body = (
                "BabyGuard is currently running in <strong>Free Standard Camera Mode</strong>. "
                "Live camera viewing, Wi-Fi camera setup, and phone QR monitoring remain <strong>free forever</strong>. "
                "AI monitoring, daily storytelling, A4 pediatrician reports, lullabies, and two-way talkback require <strong>BabyGuard AI Pro</strong>."
            )
            btn = "← Back to Camera Dashboard"
        else:
            title = "Chế Độ Camera Thường (Miễn Phí) — BabyGuard"
            heading = "Đã Kết Thúc 14 Ngày Trải Nghiệm Đầy Đủ"
            body = (
                "BabyGuard hiện đang hoạt động ở <strong>Chế độ Camera Thường (Miễn phí vĩnh viễn)</strong>. "
                "Tính năng kết nối &amp; xem camera trực tiếp, quét QR trên điện thoại vẫn luôn <strong>miễn phí trọn đời</strong>. "
                "Các tính năng AI, kể chuyện hằng ngày, hồ sơ khám Nhi A4, nhạc ru và đàm thoại 2 chiều yêu cầu gói <strong>BabyGuard AI Pro</strong>."
            )
            btn = "← Quay lại màn hình Camera"
        return f"""<!DOCTYPE html>
<html lang="{'en' if is_en else 'vi'}">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{title}</title>
  <style>
    body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #09090b; color: #f4f4f5; display: flex; align-items: center; justify-content: center; min-height: 100vh; padding: 24px; }}
    .card {{ max-width: 520px; width: 100%; background: #18181b; border: 1px solid #27272a; border-radius: 20px; padding: 32px; box-shadow: 0 24px 64px rgba(0,0,0,0.45); text-align: center; }}
    .badge {{ display: inline-block; padding: 6px 12px; border-radius: 999px; background: rgba(245, 158, 11, 0.14); border: 1px solid rgba(245, 158, 11, 0.35); color: #fcd34d; font-size: 12px; font-weight: 700; margin-bottom: 16px; }}
    h1 {{ font-size: 22px; margin: 0 0 12px; line-height: 1.35; }}
    p {{ color: #d4d4d8; font-size: 14px; line-height: 1.65; margin: 0 0 24px; }}
    a.btn {{ display: inline-block; padding: 12px 22px; border-radius: 12px; background: #f4f4f5; color: #09090b; text-decoration: none; font-weight: 700; font-size: 14px; }}
    a.btn:hover {{ background: #e4e4e7; }}
  </style>
</head>
<body>
  <div class="card">
    <div class="badge">🔒 BabyGuard AI Pro</div>
    <h1>{heading}</h1>
    <p>{body}</p>
    <a class="btn" href="/">{btn}</a>
  </div>
</body>
</html>"""

    _sync_license_and_ai_state()
    ptz_controller = PTZController(load_config())
    vision_tracker.ptz_controller = ptz_controller
    threading.Thread(target=ptz_controller.probe_camera, daemon=True).start()

    def get_family_pin(cfg: dict) -> str:
        return str(cfg.get("family_pin", "888888")).strip()

    def get_access_key(cfg: dict) -> str:
        key = cfg.get("access_key", "")
        if not key:
            key = "bg_" + secrets.token_hex(16)
            cfg["access_key"] = key
            save_config(cfg)
        return str(key).strip()

    def generate_session_token(machine_id: str, pin: str) -> str:
        msg = f"BG_FAMILY_AUTH:{machine_id}:{pin}:{MASTER_SECRET.decode(errors='ignore')}".encode()
        return hmac.new(MASTER_SECRET, msg, hashlib.sha256).hexdigest()

    def is_local_request(request: Request) -> bool:
        """Kiểm tra request có thực sự bắt nguồn từ máy tính nội bộ / mạng WiFi gia đình hay không.
        Phải kiểm tra request.client.host thuộc IP nội bộ (127.0.0.1, ::1, 192.168.x.x, 10.x.x.x, 172.16-31.x.x)
        VÀ không có các header Cloudflare (cf-ray, cf-connecting-ip, x-forwarded-for)."""
        if request.headers.get("cf-ray") or request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for"):
            return False
        host = request.headers.get("host", "").lower()
        if "babyguard.site" in host or "trycloudflare.com" in host:
            return False
        client_ip = (request.client.host if request.client else "").strip()
        if not client_ip:
            return False
        if client_ip in ("127.0.0.1", "::1", "localhost"):
            return True
        if client_ip.startswith("192.168.") or client_ip.startswith("10."):
            return True
        if client_ip.startswith("172."):
            parts = client_ip.split(".")
            if len(parts) == 4 and parts[1].isdigit() and 16 <= int(parts[1]) <= 31:
                return True
        return False

    def is_request_authenticated(request: Request, cfg: dict) -> bool:
        if is_local_request(request):
            return True

        acc_key = get_access_key(cfg)

        # 1. Chìa khóa cookie tự động trên điện thoại (Không bao giờ phải nhập mật khẩu/mã PIN)
        auth_cookie = request.cookies.get("babyguard_auth", "")
        if auth_cookie and hmac.compare_digest(auth_cookie, acc_key):
            return True

        # 2. Chìa khóa tự động trong link Telegram (?k= hoặc ?key= hoặc ?token= hoặc ?auth=)
        q_key = (
            request.query_params.get("k", "")
            or request.query_params.get("key", "")
            or request.query_params.get("token", "")
            or request.query_params.get("auth", "")
        )
        if q_key and hmac.compare_digest(q_key, acc_key):
            return True

        # 3. Fallback phiên làm việc cũ (đã loại bỏ hoàn toàn kiểm tra Referer dễ bị giả mạo)
        pin = get_family_pin(cfg)
        mid = get_machine_fingerprint()
        expected_token = generate_session_token(mid, pin)

        auth_session = request.cookies.get("babyguard_family_session", "")
        if auth_session and hmac.compare_digest(auth_session, expected_token):
            return True

        auth_param = request.query_params.get("pin_token", "") or request.headers.get("X-Family-Token", "")
        if auth_param and hmac.compare_digest(auth_param, expected_token):
            return True

        q_pin = request.query_params.get("pin", "")
        if q_pin and q_pin == pin:
            return True

        return False

    @app.get("/api/auth/status")
    def get_auth_status(request: Request):
        cfg = load_config()
        authed = is_request_authenticated(request, cfg)
        host = request.headers.get("host", "").lower()
        client_ip = request.client.host if request.client else ""
        is_local = "localhost" in host or "127.0.0.1" in host or client_ip in ["127.0.0.1", "::1"]
        return {
            "authenticated": authed,
            "is_local": is_local,
            "has_pin_set": bool(cfg.get("family_pin"))
        }

    logs_dir = os.path.join(BASE_DIR, "logs")
    os.makedirs(logs_dir, exist_ok=True)
    security_audit_log_path = os.path.join(logs_dir, "security_audit.log")
    _pin_rate_limit_lock = threading.Lock()
    _pin_failed_attempts = {}  # ip -> list of failure timestamps
    _pin_locked_until = {}     # ip -> timestamp when lock expires

    def _get_client_ip_for_audit(request: Request) -> str:
        cf_ip = request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if cf_ip:
            return cf_ip
        return (request.client.host if request.client else "unknown").strip()

    def _write_security_audit_log(event_type: str, ip: str, detail: str):
        try:
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            line = f"[{ts}] [{event_type}] IP={ip} | {detail}\n"
            with open(security_audit_log_path, "a", encoding="utf-8") as f:
                f.write(line)
        except Exception as e:
            print(f"[SecurityAudit] Lỗi ghi log: {e}")

    def _check_pin_rate_limit(ip: str) -> tuple[bool, int]:
        now = time.time()
        with _pin_rate_limit_lock:
            locked_until = _pin_locked_until.get(ip, 0.0)
            if now < locked_until:
                return False, int(locked_until - now)
            return True, 0

    def _record_pin_failure(ip: str, endpoint_name: str) -> bool:
        now = time.time()
        with _pin_rate_limit_lock:
            attempts = [t for t in _pin_failed_attempts.get(ip, []) if (now - t) <= 60.0]
            attempts.append(now)
            _pin_failed_attempts[ip] = attempts
            if len(attempts) > 5:
                _pin_locked_until[ip] = now + 300.0
                _write_security_audit_log(
                    "PIN_BRUTEFORCE_LOCKED",
                    ip,
                    f"Nhập sai PIN {len(attempts)} lần trong 60s tại {endpoint_name}. Khóa IP 5 phút."
                )
                return True
            else:
                _write_security_audit_log(
                    "PIN_AUTH_FAILED",
                    ip,
                    f"Nhập sai PIN tại {endpoint_name} ({len(attempts)}/5 lần trong 60s)."
                )
                return False

    def _clear_pin_failures(ip: str):
        with _pin_rate_limit_lock:
            _pin_failed_attempts.pop(ip, None)
            _pin_locked_until.pop(ip, None)

    @app.post("/api/auth/verify-pin")
    async def verify_family_pin(request: Request):
        client_ip = _get_client_ip_for_audit(request)
        allowed, wait_sec = _check_pin_rate_limit(client_ip)
        if not allowed:
            return JSONResponse({
                "success": False,
                "message": f"Tạm khóa đăng nhập do nhập sai mã PIN quá 5 lần. Vui lòng thử lại sau {wait_sec} giây."
            }, status_code=429)

        try:
            body = await request.json()
        except Exception:
            body = {}
        entered_pin = str(body.get("pin", "")).strip()
        cfg = load_config()
        correct_pin = get_family_pin(cfg)

        if entered_pin and entered_pin == correct_pin:
            _clear_pin_failures(client_ip)
            mid = get_machine_fingerprint()
            token = generate_session_token(mid, correct_pin)
            response = JSONResponse({
                "success": True,
                "message": "Xác thực mã PIN bảo vệ gia đình thành công!",
                "token": token
            })
            response.set_cookie(
                key="babyguard_family_session",
                value=token,
                max_age=30 * 86400,
                httponly=True,
                samesite="lax"
            )
            return response
        else:
            locked = _record_pin_failure(client_ip, "/api/auth/verify-pin")
            if locked:
                return JSONResponse({
                    "success": False,
                    "message": "Tạm khóa 5 phút do nhập sai mã PIN quá 5 lần liên tiếp!"
                }, status_code=429)
            return JSONResponse({
                "success": False,
                "message": "Mã PIN bảo vệ không chính xác. Vui lòng thử lại!"
            }, status_code=401)

    @app.post("/api/auth/change-pin")
    async def change_family_pin(request: Request):
        client_ip = _get_client_ip_for_audit(request)
        allowed, wait_sec = _check_pin_rate_limit(client_ip)
        if not allowed:
            return JSONResponse({
                "success": False,
                "message": f"Tạm khóa do nhập sai mã PIN quá 5 lần. Vui lòng thử lại sau {wait_sec} giây."
            }, status_code=429)

        try:
            body = await request.json()
        except Exception:
            body = {}
        old_pin = str(body.get("old_pin", "")).strip()
        new_pin = str(body.get("new_pin", "")).strip()
        cfg = load_config()
        current_pin = get_family_pin(cfg)

        if old_pin != current_pin:
            locked = _record_pin_failure(client_ip, "/api/auth/change-pin")
            if locked:
                return JSONResponse({
                    "success": False,
                    "message": "Tạm khóa 5 phút do nhập sai mã PIN quá 5 lần liên tiếp!"
                }, status_code=429)
            return JSONResponse({"success": False, "message": "Mã PIN cũ không chính xác!"}, status_code=400)
        if len(new_pin) < 4 or len(new_pin) > 8 or not new_pin.isdigit():
            return JSONResponse({"success": False, "message": "Mã PIN mới phải gồm 4 đến 8 chữ số!"}, status_code=400)

        _clear_pin_failures(client_ip)
        cfg["family_pin"] = new_pin
        save_config(cfg)
        _write_security_audit_log("PIN_CHANGED", client_ip, "Đã đổi Mã PIN gia đình thành công.")
        return {"success": True, "message": "Đã đổi Mã PIN bảo vệ gia đình thành công!"}

    @app.api_route("/cam", methods=["GET", "HEAD"])
    @app.api_route("/station", methods=["GET", "HEAD"])
    @app.api_route("/station/{secret_key}", methods=["GET", "HEAD"])
    async def view_station_mode(request: Request, secret_key: str = None):
        """Chế độ Máy Trạm AI độc lập trên điện thoại (Phone Station Mode)."""
        # Nếu có tham số token/key/k -> Đây là link xem camera của ba mẹ từ Telegram/Web!
        q_key = request.query_params.get("key", "") or request.query_params.get("token", "") or request.query_params.get("k", "")
        if q_key:
            return await view_camera_live(request, secret_key=q_key)

        response = templates.TemplateResponse(
            request=request,
            name="station.html",
            context={}
        )
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        return response

    @app.api_route("/cam/{secret_key}", methods=["GET", "HEAD"])
    @app.api_route("/v/{secret_key}", methods=["GET", "HEAD"])
    @app.api_route("/watch", methods=["GET", "HEAD"])
    @app.api_route("/live", methods=["GET", "HEAD"])
    async def view_camera_live(request: Request, secret_key: str = None):
        cfg = load_config()
        acc_key = get_access_key(cfg)
        # Nếu vào /watch hoặc /live mà không có secret_key khớp -> bắt ghép nối
        is_matched = secret_key and secret_key == acc_key
        response = templates.TemplateResponse(
            request=request,
            name="index.html",
            context={"is_hub": True, "requires_pairing": not is_matched}
        )
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        if is_matched:
            response.set_cookie(
                key="babyguard_auth",
                value=acc_key,
                max_age=365 * 86400,
                httponly=True,
                samesite="lax"
            )
        return response

    @app.get("/app")
    @app.get("/setup")
    @app.get("/dashboard")
    @app.get("/control")
    async def view_app_dashboard(request: Request):
        """Cổng mở Giao diện Ứng dụng BabyGuard AI."""
        # Nếu là truy cập từ xa bên ngoài qua babyguard.site -> BẮT BUỘC GHÉP NỐI (requires_pairing = True)
        # để khách hàng không xem trộm camera nhà chủ máy chủ!
        is_local = is_local_request(request)
        is_authed = is_request_authenticated(request, load_config())
        needs_pairing = not (is_local or is_authed)

        cfg = load_config()
        acc_key = get_access_key(cfg)
        response = templates.TemplateResponse(
            request=request,
            name="index.html",
            context={"is_hub": is_local, "requires_pairing": needs_pairing}
        )
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        if is_local or is_authed:
            response.set_cookie(
                key="babyguard_auth",
                value=acc_key,
                max_age=365 * 86400,
                httponly=True,
                samesite="lax"
            )
        return response

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        raw_host = request.headers.get("host", "").lower().split(":")[0]
        landing_file = os.path.join(BASE_DIR, "docs", "index.html")

        # =========================================================================
        # 1. TÊN MIỀN BÁN HÀNG CÔNG KHAI: babyguard.site & www.babyguard.site
        # Nếu có tham số ?k= hoặc ?key= trên link gốc thì chuyển vào camera ngay,
        # còn nếu truy cập trang chủ babyguard.site bình thường thì hiển thị Landing Page bán hàng!
        # =========================================================================
        if raw_host in ("babyguard.site", "www.babyguard.site"):
            q_key = request.query_params.get("k", "") or request.query_params.get("key", "") or request.query_params.get("token", "")
            if q_key:
                cfg = load_config()
                acc_key = get_access_key(cfg)
                if hmac.compare_digest(q_key, acc_key):
                    response = templates.TemplateResponse(
                        request=request,
                        name="index.html",
                        context={"is_hub": True, "requires_pairing": False}
                    )
                    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
                    response.set_cookie(key="babyguard_auth", value=acc_key, max_age=365 * 86400, httponly=True, samesite="lax")
                    return response
            if os.path.exists(landing_file):
                return FileResponse(landing_file, media_type="text/html")
            return HTMLResponse("<h1>BabyGuard AI Official Website</h1>", status_code=200)

        # =========================================================================
        # 2. TRUY CẬP LOCALHOST HOẶC TÊN MIỀN CAMERA TỪ XA (cam.babyguard.site / trycloudflare.com)
        # Chỉ tự động tin cậy genuine localhost (127.0.0.1 / ::1 không qua proxy/tunnel).
        # Khách truy cập từ xa BẮT BUỘC phải xác thực qua /cam/{access_key} hoặc mã PIN gia đình!
        # =========================================================================
        cfg = load_config()
        acc_key = get_access_key(cfg)
        client_ip = (request.client.host if request.client else "").strip()
        has_proxy_headers = bool(
            request.headers.get("cf-ray")
            or request.headers.get("cf-connecting-ip")
            or request.headers.get("x-forwarded-for")
        )
        is_genuine_localhost = (
            not has_proxy_headers
            and "babyguard.site" not in raw_host
            and "trycloudflare.com" not in raw_host
            and client_ip in ("127.0.0.1", "::1", "localhost")
        )
        is_authed = is_genuine_localhost or is_request_authenticated(request, cfg)
        response = templates.TemplateResponse(
            request=request,
            name="index.html",
            context={"is_hub": is_genuine_localhost, "requires_pairing": not is_authed}
        )
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        if is_authed:
            response.set_cookie(
                key="babyguard_auth",
                value=acc_key,
                max_age=365 * 86400,
                httponly=True,
                samesite="lax"
            )
        return response

    @app.get("/manifest.json")
    async def get_manifest(request: Request, lang: str = ""):
        cfg = load_config()
        is_authed = is_request_authenticated(request, cfg)
        acc_key = get_access_key(cfg) if is_authed else ""
        start_url = f"/cam/{acc_key}?pwa=1" if acc_key else "/app?source=pwa"
        accept_lang = (lang or request.headers.get("accept-language", "")).lower()
        is_en = accept_lang.startswith("en") or (not accept_lang.startswith("vi") and cfg.get("language") == "en")
        manifest_data = {
            "name": "BabyGuard AI — Local Infant Safety & Sleep Monitor" if is_en else "BabyGuard AI — Giám Sát An Toàn & Giấc Ngủ Cho Bé",
            "short_name": "BabyGuard AI",
            "description": "100% On-Device AI Infant Safety, Contactless Breathing & Sleep Monitor" if is_en else "Trợ lý AI cục bộ giám sát an toàn và theo dõi giấc ngủ bé yêu 24/7",
            "start_url": start_url,
            "scope": "/",
            "display": "standalone",
            "background_color": "#09090B",
            "theme_color": "#09090B",
            "orientation": "portrait-primary",
            "icons": [
                {"src": "/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
                {"src": "/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
                {"src": "/static/icons/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}
            ],
            "categories": ["lifestyle", "utilities"]
        }
        return JSONResponse(manifest_data, media_type="application/manifest+json", headers={"Cache-Control": "no-store"})


    @app.get("/.well-known/assetlinks.json")
    async def get_assetlinks():
        assetlinks_file = os.path.join(static_dir, ".well-known", "assetlinks.json")
        if os.path.exists(assetlinks_file):
            return FileResponse(assetlinks_file, media_type="application/json")
        return JSONResponse({"status": "error", "message": "assetlinks.json not found"}, status_code=404)

    @app.get("/sw.js")
    async def get_service_worker():
        sw_file = os.path.join(static_dir, "sw.js")
        if os.path.exists(sw_file):
            return FileResponse(sw_file, media_type="application/javascript")
        return JSONResponse({"status": "error", "message": "sw.js not found"}, status_code=404)

    @app.api_route("/version.json", methods=["GET", "HEAD"])
    async def get_version_json_manifest():
        v_file = os.path.join(RESOURCE_DIR, "version.json")
        if os.path.exists(v_file):
            return FileResponse(
                v_file,
                media_type="application/json",
                headers={
                    "Cache-Control": "no-cache, no-store, must-revalidate",
                    "Access-Control-Allow-Origin": "*"
                }
            )
        return JSONResponse(
            {
                "version": "2.1.0",
                "name": "BabyGuard AI Commercial Edition",
                "official_domain": "https://babyguard.site",
                "download_url": "https://babyguard.site/#download"
            },
            headers={"Access-Control-Allow-Origin": "*"}
        )

    @app.api_route("/download/app.apk", methods=["GET", "HEAD"])
    async def download_apk():
        apk_path = os.path.join(static_dir, "BabyGuard_AI.apk")
        if not os.path.exists(apk_path):
            return JSONResponse({"status": "not_ready", "message": "File APK đang được chuẩn bị. Vui lòng thử lại sau giây lát!"}, status_code=404)
        return FileResponse(
            apk_path,
            media_type="application/vnd.android.package-archive",
            filename="BabyGuard_AI.apk",
            headers={
                "Content-Disposition": "attachment; filename=BabyGuard_AI.apk",
                "Cache-Control": "no-cache"
            }
        )

    @app.api_route("/download/app.aab", methods=["GET", "HEAD"])
    async def download_aab():
        aab_path = os.path.join(static_dir, "BabyGuard_AI.aab")
        if not os.path.exists(aab_path):
            return JSONResponse({"status": "not_ready", "message": "File AAB đang được chuẩn bị. Vui lòng thử lại sau giây lát!"}, status_code=404)
        return FileResponse(
            aab_path,
            media_type="application/octet-stream",
            filename="BabyGuard_AI.aab",
            headers={
                "Content-Disposition": "attachment; filename=BabyGuard_AI.aab",
                "Cache-Control": "no-cache"
            }
        )

    @app.api_route("/download/desktop-app", methods=["GET", "HEAD"])
    @app.api_route("/download/app.zip", methods=["GET", "HEAD"])
    @app.api_route("/download/BabyGuard_AI.zip", methods=["GET", "HEAD"])
    @app.api_route("/download/update.zip", methods=["GET", "HEAD"])
    async def download_desktop_app():
        candidates = [
            os.path.join(static_dir, "BabyGuard_AI_v2.0_Commercial.zip"),
            os.path.join(BASE_DIR, "dist", "BabyGuard_AI_v2.0_Commercial.zip"),
            os.path.join(static_dir, "BabyGuard_Windows.zip"),
            os.path.join(BASE_DIR, "dist", "BabyGuard_Windows.zip"),
            os.path.join(BASE_DIR, "BabyGuard_AI_v1.0_Commercial.zip"),
            os.path.join(os.path.dirname(BASE_DIR), "BabyGuard_AI_v1.0_Commercial.zip")
        ]
        for c in candidates:
            if os.path.exists(c):
                return FileResponse(
                    c,
                    media_type="application/zip",
                    filename="BabyGuard_AI_v2.0_Commercial.zip",
                    headers={
                        "Content-Disposition": "attachment; filename=BabyGuard_AI_v2.0_Commercial.zip",
                        "Cache-Control": "no-cache",
                        "X-Content-Type-Options": "nosniff"
                    }
                )
        return JSONResponse({"status": "not_ready", "message": "Gói cài đặt máy tính đang được chuẩn bị. Vui lòng tải lại sau giây lát!"}, status_code=404)

    @app.api_route("/download/windows-app", methods=["GET", "HEAD"])
    @app.api_route("/download/BabyGuard_Windows.zip", methods=["GET", "HEAD"])
    async def download_windows_app():
        candidates = [
            os.path.join(BASE_DIR, "docs", "download", "BabyGuard_Windows.zip"),
            os.path.join(static_dir, "BabyGuard_Windows.zip"),
            os.path.join(BASE_DIR, "dist", "BabyGuard_Windows.zip"),
            os.path.join(static_dir, "BabyGuard_AI_v2.0_Commercial.zip"),
            os.path.join(BASE_DIR, "dist", "BabyGuard_AI_v2.0_Commercial.zip")
        ]
        for c in candidates:
            if os.path.exists(c):
                return FileResponse(
                    c,
                    media_type="application/zip",
                    filename="BabyGuard_Windows.zip",
                    headers={
                        "Content-Disposition": "attachment; filename=BabyGuard_Windows.zip",
                        "Cache-Control": "no-cache",
                        "X-Content-Type-Options": "nosniff"
                    }
                )
        return JSONResponse({"status": "not_ready", "message": "Gói cài đặt Windows đang được chuẩn bị. Vui lòng thử lại sau giây lát!"}, status_code=404)

    @app.api_route("/download/mac-pkg", methods=["GET", "HEAD"])
    @app.api_route("/download/BabyGuard_Mac.pkg", methods=["GET", "HEAD"])
    async def download_mac_pkg():
        candidates = [
            os.path.join(BASE_DIR, "dist", "BabyGuard_Mac.pkg"),
            os.path.join(BASE_DIR, "docs", "download", "BabyGuard_Mac.pkg"),
            os.path.join(static_dir, "BabyGuard_Mac.pkg"),
            os.path.join(static_dir, "download", "BabyGuard_Mac.pkg")
        ]
        for c in candidates:
            if os.path.exists(c):
                return FileResponse(
                    c,
                    media_type="application/octet-stream",
                    filename="BabyGuard_Mac.pkg",
                    headers={
                        "Content-Disposition": "attachment; filename=BabyGuard_Mac.pkg",
                        "Cache-Control": "no-cache",
                        "X-Content-Type-Options": "nosniff"
                    }
                )
        return JSONResponse({"status": "not_ready", "message": "Bản cài đặt macOS PKG đang được chuẩn bị. Vui lòng thử lại sau giây lát!"}, status_code=404)

    @app.api_route("/download/mac-app", methods=["GET", "HEAD"])
    @app.api_route("/download/BabyGuard_Mac.dmg", methods=["GET", "HEAD"])
    @app.api_route("/download/BabyGuard_Mac.zip", methods=["GET", "HEAD"])
    async def download_mac_app(request: Request):
        req_path = request.url.path
        if req_path.endswith(".zip"):
            zip_candidates = [
                os.path.join(static_dir, "BabyGuard_Mac.zip"),
                os.path.join(BASE_DIR, "dist", "BabyGuard_Mac.zip")
            ]
            for c in zip_candidates:
                if os.path.exists(c):
                    return FileResponse(
                        c,
                        media_type="application/zip",
                        filename="BabyGuard_Mac.zip",
                        headers={
                            "Content-Disposition": "attachment; filename=BabyGuard_Mac.zip",
                            "Cache-Control": "no-cache",
                            "X-Content-Type-Options": "nosniff"
                        }
                    )
        # Ưu tiên DMG cho Mac (chuẩn Native macOS 1-Click) hoặc ZIP nếu không có
        candidates = [
            os.path.join(static_dir, "BabyGuard_Mac.dmg"),
            os.path.join(BASE_DIR, "dist", "BabyGuard_Mac.dmg"),
            os.path.join(static_dir, "BabyGuard_Mac.zip"),
            os.path.join(BASE_DIR, "dist", "BabyGuard_Mac.zip")
        ]
        for c in candidates:
            if os.path.exists(c):
                fname = os.path.basename(c)
                mtype = "application/x-apple-diskimage" if fname.endswith(".dmg") else "application/zip"
                return FileResponse(
                    c,
                    media_type=mtype,
                    filename=fname,
                    headers={
                        "Content-Disposition": f"attachment; filename={fname}",
                        "Cache-Control": "no-cache",
                        "X-Content-Type-Options": "nosniff"
                    }
                )
        return JSONResponse({"status": "not_ready", "message": "Gói cài đặt MacBook đang được chuẩn bị. Vui lòng thử lại sau giây lát!"}, status_code=404)

    @app.get("/install-mac")
    @app.get("/install.sh")
    async def install_mac_script():
        script = """#!/bin/bash
set -e
echo "=========================================================="
echo "🍼 CÀI ĐẶT TỰ ĐỘNG BABYGUARD AI CHO MACOS (1-CLICK NATIVE)"
echo "=========================================================="
TARGET_DIR="/Applications"
DEST_APP="$TARGET_DIR/BabyGuard AI.app"
RUNTIME_DIR="$HOME/BabyGuard_AI"
TEMP_ZIP="/tmp/BabyGuard_Mac.zip"

# Gỡ bỏ cờ cách ly cho mọi file BabyGuard trong thư mục Downloads (nếu có)
xattr -cr "$HOME/Downloads/BabyGuard"* 2>/dev/null || true

echo "⬇️ Đang tải BabyGuard AI từ https://babyguard.site..."
curl -fsSL -o "$TEMP_ZIP" "https://babyguard.site/download/BabyGuard_Mac.zip"

echo "📦 Đang cài đặt vào Thư mục Ứng dụng (/Applications)..."
rm -rf "/tmp/bg_mac_extract"
mkdir -p "/tmp/bg_mac_extract"
unzip -q -o "$TEMP_ZIP" -d "/tmp/bg_mac_extract"
rm -f "$TEMP_ZIP"

if [ -d "$DEST_APP" ]; then
    rm -rf "$DEST_APP"
fi
cp -R "/tmp/bg_mac_extract/BabyGuard AI.app" "$DEST_APP"
rm -rf "/tmp/bg_mac_extract"

echo "🛡️ Đang gỡ bỏ hoàn toàn cờ cách ly macOS Gatekeeper (Chống báo lỗi Thùng rác)..."
xattr -cr "$DEST_APP" 2>/dev/null || true
xattr -dr com.apple.quarantine "$DEST_APP" 2>/dev/null || true
chmod +x "$DEST_APP/Contents/MacOS/BabyGuard AI" 2>/dev/null || true
chmod +x "$DEST_APP/Contents/Resources/start.sh" "$DEST_APP/Contents/Resources/stop.sh" 2>/dev/null || true
codesign --force --deep -s - "$DEST_APP" 2>/dev/null || true

echo "🎉 Cài đặt hoàn tất! Đang khởi chạy BabyGuard AI..."
open "$DEST_APP"
"""
        return PlainTextResponse(script, media_type="text/plain; charset=utf-8")

    @app.get("/install-win.ps1")
    async def install_win_script():
        script = """Write-Host "==========================================================" -ForegroundColor Green
Write-Host "🍼 CÀI ĐẶT TỰ ĐỘNG BABYGUARD AI CHO WINDOWS (1-CLICK)" -ForegroundColor Green
Write-Host "==========================================================" -ForegroundColor Green
$destDir = "$env:LOCALAPPDATA\\BabyGuard_Windows"
$zipPath = "$env:TEMP\\BabyGuard_Windows.zip"

Write-Host "⬇️ Đang tải BabyGuard AI từ máy chủ https://babyguard.site..." -ForegroundColor Cyan
Invoke-WebRequest -Uri "https://babyguard.site/download/BabyGuard_Windows.zip" -OutFile $zipPath

Write-Host "📦 Đang giải nén cài đặt..." -ForegroundColor Cyan
if (Test-Path $destDir) { Remove-Item -Recurse -Force $destDir }
Expand-Archive -Path $zipPath -DestinationPath $env:LOCALAPPDATA -Force
Remove-Item -Force $zipPath

Write-Host "🛡️ Gỡ bỏ cờ bảo mật SmartScreen..." -ForegroundColor Cyan
Get-ChildItem -Path "$destDir" -Recurse | Unblock-File -ErrorAction SilentlyContinue

Write-Host "📌 Đang tạo lối tắt Desktop..." -ForegroundColor Cyan
$wsh = New-Object -ComObject WScript.Shell
$shortcut = $wsh.CreateShortcut("$env:USERPROFILE\\Desktop\\BabyGuard AI.lnk")
$shortcut.TargetPath = "$destDir\\BabyGuard AI.bat"
$shortcut.WorkingDirectory = "$destDir"
$shortcut.Save()

Write-Host "🎉 Cài đặt thành công! Đang khởi động BabyGuard AI..." -ForegroundColor Green
Start-Process "$destDir\\BabyGuard AI.bat"
"""
        return PlainTextResponse(script, media_type="text/plain; charset=utf-8")

    @app.get("/landing", response_class=HTMLResponse)
    @app.get("/huong-dan", response_class=HTMLResponse)
    @app.get("/guide", response_class=HTMLResponse)
    async def landing_and_guide_page(request: Request):
        doc_path = os.path.join(BASE_DIR, "docs", "index.html")
        if os.path.exists(doc_path):
            return FileResponse(doc_path, media_type="text/html")
        return templates.TemplateResponse(request=request, name="index.html")

    @app.api_route("/policy", methods=["GET", "HEAD"], response_class=HTMLResponse)
    @app.api_route("/privacy", methods=["GET", "HEAD"], response_class=HTMLResponse)
    @app.api_route("/terms", methods=["GET", "HEAD"], response_class=HTMLResponse)
    @app.api_route("/disclaimer", methods=["GET", "HEAD"], response_class=HTMLResponse)
    @app.api_route("/chinh-sach", methods=["GET", "HEAD"], response_class=HTMLResponse)
    async def policy_and_terms_page(request: Request):
        policy_path = os.path.join(BASE_DIR, "docs", "policy.html")
        if os.path.exists(policy_path):
            return FileResponse(policy_path, media_type="text/html")
        doc_path = os.path.join(BASE_DIR, "docs", "index.html")
        if os.path.exists(doc_path):
            return FileResponse(doc_path, media_type="text/html")
        return templates.TemplateResponse(request=request, name="index.html")

    @app.get("/api/app-info")
    async def get_app_info():
        apk_path = os.path.join(static_dir, "BabyGuard_AI.apk")
        aab_path = os.path.join(static_dir, "BabyGuard_AI.aab")
        has_apk = os.path.exists(apk_path)
        has_aab = os.path.exists(aab_path)
        apk_size_mb = round(os.path.getsize(apk_path) / (1024 * 1024), 2) if has_apk else 0
        aab_size_mb = round(os.path.getsize(aab_path) / (1024 * 1024), 2) if has_aab else 0
        tunnel_url = ""
        if tunnel_manager and hasattr(tunnel_manager, "get_url"):
            tunnel_url = tunnel_manager.get_url() or ""
        return {
            "app_name": "BabyGuard AI",
            "version": "1.0.0",
            "package_id": "vn.babyguard.ai",
            "has_apk": has_apk,
            "apk_size_mb": apk_size_mb,
            "download_url": "/download/app.apk",
            "has_aab": has_aab,
            "aab_size_mb": aab_size_mb,
            "aab_download_url": "/download/app.aab",
            "tunnel_url": tunnel_url
        }

    @app.get("/api/pairing-info")
    async def get_pairing_info(request: Request):
        """Trả về thông tin kết nối và đường dẫn mã QR ghép nối cho điện thoại của ba mẹ."""
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        acc_key = get_access_key(cfg)
        port = cfg.get("web_port", 8080)

        # Lấy địa chỉ IP mạng nội bộ WiFi thực tế
        primary_ip = "127.0.0.1"
        try:
            import socket
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            primary_ip = s.getsockname()[0]
            s.close()
        except Exception:
            pass

        # Lấy link Cloudflare Tunnel xem từ xa ngoài WiFi nếu có
        remote_url = cfg.get("remote_access_url", "")
        if tunnel_manager and hasattr(tunnel_manager, "current_url") and tunnel_manager.current_url:
            remote_url = tunnel_manager.current_url
        elif tunnel_manager and hasattr(tunnel_manager, "get_url"):
            t_url = tunnel_manager.get_url()
            if t_url:
                remote_url = t_url

        if remote_url in ("https://babyguard.site", "http://babyguard.site"):
            remote_url = "https://cam.babyguard.site"

        local_pair_url = f"http://{primary_ip}:{port}/cam/{acc_key}"
        remote_pair_url = f"{remote_url.rstrip('/')}/cam/{acc_key}" if remote_url else ""

        return {
            "success": True,
            "baby_name": cfg.get("baby_name", "Bé Yêu"),
            "access_key": acc_key,
            "local_ip": primary_ip,
            "local_port": port,
            "local_pair_url": local_pair_url,
            "remote_pair_url": remote_pair_url,
            "has_remote": bool(remote_pair_url),
            "active_pair_url": remote_pair_url if remote_pair_url else local_pair_url
        }

    def generate_frames(annotated: bool = True):
        last_good_bytes = None
        last_sent_seq = -1
        last_send_ts = 0.0
        consecutive_errors = 0
        while True:
            try:
                now_t = time.time()
                if hasattr(vision_tracker, "get_latest_jpeg"):
                    seq, jpg_bytes = vision_tracker.get_latest_jpeg(annotated=annotated, quality=80)
                    if jpg_bytes is not None:
                        last_good_bytes = jpg_bytes
                        consecutive_errors = 0
                        # Chỉ gửi khi có frame mới thực sự (hoặc heartbeat 1.0s giữ kết nối)
                        if seq != last_sent_seq or (now_t - last_send_ts) >= 1.0:
                            last_sent_seq = seq
                            last_send_ts = now_t
                            yield (b"--frame\r\n"
                                   b"Content-Type: image/jpeg\r\n\r\n" + last_good_bytes + b"\r\n")
                        time.sleep(1.0 / 20.0)
                        continue
                else:
                    frame = vision_tracker.get_latest_frame(annotated=annotated)
                    if frame is not None and frame.size > 0:
                        ret, buffer = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
                        if ret:
                            last_good_bytes = buffer.tobytes()
                            consecutive_errors = 0

                if last_good_bytes is None:
                    placeholder = vision_tracker._make_disconnected_frame("Đang kết nối camera...") if hasattr(vision_tracker, "_make_disconnected_frame") else None
                    if placeholder is not None:
                        ret, buffer = cv2.imencode(".jpg", placeholder, [cv2.IMWRITE_JPEG_QUALITY, 75])
                        if ret:
                            last_good_bytes = buffer.tobytes()

                if last_good_bytes is not None:
                    last_send_ts = now_t
                    yield (b"--frame\r\n"
                           b"Content-Type: image/jpeg\r\n\r\n" + last_good_bytes + b"\r\n")
                
                time.sleep(1.0 / 20.0)
            except (GeneratorExit, BrokenPipeError, ConnectionResetError):
                break
            except Exception:
                consecutive_errors += 1
                if consecutive_errors > 100:
                    break
                time.sleep(0.05)

    @app.get("/video_feed")
    def video_feed(request: Request, annotated: bool = True):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"status": "forbidden", "message": "Yêu cầu mã PIN bảo vệ gia đình để truy cập camera phòng ngủ."}, status_code=401)
        return StreamingResponse(
            generate_frames(annotated=annotated),
            media_type="multipart/x-mixed-replace; boundary=frame",
            headers={
                "Cache-Control": "no-cache, no-store, must-revalidate, max-age=0",
                "Pragma": "no-cache",
                "Expires": "0",
                "X-Accel-Buffering": "no"
            }
        )

    @app.get("/api/current_frame.jpg")
    def get_current_frame_jpg(request: Request):
        """Lấy 1 khung hình JPEG tức thì phục vụ watchdog kiểm tra luồng và fallback chống đen màn hình."""
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"status": "forbidden", "message": "Yêu cầu mã PIN bảo vệ gia đình để truy cập camera phòng ngủ."}, status_code=401)
        from fastapi import Response
        if hasattr(vision_tracker, "get_latest_jpeg"):
            _, jpg_bytes = vision_tracker.get_latest_jpeg(annotated=True, quality=80)
            if jpg_bytes is not None:
                return Response(
                    content=jpg_bytes,
                    media_type="image/jpeg",
                    headers={"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache", "Expires": "0"}
                )
        frame = vision_tracker.get_latest_frame(annotated=True)
        if frame is None or frame.size == 0:
            frame = vision_tracker._make_disconnected_frame() if hasattr(vision_tracker, "_make_disconnected_frame") else None
        if frame is not None and frame.size > 0:
            ret, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
            if ret:
                return Response(
                    content=buf.tobytes(),
                    media_type="image/jpeg",
                    headers={"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache", "Expires": "0"}
                )
        return Response(content=b"", media_type="image/jpeg")

    @app.get("/audio_feed")
    @app.get("/api/audio_feed")
    def audio_feed(request: Request):
        """Phát luồng âm thanh phòng bé thời gian thực qua Web Audio (WAV 16kHz mono)."""
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"status": "forbidden", "message": "Yêu cầu mã PIN bảo vệ gia đình để nghe âm thanh phòng ngủ."}, status_code=401)
        def generate_wav_stream():
            import struct
            header = bytearray(44)
            header[0:4] = b'RIFF'
            struct.pack_into('<I', header, 4, 0x7FFFFFFF)
            header[8:12] = b'WAVE'
            header[12:16] = b'fmt '
            struct.pack_into('<I', header, 16, 16)
            struct.pack_into('<H', header, 20, 1)
            struct.pack_into('<H', header, 22, 1)
            struct.pack_into('<I', header, 24, 16000)
            struct.pack_into('<I', header, 28, 32000)
            struct.pack_into('<H', header, 32, 2)
            struct.pack_into('<H', header, 34, 16)
            header[36:40] = b'data'
            struct.pack_into('<I', header, 40, 0x7FFFFFFF)
            yield bytes(header)

            if not hasattr(audio_detector, "subscribe_audio"):
                return

            q = audio_detector.subscribe_audio()
            try:
                while True:
                    try:
                        chunk = q.get(timeout=2.0)
                        yield chunk
                    except Exception:
                        yield b'\x00' * 320
            finally:
                if hasattr(audio_detector, "unsubscribe_audio"):
                    audio_detector.unsubscribe_audio(q)

        return StreamingResponse(
            generate_wav_stream(),
            media_type="audio/wav",
            headers={
                "Cache-Control": "no-cache, no-store, must-revalidate",
                "Pragma": "no-cache",
                "Expires": "0"
            }
        )

    @app.get("/api/status")
    def api_status(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        ai_ok, lic_st = _sync_license_and_ai_state(cfg)
        vis_st = vision_tracker.get_status()
        aud_st = audio_detector.get_status()
        sleep_st = sleep_tracker.get_summary(
            adult_holding=vis_st.get("adult_holding", False),
            is_crying=aud_st.get("is_crying", False)
        )
        t_url = cfg.get("remote_access_url", "")
        tunnel_info = tunnel_manager.get_status() if tunnel_manager else {"active": bool(t_url), "url": t_url, "type": "config"}
        if not tunnel_info.get("url") and t_url:
            tunnel_info["url"] = t_url
            tunnel_info["active"] = True

        vaccine_summary = {}
        if vaccine_tracker:
            b_date = cfg.get("baby_birth_date", "2026-09-05")
            v_sched = vaccine_tracker.get_schedule(b_date)
            vaccine_summary = {
                "has_urgent_due": v_sched.get("has_urgent_due", False),
                "due_count": len(v_sched.get("due_or_overdue_vaccines", [])),
                "items": v_sched.get("due_or_overdue_vaccines", [])[:3],
                "next_milestone_name": v_sched.get("next_due_milestone", {}).get("name", "") if v_sched.get("next_due_milestone") else "",
                "next_due_date": v_sched.get("next_due_milestone", {}).get("due_date", "") if v_sched.get("next_due_milestone") else ""
            }

        return {
            "vision": vis_st,
            "audio": aud_st,
            "music": music_player.get_status(),
            "sleep": sleep_st,
            "gemini": gemini_verifier.get_status() if gemini_verifier else {},
            "tunnel": tunnel_info,
            "vaccine_alert": vaccine_summary,
            "license": {
                "ai_enabled": ai_ok,
                "mode": lic_st.get("mode", "AI_PRO_TRIAL" if ai_ok else "FREE_STANDARD_CAMERA"),
                "status": lic_st.get("status", "trial"),
            },
            "baby_profile": {
                "name": cfg.get("baby_name", "Bé Siu"),
                "age_months": cfg.get("baby_age_months", 3),
                "setup_completed": cfg.get("setup_completed", False)
            }
        }

    @app.get("/api/system/version")
    def get_system_version():
        v_file = os.path.join(RESOURCE_DIR, "version.json")
        if os.path.exists(v_file):
            try:
                with open(v_file, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return {"version": "2.1.0", "status": "latest", "name": "BabyGuard AI Commercial Edition"}

    @app.get("/api/system/check_update")
    def check_system_update():
        local_info = {"version": "2.1.0"}
        v_file = os.path.join(RESOURCE_DIR, "version.json")
        if os.path.exists(v_file):
            try:
                with open(v_file, "r", encoding="utf-8") as f:
                    local_info = json.load(f)
            except Exception:
                pass

        current_v = local_info.get("version", "2.1.0")
        remote_info = None
        has_update = False

        endpoints = [
            "https://babyguard.site/version.json",
            "https://cam.babyguard.site/version.json",
            "https://raw.githubusercontent.com/nvtthanh11/Babyguard/main/version.json"
        ]
        for ep in endpoints:
            try:
                resp = requests.get(ep, timeout=4)
                if resp.status_code == 200:
                    remote_info = resp.json()
                    remote_v = remote_info.get("version", current_v)

                    def to_tuple(v):
                        return tuple(int(x) for x in str(v).replace("v", "").split(".") if x.isdigit())

                    if to_tuple(remote_v) > to_tuple(current_v):
                        has_update = True
                    break
            except Exception as e:
                continue

        return {
            "has_update": has_update,
            "current_version": current_v,
            "latest_version": remote_info.get("version", current_v) if remote_info else current_v,
            "release_date": remote_info.get("release_date", "") if remote_info else "",
            "features": remote_info.get("features", []) if remote_info else [],
            "download_url": (__import__("auto_updater").select_platform_installer_url(remote_info) if remote_info else "https://babyguard.site/#download")
        }

    @app.post("/api/system/perform_update")
    def perform_system_update(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        from auto_updater import AutoUpdateWorker, select_platform_installer_url
        worker = AutoUpdateWorker(base_dir=BASE_DIR, alert_manager=alert_manager)
        remote_info = worker.fetch_remote_manifest() or {}
        ok, msg = worker.apply_update(remote_info)
        return {
            "success": ok,
            "method": "installer",
            "message": msg,
            "download_url": select_platform_installer_url(remote_info),
        }


    @app.get("/api/tunnel-status")
    def get_tunnel_status():
        cfg = load_config()
        t_url = cfg.get("remote_access_url", "")
        if tunnel_manager is not None:
            st = tunnel_manager.get_status()
            if not st.get("url") and t_url:
                st["url"] = t_url
                st["active"] = True
            return st
        return {"active": bool(t_url), "url": t_url, "type": "config"}

    @app.post("/api/tunnel/restart")
    def restart_tunnel(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        if tunnel_manager is None:
            return {"success": False, "error": "Chưa kích hoạt Tunnel Manager"}
        new_url = tunnel_manager.restart()
        if new_url:
            alert_manager.update_config({"remote_access_url": new_url})
            return {"success": True, "url": new_url}
        return {"success": False, "error": "Không thể lấy link mới lúc này"}

    @app.get("/api/events")
    def api_events(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        return alert_manager.get_events()

    @app.get("/api/snapshots/{filename:path}")
    def get_snapshot(request: Request, filename: str):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        clean_fn = filename.replace("\\", "/").lstrip("/")
        file_path = os.path.join(snapshots_dir, clean_fn)
        real_snapshots_dir = os.path.realpath(snapshots_dir)
        if not os.path.realpath(file_path).startswith(real_snapshots_dir):
            return JSONResponse({"error": "Invalid path"}, status_code=403)
        if not os.path.exists(file_path):
            base = os.path.basename(clean_fn)
            cand = glob.glob(os.path.join(snapshots_dir, "**", base), recursive=True)
            if cand:
                file_path = cand[0]
        if os.path.exists(file_path) and os.path.realpath(file_path).startswith(real_snapshots_dir):
            return FileResponse(file_path)
        return JSONResponse({"error": "File not found"}, status_code=404)

    @app.get("/api/recordings")
    def api_recordings(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        return video_recorder.get_recordings()

    @app.get("/api/recordings/{filename:path}")
    def get_recording_file(request: Request, filename: str):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        clean_fn = filename.replace("\\", "/").lstrip("/")
        file_path = os.path.join(recordings_dir, clean_fn)
        real_recordings_dir = os.path.realpath(recordings_dir)
        if not os.path.realpath(file_path).startswith(real_recordings_dir):
            return JSONResponse({"error": "Invalid path"}, status_code=403)
        if not os.path.exists(file_path):
            base = os.path.basename(clean_fn)
            cand = glob.glob(os.path.join(recordings_dir, "**", base), recursive=True)
            if cand:
                file_path = cand[0]
        if os.path.exists(file_path) and os.path.realpath(file_path).startswith(real_recordings_dir):
            media_type = "video/mp4" if filename.endswith(".mp4") else "image/jpeg"
            return FileResponse(file_path, media_type=media_type)
        return JSONResponse({"error": "File not found"}, status_code=404)

    # --- TWO-WAY AUDIO TALKBACK ---
    @app.post("/api/talkback")
    async def talkback(request: Request, audio_file: UploadFile = File(...)):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        pro_err = _require_pro_license("talkback", cfg)
        if pro_err:
            return pro_err
        try:
            import tempfile
            ts = int(time.time() * 1000)
            tmp_dir = tempfile.gettempdir()
            temp_in = os.path.join(tmp_dir, f"talkback_in_{ts}.webm")
            temp_out = os.path.join(tmp_dir, f"talkback_out_{ts}.wav")

            content = await audio_file.read()
            with open(temp_in, "wb") as f:
                f.write(content)

            ffmpeg_bin = "/opt/homebrew/bin/ffmpeg" if os.path.exists("/opt/homebrew/bin/ffmpeg") else (shutil.which("ffmpeg") or "ffmpeg")
            subprocess.run([
                ffmpeg_bin, "-y", "-i", temp_in,
                "-ar", "44100", "-ac", "2", temp_out
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

            def _play():
                try:
                    if sys.platform == "darwin":
                        subprocess.run(["afplay", temp_out], check=False)
                    elif sys.platform == "win32":
                        import winsound
                        winsound.PlaySound(temp_out, winsound.SND_FILENAME)
                finally:
                    for p in (temp_in, temp_out):
                        if os.path.exists(p):
                            try: os.remove(p)
                            except: pass

            threading.Thread(target=_play, daemon=True).start()
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    # --- WHITE NOISE & INSTRUMENTAL LULLABY PLAYER APIS (CLOSED-LOOP MIC CALIBRATION) ---
    @app.get("/api/music/list")
    def get_music_list(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        return music_player.get_playlist()

    class PlayMusicRequest(BaseModel):
        filename: str = "Tieng_on_trang_White_Noise.wav"
        loop: bool = True
        volume: Optional[float] = None
        adaptive_mic: Optional[bool] = None

    @app.post("/api/music/play")
    def play_music(request: Request, req: PlayMusicRequest):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        pro_err = _require_pro_license("lullaby", cfg)
        if pro_err:
            return pro_err
        cfg["selected_lullaby"] = req.filename
        if req.volume is not None:
            cfg["lullaby_max_volume"] = float(req.volume)
        if req.adaptive_mic is not None:
            cfg["lullaby_adaptive_mic"] = bool(req.adaptive_mic)
        save_config(cfg)
        success = music_player.play_track(
            req.filename, loop=req.loop, volume=req.volume, adaptive_mic=req.adaptive_mic
        )
        return {"success": success, "status": music_player.get_status()}

    class MusicConfigRequest(BaseModel):
        max_volume_pct: Optional[int] = None
        target_mic_pct: Optional[int] = None
        adaptive_mic_mode: Optional[bool] = None
        selected_lullaby: Optional[str] = None

    @app.post("/api/music/config")
    def update_music_config(request: Request, req: MusicConfigRequest):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        max_vol = None
        if req.max_volume_pct is not None:
            max_vol = max(0.05, min(1.0, float(req.max_volume_pct) / 100.0))
            cfg["lullaby_max_volume"] = round(max_vol, 2)
        if req.target_mic_pct is not None:
            cfg["lullaby_target_mic_pct"] = int(req.target_mic_pct)
        if req.adaptive_mic_mode is not None:
            cfg["lullaby_adaptive_mic"] = bool(req.adaptive_mic_mode)
        if req.selected_lullaby:
            cfg["selected_lullaby"] = req.selected_lullaby
        save_config(cfg)
        music_player.configure_adaptive(
            max_volume=max_vol,
            adaptive_mic_mode=req.adaptive_mic_mode,
            target_mic_pct=req.target_mic_pct,
            selected_track=req.selected_lullaby
        )
        return {"success": True, "status": music_player.get_status()}

    @app.post("/api/music/stop")
    def stop_music(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        music_player.stop()
        return {"success": True, "status": music_player.get_status()}

    @app.post("/api/music/upload")
    async def upload_music(request: Request, files: list[UploadFile] = File(None), file: UploadFile = File(None)):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        uploaded = []
        all_files = []
        if files:
            all_files.extend(files)
        if file:
            all_files.append(file)
        real_music_dir = os.path.realpath(music_dir)
        for f in all_files:
            if not f.filename:
                continue
            safe_name = os.path.basename(f.filename).replace(" ", "_")
            dest = os.path.join(music_dir, safe_name)
            if not os.path.realpath(dest).startswith(real_music_dir):
                continue
            content = await f.read()
            with open(dest, "wb") as fp:
                fp.write(content)
            uploaded.append(safe_name)
        return {"success": True, "uploaded": uploaded, "playlist": music_player.get_playlist()}

    @app.delete("/api/music/{filename}")
    def delete_music(request: Request, filename: str):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        safe_fn = os.path.basename(filename)
        file_path = os.path.join(music_dir, safe_fn)
        if not os.path.realpath(file_path).startswith(os.path.realpath(music_dir)):
            return JSONResponse({"error": "Invalid path"}, status_code=403)
        success = music_player.delete_track(safe_fn)
        return {"success": success, "playlist": music_player.get_playlist()}

    # --- SLEEP ANALYTICS & MORNING 07:00 PEDIATRIC AI REPORT APIS ---
    _ai_sleep_State = {"generating": False, "last_auto_date": ""}

    def _extract_vaccine_context(b_date: str) -> dict:
        """Trích xuất trạng thái tiêm chủng có cấu trúc (mũi đến hạn/quá hạn & mũi vừa tiêm trong 72h)."""
        if not vaccine_tracker:
            return {"due_or_overdue_vaccines": [], "has_urgent_due": False, "recently_injected_vaccines": []}
        try:
            from datetime import date as _date
            sched = vaccine_tracker.get_schedule(b_date)
            recent = []
            today_d = _date.today()
            for ms in sched.get("milestones", []):
                for v in ms.get("vaccines", []):
                    if v.get("completed") and v.get("injected_date"):
                        try:
                            inj_d = datetime.strptime(str(v["injected_date"])[:10], "%Y-%m-%d").date()
                            if 0 <= (today_d - inj_d).days <= 3:
                                recent.append(v)
                        except Exception:
                            pass
            return {
                "due_or_overdue_vaccines": sched.get("due_or_overdue_vaccines", []),
                "has_urgent_due": bool(sched.get("has_urgent_due", False)),
                "recently_injected_vaccines": recent,
                "next_due_milestone": sched.get("next_due_milestone"),
            }
        except Exception as ve:
            print(f"[WebServer] Lỗi trích xuất vaccine_context: {ve}")
            return {"due_or_overdue_vaccines": [], "has_urgent_due": False, "recently_injected_vaccines": []}

    def _enrich_summary_with_health_metrics(summary_dict: dict, use_completed_cycle: bool = False) -> dict:
        import baby_profile
        cfg = load_config()
        b_date = cfg.get("baby_birth_date", "2026-09-29")
        gender = cfg.get("baby_gender", "boy")
        age_profile = baby_profile.calculate_exact_age_profile(b_date)

        summary_dict["baby_name"] = cfg.get("baby_name", "Bé")
        summary_dict["age_display"] = age_profile["age_display"]
        summary_dict["age_stage"] = age_profile["age_stage"]
        summary_dict["age_info"] = age_profile

        growth_eval = growth_tracker.evaluate_growth(b_date, gender)
        if growth_eval.get("has_data") and growth_eval.get("latest_record"):
            summary_dict["growth_data"] = {
                "weight_kg": growth_eval["latest_record"].get("weight_kg"),
                "height_cm": growth_eval["latest_record"].get("height_cm"),
                "weight_status": growth_eval.get("weight_status"),
                "length_status": growth_eval.get("length_status"),
                "growth_velocity": growth_eval.get("growth_velocity"),
            }

        # Xác định chu kỳ 24h đồng nhất (khi chạy lúc 07:00 sáng hoặc vừa lật ngày mới -> dùng trọn vẹn chu kỳ hôm qua)
        hist = summary_dict.get("daily_history", [])
        cur_tracked = float(summary_dict.get("total_sleep_today_hours", 0.0)) + float(summary_dict.get("total_awake_today_hours", 0.0))
        prev_day = hist[0] if (hist and len(hist) > 0) else None
        should_use_prev = (
            prev_day is not None
            and (use_completed_cycle or (cur_tracked < 2.5 and float(prev_day.get("total_sleep_hours", 0.0)) > 1.0))
        )

        if should_use_prev:
            target_cycle_date = prev_day.get("date")
            summary_dict["is_completed_24h_cycle"] = True
            summary_dict["report_cycle_date"] = target_cycle_date
            summary_dict["total_sleep_today_hours"] = float(prev_day.get("total_sleep_hours", summary_dict.get("total_sleep_today_hours", 0.0)))
            summary_dict["total_awake_today_hours"] = float(prev_day.get("total_awake_hours", summary_dict.get("total_awake_today_hours", 0.0)))
            summary_dict["longest_nap_minutes"] = float(prev_day.get("longest_nap_minutes", summary_dict.get("longest_nap_minutes", 0.0)))
            summary_dict["sleep_score"] = int(prev_day.get("sleep_score", summary_dict.get("sleep_score", 85)))
            if prev_day.get("head_orientation") and prev_day["head_orientation"].get("has_data"):
                summary_dict["head_orientation"] = prev_day["head_orientation"]
            if prev_day.get("tummy_time_minutes") is not None:
                tt = dict(summary_dict.get("tummy_time") or {})
                tt["total_minutes"] = float(prev_day.get("tummy_time_minutes", 0.0))
                summary_dict["tummy_time"] = tt
        else:
            target_cycle_date = summary_dict.get("today_date")
            summary_dict["is_completed_24h_cycle"] = False
            summary_dict["report_cycle_date"] = target_cycle_date

        # Lấy thống kê sự kiện đồng nhất 100% theo đúng target_cycle_date
        daily_counts = alert_manager.get_daily_event_counts(target_cycle_date) if alert_manager else {}
        delta_summary = {}
        if hasattr(sleep_tracker, "get_health_cluster_summary"):
            delta_summary = sleep_tracker.get_health_cluster_summary(target_cycle_date)
            summary_dict["delta_summary"] = delta_summary

        delta_tots = delta_summary.get("daily_totals", {}) if delta_summary else {}
        prev_src = prev_day if should_use_prev else {}
        summary_dict["whimper_count"] = max(int(daily_counts.get("whimper_count", 0)), int(delta_tots.get("whimper_count", 0)), int(prev_src.get("whimper_count", 0)))
        summary_dict["crying_count"] = max(int(daily_counts.get("crying_count", 0)), int(delta_tots.get("crying_count", 0)), int(prev_src.get("crying_count", 0)))
        summary_dict["cough_count"] = max(int(daily_counts.get("cough_count", 0)), int(delta_tots.get("cough_count", 0)), int(prev_src.get("cough_count", 0)))
        summary_dict["choke_risk_count"] = max(int(daily_counts.get("choke_risk_count", 0)), int(delta_tots.get("choke_risk_count", 0)), int(prev_src.get("choke_risk_count", 0)))
        summary_dict["spit_up_count"] = max(int(daily_counts.get("spit_up_count", 0)), int(delta_tots.get("spit_up_count", 0)), int(prev_src.get("spit_up_count", 0)))
        summary_dict["apnea_count"] = max(int(daily_counts.get("apnea_count", 0)), int(delta_tots.get("apnea_count", 0)), int(prev_src.get("apnea_count", 0)))
        summary_dict["prone_count"] = max(int(daily_counts.get("prone_count", 0)), int(delta_tots.get("prone_count", 0)), int(prev_src.get("prone_count", 0)))
        summary_dict["covered_face_count"] = max(int(daily_counts.get("covered_face_count", 0)), int(delta_tots.get("covered_face_count", 0)), int(prev_src.get("covered_face_count", 0)))

        # Nhịp thở lâm sàng đo khi ngủ (loại bỏ lúc thức / cử động / ngoài nôi)
        vis_bpm = 0.0
        breath_stats = {}
        if vision_tracker and hasattr(vision_tracker, "get_sleep_breathing_stats"):
            breath_stats = vision_tracker.get_sleep_breathing_stats()
            vis_bpm = float(breath_stats.get("median_bpm", 0.0))
        elif vision_tracker and hasattr(vision_tracker, "get_sleep_breathing_bpm"):
            vis_bpm = vision_tracker.get_sleep_breathing_bpm()
        elif vision_tracker:
            vis_bpm = vision_tracker.breathing_bpm
        if vis_bpm < 15.0:
            if prev_day and float(prev_day.get("avg_bpm", 0)) >= 15.0 and prev_day.get("avg_bpm") != 38.5:
                vis_bpm = float(prev_day["avg_bpm"])
            else:
                vis_bpm = 0.0
        summary_dict["avg_bpm"] = round(vis_bpm, 1)
        summary_dict["min_bpm"] = breath_stats.get("min_bpm", 0.0)
        summary_dict["max_bpm"] = breath_stats.get("max_bpm", 0.0)
        resp_label = age_profile["clinical_standards"]["resp_label_vi"]
        summary_dict["breathing_display_vi"] = (
            f"{vis_bpm:.1f} BPM ({resp_label})" if vis_bpm >= 15.0 else f"Đang tích lũy mẫu đo quang học ({resp_label})"
        )

        # Trích xuất thông tin Tiêm chủng có cấu trúc để liên kết chéo với Hô hấp & Câu chuyện
        vaccine_info = _extract_vaccine_context(b_date)
        summary_dict["vaccine_info"] = vaccine_info
        if vaccine_tracker:
            v_alert = vaccine_tracker.format_telegram_alert(b_date, cfg.get("baby_name", "Bé"))
            if v_alert:
                summary_dict["vaccine_alert_text"] = v_alert

        # Tích hợp toàn bộ tín hiệu v3.0 (Wonder Weeks, Xu hướng 7 ngày, Nhật ký /bu /ta /sot, Môi trường & Biểu cảm 3D)
        wonder_week = {}
        trend_7d = {}
        try:
            import pediatric_insights
            wonder_week = pediatric_insights.get_wonder_week_status(age_profile["total_days"])
            trend_7d = pediatric_insights.analyze_7day_anomaly_trend(
                current_cough=int(summary_dict.get("cough_count", 0)),
                current_sleep_h=float(summary_dict.get("total_sleep_today_hours", 0.0)),
                daily_history=hist,
            )
        except Exception as pi_err:
            print(f"[WebServer] Lỗi tính v3.0 pediatric_insights: {pi_err}")

        care_log = {}
        if alert_manager and hasattr(alert_manager, "get_care_log_summary"):
            try:
                care_log = alert_manager.get_care_log_summary(target_cycle_date)
            except TypeError:
                care_log = alert_manager.get_care_log_summary()
            except Exception:
                care_log = {}

        vis_st = vision_tracker.get_status() if vision_tracker else {}
        aud_st = audio_detector.get_status() if audio_detector else {}
        env_stats = {
            "room_brightness": vis_st.get("room_brightness", 128.0),
            "room_light_status_vi": vis_st.get("room_light_status_vi", ""),
            "night_enhance_active": vis_st.get("night_enhance_active", False),
            "ambient_db": aud_st.get("ambient_db", 35.0),
            "noise_too_loud": aud_st.get("noise_too_loud", False),
            "noise_status_vi": aud_st.get("noise_status_vi", ""),
            "noise_loud_minutes": float(prev_src.get("noise_loud_minutes", getattr(sleep_tracker, "noise_loud_minutes_today", 0.0) if sleep_tracker else 0.0)),
        }
        face_3d_stats = {
            "is_yawning": vis_st.get("is_yawning", False),
            "yawn_count_15m": int(vis_st.get("yawn_count_15m", 0)),
            "yawn_total": int(prev_src.get("yawn_total", getattr(sleep_tracker, "yawn_total_today", 0) if sleep_tracker else 0)),
            "is_in_pain": vis_st.get("is_in_pain", False),
            "pain_score": float(vis_st.get("pain_score", 0.0)),
            "pain_peak": float(prev_src.get("pain_peak", getattr(sleep_tracker, "pain_peak_today", 0.0) if sleep_tracker else 0.0)),
            "head_orientation_vi": vis_st.get("head_orientation_vi", "Chính giữa"),
        }

        summary_dict["wonder_week"] = wonder_week
        summary_dict["trend_7d"] = trend_7d
        summary_dict["care_log"] = care_log
        summary_dict["env_stats"] = env_stats
        summary_dict["face_3d_stats"] = face_3d_stats

        # Đối chiếu Quy chuẩn Y khoa Quốc tế TOÀN DIỆN (8 chỉ số + Tổng hợp liên kết chéo + Tín hiệu v3.0)
        tracked_h = round(float(summary_dict.get("total_sleep_today_hours", 0.0)) + float(summary_dict.get("total_awake_today_hours", 0.0)), 1)
        cam_offline_h = round(max(0.0, 24.0 - tracked_h), 1)
        try:
            import inspect
            import clinical_evaluator
            eval_kwargs = dict(
                whimper_count=summary_dict["whimper_count"],
                cough_count=summary_dict["cough_count"],
                choke_count=summary_dict["choke_risk_count"],
                avg_bpm=summary_dict["avg_bpm"],
                age_days=age_profile["total_days"],
                spit_up_count=summary_dict["spit_up_count"],
                age_months=age_profile["months"],
                max_bpm=summary_dict["max_bpm"],
                head_orientation=summary_dict.get("head_orientation"),
                prone_count=summary_dict["prone_count"],
                covered_face_count=summary_dict["covered_face_count"],
                total_sleep_hours=float(summary_dict.get("total_sleep_today_hours", 0.0)),
                tummy_minutes=float((summary_dict.get("tummy_time") or {}).get("total_minutes", 0.0)),
                camera_offline_hours=cam_offline_h,
                age_profile=age_profile,
                growth_data=summary_dict.get("growth_data"),
                vaccine_info=vaccine_info,
            )
            sig_params = inspect.signature(clinical_evaluator.evaluate_full_daily_health).parameters
            optional_v3 = {
                "wonder_week": wonder_week,
                "trend_7d": trend_7d,
                "care_log": care_log,
                "env_stats": env_stats,
                "face_3d_stats": face_3d_stats,
            }
            for k, v in optional_v3.items():
                if k in sig_params:
                    eval_kwargs[k] = v
            summary_dict["clinical_benchmarks"] = clinical_evaluator.evaluate_full_daily_health(**eval_kwargs)
        except Exception as c_err:
            print(f"[WebServer] Lỗi tính clinical_benchmarks: {c_err}")
            summary_dict["clinical_benchmarks"] = {}

        if prev_day:
            summary_dict["yesterday_sleep"] = prev_day

        # Bổ sung 1 Ngày 1 Câu Chuyện Ý Nghĩa — LIÊN KẾT ĐỘ TUỔI + BỐI CẢNH SỨC KHỎE 24H
        if daily_story_tracker:
            try:
                ho_eval = (summary_dict.get("clinical_benchmarks") or {}).get("head_orientation", {})
                due_v = vaccine_info.get("due_or_overdue_vaccines") or []
                daily_context = {
                    "total_sleep_hours": summary_dict.get("total_sleep_today_hours", 0.0),
                    "cough_count": summary_dict.get("cough_count", 0),
                    "choke_count": summary_dict.get("choke_risk_count", 0),
                    "head_bias_side": ho_eval.get("dominant_side"),
                    "has_urgent_vaccine": vaccine_info.get("has_urgent_due", False),
                    "vaccine_names": ", ".join([v.get("name", "") for v in due_v[:2]]),
                    "recently_vaccinated": len(vaccine_info.get("recently_injected_vaccines") or []) > 0,
                }
                story = daily_story_tracker.get_today_story(
                    gemini_verifier=gemini_verifier,
                    baby_name=cfg.get("baby_name", "Bé"),
                    age_display=age_profile["age_display"],
                    age_days=age_profile["total_days"],
                    age_profile=age_profile,
                    daily_context=daily_context,
                )
                if story:
                    summary_dict["daily_story"] = story
            except Exception as e:
                print(f"[WebServer] Lỗi lấy câu chuyện ngày: {e}")

        return summary_dict

    def _send_morning_sequence(rep: dict, story: dict, b_name: str, story_context: str = "Morning Pin 07:00") -> bool:
        """
        Gửi chuỗi 3 tin buổi sáng theo đúng thứ tự ưu tiên:
        Tin 1 (Ghim chính): Thông tin về Em bé
        Tin 2: Cách tương tác với trẻ hôm nay
        Tin 3: Câu chuyện gắn kết + Tâm lý trẻ đúng tuổi
        Ưu tiên dùng alert_manager.send_telegram_sequence nếu có, fallback về send_telegram_text.
        """
        if alert_manager is None:
            return False

        messages = []
        raw_seq = rep.get("telegram_messages") if isinstance(rep, dict) else None
        if isinstance(raw_seq, list) and len(raw_seq) >= 2:
            messages = [m for m in raw_seq if isinstance(m, str) and m.strip()]
        else:
            tele_text = rep.get("telegram_text") if isinstance(rep, dict) else None
            if tele_text:
                messages.append(tele_text)

        # Nếu chuỗi từ report chưa gồm Tin 3 (Story), ghép thêm story_tele ở vị trí cuối cùng
        story_tele = None
        if story and daily_story_tracker:
            story_tele = daily_story_tracker.format_telegram_story(story, baby_name=b_name)
        if story_tele and len(messages) < 3:
            messages.append(story_tele)

        if not messages:
            return False

        ok = False
        if hasattr(alert_manager, "send_telegram_sequence"):
            try:
                ok = bool(alert_manager.send_telegram_sequence(
                    messages,
                    pin_first=True,
                    tag_recipients=True,
                    unpin_old=True,
                ))
            except Exception as seq_err:
                print(f"[WebServer] ⚠️ send_telegram_sequence fallback ({seq_err})")
                ok = False

        if not ok:
            for idx, msg_txt in enumerate(messages):
                if idx > 0:
                    time.sleep(1.5)
                sent = alert_manager.send_telegram_text(
                    msg_txt,
                    pin=(idx == 0),
                    tag_recipients=(idx == 0),
                    unpin_old=(idx == 0),
                )
                if idx == 0:
                    ok = bool(sent)

        if story and daily_story_tracker and ok:
            try:
                daily_story_tracker.log_story_history(story, context=story_context, telegram_pinned=False)
            except Exception:
                pass
        return ok

    def _trigger_morning_ai_sleep_report(summary_snapshot: dict):
        if _ai_sleep_State["generating"]:
            return
        _ai_sleep_State["generating"] = True

        def _bg():
            try:
                import baby_profile
                cfg = load_config()
                b_name = cfg.get("baby_name", "Bé")
                enriched = _enrich_summary_with_health_metrics(summary_snapshot.copy(), use_completed_cycle=True)

                # 1. Gọi bộ sinh báo cáo (Tự động kích hoạt Fallback Rule-based nếu Gemini API hết quota / bận)
                res = None
                if gemini_verifier:
                    res = gemini_verifier.generate_daily_sleep_report(enriched)

                rep = None
                if res and res.get("success") and res.get("report"):
                    rep = res["report"]
                    rep["telegram_sent"] = True
                    sleep_tracker.save_daily_ai_report(rep)

                # 2. Chuẩn bị Câu Chuyện Ý Nghĩa Của Ngày (Tin 3)
                story = enriched.get("daily_story")
                if not story and daily_story_tracker:
                    b_date = baby_profile.get_birth_date(cfg) if hasattr(baby_profile, "get_birth_date") else cfg.get("baby_birth_date", "2026-09-29")
                    age_prof = baby_profile.calculate_exact_age_profile(b_date)
                    story = daily_story_tracker.get_today_story(
                        baby_name=b_name,
                        age_display=age_prof["age_display"],
                        age_days=age_prof["total_days"],
                        age_profile=age_prof,
                    )

                sent_report_ok = _send_morning_sequence(rep or {}, story, b_name=b_name, story_context="Morning Pin 07:00")
                if sent_report_ok:
                    print("[WebServer] 📌 Đã gửi chuỗi 3 tin Buổi Sáng (Bé -> Tương tác -> Câu chuyện) lên Telegram!")
                    _ai_sleep_State["last_auto_date"] = summary_snapshot.get("today_date", "")

            except Exception as e_bg:
                print(f"[WebServer] ❌ Lỗi tổng hợp báo cáo buổi sáng: {e_bg}")
            finally:
                _ai_sleep_State["generating"] = False

        threading.Thread(target=_bg, daemon=True).start()

    # Luồng chạy ngầm điều phối Đánh Giá Giấc Ngủ Chuẩn AAP 07:00 Sáng, Giám sát Cụm Bất Thường Ban Ngày & Video Kỷ Niệm Cuối Tháng
    def _start_background_pediatric_scheduler():
        last_anomaly_check_time = 0.0
        last_montage_check_time = 0.0
        while True:
            try:
                time.sleep(15)
                now_dt = datetime.now()
                now_t = time.time()

                # Tự động lật ngày mới (sau 07:00 sáng) ngay cả khi không có frame camera
                if hasattr(sleep_tracker, "check_cycle_rollover"):
                    sleep_tracker.check_cycle_rollover(now_t)

                # 1. Kể từ 07:00 sáng trở đi: Thu thập dữ liệu 24h đồng nhất & gửi ghim Telegram
                if now_dt.hour >= 7:
                    cur_cycle = getattr(sleep_tracker, "today_date", "")
                    rep = getattr(sleep_tracker, "daily_ai_report", None)
                    already_sent = (
                        rep is not None 
                        and rep.get("date") == cur_cycle 
                        and rep.get("telegram_sent") is True
                    ) or (_ai_sleep_State.get("last_auto_date") == cur_cycle)

                    if not already_sent and not _ai_sleep_State["generating"]:
                        cfg = load_config()
                        from license_manager import LicenseManager
                        lm = LicenseManager(cfg)
                        if not lm.is_ai_enabled():
                            print("[WebServer] 📹 Hệ thống đang ở Chế độ Camera Tiêu Chuẩn (hết hạn 14 ngày dùng thử AI). Bỏ qua Báo cáo Tổng hợp 07:00 sáng.")
                            _ai_sleep_State["last_auto_date"] = cur_cycle
                            continue

                        import baby_profile
                        age_m = baby_profile.calculate_exact_age_profile(cfg.get("baby_birth_date", "2026-09-29"))["months"]
                        vis_st = vision_tracker.get_status() if vision_tracker else {}
                        aud_st = audio_detector.get_status() if audio_detector else {}
                        snap = sleep_tracker.get_summary(
                            adult_holding=vis_st.get("adult_holding", False),
                            is_crying=aud_st.get("is_crying", False),
                            age_months=age_m
                        )
                        print(f"[WebServer] ⏰ ĐÃ QUA 07:00 SÁNG (Hiện tại {now_dt.strftime('%H:%M')}): Tự động tổng hợp giấc ngủ & y khoa 24h đồng nhất gửi ghim Telegram...")
                        _trigger_morning_ai_sleep_report(snap)

                # 2. Giám sát Cụm Biến Động Khẩn Cấp trong ngày (Micro-Triage)
                if (now_t - last_anomaly_check_time) >= 90.0:
                    last_anomaly_check_time = now_t
                    if hasattr(sleep_tracker, "check_health_cluster_anomaly"):
                        anomaly = sleep_tracker.check_health_cluster_anomaly(window_minutes=30)
                        if anomaly.get("has_anomaly") and anomaly.get("severity") in ["CRITICAL", "HIGH"]:
                            print(f"[WebServer] 🚨 PHÁT HIỆN CỤM BẤT THƯỜNG: {anomaly.get('reason')}")
                            # Nếu có nguy cơ sặc hoặc ngưng thở, AlertManager đã có sẵn cooldown nội bộ
                            if alert_manager:
                                alert_manager.trigger_event("cough", message=anomaly.get("reason"), extra_info=anomaly.get("counts"))

                # 3. TỰ ĐỘNG TỔNG HỢP VIDEO KỶ NIỆM CUỐI THÁNG (Flipbook Monthly Video)
                if (now_t - last_montage_check_time) >= 300.0:
                    last_montage_check_time = now_t
                    try:
                        import calendar
                        _, last_day = calendar.monthrange(now_dt.year, now_dt.month)
                        target_month_str = None
                        if now_dt.day == last_day and now_dt.hour >= 20:
                            target_month_str = now_dt.strftime("%Y-%m")
                        elif now_dt.day == 1 and now_dt.hour < 12:
                            prev_month_date = now_dt.replace(day=1) - timedelta(days=1)
                            target_month_str = prev_month_date.strftime("%Y-%m")

                        if target_month_str:
                            cfg = load_config()
                            last_done = cfg.get("last_monthly_montage_done", "")
                            if target_month_str != last_done:
                                print(f"[WebServer] 🎬 Kích hoạt tự động tổng hợp Video Kỷ Niệm tháng {target_month_str}...")
                                m_pat = os.path.join(BASE_DIR, "moments", f"{target_month_str}-*", "*.jpg")
                                all_m = sorted([p for p in glob.glob(m_pat) if "rejected_backup" not in p])
                                if len(all_m) >= 2 and video_recorder:
                                    step = max(1, len(all_m) // 50)
                                    selected = all_m[::step][:50]
                                    m_year, m_month = target_month_str.split("-")
                                    m_title = f"Bé A Siu - Kỷ Niệm Tháng {m_month}/{m_year}"
                                    res_m = video_recorder.create_montage_video(
                                        image_paths=selected,
                                        title=m_title,
                                        include_music=True
                                    )
                                    if res_m.get("success") and alert_manager and alert_manager.is_configured():
                                        mp4_f = os.path.join(video_recorder.recordings_dir, res_m["filename"])
                                        cap = f"🎬 <b>TỔNG KẾT THÁNG {m_month}/{m_year}: VIDEO KỶ NIỆM BÉ A SIU</b>\n✨ Được tạo tự động từ {res_m['count']} khoảnh khắc đẹp nhất kèm nhạc ru Brahms Lullaby."
                                        alert_manager.send_telegram_video(mp4_f, cap, event_type="montage", force=True)
                                cfg["last_monthly_montage_done"] = target_month_str
                                save_config(cfg)
                    except Exception as me:
                        print(f"[WebServer] Lỗi kiểm tra video kỷ niệm cuối tháng: {me}")
            except Exception as se:
                print(f"[WebServer] Lỗi background pediatric scheduler: {se}")

    threading.Thread(target=_start_background_pediatric_scheduler, daemon=True).start()

    @app.get("/api/sleep_summary")
    def get_sleep_summary(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        vis_st = vision_tracker.get_status() if vision_tracker else {}
        aud_st = audio_detector.get_status() if audio_detector else {}
        age_m = int(cfg.get("baby_age_months", 1))
        summary = sleep_tracker.get_summary(
            adult_holding=vis_st.get("adult_holding", False),
            is_crying=aud_st.get("is_crying", False),
            age_months=age_m
        )
        return _enrich_summary_with_health_metrics(summary)

    @app.post("/api/sleep/analyze-ai")
    def analyze_sleep_with_ai(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        pro_err = _require_pro_license("sleep_ai_analysis", cfg)
        if pro_err:
            return pro_err
        if gemini_verifier is None or not gemini_verifier.is_ready():
            return {"success": False, "error": "Chưa cấu hình hoặc chưa sẵn sàng Gemini API Key"}
        vis_st = vision_tracker.get_status()
        aud_st = audio_detector.get_status()
        summary = sleep_tracker.get_summary(
            adult_holding=vis_st.get("adult_holding", False),
            is_crying=aud_st.get("is_crying", False)
        )
        enriched = _enrich_summary_with_health_metrics(summary)
        res = gemini_verifier.generate_daily_sleep_report(enriched)
        if res.get("success") and res.get("report"):
            sleep_tracker.save_daily_ai_report(res["report"])
            _send_morning_sequence(
                res["report"],
                enriched.get("daily_story"),
                b_name=cfg.get("baby_name", "Bé"),
                story_context="Manual Sleep Analyze AI",
            )
            return {
                "success": True,
                "report": res["report"],
                "summary": sleep_tracker.get_summary(
                    adult_holding=vis_st.get("adult_holding", False),
                    is_crying=aud_st.get("is_crying", False)
                )
            }
        return {"success": False, "error": res.get("error", "Không thể tạo báo cáo AI")}

    @app.post("/api/sleep/pin-telegram")
    def pin_sleep_report_to_telegram(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        pro_err = _require_pro_license("sleep_report", cfg)
        if pro_err:
            return pro_err
        if alert_manager is None:
            return {"success": False, "error": "Chưa khởi tạo Alert Manager"}
        report = sleep_tracker.daily_ai_report
        tele_text = report.get("telegram_text") if report else None
        b_name = cfg.get("baby_name", "Bé")

        if not tele_text:
            if gemini_verifier is None or not gemini_verifier.is_ready():
                return {"success": False, "error": "Chưa có báo cáo và chưa cấu hình Gemini API Key"}
            vis_st = vision_tracker.get_status() if vision_tracker else {}
            aud_st = audio_detector.get_status() if audio_detector else {}
            summary = sleep_tracker.get_summary(
                adult_holding=vis_st.get("adult_holding", False),
                is_crying=aud_st.get("is_crying", False)
            )
            enriched = _enrich_summary_with_health_metrics(summary)
            res = gemini_verifier.generate_daily_sleep_report(enriched)
            if res.get("success") and res.get("report"):
                rep = res["report"]
                rep["telegram_sent"] = True
                sleep_tracker.save_daily_ai_report(rep)
                report = rep
                tele_text = rep.get("telegram_text")
            else:
                return {"success": False, "error": res.get("error", "Không thể tạo báo cáo")}

        story = report.get("daily_story") if report else None
        if not story and daily_story_tracker:
            import baby_profile
            b_date = baby_profile.get_birth_date(cfg) if hasattr(baby_profile, "get_birth_date") else cfg.get("baby_birth_date", "2026-09-29")
            age_prof = baby_profile.calculate_exact_age_profile(b_date)
            story = daily_story_tracker.get_today_story(
                gemini_verifier=gemini_verifier,
                baby_name=b_name,
                age_display=age_prof["age_display"],
                age_days=age_prof["total_days"],
                age_profile=age_prof,
                daily_context=_build_story_daily_context(b_date),
            )

        ok = _send_morning_sequence(report or {"telegram_text": tele_text}, story, b_name=b_name, story_context="Manual Sleep Pin API")
        if ok:
            return {"success": True, "message": "Đã gửi và ghim chuỗi Báo cáo Sức khỏe, Cách tương tác & Câu chuyện Hôm nay lên Telegram!"}
        return {"success": False, "error": "Không gửi được qua Telegram. Vui lòng kiểm tra lại Bot Token và Chat ID trong Cài đặt."}

    @app.post("/api/daily-story/pin-telegram")
    def pin_daily_story_to_telegram(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        pro_err = _require_pro_license("daily_story", cfg)
        if pro_err:
            return pro_err
        if alert_manager is None:
            return {"success": False, "error": "Chưa khởi tạo Alert Manager"}
        if not daily_story_tracker:
            return {"success": False, "error": "Chưa khởi tạo DailyStoryTracker"}
        import baby_profile
        b_name = cfg.get("baby_name", "Bé")
        b_date = baby_profile.get_birth_date(cfg) if hasattr(baby_profile, "get_birth_date") else cfg.get("baby_birth_date", "2026-09-29")
        age_prof = baby_profile.calculate_exact_age_profile(b_date)
        story = daily_story_tracker.get_today_story(
            gemini_verifier=gemini_verifier,
            baby_name=b_name,
            age_display=age_prof["age_display"],
            age_days=age_prof["total_days"],
            age_profile=age_prof,
            daily_context=_build_story_daily_context(b_date),
        )
        if story:
            st_text = daily_story_tracker.format_telegram_story(story, baby_name=b_name)
            alert_manager.send_telegram_text(st_text, pin=True, tag_recipients=True, unpin_old=False)
            daily_story_tracker.log_story_history(story, context="Direct Daily Story Pin API", telegram_pinned=True)
            return {"success": True, "message": f"Đã ghim câu chuyện '{story.get('title')}' lên Telegram!"}
        return {"success": False, "error": "Không tìm thấy câu chuyện hôm nay"}

    # --- HEALTH & CLINICAL EVENT APIS (SỔ NHẬT KÝ SỨC KHỎE BÉ) ---
    @app.post("/api/health/log-event")
    async def log_health_event_api(request: Request):
        """API cho phép phụ huynh ghi nhận nhanh các sự kiện: Ho, Sặc sữa, Trớ sữa, Cữ bú, Vỗ ợ hơi..."""
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        try:
            body = await request.json()
        except Exception:
            body = {}
        
        event_type = str(body.get("event_type", "cough")).strip().lower()
        note = str(body.get("note", "")).strip()
        extra = body.get("extra") or {}

        type_labels = {
            "cough": "Bé ho",
            "choke": "Bé sặc sữa / ngộp",
            "spit_up": "Bé trớ sữa / ọc sữa",
            "feed": "Cữ bú sữa",
            "burp": "Vỗ ợ hơi",
            "diaper": "Thay tã / Vệ sinh"
        }
        lbl = type_labels.get(event_type, "Sự kiện sức khỏe")
        msg = note if note else f"Ba mẹ ghi nhận: {lbl}"

        rec = None
        if alert_manager:
            rec = alert_manager.log_manual_health_event(event_type, msg, extra_info=extra)

        if sleep_tracker:
            sleep_tracker.record_health_event(event_type, msg, extra=extra, severity="INFO")

        return JSONResponse({
            "success": True,
            "message": f"Đã ghi nhận thành công: {lbl}",
            "event": rec
        })

    @app.get("/api/health/events")
    def get_health_events_api(request: Request, limit: int = 50, event_type: str = None):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        if alert_manager:
            return {
                "success": True,
                "events": alert_manager.get_events(limit=limit, event_type=event_type)
            }
        return {"success": True, "events": []}

    # --- CUTE MOMENTS ALBUM APIS (CÓ GIÁM KHẢO THẨM MỸ & KIỂM DUYỆT NGƯỜI ĐI CÙNG QUA GEMINI) ---
    moments_dir = os.path.join(BASE_DIR, "moments")
    os.makedirs(moments_dir, exist_ok=True)

    def _resolve_moment_file(filename: str):
        if not filename:
            return None
        real_moments_dir = os.path.realpath(moments_dir)
        clean_name = filename.replace("\\", "/").lstrip("/")
        p = os.path.join(moments_dir, clean_name)
        if not os.path.realpath(p).startswith(real_moments_dir):
            return None
        if os.path.exists(p) and os.path.isfile(p):
            return p
        base = os.path.basename(clean_name)
        cand = glob.glob(os.path.join(moments_dir, "**", base), recursive=True)
        if cand:
            cand_path = cand[0]
            if os.path.realpath(cand_path).startswith(real_moments_dir):
                return cand_path
        return None

    @app.post("/api/take-snapshot")
    def take_snapshot(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        # 1. Lấy khung hình an toàn qua get_snapshot_frame
        frame = None
        face_info = None
        if hasattr(vision_tracker, "get_snapshot_frame"):
            frame, face_info = vision_tracker.get_snapshot_frame()
        if frame is None:
            frame = vision_tracker.get_latest_frame(annotated=False)
        if frame is None:
            frame = vision_tracker.get_latest_frame(annotated=True)
        if frame is None:
            return {"success": False, "error": "Không lấy được khung hình từ camera"}

        # 2. Ảnh chụp thủ công của ba mẹ: Lưu theo thư mục ngày tháng YYYY-MM-DD
        frame_to_save = frame.copy()
        now_dt = datetime.now()
        ts_moment = now_dt.strftime("%Y%m%d_%H%M%S")
        date_folder = now_dt.strftime("%Y-%m-%d")
        day_moments_dir = os.path.join(moments_dir, date_folder)
        os.makedirs(day_moments_dir, exist_ok=True)
        day_snapshots_dir = os.path.join(snapshots_dir, date_folder)
        os.makedirs(day_snapshots_dir, exist_ok=True)

        moment_fn = f"moment_{ts_moment}.jpg"
        rel_fn = f"{date_folder}/{moment_fn}"
        moment_path = os.path.join(day_moments_dir, moment_fn)
        snapshot_path = os.path.join(day_snapshots_dir, moment_fn)

        # Lưu tệp đĩa ngay lập tức
        cv2.imwrite(moment_path, frame_to_save)
        cv2.imwrite(snapshot_path, frame_to_save)

        # Gán metadata ban đầu để giao diện hiển thị ngay lập tức
        base_caption = f"Khoảnh khắc kỷ niệm của bé ({now_dt.strftime('%H:%M:%S')})"
        base_meta = {
            "checked_by_gemini": False,
            "approved": True,
            "privacy_safe": True,
            "baby_face_clear": True,
            "caption_vi": base_caption,
            "aesthetic_score": 9,
            "has_other_person": True,
            "is_manual": True
        }
        if gemini_verifier is not None:
            gemini_verifier.save_moment_metadata(moment_fn, base_meta)
            gemini_verifier.save_moment_metadata(rel_fn, base_meta)

        # 3. ĐẨY XỬ LÝ NẶNG SANG THREAD CHẠY NGẦM
        def _bg_snapshot_tasks(m_path, m_fn, img_data):
            try:
                cfg = load_config()
                # A. Tự động đồng bộ lên Google Drive nếu đã bật
                from google_drive_sync import save_moment_to_google_drive
                save_moment_to_google_drive(img_data, cfg)

                # B. Gọi Gemini sinh câu chú thích ấm áp trong nền
                if gemini_verifier is not None and gemini_verifier.is_ready():
                    eval_res = gemini_verifier.evaluate_cute_moment(img_data, is_manual=True)
                    if eval_res and isinstance(eval_res, dict):
                        eval_res["approved"] = True
                        eval_res["is_manual"] = True
                        gemini_verifier.save_moment_metadata(m_fn, eval_res)
                        caption_final = eval_res.get("caption_vi", base_caption)
                        alert_manager.trigger_event("manual", caption_final, frame=img_data)
            except Exception as ex:
                print(f"[Snapshot BG] Lỗi xử lý nền: {ex}")

        threading.Thread(target=_bg_snapshot_tasks, args=(moment_path, moment_fn, frame_to_save), daemon=True).start()

        return {
            "success": True,
            "filename": rel_fn,
            "url": f"/api/moments/{rel_fn}",
            "caption_vi": base_caption,
            "checked_by_gemini": True,
            "auto_cropped": False
        }

    @app.get("/api/moments")
    def get_moments(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        files = []
        meta_map = gemini_verifier.load_moments_metadata() if gemini_verifier else {}
        if os.path.exists(moments_dir):
            all_paths = glob.glob(os.path.join(moments_dir, "**", "*.jpg"), recursive=True) + \
                        glob.glob(os.path.join(moments_dir, "**", "*.png"), recursive=True)
            all_paths.sort(key=lambda p: os.path.getmtime(p), reverse=True)

            today_str = datetime.now().strftime("%Y-%m-%d")
            yesterday_str = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")

            for p in all_paths:
                rel_path = os.path.relpath(p, moments_dir).replace("\\", "/")
                if "rejected_backup" in rel_path.split("/"):
                    continue
                base = os.path.basename(p)
                st = os.stat(p)
                mtime_dt = datetime.fromtimestamp(st.st_mtime)

                parent_dir = os.path.basename(os.path.dirname(p))
                if re.match(r"^\d{4}-\d{2}-\d{2}$", parent_dir):
                    date_folder = parent_dir
                else:
                    date_folder = mtime_dt.strftime("%Y-%m-%d")

                try:
                    df_obj = datetime.strptime(date_folder, "%Y-%m-%d")
                    d_formatted = df_obj.strftime("%d/%m/%Y")
                except Exception:
                    d_formatted = date_folder

                if date_folder == today_str:
                    date_display = f"Hôm nay ({d_formatted})"
                elif date_folder == yesterday_str:
                    date_display = f"Hôm qua ({d_formatted})"
                else:
                    date_display = d_formatted

                m_info = meta_map.get(base, {}) or meta_map.get(rel_path, {})
                if cfg.get("gemini_filter_moments", True):
                    is_manual = bool(m_info.get("is_manual", False))
                    is_checked = bool(m_info.get("checked_by_gemini", False))
                    is_approved = bool(m_info.get("approved", True))
                    if not is_manual and (not is_checked or not is_approved):
                        continue
                files.append({
                    "filename": rel_path,
                    "base_filename": base,
                    "date_folder": date_folder,
                    "date_display": date_display,
                    "time_str": mtime_dt.strftime("%H:%M:%S"),
                    "url": f"/api/moments/{rel_path}",
                    "timestamp": mtime_dt.strftime("%H:%M:%S - %d/%m/%Y"),
                    "size_kb": round(st.st_size / 1024, 1),
                    "caption_vi": m_info.get("caption_vi", "Khoảnh khắc đáng yêu của bé"),
                    "aesthetic_score": m_info.get("aesthetic_score", None),
                    "has_other_person": m_info.get("has_other_person", False),
                    "checked_by_gemini": m_info.get("checked_by_gemini", False),
                    "is_manual": bool(m_info.get("is_manual", False))
                })
        return files

    @app.get("/api/moments/{filename:path}")
    def get_moment_file(request: Request, filename: str):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        p = _resolve_moment_file(filename)
        if p and os.path.exists(p):
            return FileResponse(p, media_type="image/jpeg")
        return JSONResponse({"error": "File not found"}, status_code=404)

    @app.delete("/api/moments/{filename:path}")
    def delete_moment(request: Request, filename: str):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        p = _resolve_moment_file(filename)
        if p and os.path.exists(p):
            try:
                parent_dir = os.path.dirname(p)
                os.remove(p)
                if parent_dir != moments_dir and os.path.exists(parent_dir) and not os.listdir(parent_dir):
                    try:
                        os.rmdir(parent_dir)
                    except:
                        pass
                return {"success": True}
            except Exception as e:
                return {"success": False, "error": str(e)}
        return JSONResponse({"error": "File not found"}, status_code=404)

    @app.post("/api/moments/batch-delete")
    async def batch_delete_moments(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        try:
            data = await request.json()
            filenames = data.get("filenames", [])
            deleted = []
            for fn in filenames:
                p = _resolve_moment_file(fn)
                if p and os.path.exists(p):
                    try:
                        parent_dir = os.path.dirname(p)
                        os.remove(p)
                        deleted.append(fn)
                        if parent_dir != moments_dir and os.path.exists(parent_dir) and not os.listdir(parent_dir):
                            try:
                                os.rmdir(parent_dir)
                            except:
                                pass
                    except Exception as e:
                        print(f"[Moments] Lỗi xóa file {fn}: {e}")
            return {"success": True, "deleted_count": len(deleted), "deleted": deleted}
        except Exception as e:
            return JSONResponse({"success": False, "error": str(e)}, status_code=500)

    @app.post("/api/moments/batch-download")
    async def batch_download_moments(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        try:
            data = await request.json()
            filenames = data.get("filenames", [])
            if not filenames:
                return JSONResponse({"error": "Không có ảnh nào được chọn"}, status_code=400)
            
            zip_buffer = io.BytesIO()
            with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
                for fn in filenames:
                    p = _resolve_moment_file(fn)
                    if p and os.path.exists(p):
                        zip_file.write(p, arcname=os.path.basename(p))
            
            zip_buffer.seek(0)
            now_str = datetime.now().strftime("%Y%m%d_%H%M%S")
            zip_filename = f"khoanh_khac_be_{now_str}.zip"
            
            return StreamingResponse(
                zip_buffer,
                media_type="application/zip",
                headers={
                    "Content-Disposition": f'attachment; filename="{zip_filename}"',
                    "Access-Control-Expose-Headers": "Content-Disposition"
                }
            )
        except Exception as e:
            return JSONResponse({"error": str(e)}, status_code=500)

    @app.post("/api/moments/create-video")
    async def create_moments_video(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        try:
            data = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
            filenames = data.get("filenames", [])
            title = data.get("title", "Bé A Siu - Hành Trình Khôn Lớn")
            include_music = data.get("include_music", True)
            send_telegram = data.get("send_telegram", False)

            # Resolve paths
            image_paths = []
            if filenames:
                for fn in filenames:
                    p = _resolve_moment_file(fn)
                    if p and os.path.exists(p):
                        image_paths.append(p)

            # Create video via video_recorder
            res = video_recorder.create_montage_video(
                image_paths=image_paths if image_paths else None,
                title=title,
                include_music=include_music
            )

            # Optionally send to Telegram
            if send_telegram and alert_manager and alert_manager.is_configured():
                mp4_path = os.path.join(video_recorder.recordings_dir, res["filename"])
                if not os.path.exists(mp4_path):
                    cand = glob.glob(os.path.join(video_recorder.recordings_dir, "**", os.path.basename(res["filename"])), recursive=True)
                    if cand: mp4_path = cand[0]
                caption = f"🎬 <b>VIDEO KỶ NIỆM HÀNH TRÌNH KHÔN LỚN CỦA BÉ A SIU</b>\n✨ Được tạo tự động từ {res['count']} khoảnh khắc đẹp nhất kèm nhạc ru Brahms Lullaby êm dịu."
                alert_manager.send_telegram_video(mp4_path, caption, event_type="montage", force=True)
                res["telegram_sent"] = True
            else:
                res["telegram_sent"] = False

            return JSONResponse(res)
        except Exception as e:
            return JSONResponse({"success": False, "error": str(e)}, status_code=500)

    @app.post("/api/recordings/send-telegram")
    async def send_recording_to_telegram(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        try:
            data = await request.json()
            raw_fn = data.get("filename", "").replace("\\", "/").lstrip("/")
            if not raw_fn:
                return JSONResponse({"success": False, "error": "Thiếu tên tệp video"}, status_code=400)

            real_rec_dir = os.path.realpath(video_recorder.recordings_dir)
            p = os.path.join(video_recorder.recordings_dir, raw_fn)
            if not os.path.realpath(p).startswith(real_rec_dir):
                return JSONResponse({"success": False, "error": "Invalid path"}, status_code=403)
            if not os.path.exists(p):
                cand = glob.glob(os.path.join(video_recorder.recordings_dir, "**", os.path.basename(raw_fn)), recursive=True)
                if cand and os.path.realpath(cand[0]).startswith(real_rec_dir):
                    p = cand[0]
                else:
                    return JSONResponse({"success": False, "error": "Tệp video không tồn tại"}, status_code=404)

            caption = data.get("caption", "🎬 <b>VIDEO KỶ NIỆM BÉ A SIU</b>\nBabyGuard AI đã gửi thước phim kỷ niệm của con đến ba mẹ!")
            if alert_manager and alert_manager.is_configured():
                alert_manager.send_telegram_video(p, caption, event_type="montage", force=True)
                return JSONResponse({"success": True, "message": "Đã gửi video qua Telegram thành công!"})
            else:
                return JSONResponse({"success": False, "error": "Chưa kích hoạt hoặc chưa cấu hình Telegram Bot"}, status_code=400)
        except Exception as e:
            return JSONResponse({"success": False, "error": str(e)}, status_code=500)

    @app.get("/api/download/full-package")
    def download_full_package():
        zip_path = os.path.join(BASE_DIR, "BabyGuard_AI_v1.0_Commercial.zip")
        if not os.path.exists(zip_path):
            zip_path = os.path.join(os.path.dirname(BASE_DIR), "BabyGuard_AI_v1.0_Commercial.zip")
        if os.path.exists(zip_path):
            return FileResponse(
                zip_path,
                media_type="application/zip",
                filename="BabyGuard_AI_v1.0_Commercial.zip"
            )
        return JSONResponse({"error": "Chưa tìm thấy tệp nén cài đặt"}, status_code=404)

    @app.get("/api/tunnel_url")
    def get_tunnel_url():
        log_file = os.path.join(BASE_DIR, "logs", "tunnel.log")
        if not os.path.exists(log_file):
            log_file = os.path.join(BASE_DIR, "tunnel.log")
        if os.path.exists(log_file):
            try:
                with open(log_file, "r") as f:
                    for line in f:
                        if ".trycloudflare.com" in line:
                            parts = line.strip().split()
                            for p in parts:
                                if "trycloudflare.com" in p and p.startswith("http"):
                                    return {"url": p}
            except Exception:
                pass
        return {"url": "https://statistical-study-jewellery-citations.trycloudflare.com"}

    @app.get("/api/config")
    def get_config(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        return cfg

    @app.get("/api/settings/google-drive")
    def get_google_drive_settings(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        from google_drive_sync import get_google_drive_status
        return get_google_drive_status(cfg)

    @app.post("/api/settings/google-drive/scan")
    def scan_google_drive_settings(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        from google_drive_sync import detect_macos_google_drive_path
        detected = detect_macos_google_drive_path()
        return {
            "success": bool(detected),
            "detected_path": detected,
            "message": f"Đã tìm thấy Google Drive: {detected}" if detected else "Chưa phát hiện ứng dụng Google Drive trên máy."
        }

    @app.post("/api/settings/google-drive")
    def update_google_drive_settings(request: Request, payload: dict):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        if "enabled" in payload:
            cfg["google_drive_enabled"] = bool(payload["enabled"])
        if "path" in payload:
            cfg["google_drive_path"] = str(payload["path"]).strip()
        save_config(cfg)
        from google_drive_sync import get_google_drive_status
        return {
            "success": True,
            "status": get_google_drive_status(cfg)
        }

    @app.get("/api/license/status")
    def get_license_status():
        cfg = load_config()
        _, st = _sync_license_and_ai_state(cfg)
        return st

    # =========================================================================
    # REMOTE ANNOUNCEMENTS API (FREE FOREVER — IN-APP BANNER + TELEGRAM PUSH)
    # =========================================================================
    @app.get("/api/announcements")
    def get_announcements(refresh: int = 0):
        cfg = load_config()
        if refresh or announcement_manager.last_checked is None:
            items = announcement_manager.check_and_broadcast(cfg, alert_manager=alert_manager)
        else:
            items = announcement_manager.get_visible_announcements()
        return {
            "success": True,
            "announcements": items,
            "last_checked": announcement_manager.last_checked,
        }

    @app.post("/api/announcements/dismiss")
    def dismiss_announcement(payload: dict):
        ann_id = str((payload or {}).get("id", "")).strip()
        if not ann_id:
            return JSONResponse({"success": False, "error": "Missing announcement id"}, status_code=400)
        announcement_manager.dismiss(ann_id)
        return {"success": True, "dismissed_id": ann_id}

    @app.post("/api/license/activate")
    def activate_license(payload: dict):
        key = str(payload.get("license_key", "")).strip()
        cfg = load_config()
        lm = LicenseManager(cfg)
        res = lm.activate_key(key)
        if res.get("success"):
            if vision_tracker:
                vision_tracker.ai_enabled = True
            if audio_detector:
                audio_detector.ai_enabled = True
        return res

    # =========================================================================
    # SHARETHINGS.TOP SEPAY VIETQR BILLING PROXY (29K/THÁNG & 199K/NĂM)
    # =========================================================================
    _notified_paid_orders = set()

    @app.post("/api/billing/create-order")
    def billing_create_order(payload: dict):
        plan_key = str((payload or {}).get("plan_key") or "bg_annual").strip()
        email = str((payload or {}).get("email") or "").strip()
        if plan_key not in ("bg_monthly", "bg_annual"):
            return JSONResponse(
                {"success": False, "error": "Gói không hợp lệ (chỉ hỗ trợ bg_monthly hoặc bg_annual)."},
                status_code=400,
            )
        req_body = {
            "plan_key": plan_key,
            "machine_id": license_manager.machine_id,
            "email": email,
        }
        url = f"{SHARETHINGS_API_BASE}/api/babyguard/billing/create-order"
        try:
            resp = requests.post(url, json=req_body, timeout=12)
            try:
                data = resp.json()
            except Exception:
                data = {"error": resp.text[:300]}
            if resp.status_code >= 400:
                return JSONResponse(
                    {
                        "success": False,
                        "error": data.get("detail") or data.get("error") or f"Billing server HTTP {resp.status_code}",
                    },
                    status_code=resp.status_code,
                )
            if isinstance(data, dict):
                data.setdefault("success", True)
                data.setdefault("machine_id", license_manager.machine_id)
                data.setdefault("plan_key", plan_key)
            return data
        except Exception as e:
            return JSONResponse(
                {"success": False, "error": f"Không thể kết nối máy chủ thanh toán: {e}"},
                status_code=502,
            )

    @app.get("/api/billing/order/{order_code}")
    def billing_get_order(order_code: str):
        clean_code = str(order_code or "").strip()
        if not clean_code:
            return JSONResponse({"success": False, "error": "Missing order_code"}, status_code=400)
        url = f"{SHARETHINGS_API_BASE}/api/babyguard/billing/order/{clean_code}"
        try:
            resp = requests.get(url, timeout=12)
            try:
                data = resp.json()
            except Exception:
                data = {"error": resp.text[:300]}
            if resp.status_code >= 400:
                return JSONResponse(
                    {
                        "success": False,
                        "error": data.get("detail") or data.get("error") or f"Billing server HTTP {resp.status_code}",
                    },
                    status_code=resp.status_code,
                )
        except Exception as e:
            return JSONResponse(
                {"success": False, "error": f"Không thể kiểm tra đơn hàng: {e}"},
                status_code=502,
            )

        if isinstance(data, dict) and str(data.get("status", "")).lower() == "paid":
            lic_key = str(data.get("license_key") or "").strip()
            if lic_key:
                act_res = license_manager.activate_key(lic_key)
                data["activation"] = act_res
                if act_res.get("success"):
                    cfg = load_config()
                    cfg["license_key"] = lic_key
                    cfg["license_activated_via"] = "sepay_sharethings_auto"
                    cfg["license_activated_at"] = datetime.now().isoformat()
                    save_config(cfg)
                    if vision_tracker is not None:
                        vision_tracker.ai_enabled = True
                    if audio_detector is not None:
                        audio_detector.ai_enabled = True
                    data["activated"] = True
                    data["license_status"] = act_res.get("status")
                    if (
                        clean_code not in _notified_paid_orders
                        and alert_manager is not None
                        and callable(getattr(alert_manager, "send_telegram_text", None))
                        and cfg.get("telegram_bot_token")
                        and cfg.get("telegram_chat_id")
                    ):
                        try:
                            alert_manager.send_telegram_text(
                                "✅ Gia hạn BabyGuard Pro thành công! Toàn bộ tính năng AI bảo vệ bé đã được mở khóa tự động."
                            )
                            _notified_paid_orders.add(clean_code)
                        except Exception as te:
                            print(f"[Billing] Telegram confirmation error: {te}")
        return data

    @app.post("/api/license/self-activate")
    def self_activate_license(request: Request):
        """Dành riêng cho môi trường phát triển nội bộ khi bật BABYGUARD_DEV_MODE=1."""
        if os.environ.get("BABYGUARD_DEV_MODE") != "1" or not is_local_request(request):
            return JSONResponse({"error": "Forbidden: Disabled in commercial release"}, status_code=403)
        mid = get_machine_fingerprint()
        key = generate_license_key(mid, tier="LIFETIME")
        cfg = load_config()
        cfg["license_key"] = key
        cfg["developer_mode"] = True
        save_config(cfg)
        lm = LicenseManager(cfg)
        if vision_tracker:
            vision_tracker.ai_enabled = True
        if audio_detector:
            audio_detector.ai_enabled = True
        return {
            "success": True,
            "message": "Đã tự kích hoạt quyền Tác Giả (Developer Master Lifetime) thành công!",
            "license_key": key,
            "status": lm.get_status()
        }

    @app.get("/api/license/auto-check")
    def auto_check_license():
        """
        Endpoint kiểm tra trạng thái kích hoạt tự động theo thời gian thực cho popup thanh toán.
        Tự động truy vấn cloud verify trên babyguard.site nếu là máy khách hàng chưa kích hoạt.
        """
        cfg = load_config()
        lm = LicenseManager(cfg)
        status = lm.get_status()

        # Nếu chưa kích hoạt vĩnh viễn, thử kiểm tra xác thực qua babyguard.site
        if not status.get("is_lifetime") and status.get("status") != "activated":
            mid = get_machine_fingerprint()
            short_id = mid.split("-")[-1] if "-" in mid else mid[:6]
            
            # 1. Kiểm tra trong paid_licenses.json nội bộ trước (nếu là server chính)
            paid_path = os.path.join(BASE_DIR, "paid_licenses.json")
            if os.path.exists(paid_path):
                try:
                    with open(paid_path, "r", encoding="utf-8") as pf:
                        paid_data = json.load(pf)
                    if short_id in paid_data or mid in paid_data:
                        rec = paid_data.get(short_id) or paid_data.get(mid)
                        new_key = rec.get("license_key") or generate_license_key(mid, tier="LIFETIME")
                        cfg["license_key"] = new_key
                        cfg["license_activated_via"] = "cloud_sepay_auto"
                        cfg["license_activated_at"] = datetime.now().isoformat()
                        save_config(cfg)
                        lm = LicenseManager(cfg)
                        status = lm.get_status()
                except Exception as e:
                    print(f"[LicenseAutoCheck] Lỗi kiểm tra file cục bộ: {e}")

            # 2. Nếu vẫn chưa kích hoạt và không phải chính babyguard.site thì gọi cloud API
            if not status.get("is_lifetime") and cfg.get("remote_access_url") != "https://babyguard.site":
                try:
                    import urllib.request
                    cloud_url = f"https://babyguard.site/api/license/cloud-verify?short_id={short_id}&machine_id={mid}"
                    req = urllib.request.Request(cloud_url, headers={"User-Agent": "BabyGuard-Client/2.0"})
                    with urllib.request.urlopen(req, timeout=2.5) as resp:
                        if resp.status == 200:
                            cdata = json.loads(resp.read().decode("utf-8"))
                            if cdata.get("valid") and cdata.get("license_key"):
                                new_key = cdata["license_key"]
                                cfg["license_key"] = new_key
                                cfg["license_activated_via"] = "cloud_sepay_remote"
                                cfg["license_activated_at"] = datetime.now().isoformat()
                                save_config(cfg)
                                lm = LicenseManager(cfg)
                                status = lm.get_status()
                except Exception:
                    pass

        return {
            "valid": status.get("valid", False),
            "tier": status.get("tier", "TRIAL"),
            "is_lifetime": status.get("is_lifetime", False),
            "status": status.get("status", "trial"),
            "machine_id": status.get("machine_id", ""),
            "license_key": cfg.get("license_key", "")
        }

    @app.get("/api/license/cloud-verify")
    def cloud_verify_license(short_id: str = "", machine_id: str = ""):
        """
        Dịch vụ Xác thực Giấy phép Đám mây (Cloud Licensing Verification) trên babyguard.site:
        Khách hàng ở bất kỳ đâu chuyển khoản 49k, máy tính của họ sẽ gọi về đây để nhận License Key tự động.
        """
        short_id = short_id.strip().upper()
        clean_short = short_id.replace("BG", "").replace("-", "").replace("_", "").strip()
        machine_id = machine_id.strip().upper()
        if not short_id and not machine_id:
            return {"valid": False, "reason": "missing_id"}

        paid_path = os.path.join(BASE_DIR, "paid_licenses.json")
        paid_data = {}
        if os.path.exists(paid_path):
            try:
                with open(paid_path, "r", encoding="utf-8") as pf:
                    paid_data = json.load(pf)
            except Exception:
                paid_data = {}

        # Tra cứu theo short_id hoặc machine_id
        matched_rec = None
        for k, v in paid_data.items():
            k_up = str(k).upper()
            k_clean = k_up.replace("BG", "").replace("-", "").replace("_", "").strip()
            if (short_id and (short_id in k_up or k_up in short_id or (clean_short and clean_short == k_clean))) or (machine_id and (machine_id in k_up or k_up in machine_id)):
                matched_rec = v
                break

        if matched_rec:
            target_mid = machine_id or f"BG-MAC-{short_id}"
            key = matched_rec.get("license_key") or generate_license_key(target_mid, tier="LIFETIME")
            return {
                "valid": True,
                "status": "activated",
                "tier": "LIFETIME",
                "is_lifetime": True,
                "license_key": key,
                "amount_paid": matched_rec.get("amount", 49000),
                "message": "Xác thực thanh toán 49.000đ thành công. Đã cấp bản quyền Vĩnh Viễn!"
            }

        return {
            "valid": False,
            "status": "pending_payment",
            "message": "Chưa ghi nhận thanh toán cho mã máy này. Vui lòng quét mã VietQR và chờ 3-5 giây."
        }

    @app.get("/api/sepay/info")
    def get_sepay_info():
        mid = get_machine_fingerprint()
        short_id = mid.split("-")[-1] if "-" in mid else mid[:6]
        transfer_content = f"BG {short_id}"
        
        cfg = load_config()
        sepay_cfg_path = os.path.join(BASE_DIR, "sepay_config.json")
        sepay_cfg = {}
        if os.path.exists(sepay_cfg_path):
            try:
                with open(sepay_cfg_path, "r", encoding="utf-8") as f:
                    sepay_cfg = json.load(f)
            except Exception:
                pass

        merchant_id = sepay_cfg.get("merchant_id", "SP-TEST-NV5B9824")
        amount = int(sepay_cfg.get("default_amount", 49000))
        tunnel_url = cfg.get("remote_access_url", "https://cam.babyguard.site")
        if tunnel_url in ("https://babyguard.site", "http://babyguard.site"):
            tunnel_url = "https://cam.babyguard.site"
        ipn_url = f"{tunnel_url.rstrip('/')}/api/sepay/ipn"

        bank_bin = sepay_cfg.get("bank_bin", "970422")
        acc_num = sepay_cfg.get("account_number", "1550107316004")
        acc_name = sepay_cfg.get("account_name", "Nguyen Vu Truong Thanh")
        encoded_name = acc_name.replace(" ", "%20")
        encoded_content = transfer_content.replace(" ", "%20")

        return {
            "merchant_id": merchant_id,
            "machine_id": mid,
            "short_id": short_id,
            "transfer_content": transfer_content,
            "amount": amount,
            "currency": "VND",
            "bank_name": "MBBank",
            "account_number": acc_num,
            "account_name": acc_name,
            "ipn_url": ipn_url,
            "checkout_url": f"https://my.sepay.vn/pg/checkout?merchant_id={merchant_id}&amount={amount}&order_id=INV-{short_id}",
            "vietqr_url": f"https://img.vietqr.io/image/{bank_bin}-{acc_num}-compact2.png?amount={amount}&addInfo={encoded_content}&accountName={encoded_name}"
        }

    @app.get("/api/sepay/ipn")
    def sepay_ipn_health():
        return {
            "status": "online",
            "service": "BabyGuard AI SePay IPN Webhook Receiver",
            "method_required": "POST",
            "endpoint": "/api/sepay/ipn",
            "time": datetime.now().isoformat()
        }

    @app.post("/api/sepay/ipn")
    async def sepay_ipn_webhook(request: Request):
        """
        Nhận thông báo thanh toán tức thì (IPN / Webhook) từ SePay.
        Hỗ trợ cả 2 định dạng:
        1. Cổng thanh toán SePay PG (ORDER_PAID)
        2. Webhook biến động số dư SePay Hub (transferType: in)
        3. Test webhook từ SePay dashboard (Gửi test)
        BẮT BUỘC xác thực header Authorization: Apikey <secret_key> khớp với sepay_config.json["secret_key"].
        """
        # Xác thực SePay Authorization Header (Apikey <secret_key>)
        sepay_cfg_path = os.path.join(BASE_DIR, "sepay_config.json")
        expected_secret = ""
        if os.path.exists(sepay_cfg_path):
            try:
                with open(sepay_cfg_path, "r", encoding="utf-8") as sf:
                    expected_secret = str(json.load(sf).get("secret_key", "")).strip()
            except Exception:
                expected_secret = ""

        auth_header = (request.headers.get("authorization") or request.headers.get("x-sepay-apikey") or "").strip()
        provided_key = ""
        if auth_header.lower().startswith("apikey "):
            provided_key = auth_header[7:].strip()
        elif auth_header.lower().startswith("bearer "):
            provided_key = auth_header[7:].strip()
        elif auth_header:
            provided_key = auth_header

        if not expected_secret or not provided_key or not hmac.compare_digest(provided_key, expected_secret):
            client_ip = _get_client_ip_for_audit(request)
            _write_security_audit_log("SEPAY_IPN_UNAUTHORIZED", client_ip, "Từ chối webhook SePay IPN không hợp lệ / thiếu Apikey.")
            return JSONResponse({"success": False, "error": "Unauthorized SePay IPN"}, status_code=401)

        try:
            body = await request.json()
        except Exception:
            body = {}

        print(f"[SePay IPN] Nhận webhook từ SePay: {body}")

        # Kiểm tra nếu là webhook test rỗng hoặc ping
        if body.get("test") is True or body.get("notification_type") == "TEST":
            return {"success": True, "message": "Test ping acknowledged by BabyGuard AI"}

        # Trích xuất dữ liệu giao dịch
        amount = 0
        order_code = ""
        trans_id = str(body.get("id") or body.get("transaction_id") or int(time.time()))

        if "order" in body or body.get("notification_type") == "ORDER_PAID":
            order_data = body.get("order", {})
            amount = float(order_data.get("order_amount", 0) or order_data.get("amount", 0) or 0)
            order_code = str(order_data.get("order_invoice_number") or order_data.get("id") or "")
        elif "transferAmount" in body or body.get("transferType") == "in":
            amount = float(body.get("transferAmount", 0) or 0)
            order_code = str(body.get("code") or body.get("content") or "")
        else:
            amount = float(body.get("amount", 0) or body.get("transferAmount", 0) or 0)
            order_code = str(body.get("content") or body.get("description") or "")

        # Trích xuất Machine Short ID bắt buộc phải có mã đơn hàng BG (VD: 'BG F7A7' hoặc 'BG 29BF')
        import re
        target_short_id = ""
        m_match = re.search(r'\bBG[\s_-]?([A-Za-z0-9]{4,16})\b', order_code, re.IGNORECASE)
        if m_match:
            target_short_id = m_match.group(1).upper()
        else:
            raw_content = f"{body.get('content', '')} {body.get('description', '')} {body.get('code', '')}"
            m_raw = re.search(r'\bBG[\s_-]?([A-Za-z0-9]{4,16})\b', raw_content, re.IGNORECASE)
            if m_raw:
                target_short_id = m_raw.group(1).upper()

        if not target_short_id or amount < 49000:
            client_ip = _get_client_ip_for_audit(request)
            _write_security_audit_log(
                "SEPAY_WEBHOOK_IGNORED",
                client_ip,
                f"Bỏ qua giao dịch không khớp chuẩn BabyGuard (amount={amount}, order_code='{order_code[:60]}')."
            )
            return {
                "success": False,
                "status": "IGNORED_UNMATCHED_TRANSACTION",
                "message": "Giao dịch không chứa mã đơn hàng BG hợp lệ hoặc số tiền < 49.000đ. Đã bỏ qua an toàn."
            }

        # Lưu lịch sử giao dịch SePay
        sepay_history_path = os.path.join(BASE_DIR, "sepay_transactions.json")
        history = []
        if os.path.exists(sepay_history_path):
            try:
                with open(sepay_history_path, "r", encoding="utf-8") as f:
                    history = json.load(f)
            except Exception:
                history = []

        tx_record = {
            "timestamp": datetime.now().isoformat(),
            "transaction_id": trans_id,
            "amount": amount,
            "order_code": order_code,
            "matched_short_id": target_short_id,
            "raw_payload": body
        }
        history.append(tx_record)
        try:
            with open(sepay_history_path, "w", encoding="utf-8") as f:
                json.dump(history[-100:], f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"[SePay IPN] Lỗi lưu lịch sử: {e}")

        # TỰ ĐỘNG TẠO VÀ LƯU BẢN QUYỀN VĨNH VIỄN VÀO CLOUD REGISTRY
        mid = get_machine_fingerprint()
        local_short_id = mid.split("-")[-1] if "-" in mid else mid[:6]
        
        target_machine_for_key = f"BG-MAC-{target_short_id}" if target_short_id else mid
        customer_lifetime_key = generate_license_key(target_machine_for_key, tier="LIFETIME")
        universal_key = generate_license_key("UNIVERSAL", tier="LIFETIME")

        # Ghi nhận vào paid_licenses.json để mọi máy khách hàng có thể gọi về lấy
        paid_path = os.path.join(BASE_DIR, "paid_licenses.json")
        paid_data = {}
        if os.path.exists(paid_path):
            try:
                with open(paid_path, "r", encoding="utf-8") as pf:
                    paid_data = json.load(pf)
            except Exception:
                paid_data = {}

        key_anchor = target_short_id or local_short_id
        paid_data[key_anchor] = {
            "short_id": key_anchor,
            "amount": amount,
            "transaction_id": trans_id,
            "order_code": order_code,
            "license_key": customer_lifetime_key,
            "universal_key": universal_key,
            "paid_at": datetime.now().isoformat()
        }
        try:
            with open(paid_path, "w", encoding="utf-8") as pf:
                json.dump(paid_data, pf, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"[SePay IPN] Lỗi ghi paid_licenses: {e}")

        # Nếu là thanh toán cho máy hiện tại (hoặc không chỉ định thì mặc định active máy hiện tại)
        if not target_short_id or target_short_id == local_short_id or target_short_id in mid:
            cfg = load_config()
            cfg["license_key"] = customer_lifetime_key
            cfg["license_activated_via"] = "sepay_auto"
            cfg["license_activated_at"] = datetime.now().isoformat()
            cfg["last_payment"] = {
                "amount": amount,
                "transaction_id": trans_id,
                "order_code": order_code,
                "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            }
            save_config(cfg)
            LicenseManager(cfg)

        # Gửi thông báo chúc mừng tới Telegram của phụ huynh / Tác giả
        tele_msg = (
            f"🎉 <b>[ĐÃ NHẬN THANH TOÁN 49.000đ - BABYGUARD AI]</b>\n\n"
            f"💰 <b>Số tiền:</b> {amount:,.0f} VNĐ\n"
            f"📋 <b>Mã GD / Nội dung:</b> <code>{order_code or trans_id}</code>\n"
            f"🆔 <b>Mã Máy Khách:</b> <code>{target_short_id or local_short_id}</code>\n"
            f"🔑 <b>Key Vĩnh Viễn:</b> <code>{customer_lifetime_key}</code>\n"
            f"🌐 <b>Key Toàn Năng:</b> <code>{universal_key}</code>\n\n"
            f"✨ <i>Hệ thống đã TỰ ĐỘNG CẤP BẢN QUYỀN VĨNH VIỄN! Khách hàng có thể sử dụng trọn đời không giới hạn.</i> ❤️"
        )
        if alert_manager is not None:
            try:
                alert_manager.send_telegram_text(tele_msg, pin=True, tag_recipients=True)
            except Exception as e:
                print(f"[SePay IPN] Lỗi gửi telegram: {e}")

        return {
            "success": True,
            "message": "Payment verified and lifetime license activated successfully!",
            "status": "LICENSE_ACTIVATED",
            "license_key": customer_lifetime_key,
            "transaction_id": trans_id
        }

    @app.post("/api/sepay/simulate-test-payment")
    def simulate_sepay_test_payment(request: Request):
        if os.environ.get("BABYGUARD_DEV_MODE") != "1":
            return JSONResponse({"error": "Disabled in commercial build"}, status_code=403)
        """Cho phép trải nghiệm luồng tự động kích hoạt tức thì 100% trong 1 click."""
        if not is_local_request(request):
            return JSONResponse({"error": "Forbidden: Local access only"}, status_code=403)
        mid = get_machine_fingerprint()
        lifetime_key = generate_license_key(mid, tier="LIFETIME")
        cfg = load_config()
        cfg["license_key"] = lifetime_key
        cfg["license_activated_via"] = "sepay_simulated_test"
        cfg["license_activated_at"] = datetime.now().isoformat()
        save_config(cfg)
        lm = LicenseManager(cfg)

        tele_msg = (
            f"🧪 <b>[KIỂM THỬ KÍCH HOẠT TỰ ĐỘNG - SEPAY TEST]</b>\n\n"
            f"💰 <b>Số tiền mô phỏng:</b> 199,000 VNĐ\n"
            f"🔑 <b>Key Bản Quyền:</b> <code>{lifetime_key}</code>\n"
            f"✅ <i>Hệ thống đã tự động kích hoạt vĩnh viễn thành công mà không cần gõ key!</i>"
        )
        if alert_manager is not None:
            try:
                alert_manager.send_telegram_text(tele_msg, pin=False)
            except Exception as e:
                print(f"[SePay IPN] Lỗi gửi telegram: {e}")

        return {
            "success": True,
            "message": "Mô phỏng thanh toán thành công! Bản quyền đã được kích hoạt vĩnh viễn tự động.",
            "license_key": lifetime_key,
            "status": lm.get_status()
        }

    @app.get("/api/system/audit")
    def run_system_audit():
        cfg = load_config()
        lm = LicenseManager(cfg)
        lic_stat = lm.get_status()

        # 1. Camera check
        cam_ok = vision_tracker is not None and getattr(vision_tracker, "is_running", False)
        # 2. Audio check
        audio_ok = audio_detector is not None and getattr(audio_detector, "is_running", False)
        # 3. Models check (7 Commercial ONNX/MediaPipe models in RESOURCE_DIR)
        required_models = [
            "yolox_tiny.onnx",
            "rtmpose_s.onnx",
            "face_detection_yunet.onnx",
            "face_landmarker.task",
            "depth_anything_v2_small.onnx",
            "silero_vad.onnx",
            "yamnet.onnx",
        ]
        models_ok = all(
            os.path.exists(os.path.join(RESOURCE_DIR, "models", m)) or os.path.exists(os.path.join(BASE_DIR, "models", m))
            for m in required_models
        )
        # 4. Gemini check
        gemini_key = str(cfg.get("gemini_api_key", "")).strip()
        gemini_ok = bool(gemini_key and len(gemini_key) > 10)
        # 5. Telegram check
        tg_token = str(cfg.get("telegram_bot_token", "")).strip()
        tg_chat = str(cfg.get("telegram_chat_id", "")).strip()
        tg_ok = bool(tg_token and tg_chat)
        # 6. Medical RAG check
        proto_path = os.path.join(RESOURCE_DIR, "medical_knowledge", "infant_first_aid_protocols.json")
        if not os.path.exists(proto_path):
            proto_path = os.path.join(BASE_DIR, "medical_knowledge", "infant_first_aid_protocols.json")
        rag_ok = os.path.exists(proto_path)
        # 7. Drive check
        from google_drive_sync import get_google_drive_status
        drive_stat = get_google_drive_status(cfg)

        return {
            "timestamp": datetime.now().isoformat(),
            "overall_healthy": cam_ok and audio_ok and models_ok and lic_stat.get("valid", False),
            "license": lic_stat,
            "subsystems": {
                "camera_stream": {"status": "online" if cam_ok else "offline", "healthy": cam_ok},
                "audio_detector": {"status": "online" if audio_ok else "offline", "healthy": audio_ok},
                "ai_models": {"status": "loaded" if models_ok else "missing", "healthy": models_ok},
                "gemini_hybrid_cloud": {"status": "configured" if gemini_ok else "not_configured", "healthy": gemini_ok},
                "telegram_alerts": {"status": "configured" if tg_ok else "unpaired", "healthy": tg_ok},
                "medical_rag_protocols": {"status": "ready" if rag_ok else "missing", "healthy": rag_ok},
                "google_drive_sync": drive_stat
            }
        }

    class ConfigToggle(BaseModel):
        key: str
        value: bool

    @app.post("/api/config/toggle")
    def toggle_config(request: Request, payload: ConfigToggle):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        if payload.key == "language":
            val = "en" if payload.value is True else ("vi" if payload.value is False else str(payload.value))
            cfg["language"] = val
        else:
            cfg[payload.key] = payload.value
        save_config(cfg)
        
        alert_manager.update_config(cfg)
        if any(k in update_data for k in ('telegram_bot_token', 'telegram_chat_id', 'telegram_enabled')):
            threading.Thread(target=_sync_cloud_story_vault_bg, args=(dict(cfg),), daemon=True).start()
        video_recorder.update_config(cfg)
        if gemini_verifier is not None:
            gemini_verifier.update_config(cfg)
        if hasattr(vision_tracker, payload.key):
            setattr(vision_tracker, payload.key, payload.value)
        if hasattr(audio_detector, payload.key):
            setattr(audio_detector, payload.key, payload.value)
        print(f"[BabyGuard AI] Toggle updated: {payload.key} = {payload.value}")
        return {"success": True, "key": payload.key, "value": payload.value, "config": cfg}

    # --- PEDIATRIC GROWTH TRACKING & MONTHLY REMINDER APIS ---
    @app.get("/api/growth")
    def get_growth_api(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        b_date = cfg.get("baby_birth_date", "2026-09-05")
        gender = cfg.get("baby_gender", "boy")
        growth_eval = growth_tracker.evaluate_growth(b_date, gender)
        return {
            "success": True,
            "baby_name": cfg.get("baby_name", "Bé"),
            "baby_birth_date": b_date,
            "baby_gender": gender,
            "age_info": calculate_exact_age(b_date),
            "growth_evaluation": growth_eval,
            "ai_analysis": growth_tracker.get_latest_ai_analysis(),
            "monthly_reminder": growth_tracker.should_trigger_monthly_reminder()
        }

    class GrowthRecordPayload(BaseModel):
        weight_kg: float
        height_cm: float
        head_circ_cm: Optional[float] = None
        date: Optional[str] = None
        note: Optional[str] = ""

    @app.post("/api/growth")
    def add_growth_api(request: Request, payload: GrowthRecordPayload):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        rec = growth_tracker.add_record(
            weight_kg=payload.weight_kg,
            height_cm=payload.height_cm,
            head_circ_cm=payload.head_circ_cm,
            record_date_str=payload.date,
            note=payload.note
        )
        b_date = cfg.get("baby_birth_date", "2026-09-05")
        gender = cfg.get("baby_gender", "boy")
        b_name = cfg.get("baby_name", "Bé")

        # Cập nhật ngay lập tức phân tích lâm sàng chuẩn WHO theo số đo mới nhất
        ai_analysis = growth_tracker.generate_instant_ai_summary(b_date, gender, b_name)
        growth_eval = growth_tracker.evaluate_growth(b_date, gender)

        # Gọi Gemini AI nâng cao trong background thread (không làm chậm hay treo phản hồi của ba mẹ)
        if gemini_verifier is not None and gemini_verifier.is_ready():
            def _async_gemini_growth():
                try:
                    prev_rec = None
                    history = growth_eval.get("history", [])
                    for idx, r in enumerate(history):
                        if r.get("date") == rec.get("date") and idx > 0:
                            prev_rec = history[idx - 1]
                            break
                    if not prev_rec and len(history) >= 2:
                        prev_rec = history[-2]

                    ai_res = gemini_verifier.consult_growth_progress(
                        baby_name=b_name,
                        age_display=growth_eval.get("age_info", {}).get("age_display", "1.5 tháng tuổi"),
                        gender="Bé Trai" if gender == "boy" else "Bé Gái",
                        current_rec=rec,
                        prev_rec=prev_rec,
                        who_standard=growth_eval.get("who_standards")
                    )
                    if ai_res and ai_res.get("success"):
                        growth_tracker.save_ai_analysis(ai_res.get("analysis"))
                except Exception as e:
                    print(f"[Growth] Lỗi ngầm Gemini đánh giá tăng trưởng WHO: {e}")

            threading.Thread(target=_async_gemini_growth, daemon=True).start()

        return {
            "success": True,
            "record": rec,
            "growth_evaluation": growth_eval,
            "ai_analysis": ai_analysis,
            "monthly_reminder": growth_tracker.should_trigger_monthly_reminder()
        }

    @app.delete("/api/growth/{date_str}")
    def delete_growth_api(request: Request, date_str: str):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        success = growth_tracker.delete_record(date_str)
        b_date = cfg.get("baby_birth_date", "2026-09-05")
        gender = cfg.get("baby_gender", "boy")
        growth_eval = growth_tracker.evaluate_growth(b_date, gender)
        return {
            "success": success,
            "growth_evaluation": growth_eval,
            "ai_analysis": growth_tracker.get_latest_ai_analysis(),
            "monthly_reminder": growth_tracker.should_trigger_monthly_reminder()
        }

    # =========================================================================
    # VACCINE TRACKER REST APIS (LỊCH TIÊM CHỦNG QUỐC GIA & DỊCH VỤ)
    # =========================================================================
    class VaccineUpdateRequest(BaseModel):
        vaccine_id: str
        completed: bool
        injected_date: str = ""
        note: str = ""

    class VaccineAddRequest(BaseModel):
        milestone_id: str = "milestone_2m"
        name: str
        disease: str = ""
        injected_date: str = ""
        note: str = ""
        completed: bool = False

    class VaccineScheduleCountryRequest(BaseModel):
        country: str

    @app.get("/api/vaccines")
    def get_vaccines(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        b_date = cfg.get("baby_birth_date", "2026-09-05")
        lang = request.query_params.get("lang") or cfg.get("language") or cfg.get("ui_lang") or "vi"
        country = request.query_params.get("country") or None
        sched = vaccine_tracker.get_schedule(b_date, country=country, lang=lang)
        sched["baby_name"] = cfg.get("baby_name", "Bé A Siu")
        return sched

    @app.post("/api/vaccines/schedule")
    def set_vaccine_schedule_country(request: Request, req: VaccineScheduleCountryRequest):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        try:
            chosen = vaccine_tracker.set_schedule_country(req.country)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        b_date = cfg.get("baby_birth_date", "2026-09-05")
        lang = cfg.get("language") or cfg.get("ui_lang") or "vi"
        sched = vaccine_tracker.get_schedule(b_date, country=chosen, lang=lang)
        sched["baby_name"] = cfg.get("baby_name", "Bé A Siu")
        return {"success": True, "country": chosen, "schedule": sched}

    @app.post("/api/vaccines/update")
    def update_vaccine_status(request: Request, req: VaccineUpdateRequest):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        success = vaccine_tracker.update_record(
            vaccine_id=req.vaccine_id,
            completed=req.completed,
            injected_date=req.injected_date,
            note=req.note
        )
        b_date = cfg.get("baby_birth_date", "2026-09-05")
        return {
            "success": success,
            "schedule": vaccine_tracker.get_schedule(b_date)
        }

    @app.post("/api/vaccines/add")
    def add_custom_vaccine(request: Request, req: VaccineAddRequest):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        new_item = vaccine_tracker.add_custom_vaccine(
            milestone_id=req.milestone_id,
            name=req.name,
            disease=req.disease,
            injected_date=req.injected_date,
            note=req.note,
            completed=req.completed
        )
        b_date = cfg.get("baby_birth_date", "2026-09-05")
        return {
            "success": True,
            "item": new_item,
            "schedule": vaccine_tracker.get_schedule(b_date)
        }

    @app.delete("/api/vaccines/{vaccine_id}")
    def delete_custom_vaccine(request: Request, vaccine_id: str):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        success = vaccine_tracker.delete_custom_vaccine(vaccine_id)
        b_date = cfg.get("baby_birth_date", "2026-09-05")
        return {
            "success": success,
            "schedule": vaccine_tracker.get_schedule(b_date)
        }

    # =========================================================================
    # DAILY STORY REST APIS (1 NGÀY 1 CÂU CHUYỆN Ý NGHĨA & DẠY CON)
    # =========================================================================
    def _build_story_daily_context(b_date: str) -> dict:
        v_info = _extract_vaccine_context(b_date)
        due_v = v_info.get("due_or_overdue_vaccines") or []
        counts = alert_manager.get_daily_event_counts() if alert_manager else {}
        ho = sleep_tracker.get_head_orientation_stats() if sleep_tracker else {}
        dom = ho.get("dominant_side")
        dom_vi = "Trái" if dom == "left" else ("Phải" if dom == "right" else None)
        return {
            "total_sleep_hours": round(float(getattr(sleep_tracker, "total_sleep_today", 0.0)) / 3600.0, 1) if sleep_tracker else 0.0,
            "cough_count": int(counts.get("cough_count", 0)),
            "choke_count": int(counts.get("choke_risk_count", 0)),
            "head_bias_side": dom_vi if ho.get("is_imbalanced") else None,
            "has_urgent_vaccine": v_info.get("has_urgent_due", False),
            "vaccine_names": ", ".join([v.get("name", "") for v in due_v[:2]]),
            "recently_vaccinated": len(v_info.get("recently_injected_vaccines") or []) > 0,
        }

    @app.get("/api/daily-story")
    def get_daily_story():
        import baby_profile
        cfg = load_config()
        pro_err = _require_pro_license("daily_story", cfg)
        if pro_err:
            return pro_err
        b_date = cfg.get("baby_birth_date", "2026-09-29")
        age_prof = baby_profile.calculate_exact_age_profile(b_date)
        story = daily_story_tracker.get_today_story(
            gemini_verifier=gemini_verifier,
            baby_name=cfg.get("baby_name", "Bé"),
            age_display=age_prof["age_display"],
            age_days=age_prof["total_days"],
            age_profile=age_prof,
            daily_context=_build_story_daily_context(b_date),
        )
        return {"success": True, "story": story}

    @app.post("/api/daily-story/refresh")
    def refresh_daily_story(request: Request):
        import baby_profile
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        pro_err = _require_pro_license("daily_story", cfg)
        if pro_err:
            return pro_err
        b_date = baby_profile.get_birth_date(cfg) if hasattr(baby_profile, "get_birth_date") else cfg.get("baby_birth_date", "2026-09-29")
        age_prof = baby_profile.calculate_exact_age_profile(b_date)
        story = daily_story_tracker.get_today_story(
            gemini_verifier=gemini_verifier,
            baby_name=cfg.get("baby_name", "Bé"),
            age_display=age_prof["age_display"],
            force_refresh=True,
            age_days=age_prof["total_days"],
            age_profile=age_prof,
            daily_context=_build_story_daily_context(b_date),
        )
        return {"success": True, "story": story}

    # =========================================================================
    # BABYGUARD AI v3.0 — LONGITUDINAL INSIGHTS & 1-CLICK DOCTOR PDF EXPORT
    # =========================================================================
    @app.get("/api/insights/v3")
    def get_v3_insights(request: Request):
        import baby_profile, pediatric_insights
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        pro_err = _require_pro_license("ai_insights", cfg)
        if pro_err:
            return pro_err
        b_date = baby_profile.get_birth_date(cfg) if hasattr(baby_profile, "get_birth_date") else cfg.get("baby_birth_date", "2026-09-29")
        age_prof = baby_profile.calculate_exact_age_profile(b_date)
        counts = alert_manager.get_daily_event_counts() if alert_manager else {}
        care_log = alert_manager.get_care_log_summary() if (alert_manager and hasattr(alert_manager, "get_care_log_summary")) else {}
        cur_sleep_h = round(float(getattr(sleep_tracker, "total_sleep_today", 0.0)) / 3600.0, 1) if sleep_tracker else 0.0
        hist = getattr(sleep_tracker, "daily_history", []) if sleep_tracker else []

        wonder = pediatric_insights.get_wonder_week_status(age_prof["total_days"])
        trend_7d = pediatric_insights.analyze_7day_anomaly_trend(
            current_cough=int(counts.get("cough_count", 0)),
            current_sleep_h=cur_sleep_h,
            daily_history=hist,
        )
        heatmap = (
            vision_tracker.trajectory_tracker.get_heatmap_summary()
            if (vision_tracker and getattr(vision_tracker, "trajectory_tracker", None))
            else {"has_data": False}
        )
        vis_st = vision_tracker.get_status() if vision_tracker else {}
        aud_st = audio_detector.get_status() if audio_detector else {}
        return {
            "success": True,
            "age_profile": age_prof,
            "wonder_weeks": wonder,
            "trend_7d": trend_7d,
            "care_log": care_log,
            "sleep_heatmap": heatmap,
            "environment": {
                "room_brightness": vis_st.get("room_brightness", 128.0),
                "room_light_status_vi": vis_st.get("room_light_status_vi", ""),
                "night_enhance_active": vis_st.get("night_enhance_active", False),
                "ambient_db": aud_st.get("ambient_db", 35.0),
                "noise_too_loud": aud_st.get("noise_too_loud", False),
                "noise_status_vi": aud_st.get("noise_status_vi", ""),
            },
            "face_3d": {
                "is_yawning": vis_st.get("is_yawning", False),
                "yawn_count_15m": vis_st.get("yawn_count_15m", 0),
                "is_in_pain": vis_st.get("is_in_pain", False),
                "pain_score": vis_st.get("pain_score", 0.0),
                "head_orientation_vi": vis_st.get("head_orientation_vi", "Chính giữa"),
            },
            "cry_translation": aud_st.get("cry_translation"),
            "motor_milestones": vis_st.get("motor_milestones", []),
            "trajectory": vis_st.get("trajectory", {}),
        }

    @app.get("/api/health/doctor-report", response_class=HTMLResponse)
    def get_doctor_visit_report(request: Request, lang: str = ""):
        """Xuất Hồ sơ Sức khỏe 1 trang chuẩn in A4 / Lưu PDF khi đưa bé đi khám Bác sĩ Nhi."""
        import baby_profile, pediatric_insights
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        ai_ok, _ = _sync_license_and_ai_state(cfg)
        if not ai_ok:
            req_lang = (lang or "").strip().lower()
            cfg_lang = str(cfg.get("language", "") or "").strip().lower()
            is_en = (
                req_lang.startswith("en")
                or (not req_lang.startswith("vi") and cfg_lang.startswith("en"))
                or (not req_lang and not cfg_lang and request.headers.get("accept-language", "").lower().startswith("en"))
            )
            return HTMLResponse(content=_render_doctor_report_locked_html(is_en=is_en), status_code=403)
        b_name = cfg.get("baby_name", "Bé")
        b_date = baby_profile.get_birth_date(cfg) if hasattr(baby_profile, "get_birth_date") else cfg.get("baby_birth_date", "2026-09-29")
        gender = cfg.get("baby_gender", "boy")
        age_prof = baby_profile.calculate_exact_age_profile(b_date)
        growth_eval = growth_tracker.evaluate_growth(b_date, gender) if growth_tracker else {}
        vac_sched = vaccine_tracker.get_schedule(b_date) if vaccine_tracker else {}
        hist = getattr(sleep_tracker, "daily_history", []) if sleep_tracker else []
        care_log = alert_manager.get_care_log_summary() if (alert_manager and hasattr(alert_manager, "get_care_log_summary")) else {}
        counts = alert_manager.get_daily_event_counts() if alert_manager else {}
        cur_sleep_h = round(float(getattr(sleep_tracker, "total_sleep_today", 0.0)) / 3600.0, 1) if sleep_tracker else 0.0
        trend_7d = pediatric_insights.analyze_7day_anomaly_trend(int(counts.get("cough_count", 0)), cur_sleep_h, hist)
        wonder = pediatric_insights.get_wonder_week_status(age_prof["total_days"])
        html = pediatric_insights.render_doctor_visit_html_report(
            baby_name=b_name,
            age_profile=age_prof,
            growth_eval=growth_eval,
            vaccine_sched=vac_sched,
            daily_history=hist,
            care_log=care_log,
            trend_7d=trend_7d,
            wonder_week=wonder,
        )
        req_lang = (lang or "").strip().lower()
        if not req_lang:
            cfg_lang = cfg.get("language", "")
            if cfg_lang is True or str(cfg_lang).lower() == "en":
                req_lang = "en"
            elif request.headers.get("accept-language", "").lower().startswith("en"):
                req_lang = "en"
        if req_lang == "en":
            en_replacements = [
                ('<html lang="vi">', '<html lang="en">'),
                ("HỒ SƠ TÓM TẮT THEO DÕI NHI KHOA TẠI NHÀ", "PEDIATRIC HOME TELEMETRY & CLINICAL SBAR SUMMARY"),
                ("In / Lưu PDF (A4)", "Print / Save PDF (A4)"),
                ("Bệnh nhi:", "Infant:"),
                ("Tuổi:", "Age:"),
                ("Ngày sinh:", "DOB:"),
                ("Xuất báo cáo:", "Generated:"),
                ("SÀNG LỌC CẤP TÍNH (WHO IMCI): KHÔNG GHI NHẬN CỜ ĐỎ TRONG 24H QUA", "ACUTE TRIAGE (WHO IMCI): NO RED-FLAG INDICATORS RECORDED IN PAST 24H"),
                ("CẦN BÁC SĨ LƯU Ý (WHO IMCI TRIAGE FLAGS)", "CLINICAL ATTENTION FLAGS (WHO IMCI TRIAGE)"),
                ("Nhịp thở trong giới hạn tham chiếu theo tuổi (", "Respiratory rate within age-matched WHO reference ("),
                ("), không ghi nhận sốt ≥ 38.0°C hoặc biến động bất thường cấp tính.", "), no fever ≥ 38.0°C or acute clinical anomalies observed."),
                ("1. Dữ liệu Lâm sàng &amp; Nhân trắc (WHO / AAP / AASM)", "1. Clinical Vitals &amp; Anthropometry (WHO / AAP / AASM)"),
                ("Nhân trắc &amp; Tăng trưởng (WHO Child Growth)", "Anthropometry &amp; WHO Child Growth"),
                ("Cân nặng hiện tại", "Current Weight"),
                ("Chiều dài / Chiều cao", "Length / Height"),
                ("Đánh giá chuẩn WHO", "WHO Growth Assessment"),
                ("Nằm trong ngưỡng an toàn chuẩn WHO", "Within healthy WHO range"),
                ("dưới mức trung vị", "below median"),
                ("trên mức trung vị", "above median"),
                ("chuẩn trung vị", "at WHO median"),
                ("Giai đoạn phát triển", "Developmental Stage"),
                ("Tuần nắng đẹp (Tuần thứ ", "Sunny Week (Week "),
                (") — Tâm trạng ổn định", ") — Stable Temperament"),
                ("Tuần khủng hoảng (Wonder Week ", "Wonder Week Leap (Week "),
                ("Sắp bước vào Tuần Khủng Hoảng #", "Upcoming Wonder Week Leap #"),
                ("Đang trong Tuần Khủng Hoảng #", "Active Wonder Week Leap #"),
                ("(còn ", "(in "),
                (" ngày):", " days):"),
                (" ngày)", " days)"),
                ("Cảm nhận thế giới giác quan", "Changing Sensations"),
                ("Nhận biết các khuôn mẫu", "Patterns & Shapes"),
                ("Sự chuyển tiếp mượt mà", "Smooth Transitions"),
                ("Chuỗi sự kiện", "Events & Sequences"),
                ("Mối quan hệ không gian", "Spatial Relationships"),
                ("Phân loại thế giới", "Categorizing"),
                ("Trình tự logic", "Sequences"),
                ("Các chương trình hành động", "Programs"),
                ("Nguyên tắc & Quy luật", "Principles"),
                ("Hệ thống tổng thể", "Systems"),
                ("Chưa nhập kg", "Not entered"),
                ("Chưa nhập cm", "Not entered"),
                ("Đang cập nhật", "Updating"),
                ("Chưa có dữ liệu lịch sử nhiều ngày", "Accumulating multi-day longitudinal sleep history"),
                ("Hô hấp &amp; Thân nhiệt (WHO IMCI)", "Respiration &amp; Temperature (WHO IMCI)"),
                ("Ngưỡng nhịp thở tham chiếu", "WHO Reference Resp Rate"),
                ("Nhịp thở TB gần nhất", "Latest Mean Resp Rate"),
                ("lần/phút", "breaths/min"),
                (" l/p", " BPM"),
                ("Thân nhiệt 24h", "24h Temperature"),
                ("Không sốt / Chưa đo", "Afebrile / Not measured"),
                ("Xu hướng 7 ngày", "7-Day Baseline Trend"),
                ("Đường chuẩn 7 ngày của bé: Trung bình ", "7-day baseline: Mean "),
                ("h ngủ/ngày • ", "h sleep/day • "),
                (" lần ho/ngày. Nhịp sinh học ổn định.", " coughs/day. Stable circadian rhythm."),
                ("Ổn định", "Stable"),
                ("Dinh dưỡng &amp; Bài tiết 24h (Intake / Output)", "24h Nutrition &amp; Output (Intake / Output)"),
                ("Số cữ bú / Tổng lượng sữa", "Feedings / Total Volume"),
                (" cữ (", " feeds ("),
                ("Tã ướt (Nước tiểu)", "Wet Diapers (Urine)"),
                (" tã / 24h", " diapers / 24h"),
                ("Tã bẩn (Phân)", "Soiled Diapers (Stool)"),
                (" lần / 24h", " stools / 24h"),
                ("Khuyến nghị giấc ngủ (AASM)", "AASM Recommended Sleep"),
                ("Tiêm chủng (EPI / VNVC)", "Immunization Status"),
                ("Tỷ lệ hoàn thành theo tuổi", "Age-Matched Completion"),
                ("Mũi đến hạn / Cần lưu ý", "Due / Upcoming Doses"),
                ("Đã hoàn thành các mũi đến hạn", "Up to date on scheduled doses"),
                ("Vắc-xin 6 trong 1 (hoặc 5 trong 1) — Mũi ", "Hexavalent 6-in-1 (DTaP-IPV-Hib-HepB) — Dose "),
                ("Vắc-xin Rota Virus — Liều ", "Rotavirus Oral Vaccine — Dose "),
                ("Vắc-xin Phế cầu khuẩn — Mũi ", "Pneumococcal Conjugate (PCV) — Dose "),
                ("Nguồn dữ liệu theo dõi", "Telemetry Source"),
                ("Camera quang học AI + Nhật ký phụ huynh", "100% Local Optical Vision + Parent Care Log"),
                ("2. Diễn biến Dọc 10 Ngày Gần Nhất (Chu kỳ 24h neo 07:00 sáng)", "2. 10-Day Longitudinal Telemetry (24h Cycle Anchored at 07:00 AM)"),
                ("<th>Ngày</th>", "<th>Date</th>"),
                ("<th>Tổng giấc ngủ</th>", "<th>Total Sleep</th>"),
                ("<th>Nhịp thở TB (BPM)</th>", "<th>Mean Resp (BPM)</th>"),
                ("<th>Số lần ho</th>", "<th>Night Coughs</th>"),
                ("<th>Sặc / Trớ</th>", "<th>Choke / Spit-up</th>"),
                ("<th>Nghiêng đầu 3D (AAP)</th>", "<th>3D Head-Tilt (L/C/R)</th>"),
                ("% T / ", "% L / "),
                ("% G / ", "% C / "),
                ("% P</td>", "% R</td>"),
                (" phút</td>", " min</td>"),
                ("Chưa có dữ liệu lịch sử nhiều ngày", "Multi-day longitudinal history accumulating"),
                ("3. Ghi chú đánh giá &amp; Chỉ định của Bác sĩ Nhi khoa (Physician Assessment &amp; Plan)", "3. Pediatrician Assessment &amp; Clinical Plan"),
                ("<b>Tuyên bố giới hạn y tế (Clinical Disclaimer):</b> Bản tóm tắt này được tổng hợp tự động từ hệ thống giám sát tại nhà BabyGuard AI (quang học không tiếp xúc, phân tích âm thanh và nhật ký phụ huynh) nhằm cung cấp dữ liệu tham chiếu hỗ trợ Bác sĩ chuyên khoa Nhi trong quá trình thăm khám. Hệ thống không phải là thiết bị y tế chẩn đoán và không thay thế khám lâm sàng trực tiếp.", "<b>Clinical Disclaimer:</b> This summary is automatically compiled by the on-device BabyGuard home nursery monitor (contactless optical chest tracking, acoustic analysis, and parent logs) as longitudinal reference context for your pediatrician. BabyGuard is a consumer wellness monitor, NOT a diagnostic medical device, and does not replace direct clinical examination."),
                ("Đạt chuẩn trung vị WHO", "At WHO median"),
                ("Đạt at WHO median WHO", "At WHO median"),
                ("Nhẹ cân so với chuẩn WHO", "Below WHO reference"),
                ("Vượt trên chuẩn WHO", "Above WHO reference"),
                ("Rất tốt", "Optimal"),
                ("Đang tích lũy dữ liệu tối thiểu 3–7 ngày để tạo đường chuẩn sinh học riêng của bé.", "Accumulating 3–7 days of baseline telemetry to establish your baby's personalized circadian reference."),
                ("Đang tích lũy dữ liệu tối thiểu 3-7 ngày để tạo đường chuẩn sinh học riêng của bé.", "Accumulating 3-7 days of baseline telemetry to establish your baby's personalized circadian reference."),
                ("Chưa nhập", "Not entered"),
                ("Đang cập nhật", "Updating"),
                (" thg ", " mos "),
                (" tháng ", " months "),
                (" ngày", " days"),
            ]
            for vi_s, en_s in en_replacements:
                html = html.replace(vi_s, en_s)
        return HTMLResponse(content=html)

    @app.post("/api/security/rotate-access-key")
    def rotate_camera_access_key(request: Request):
        """Thu hồi toàn bộ link camera cũ & cấp chìa khóa 128-bit mới, tự động gửi về Telegram gia đình."""
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        new_key = "bg_" + secrets.token_hex(16)
        cfg["access_key"] = new_key
        save_config(cfg)
        if alert_manager:
            alert_manager.update_config({"access_key": new_key})
            try:
                alert_manager.send_telegram_text(
                    "🔐 <b>Đã đổi Link Bảo Mật Camera mới!</b>\n"
                    "<i>Toàn bộ link cũ và thiết bị đã chia sẻ trước đó đều bị thu hồi ngay lập tức. Ba mẹ bấm link mới bên dưới để xem camera:</i>"
                )
            except Exception:
                pass
        base_url = str(cfg.get("remote_access_url", "https://cam.babyguard.site")).strip().rstrip("/")
        if not base_url or base_url in ("https://babyguard.site", "http://babyguard.site"):
            base_url = "https://cam.babyguard.site"
        resp = JSONResponse({
            "status": "ok",
            "new_url": f"{base_url}/cam/{new_key}",
            "message": "Đã thu hồi toàn bộ link cũ và gửi link bảo mật mới qua Telegram."
        })
        resp.set_cookie(
            key="babyguard_auth",
            value=new_key,
            max_age=365 * 24 * 3600,
            httponly=True,
            samesite="lax"
        )
        return resp

    class ConfigUpdate(BaseModel):
        baby_name: str = None
        baby_age_months: int = None
        baby_birth_date: str = None
        baby_gender: str = None
        remote_access_url: str = None
        safe_zone_polygon: list = None
        gemini_api_key: str = None
        gemini_enabled: bool = None
        gemini_verify_alerts: bool = None
        gemini_filter_moments: bool = None
        gemini_model: str = None
        setup_completed: bool = None
        camera_source_type: str = None
        camera_rtsp_url: str = None
        camera_index: int = None
        audio_device_index: int = None
        google_drive_enabled: bool = None
        google_drive_path: str = None
        telegram_enabled: bool = None
        telegram_bot_token: str = None
        telegram_chat_id: str = None
        telegram_recipients: list = None
        telegram_send_video: bool = None
        telegram_notify_motion: bool = None
        sound_alert_on_mac: bool = None
        cry_threshold: float = None
        cough_threshold: float = None
        choke_threshold: float = None
        motion_threshold: float = None
        alert_cooldown_seconds: int = None
        record_on_event: bool = None
        pre_roll_seconds: int = None
        post_roll_seconds: int = None
        max_storage_gb: float = None
        max_retention_days: int = None
        prone_alert_enabled: bool = None
        covered_face_alert: bool = None
        danger_zone_enabled: bool = None
        cry_alert_enabled: bool = None
        cough_alert_enabled: bool = None
        choke_alert_enabled: bool = None
        breathing_monitor_enabled: bool = None
        sleep_analytics_enabled: bool = None
        wake_window_predictor: bool = None
        cute_moments_enabled: bool = None
        auto_soothing_enabled: bool = None
        safe_zone_top: float = None
        safe_zone_bottom: float = None
        safe_zone_left: float = None
        safe_zone_right: float = None
        danger_zone_y_percent: float = None
        danger_zone_x_percent: float = None
        auto_lullaby_on_cry: bool = None
        selected_lullaby: str = None
        ptz_auto_tracking: bool = None

    @app.post("/api/config")
    def update_config(request: Request, payload: ConfigUpdate):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        raw_dict = payload.dict(exclude_unset=True)
        update_data = {k: v for k, v in raw_dict.items() if v is not None}

        if "telegram_bot_token" in update_data and not str(update_data["telegram_bot_token"]).strip():
            update_data.pop("telegram_bot_token", None)
        if "telegram_chat_id" in update_data and not str(update_data["telegram_chat_id"]).strip():
            update_data.pop("telegram_chat_id", None)

        cfg.update(update_data)
        save_config(cfg)
        
        alert_manager.update_config(cfg)
        video_recorder.update_config(cfg)
        if gemini_verifier is not None:
            gemini_verifier.update_config(cfg)

        # Đổi nóng nguồn Camera (USB hoặc RTSP Wi-Fi) nếu người dùng thay đổi
        src_type = cfg.get("camera_source_type", "usb")
        rtsp_url = str(cfg.get("camera_rtsp_url", "")).strip()
        if src_type == "rtsp" and rtsp_url:
            vision_tracker.switch_camera(rtsp_url)
        elif "camera_index" in update_data or "camera_source_type" in update_data:
            vision_tracker.switch_camera(int(cfg.get("camera_index", 0)))

        ptz_controller.update_config(cfg)
        if "camera_source_type" in update_data or "camera_rtsp_url" in update_data or "camera_index" in update_data:
            threading.Thread(target=ptz_controller.probe_camera, args=(src_type, rtsp_url), daemon=True).start()

        # Đổi nóng cổng Micro thu âm nếu người dùng thay đổi
        if "audio_device_index" in update_data and hasattr(audio_detector, "switch_device"):
            audio_detector.switch_device(int(cfg.get("audio_device_index", 0)))

        if "cry_threshold" in update_data:
            audio_detector.cry_threshold = cfg.get("cry_threshold", 0.3)
        if "cough_threshold" in update_data:
            audio_detector.cough_threshold = cfg.get("cough_threshold", 0.25)
        if "choke_threshold" in update_data:
            audio_detector.choke_threshold = cfg.get("choke_threshold", 0.20)
        if "motion_threshold" in update_data:
            vision_tracker.motion_threshold = cfg.get("motion_threshold", 18.0)
            
        for k in ["prone_alert_enabled", "covered_face_alert", "danger_zone_enabled",
                  "breathing_monitor_enabled", "cute_moments_enabled", "show_baby_box", "show_skeleton"]:
            if k in update_data and hasattr(vision_tracker, k):
                setattr(vision_tracker, k, update_data[k])
                
        for k in ["cry_alert_enabled", "cough_alert_enabled", "choke_alert_enabled"]:
            if k in update_data and hasattr(audio_detector, k):
                setattr(audio_detector, k, update_data[k])

        def _clean_coord_val(val, default_val, max_d):
            try:
                v = float(val) if val is not None else default_val
                if v > 1.0:
                    v = v / 1000.0 if v <= 1000.0 else v / max_d
                return round(max(0.01, min(0.99, v)), 3)
            except Exception:
                return default_val

        if "safe_zone_polygon" in update_data and isinstance(update_data["safe_zone_polygon"], list) and len(update_data["safe_zone_polygon"]) == 4:
            clean_poly = []
            for p in update_data["safe_zone_polygon"]:
                clean_poly.append([
                    _clean_coord_val(p[0], 0.15, 1280.0),
                    _clean_coord_val(p[1], 0.18, 720.0)
                ])
            vision_tracker.safe_zone_polygon = clean_poly
            xs = [p[0] for p in vision_tracker.safe_zone_polygon]
            ys = [p[1] for p in vision_tracker.safe_zone_polygon]
            vision_tracker.safe_zone_left = round(min(xs), 3)
            vision_tracker.safe_zone_right = round(max(xs), 3)
            vision_tracker.safe_zone_top = round(min(ys), 3)
            vision_tracker.safe_zone_bottom = round(max(ys), 3)
            cfg["safe_zone_left"] = vision_tracker.safe_zone_left
            cfg["safe_zone_right"] = vision_tracker.safe_zone_right
            cfg["safe_zone_top"] = vision_tracker.safe_zone_top
            cfg["safe_zone_bottom"] = vision_tracker.safe_zone_bottom
            cfg["safe_zone_polygon"] = vision_tracker.safe_zone_polygon
            save_config(cfg)
        else:
            if "safe_zone_top" in update_data:
                vision_tracker.safe_zone_top = _clean_coord_val(cfg.get("safe_zone_top"), 0.18, 720.0)
                cfg["safe_zone_top"] = vision_tracker.safe_zone_top
            if "safe_zone_bottom" in update_data:
                vision_tracker.safe_zone_bottom = _clean_coord_val(cfg.get("safe_zone_bottom"), 0.95, 720.0)
                cfg["safe_zone_bottom"] = vision_tracker.safe_zone_bottom
                vision_tracker.danger_zone_y_percent = vision_tracker.safe_zone_bottom
            if "safe_zone_left" in update_data:
                vision_tracker.safe_zone_left = _clean_coord_val(cfg.get("safe_zone_left"), 0.15, 1280.0)
                cfg["safe_zone_left"] = vision_tracker.safe_zone_left
            if "safe_zone_right" in update_data:
                vision_tracker.safe_zone_right = _clean_coord_val(cfg.get("safe_zone_right"), 0.92, 1280.0)
                cfg["safe_zone_right"] = vision_tracker.safe_zone_right
                vision_tracker.danger_zone_x_percent = vision_tracker.safe_zone_right
            save_config(cfg)
        return {"success": True, "config": cfg}

    @app.get("/api/camera/ptz/status")
    def get_camera_ptz_status(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        return ptz_controller.get_status()

    @app.post("/api/camera/ptz/probe")
    async def probe_camera_ptz(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        try:
            body = await request.json()
        except Exception:
            body = {}
        src_type = body.get("camera_source_type")
        rtsp_url = body.get("camera_rtsp_url")
        onvif_port = body.get("onvif_port")
        res = ptz_controller.probe_camera(source_type=src_type, rtsp_url=rtsp_url, onvif_port=onvif_port)
        return res

    @app.post("/api/camera/ptz/move")
    async def move_camera_ptz(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        try:
            body = await request.json()
        except Exception:
            body = {}
        direction = str(body.get("direction", "stop")).strip().lower()
        speed = float(body.get("speed", 0.5))
        duration = float(body.get("duration", 0.45))
        return ptz_controller.move(direction=direction, speed=speed, duration=duration)

    @app.post("/api/camera/ptz/auto-track")
    async def toggle_camera_ptz_auto_track(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        try:
            body = await request.json()
        except Exception:
            body = {}
        enabled = bool(body.get("enabled", False))
        cfg["ptz_auto_tracking"] = enabled
        save_config(cfg)
        ptz_controller.update_config(cfg)
        return {"success": True, "auto_tracking": ptz_controller.auto_tracking_enabled}

    @app.post("/api/crib/baby-out")
    async def set_baby_out_of_crib_api(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        try:
            body = await request.json()
        except Exception:
            body = {}
        out_of_crib = bool(body.get("out_of_crib", True))
        vision_tracker.set_baby_out_of_crib(out_of_crib)
        return {"success": True, "baby_out_of_crib_confirmed": vision_tracker.baby_out_of_crib_confirmed}

    # --- HARDWARE DISCOVERY (USB UVC CHIP DESCRIPTOR + AVFOUNDATION), WIFI RTSP/OUI SCANNER & LIVE PREVIEW ---
    USB_VENDOR_MAP = {
        "1133": "Logitech",
        "046d": "Logitech",
        "1452": "Apple",
        "05ac": "Apple",
        "1356": "Sony",
        "054c": "Sony",
        "3141": "Sonix / USB HD",
        "0c45": "Sonix / USB HD",
        "7119": "Sunplus",
        "1bcf": "Sunplus",
        "1118": "Microsoft",
        "045e": "Microsoft",
        "1008": "HP",
        "0bda": "Realtek USB"
    }

    @app.get("/api/hardware/devices")
    def get_hardware_devices(request: Request):
        """
        Đọc trực tiếp thông tin phần cứng từ chip USB UVC (VendorID/ProductID) và AVFoundation
        để chỉ hiển thị ĐÚNG những chiếc Camera thực sự đang cắm vào máy (không tạo cổng ảo).
        """
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        cameras = []
        if sys.platform == "win32":
            # Windows: Lấy tên webcam thật từ WMI/PnP và dò cổng OpenCV DirectShow
            win_cam_names = []
            try:
                ps_cmd = (
                    "Get-CimInstance Win32_PnPEntity | "
                    "Where-Object { ($_.PNPClass -eq 'Camera' -or $_.PNPClass -eq 'Image') -and $_.Status -eq 'OK' } | "
                    "Select-Object -ExpandProperty Name"
                )
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                proc = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", ps_cmd],
                    capture_output=True, text=True, timeout=4, creationflags=creationflags
                )
                for line in (proc.stdout or "").splitlines():
                    ln = line.strip()
                    if ln:
                        win_cam_names.append(ln)
            except Exception:
                pass

            active_cam_idx = None
            try:
                if not isinstance(vision_tracker.camera_index, str):
                    active_cam_idx = int(vision_tracker.camera_index)
            except Exception:
                pass

            max_probe = max(3, len(win_cam_names) + 1)
            for idx in range(min(max_probe, 6)):
                is_active = (active_cam_idx == idx)
                available = is_active
                if not available:
                    try:
                        cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
                        if cap and cap.isOpened():
                            available = True
                        if cap:
                            cap.release()
                    except Exception:
                        pass
                if available:
                    cam_name = win_cam_names[idx] if idx < len(win_cam_names) else f"Windows Camera #{idx}"
                    cameras.append({
                        "index": idx,
                        "name": cam_name,
                        "conn_type": "USB / Integrated Camera",
                        "label": f"📷 Cổng {idx}: {cam_name}" + (" — Đang dùng" if is_active else ""),
                        "is_active": is_active
                    })
        else:
            sp_meta = {}
            try:
                out = subprocess.check_output(["system_profiler", "SPCameraDataType", "-json"], timeout=3)
                sp_data = json.loads(out).get("SPCameraDataType", [])
                for item in sp_data:
                    raw_name = item.get("_name") or "USB Camera"
                    model_id = item.get("spcamera_model-id", "")
                    vendor_brand = ""
                    for vid_key, brand_name in USB_VENDOR_MAP.items():
                        if f"VendorID_{vid_key}" in model_id or vid_key in model_id.lower():
                            vendor_brand = brand_name
                            break
                    conn_type = "iPhone Continuity / Apple" if "apple" in model_id.lower() or vendor_brand == "Apple" else "USB UVC"
                    full_title = f"{vendor_brand} {raw_name}".strip() if (vendor_brand and vendor_brand.lower() not in raw_name.lower()) else raw_name
                    sp_meta[raw_name] = {
                        "full_title": full_title,
                        "conn_type": conn_type,
                        "model_id": model_id
                    }
            except Exception:
                pass

            # Lấy danh sách index chính xác từ AVFoundation (bỏ qua "Capture screen")
            av_video_devices = []
            try:
                proc = subprocess.run(
                    ["/opt/homebrew/bin/ffmpeg", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
                    capture_output=True, text=True, timeout=3
                )
                lines = (proc.stderr or "").splitlines()
                in_video_section = False
                for line in lines:
                    if "AVFoundation video devices:" in line:
                        in_video_section = True
                        continue
                    if "AVFoundation audio devices:" in line:
                        break
                    if in_video_section and "[" in line and "]" in line:
                        # Ví dụ: [AVFoundation indev @ ...] [0] Brio 100
                        parts = line.split("]")
                        if len(parts) >= 3:
                            idx_str = parts[-2].split("[")[-1].strip()
                            dev_name = parts[-1].strip()
                            if idx_str.isdigit() and not dev_name.lower().startswith("capture screen"):
                                av_video_devices.append((int(idx_str), dev_name))
            except Exception:
                pass

            if not av_video_devices:
                # Fallback nếu không gọi được ffmpeg: dùng danh sách từ system_profiler
                for idx, (raw_name, info) in enumerate(sp_meta.items()):
                    av_video_devices.append((idx, raw_name))

            for idx, raw_name in av_video_devices:
                meta = sp_meta.get(raw_name, {})
                full_title = meta.get("full_title", raw_name)
                conn_type = meta.get("conn_type", "USB Camera")
                is_active = (str(vision_tracker.camera_index) == str(idx))
                cameras.append({
                    "index": idx,
                    "name": full_title,
                    "conn_type": conn_type,
                    "label": f"📷 Cổng {idx}: {full_title} ({conn_type})" + (" — Đang dùng" if is_active else ""),
                    "is_active": is_active
                })

        microphones = []
        try:
            devs = sd.query_devices()
            hostapis = sd.query_hostapis()
            for idx, d in enumerate(devs):
                if d.get("max_input_channels", 0) > 0:
                    raw_name = str(d.get("name", f"Micro {idx}")).splitlines()[0].strip()
                    low_name = raw_name.lower()
                    if sys.platform == "win32" and any(skip in low_name for skip in ("bthhfenum", "pc speaker", "stereo mix", "input ()")):
                        if audio_detector.device_index != idx:
                            continue
                    is_active = (audio_detector.device_index == idx)
                    api_name = ""
                    try:
                        api_name = hostapis[d.get("hostapi", 0)].get("name", "")
                    except Exception:
                        pass
                    display_name = f"{raw_name} ({api_name})" if (sys.platform == "win32" and api_name) else raw_name
                    microphones.append({
                        "index": idx,
                        "name": display_name,
                        "label": f"🎙️ Cổng {idx}: {display_name}" + (" — Đang dùng" if is_active else ""),
                        "is_active": is_active
                    })
        except Exception:
            pass

        return {
            "success": True,
            "cameras": cameras,
            "microphones": microphones
        }

    # Bảng nhận diện hãng sản xuất Camera Wi-Fi qua địa chỉ phần cứng MAC (OUI Prefix)
    MAC_OUI_CAMERA_BRANDS = {
        "c0:56:e3": ("Ezviz / Hikvision", "ezviz"),
        "4c:bd:8f": ("Ezviz / Hikvision", "ezviz"),
        "bc:ad:28": ("Ezviz / Hikvision", "ezviz"),
        "a4:14:37": ("Ezviz / Hikvision", "ezviz"),
        "28:57:be": ("Ezviz / Hikvision", "ezviz"),
        "e0:50:8b": ("Imou / Dahua", "imou"),
        "e4:24:6c": ("Imou / Dahua / KBVision", "imou"),
        "f4:b1:c2": ("Nomi / Imou (IPC-A22E)", "imou"),
        "3c:ef:8c": ("Imou / Dahua", "imou"),
        "90:02:a9": ("Imou / Dahua", "imou"),
        "a0:bd:1d": ("Imou / Dahua", "imou"),
        "50:c7:bf": ("TP-Link Tapo", "tapo"),
        "60:32:b1": ("TP-Link Tapo", "tapo"),
        "b0:95:75": ("TP-Link Tapo", "tapo"),
        "54:af:97": ("TP-Link Tapo", "tapo")
    }

    def _inspect_rtsp_and_mac(ip: str, port: int):
        """
        Gửi gói tin RTSP OPTIONS Handshake và tra cứu bảng MAC ARP / Hostname để biết chính xác
        chiếc Camera Wi-Fi tại địa chỉ IP đó thuộc hãng nào, tên máy và mã Serial là gì.
        """
        import re as _re
        banner_brand = None
        brand_code = "auto"
        device_serial = ""
        hostname_hint = ""

        # 1. Đọc tên thiết bị (Hostname) và địa chỉ MAC từ bảng ARP của Router
        try:
            arp_cmd = ["arp", "-a", ip] if sys.platform == "win32" else ["arp", ip]
            arp_out = subprocess.check_output(arp_cmd, text=True, timeout=1.0).strip()
            arp_lower = arp_out.lower().replace("-", ":")
            # Lấy hostname nếu có (vd: nomi-ipc-a22e-h-v2.lan (192.168.1.203) at ...)
            first_token = arp_out.split(" ")[0].strip()
            if first_token and first_token != "?" and not first_token.startswith("("):
                hostname_hint = first_token.replace(".lan", "").replace(".local", "").upper()

            for oui, (b_label, b_code) in MAC_OUI_CAMERA_BRANDS.items():
                if oui in arp_lower:
                    banner_brand = f"Camera {b_label}"
                    brand_code = b_code
                    break
        except Exception:
            pass

        # 2. Hỏi trực tiếp RTSP Server Banner & Digest Realm Serial
        if port in (554, 8554):
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.settimeout(0.45)
                sock.connect((ip, port))
                req = f"OPTIONS rtsp://{ip}:{port}/ RTSP/1.0\r\nCSeq: 1\r\nUser-Agent: BabyGuardAI\r\n\r\n"
                sock.sendall(req.encode("utf-8"))
                resp_raw = sock.recv(512).decode("utf-8", errors="ignore")
                sock.close()
                resp = resp_raw.lower()

                # Trích xuất mã Serial trong realm="Login to XXXXX" (Đặc trưng của Imou / Dahua / Nomi / KBVision)
                m_realm = _re.search(r'realm="login to ([a-zA-Z0-9_-]+)"', resp_raw, _re.IGNORECASE)
                if m_realm:
                    device_serial = m_realm.group(1)
                    if not banner_brand:
                        banner_brand = "Camera Imou / Dahua / Nomi"
                    brand_code = "imou"
                elif "hikvision" in resp or "ezviz" in resp or "dnvrs" in resp:
                    banner_brand = "Camera Ezviz / Hikvision"
                    brand_code = "ezviz"
                elif "dahua" in resp or "imou" in resp:
                    banner_brand = "Camera Imou / Dahua"
                    brand_code = "imou"
                elif "tp-link" in resp or "tapo" in resp:
                    banner_brand = "Camera TP-Link Tapo"
                    brand_code = "tapo"
                elif "yoosee" in resp or "gwell" in resp:
                    banner_brand = "Camera Yoosee / CareCam"
                    brand_code = "yoosee"
            except Exception:
                pass

        # Ghép thêm Tên máy (Hostname) và Mã thiết bị (Serial) để khách dễ phân biệt từng chiếc
        details = []
        if hostname_hint:
            details.append(hostname_hint)
        if device_serial:
            details.append(f"Mã máy: {device_serial[:8]}...")
        suffix = f" ({' • '.join(details)})" if details else ""

        final_label = f"{banner_brand or 'Camera Wi-Fi Chuẩn Quốc Tế RTSP'}{suffix}"
        return final_label, brand_code, device_serial

    @app.get("/api/hardware/scan-wifi-cameras")
    def scan_wifi_cameras(request: Request):
        """Quét mạng Wi-Fi nội bộ (LAN) kết hợp RTSP Handshake & MAC OUI để nhận diện hãng Camera IP."""
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        local_ip = "192.168.1.1"
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            local_ip = s.getsockname()[0]
            s.close()
        except Exception:
            pass

        parts = local_ip.split(".")
        subnet = f"{parts[0]}.{parts[1]}.{parts[2]}" if len(parts) == 4 else "192.168.1"

        cam_ports = [
            (554, "Camera Wi-Fi Chuẩn Quốc Tế RTSP", "auto"),
            (8554, "Camera Wi-Fi RTSP (Cổng 8554)", "auto"),
            (8000, "Camera Ezviz / Hikvision", "ezviz"),
            (37777, "Camera Imou / Dahua", "imou"),
            (2020, "Camera TP-Link Tapo (ONVIF)", "tapo")
        ]

        found_cameras = []

        def _probe_host(host_idx: int):
            ip = f"{subnet}.{host_idx}"
            if ip == local_ip:
                return None
            for port, default_label, default_code in cam_ports:
                try:
                    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    sock.settimeout(0.22)
                    res = sock.connect_ex((ip, port))
                    sock.close()
                    if res == 0:
                        detected_label, detected_code, serial = _inspect_rtsp_and_mac(ip, port)
                        return {
                            "ip": ip,
                            "port": port,
                            "brand_hint": detected_label or default_label,
                            "brand_code": detected_code or default_code,
                            "serial": serial
                        }
                except Exception:
                    pass
            return None

        with ThreadPoolExecutor(max_workers=64) as executor:
            results = list(executor.map(_probe_host, range(2, 255)))
            seen_serials = set()
            for r in results:
                if r is not None:
                    sn = r.get("serial", "")
                    if sn and sn in seen_serials:
                        continue
                    if sn:
                        seen_serials.add(sn)
                    found_cameras.append(r)

        return {
            "success": True,
            "local_ip": local_ip,
            "subnet": f"{subnet}.x",
            "cameras": found_cameras
        }

    def _fast_rtsp_auth_match(ip: str, port: int, user: str, pwd: str) -> bool:
        """
        Kiểm tra siêu tốc (15ms) xem Mã Xác Thực / Mật khẩu (pwd) có thuộc về chiếc Camera ở địa chỉ IP này không
        bằng giao thức RTSP Digest Authentication (RFC 2617).
        Nếu khớp mật khẩu, Camera trả về 'RTSP/1.0 200 OK'. Nếu sai mật khẩu, trả về '401 Unauthorized'.
        """
        import hashlib as _hashlib
        import re as _re
        if not pwd:
            return False
        uri = f"rtsp://{ip}:{port}/"
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(0.5)
            sock.connect((ip, port))
            req1 = f"OPTIONS {uri} RTSP/1.0\r\nCSeq: 1\r\nUser-Agent: BabyGuardAI\r\n\r\n"
            sock.sendall(req1.encode("utf-8"))
            resp1 = sock.recv(1024).decode("utf-8", errors="ignore")

            if "200 OK" in resp1 and "WWW-Authenticate" not in resp1:
                sock.close()
                return True

            m_realm = _re.search(r'realm="([^"]+)"', resp1, _re.IGNORECASE)
            m_nonce = _re.search(r'nonce="([^"]+)"', resp1, _re.IGNORECASE)
            if m_realm and m_nonce:
                realm = m_realm.group(1)
                nonce = m_nonce.group(1)
                ha1 = _hashlib.md5(f"{user}:{realm}:{pwd}".encode("utf-8")).hexdigest()
                ha2 = _hashlib.md5(f"OPTIONS:{uri}".encode("utf-8")).hexdigest()
                digest_resp = _hashlib.md5(f"{ha1}:{nonce}:{ha2}".encode("utf-8")).hexdigest()

                auth_header = (
                    f'Digest username="{user}", realm="{realm}", nonce="{nonce}", '
                    f'uri="{uri}", response="{digest_resp}"'
                )
                req2 = f"OPTIONS {uri} RTSP/1.0\r\nCSeq: 2\r\nAuthorization: {auth_header}\r\nUser-Agent: BabyGuardAI\r\n\r\n"
                sock.sendall(req2.encode("utf-8"))
                resp2 = sock.recv(1024).decode("utf-8", errors="ignore")
                sock.close()
                if "200 OK" in resp2:
                    return True
            else:
                sock.close()
        except Exception:
            pass
        return False

    def _build_rtsp_candidates(brand: str, user: str, pwd: str, ip: str, raw_url: str = "") -> list:
        """
        Tạo danh sách đường dẫn RTSP cho MỌI HÃNG CAMERA trên thị trường.
        Nếu khách chọn 'auto' hoặc hãng không có trong danh sách, hệ thống tự động thử lần lượt
        các chuẩn đường dẫn phổ biến nhất (Imou/Dahua/Nomi/KBVision, Ezviz/Hikvision, Tapo, Yoosee, Xiaomi/Viettel...).
        """
        if brand == "custom" and raw_url:
            return [raw_url]
        if not ip and raw_url:
            return [raw_url]

        brand_map = {
            "imou": f"rtsp://{user}:{pwd}@{ip}:554/cam/realmonitor?channel=1&subtype=0",
            "ezviz": f"rtsp://{user}:{pwd}@{ip}:554/h264/ch1/main/av_stream",
            "hikvision": f"rtsp://{user}:{pwd}@{ip}:554/Streaming/Channels/101",
            "tapo": f"rtsp://{user}:{pwd}@{ip}:554/stream1",
            "yoosee": f"rtsp://{user}:{pwd}@{ip}:554/onvif1",
            "viettel": f"rtsp://{user}:{pwd}@{ip}:554/live/ch0",
        }

        candidates = []
        if brand in brand_map:
            candidates.append(brand_map[brand])

        # Luôn bổ sung các chuẩn RTSP phổ biến khác để tự động dò nếu khách không biết hãng Camera của mình
        for key in ["imou", "ezviz", "hikvision", "tapo", "yoosee", "viettel"]:
            url = brand_map[key]
            if url not in candidates:
                candidates.append(url)
        return candidates

    class CameraPreviewRequest(BaseModel):
        source_type: str = "usb"  # "usb" hoặc "rtsp"
        camera_index: int = 0
        brand: str = "auto"       # "auto", "ezviz", "imou", "tapo", "yoosee", "viettel", "custom"
        ip: str = ""
        username: str = "admin"
        password: str = ""
        rtsp_url: str = ""
        scanned_cameras: list = None  # Danh sách các Camera đã quét để tự động dò khớp theo Mã Xác Thực / Serial

    @app.post("/api/hardware/preview-camera")
    def preview_camera(request: Request, req: CameraPreviewRequest):
        """
        Chụp 1 bức ảnh trực tiếp từ chiếc Camera được chọn (cổng USB hoặc Camera Wi-Fi).
        Đặc biệt: Nếu nhà có nhiều Camera trong danh sách quét và khách chỉ nhập Mã Xác Thực (Mật khẩu)
        hoặc Mã Serial của chiếc Camera phòng bé (không cần biết IP nào), hệ thống sẽ TỰ ĐỘNG DÒ
        trong danh sách đã quét để bắt đúng chiếc Camera khớp với mã đó!
        """
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        resolved_source = req.camera_index
        frame = None
        matched_ip = (req.ip or "").strip()
        matched_brand = req.brand or "auto"

        if req.source_type == "rtsp":
            raw_url = (req.rtsp_url or "").strip()
            user = (req.username or "admin").strip() or "admin"
            pwd = (req.password or "").strip()
            scanned_list = req.scanned_cameras if isinstance(req.scanned_cameras, list) else []

            # Nếu khách chưa biết IP nào nhưng có danh sách vừa quét + đã nhập Mã Xác Thực / Mật khẩu:
            # hoặc khách nhập Mã Serial vào ô IP / Mật khẩu -> Tự động dò trong danh sách quét!
            ip_Pool = []
            if matched_ip:
                # Kiểm tra xem khách có gõ nhầm Mã Serial (vd: E70C852C) vào ô IP không
                for cam in scanned_list:
                    cam_sn = str(cam.get("serial", "")).upper()
                    cam_hint = str(cam.get("brand_hint", "")).upper()
                    if cam_sn and matched_ip.upper() in cam_sn or matched_ip.upper() in cam_hint:
                        matched_ip = cam.get("ip", matched_ip)
                        matched_brand = cam.get("brand_code", matched_brand)
                        break
                ip_Pool.append((matched_ip, matched_brand))

            # Nếu có danh sách Camera đã quét và khách đã nhập Mã Xác Thực (pwd),
            # dùng thuật toán _fast_rtsp_auth_match (15ms/cam) để tìm đúng chiếc Camera nhận mật khẩu này!
            if pwd and scanned_list:
                for cam in scanned_list:
                    c_ip = str(cam.get("ip", "")).strip()
                    c_port = int(cam.get("port", 554) or 554)
                    c_brand = str(cam.get("brand_code", "auto"))
                    if c_ip and _fast_rtsp_auth_match(c_ip, c_port, user, pwd):
                        # Đưa chiếc Camera khớp mật khẩu lên đầu danh sách ưu tiên!
                        if (c_ip, c_brand) in ip_Pool:
                            ip_Pool.remove((c_ip, c_brand))
                        ip_Pool.insert(0, (c_ip, c_brand))

                # Bổ sung các camera còn lại trong danh sách quét làm dự phòng
                for cam in scanned_list:
                    c_ip = str(cam.get("ip", "")).strip()
                    c_brand = str(cam.get("brand_code", "auto"))
                    if c_ip and all(x[0] != c_ip for x in ip_Pool):
                        ip_Pool.append((c_ip, c_brand))

            if not ip_Pool and not raw_url:
                return {
                    "success": False,
                    "error": "Vui lòng bấm '🔍 Quét Camera trong nhà' hoặc nhập Mã xác thực / Địa chỉ IP của Camera."
                }

            if raw_url and not ip_Pool:
                f = vision_tracker.capture_preview_frame(raw_url)
                if f is not None:
                    frame = f
                    resolved_source = raw_url
            else:
                for test_ip, test_brand in ip_Pool:
                    candidates = _build_rtsp_candidates(test_brand, user, pwd, test_ip, raw_url)
                    for candidate_url in candidates:
                        f = vision_tracker.capture_preview_frame(candidate_url)
                        if f is not None:
                            frame = f
                            resolved_source = candidate_url
                            matched_ip = test_ip
                            matched_brand = test_brand
                            break
                    if frame is not None:
                        break
        else:
            resolved_source = int(req.camera_index)
            frame = vision_tracker.capture_preview_frame(resolved_source)

        if frame is None:
            if req.source_type == "rtsp":
                return {
                    "success": False,
                    "error": "Không tìm thấy chiếc Camera nào trong danh sách khớp với Mã Xác Thực / Mật khẩu này. Hãy kiểm tra lại 6 chữ cái Safety Code in dưới đáy chiếc Camera quay em bé (hoặc mật khẩu trong App)!"
                }
            return {
                "success": False,
                "error": f"Không tìm thấy tín hiệu hình ảnh ở Cổng Camera #{req.camera_index}."
            }

        h, w = frame.shape[:2]
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
        if not ok:
            return {"success": False, "error": "Lỗi mã hóa khung hình xem thử."}

        b64_img = base64.b64encode(buf.tobytes()).decode("utf-8")
        ptz_info = ptz_controller.probe_camera(
            source_type=req.source_type,
            rtsp_url=str(resolved_source) if req.source_type == "rtsp" else ""
        )
        return {
            "success": True,
            "image_base64": f"data:image/jpeg;base64,{b64_img}",
            "resolution": f"{w}x{h}",
            "resolved_source": resolved_source,
            "matched_ip": matched_ip,
            "matched_brand": matched_brand,
            "ptz_status": ptz_info
        }

    # --- MULTI-RECIPIENT FAMILY TELEGRAM APIS ---
    class TelegramTest(BaseModel):
        token: str = ""
        chat_id: str = ""
        name: str = "Người nhà"
        recipients: list = None

    # =========================================================================
    # CAMERA CALIBRATION API (Hiệu chuẩn góc đặt camera cho Tracking & 3D Head Yaw)
    # =========================================================================
    @app.get("/api/calibration")
    def get_camera_calibration(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        return {
            "success": True,
            "calibration": cfg.get("camera_calibration", {"calibrated": False}),
        }

    @app.post("/api/calibration")
    async def save_camera_calibration(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            return JSONResponse({"success": False, "error": "Invalid payload"}, status_code=400)

        cal = {
            "mount_preset": str(body.get("mount_preset", "side_high")),
            "crib_corners": body.get("crib_corners", []),
            "crib_spine_angle_deg": float(body.get("crib_spine_angle_deg", 0.0)),
            "px_per_cm": float(body.get("px_per_cm", 0.0)),
            "neutral_yaw_deg": float(body.get("neutral_yaw_deg", 0.0)),
            "baseline_shoulder_w_px": float(body.get("baseline_shoulder_w_px", 0.0)),
            "calibrated": True,
            "updated_at": datetime.now().isoformat(),
        }
        cfg["camera_calibration"] = cal
        save_config(cfg)

        if vision_tracker and hasattr(vision_tracker, "apply_calibration"):
            try:
                vision_tracker.apply_calibration(cal)
            except Exception as ce:
                print(f"[WebServer] ⚠️ Lỗi gọi vision_tracker.apply_calibration: {ce}")

        return {"success": True, "calibration": cal}

    @app.post("/api/test-telegram")
    @app.post("/api/test_telegram")
    def test_telegram(request: Request, payload: TelegramTest):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        token = (payload.token or "").strip() or str(cfg.get("telegram_bot_token", "")).strip()
        if not token:
            return {"success": False, "status": "error", "error": "Vui lòng nhập Bot Token trước.", "message": "Vui lòng nhập Bot Token trước."}

        targets = []
        if payload.chat_id and payload.chat_id.strip():
            targets.append({"name": payload.name or "Người nhận", "chat_id": payload.chat_id.strip()})
        elif payload.recipients:
            for r in payload.recipients:
                if isinstance(r, dict) and r.get("chat_id") and r.get("enabled", True):
                    targets.append({"name": r.get("name", "Người nhà"), "chat_id": str(r["chat_id"]).strip()})

        if not targets:
            return {"success": False, "status": "error", "error": "Chưa có Chat ID người nhận nào.", "message": "Vui lòng nhập Telegram Chat ID."}

        sent_count = 0
        last_err = ""
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        for t in targets:
            try:
                data = {
                    "chat_id": t["chat_id"],
                    "text": f"👶 <b>BabyGuard AI:</b> Xin chào <b>{t['name']}</b>! Điện thoại của bạn đã được kết nối vào danh sách gia đình để nhận cảnh báo an toàn của bé.",
                    "parse_mode": "HTML"
                }
                resp = requests.post(url, json=data, timeout=8)
                if resp.status_code == 200:
                    sent_count += 1
                else:
                    last_err = resp.text
            except Exception as e:
                last_err = str(e)

        if sent_count > 0:
            return {"success": True, "status": "ok", "sent_count": sent_count, "message": "Đã gửi chuông báo thử nghiệm thành công!"}
        return {"success": False, "status": "error", "error": last_err or "Không gửi được tin nhắn.", "message": last_err or "Không gửi được tin nhắn qua Telegram."}

    class TelegramDiscoverRequest(BaseModel):
        token: str

    @app.post("/api/telegram/discover-family")
    def discover_telegram_family(request: Request, payload: TelegramDiscoverRequest):
        """
        Tự động dò tìm những người nhà vừa bấm /start hoặc nhắn tin cho Bot Telegram
        để ba mẹ thêm vào danh sách dùng chung chỉ bằng 1 cú nhấp chuột (không cần tự mò Chat ID).
        """
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        token = (payload.token or "").strip()
        if not token:
            return {"success": False, "error": "Vui lòng nhập Telegram Bot Token trước."}
        try:
            url = f"https://api.telegram.org/bot{token}/getUpdates"
            resp = requests.get(url, timeout=8)
            if resp.status_code != 200:
                return {"success": False, "error": "Bot Token không hợp lệ hoặc không kết nối được Telegram."}
            data = resp.json()
            found = {}
            # 1. Lấy từ bộ nhớ liên hệ gần đây của AlertManager (do luồng auto-reply 24/7 đã lưu lại)
            for c in getattr(alert_manager, "recent_bot_contacts", []):
                cid = str(c.get("chat_id", "")).strip()
                if cid:
                    found[cid] = {
                        "name": c.get("name", f"Người nhà ({cid})"),
                        "chat_id": cid,
                        "last_text": c.get("last_text", "")
                    }
            # 2. Quét thêm từ getUpdates hiện tại
            for upd in data.get("result", []):
                msg = upd.get("message") or upd.get("edited_message") or upd.get("my_chat_member", {})
                chat = msg.get("chat", {})
                cid = str(chat.get("id", "")).strip()
                if not cid:
                    continue
                first = chat.get("first_name", "")
                last = chat.get("last_name", "")
                title = chat.get("title", "")
                uname = chat.get("username", "")
                full_name = (f"{first} {last}".strip() or title or uname or f"Người nhà ({cid})")
                if uname:
                    full_name = f"{full_name} (@{uname})"
                found[cid] = {
                    "name": full_name,
                    "chat_id": cid,
                    "last_text": str(msg.get("text", ""))[:40]
                }
            res_list = list(found.values())
            return {
                "success": True,
                "members": res_list,
                "users": res_list
            }
        except Exception as e:
            return {"success": False, "error": str(e)}

    class GeminiTestRequest(BaseModel):
        api_key: str = ""

    @app.post("/api/test-gemini")
    @app.post("/api/test_gemini")
    def test_gemini(request: Request, payload: GeminiTestRequest):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        key = (payload.api_key or "").strip() or str(cfg.get("gemini_api_key", "")).strip()
        if not key:
            return {"success": False, "status": "error", "error": "Vui lòng nhập Gemini API Key.", "message": "Vui lòng nhập Gemini API Key."}
        if gemini_verifier is None:
            return {"success": False, "status": "error", "error": "Module Gemini chưa được khởi tạo.", "message": "Module Gemini chưa được khởi tạo."}
        res = gemini_verifier.test_connection(key)
        if res.get("success"):
            res["status"] = "ok"
            if "message" not in res:
                res["message"] = "Khóa API chính xác! Google Gemini đã sẵn sàng kết nối."
        else:
            res["status"] = "error"
            if "message" not in res:
                res["message"] = res.get("error", "Lỗi kiểm tra API Key.")
        return res

    @app.post("/api/gemini/auto-calibrate")
    def auto_calibrate_crib(request: Request):
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        pro_err = _require_pro_license("ai_auto_calibrate", cfg)
        if pro_err:
            return pro_err
        frame = vision_tracker.get_enhanced_low_light_frame() if hasattr(vision_tracker, "get_enhanced_low_light_frame") else None
        if frame is None:
            frame = vision_tracker.get_latest_frame(annotated=False)
        if frame is None:
            return {"success": False, "error": "Chưa nhận được khung hình từ camera."}

        # 1. ƯU TIÊN SỐ 1: Quét nôi tức thì bằng AI Local Edge (YOLOv8) - 0 Cloud, 0 độ trễ, không tốn quota API
        if _local_crib_detector is not None and _local_crib_detector.is_ready():
            try:
                local_res = _local_crib_detector.detect_crib_and_objects(frame)
                if local_res.get("crib_found") and local_res.get("crib_box"):
                    h, w = frame.shape[:2]
                    bx1, by1, bx2, by2 = local_res["crib_box"]
                    # Nới nhẹ 3% biên an toàn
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
                    
                    if hasattr(vision_tracker, "_commit_safe_zone"):
                        vision_tracker._commit_safe_zone(clean_poly)
                    else:
                        cfg = load_config()
                        cfg["safe_zone_polygon"] = clean_poly
                        cfg["safe_zone_top"] = round(by1 / h, 3)
                        cfg["safe_zone_bottom"] = round(by2 / h, 3)
                        cfg["safe_zone_left"] = round(bx1 / w, 3)
                        cfg["safe_zone_right"] = round(bx2 / w, 3)
                        save_config(cfg)
                        
                    return {
                        "success": True,
                        "source": "Local Edge AI (YOLOv8)",
                        "message": "Đã tự động khóa vị trí nôi bằng AI Local trên máy tính (0 tốn cloud, 0 độ trễ)!",
                        "safe_zone": {
                            "polygon": clean_poly,
                            "top": round(by1 / h, 3),
                            "bottom": round(by2 / h, 3),
                            "left": round(bx1 / w, 3),
                            "right": round(bx2 / w, 3)
                        }
                    }
            except Exception as le:
                print(f"[WebServer] LocalCribDetector gặp ngoại lệ ({le}), chuyển sang Gemini dự phòng...")

        # 2. DỰ PHÒNG: Nếu AI Local chưa nhận diện được thì mới gọi Gemini Cloud
        if gemini_verifier is None:
            return {"success": False, "error": "Chưa tìm thấy nôi tự động và module Gemini chưa sẵn sàng."}
        res = gemini_verifier.auto_calibrate_crib(frame)
        if res.get("success") and "safe_zone" in res:
            sz = res["safe_zone"]
            surface_material_vi = res.get("surface_material_vi", "Vùng đệm an toàn")
            cfg = load_config()
            cfg["crib_surface_material"] = surface_material_vi
            if hasattr(vision_tracker, "surface_material_vi"):
                vision_tracker.surface_material_vi = surface_material_vi
            if "polygon" in sz and isinstance(sz["polygon"], list) and len(sz["polygon"]) == 4:
                clean_poly = [[round(max(0.01, min(0.99, float(p[0]))), 3),
                               round(max(0.01, min(0.99, float(p[1]))), 3)] for p in sz["polygon"]]
                h, w = frame.shape[:2]
                if hasattr(vision_tracker, "_validate_crib_polygon") and not vision_tracker._validate_crib_polygon(clean_poly, w=w, h=h, check_baby=False):
                    return {"success": False, "error": "Khung nôi AI đề xuất không đạt tiêu chuẩn diện tích/hình học. Giữ nguyên an toàn."}
                if hasattr(vision_tracker, "_commit_safe_zone"):
                    vision_tracker._commit_safe_zone(clean_poly)
                else:
                    cfg = load_config()
                    cfg["safe_zone_polygon"] = clean_poly
                    cfg["safe_zone_top"] = round(min(p[1] for p in clean_poly), 3)
                    cfg["safe_zone_bottom"] = round(max(p[1] for p in clean_poly), 3)
                    cfg["safe_zone_left"] = round(min(p[0] for p in clean_poly), 3)
                    cfg["safe_zone_right"] = round(max(p[0] for p in clean_poly), 3)
                    save_config(cfg)
            else:
                cfg = load_config()
                cfg["safe_zone_top"] = round(max(0.01, min(0.99, float(sz["top"]))), 3)
                cfg["safe_zone_bottom"] = round(max(0.01, min(0.99, float(sz["bottom"]))), 3)
                cfg["safe_zone_left"] = round(max(0.01, min(0.99, float(sz["left"]))), 3)
                cfg["safe_zone_right"] = round(max(0.01, min(0.99, float(sz["right"]))), 3)
                save_config(cfg)
                vision_tracker.safe_zone_top = cfg["safe_zone_top"]
                vision_tracker.safe_zone_bottom = cfg["safe_zone_bottom"]
                vision_tracker.safe_zone_left = cfg["safe_zone_left"]
                vision_tracker.safe_zone_right = cfg["safe_zone_right"]
        return res

    @app.post("/api/gemini/audit-tracking")
    def manual_audit_tracking(request: Request):
        """Kiểm tra chéo & hiệu chỉnh nóng khung Tracking của AI Local ngay lập tức bằng Gemini."""
        cfg = load_config()
        if not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        pro_err = _require_pro_license("ai_audit_tracking", cfg)
        if pro_err:
            return pro_err
        if gemini_verifier is None or not gemini_verifier.is_ready():
            return {"success": False, "error": "Vui lòng cấu hình Gemini API Key còn hạn trước."}
        raw_frame = vision_tracker.get_enhanced_low_light_frame() if hasattr(vision_tracker, "get_enhanced_low_light_frame") else None
        if raw_frame is None:
            raw_frame = vision_tracker.get_latest_frame(annotated=False)
        ann_frame = vision_tracker.get_latest_frame(annotated=True)
        if raw_frame is None or ann_frame is None:
            return {"success": False, "error": "Chưa lấy được khung hình từ camera."}

        h, w = raw_frame.shape[:2]
        norm_box = [0.0, 0.0, 0.0, 0.0]
        if getattr(vision_tracker, "last_baby_box", None) is not None:
            bx1, by1, bx2, by2 = vision_tracker.last_baby_box
            norm_box = [round(bx1 / w, 3), round(by1 / h, 3), round(bx2 / w, 3), round(by2 / h, 3)]

        local_info = {
            "baby_detected": vision_tracker.baby_detected,
            "norm_box": norm_box,
            "safe_zone": [
                round(max(0.01, min(0.99, float(vision_tracker.safe_zone_left))), 3),
                round(max(0.01, min(0.99, float(vision_tracker.safe_zone_top))), 3),
                round(max(0.01, min(0.99, float(vision_tracker.safe_zone_right))), 3),
                round(max(0.01, min(0.99, float(vision_tracker.safe_zone_bottom))), 3)
            ],
            "sleep_pose": vision_tracker.sleep_pose
        }
        res = gemini_verifier.audit_local_tracking(raw_frame, ann_frame, local_info)
        if not res.get("audited", False):
            return {"success": False, "error": res.get("error", "Không thể kiểm tra Tracking lúc này.")}

        # Áp dụng hiệu chỉnh nóng nếu Gemini phát hiện lệch
        if res.get("baby_present", True):
            acc = res.get("tracking_accurate", True)
            score = res.get("accuracy_score", 95)
            tbox = res.get("true_baby_box")
            hdir = res.get("head_direction", "up")
            if (not acc or score < 80 or not vision_tracker.baby_detected) and isinstance(tbox, list) and len(tbox) == 4:
                import numpy as np
                xmin, ymin, xmax, ymax = [float(v) for v in tbox]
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
                new_u = dir_map.get(str(hdir).lower(), np.array([-1.0, 0.0], dtype=float))
                with vision_tracker.lock:
                    vision_tracker.smoothed_box = g_box.astype(float)
                    vision_tracker.last_baby_box = g_box
                    vision_tracker.smoothed_spine_u = new_u
                    vision_tracker.gemini_anchor_box = g_box
                    vision_tracker.gemini_anchor_u = new_u
                    vision_tracker.gemini_anchor_pose = res.get("sleep_pose_vi", "Đang ngủ ngoan")
                    vision_tracker.gemini_anchor_until = time.time() + 55.0

        return {
            "success": True,
            "tracking_accurate": res.get("tracking_accurate", True),
            "accuracy_score": res.get("accuracy_score", 95),
            "feedback_vi": res.get("feedback_vi", ""),
            "usage": gemini_verifier.get_usage_stats()
        }

    @app.get("/admin", response_class=HTMLResponse)
    @app.get("/admin.html", response_class=HTMLResponse)
    async def serve_admin_page(request: Request):
        cfg = load_config()
        if not is_local_request(request) and not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        admin_path = os.path.join(BASE_DIR, "docs", "admin.html")
        if os.path.exists(admin_path):
            with open(admin_path, "r", encoding="utf-8") as f:
                return HTMLResponse(content=f.read())
        return HTMLResponse("<h1>Admin page not found</h1>", status_code=404)

    @app.get("/api/site-content")
    async def get_site_content():
        content_path = os.path.join(BASE_DIR, "docs", "content.json")
        if os.path.exists(content_path):
            with open(content_path, "r", encoding="utf-8") as f:
                return JSONResponse(json.load(f))
        return JSONResponse({"error": "content.json not found"}, status_code=404)

    @app.post("/api/admin/save-content")
    async def save_site_content(request: Request):
        cfg = load_config()
        if not is_local_request(request) or not is_request_authenticated(request, cfg):
            return JSONResponse({"error": "Forbidden: Local admin access only"}, status_code=403)
        try:
            data = await request.json()
            content_path = os.path.join(BASE_DIR, "docs", "content.json")
            with open(content_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)

            def push_to_git():
                try:
                    import subprocess
                    subprocess.run(["git", "add", "docs/content.json"], cwd=BASE_DIR, check=True)
                    subprocess.run(["git", "commit", "-m", "chore(content): update site content from admin studio"], cwd=BASE_DIR, check=True)
                    subprocess.run(["git", "push", "origin", "main"], cwd=BASE_DIR, check=True)
                except Exception as ex:
                    print(f"[AdminCMS] Git push notice: {ex}")

            threading.Thread(target=push_to_git, daemon=True).start()
            return JSONResponse({"status": "success", "message": "Đã lưu nội dung và tự động cập nhật lên GitHub Pages!"})
        except Exception as e:
            return JSONResponse({"status": "error", "message": str(e)}, status_code=500)

    return app

