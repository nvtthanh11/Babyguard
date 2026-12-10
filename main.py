import os
import sys
import json
import time
import signal

# Windows PyInstaller console=False safety guard (prevents uvicorn isatty() NoneType crash & cp1252 emoji UnicodeEncodeError)
if sys.stdout is None or sys.stderr is None:
    import tempfile
    _fallback_log = None
    _candidate_log_dirs = [
        os.path.join(
            (__import__('app_paths').get_user_data_dir()),
            "logs",
        ),
        os.path.join(tempfile.gettempdir(), "BabyGuard_AI", "logs"),
    ]
    for _fallback_log_dir in _candidate_log_dirs:
        try:
            os.makedirs(_fallback_log_dir, exist_ok=True)
            _fallback_log = open(os.path.join(_fallback_log_dir, "babyguard_runtime.log"), "a", encoding="utf-8", errors="replace", buffering=1)
            break
        except Exception:
            continue
    if _fallback_log is None:
        _fallback_log = open(os.devnull, "w", encoding="utf-8", errors="replace")
    if sys.stdout is None:
        sys.stdout = _fallback_log
    if sys.stderr is None:
        sys.stderr = _fallback_log
else:
    for _stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(_stream, "reconfigure"):
                _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

import threading
from collections import deque
import uvicorn

from vision_detector import VisionTracker
from audio_detector import AudioCryDetector
from alert_manager import AlertManager
from video_recorder import VideoRecorder
from music_player import MusicPlayer
from sleep_tracker import SleepTracker
from gemini_verifier import GeminiHybridVerifier
from tunnel_manager import TunnelManager
from web_server import create_app
from auto_updater import AutoUpdateWorker
from license_manager import LicenseManager

from app_paths import get_user_data_dir, get_resource_dir
BASE_DIR = get_user_data_dir()
RESOURCE_DIR = get_resource_dir()
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
YAMNET_MODEL_PATH = os.path.join(RESOURCE_DIR, "models", "yamnet.onnx")
YOLO_MODEL_PATH = os.path.join(BASE_DIR, "models", "yolov8n-pose.pt")
MUSIC_DIR = os.path.join(RESOURCE_DIR, "music")
SLEEP_DATA_PATH = os.path.join(BASE_DIR, "sleep_data.json")
LOGS_DIR = os.path.join(BASE_DIR, "logs")
os.makedirs(LOGS_DIR, exist_ok=True)
_MPL_DIR = os.path.join(BASE_DIR, "mpl_cache")
os.makedirs(_MPL_DIR, exist_ok=True)
os.environ.setdefault("MPLCONFIGDIR", _MPL_DIR)
if "--headless" in sys.argv or "--server-only" in sys.argv or os.environ.get("HEADLESS") == "1":
    os.environ.setdefault("OPENCV_AVFOUNDATION_SKIP_AUTH", "1")


def load_config():
    if not os.path.exists(CONFIG_PATH):
        example_cfg = os.path.join(RESOURCE_DIR, "config.example.json")
        if os.path.exists(example_cfg):
            import shutil
            shutil.copyfile(example_cfg, CONFIG_PATH)
        else:
            default_cfg = {
                "camera_index": 0, "camera_width": 1280, "camera_height": 720, "fps": 15,
                "audio_device_index": 0, "cry_threshold": 0.3, "cough_threshold": 0.25,
                "motion_threshold": 18.0, "alert_cooldown_seconds": 120, "telegram_enabled": False,
                "sound_alert_on_mac": True, "record_on_event": True, "prone_alert_enabled": True,
                "covered_face_alert": True, "danger_zone_enabled": True, "breathing_monitor_enabled": True,
                "sleep_analytics_enabled": True, "wake_window_predictor": True, "cute_moments_enabled": True,
                "web_port": 8080, "web_host": "0.0.0.0"
            }
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(default_cfg, f, indent=4)
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def main():
    print("=" * 60)
    print("   BABYGUARD AI - SMART BABY MONITOR (COMMERCIAL EDITION)   ")
    print("=" * 60)

    config = load_config()

    # 0. License Manager (Kiểm tra 14 ngày dùng thử Full AI & Chế độ Camera Tiêu chuẩn Miễn phí)
    license_manager = LicenseManager(config)
    ai_enabled = license_manager.is_ai_enabled()
    lic_stat = license_manager.get_status()
    print(f"[BabyGuard AI] 🔑 Trạng thái bản quyền: {lic_stat.get('tier_display')}")
    if ai_enabled:
        print(f"[BabyGuard AI] 🚀 ĐẦY ĐỦ TÍNH NĂNG AI: Đang kích hoạt ({lic_stat.get('mode')}).")
    else:
        print("[BabyGuard AI] 📹 CHẾ ĐỘ CAMERA TIÊU CHUẨN: Miễn phí vĩnh viễn (các tính năng AI đã tắt sau 14 ngày dùng thử).")

    # 1. Alert Manager & Recorders & Media & Gemini Hybrid Verifier
    alert_manager = AlertManager(config)
    video_recorder = VideoRecorder(config)
    music_player = MusicPlayer(music_dir=MUSIC_DIR)
    music_player.configure_adaptive(
        max_volume=float(config.get("lullaby_max_volume", 0.65)),
        adaptive_mic_mode=bool(config.get("lullaby_adaptive_mic", True)),
        target_mic_pct=int(config.get("lullaby_target_mic_pct", 32)),
        selected_track=config.get("selected_lullaby", "Tieng_on_trang_White_Noise.wav")
    )
    sleep_tracker = SleepTracker(data_path=SLEEP_DATA_PATH)
    gemini_verifier = GeminiHybridVerifier(config)

    # 2. Vision Tracker
    vision_tracker = None

    def handle_video_completion(mp4_path, thumb_path, base_name, event_type="danger"):
        caption = f"📹 <b>[CLIP QUAY LẠI SỰ KIỆN]</b>\nFile: <code>{base_name}.mp4</code>"
        alert_manager.send_telegram_video(mp4_path, caption, event_type=event_type)

    def on_motion(velocity):
        frame = vision_tracker.get_latest_frame(annotated=True)
        msg = f"Bé đang cựa quậy / thức giấc (Mức độ: {velocity:.1f} px)"
        # Tự động kích hoạt mềm Tiếng Ồn Trắng / Nhạc Không Lời (từ 4% tăng dần theo Mic) khi bé trằn trọc cựa quậy
        cur_cfg = load_config()
        if cur_cfg.get("auto_lullaby_on_cry", False) and not music_player.is_playing:
            track = cur_cfg.get("selected_lullaby", "Tieng_on_trang_White_Noise.wav")
            print(f"[BabyGuard AI] 🌊 Bé cựa quậy chuyển cữ -> Khởi động mềm Tiếng Ồn Trắng / Nhạc không lời (từ 4%): {track}")
            music_player.play_track(track, loop=True)

        if alert_manager.trigger_event(
            event_type="motion",
            message=msg,
            frame=frame,
            extra_info={"Tư thế": vision_tracker.sleep_pose, "Vận tốc cử động": f"{velocity:.1f} px"}
        ):
            video_recorder.trigger_recording(
                "motion",
                msg,
                on_complete_callback=lambda p, t, b: handle_video_completion(p, t, b, event_type="motion")
            )

    def on_prone():
        if not license_manager.is_ai_enabled():
            return
        if not vision_tracker.baby_detected or getattr(vision_tracker, "baby_out_of_crib_confirmed", False):
            return
        last_alert = gemini_verifier.last_alert_result.get("prone", {})
        if last_alert.get("is_dangerous") is False and (time.time() - gemini_verifier.last_alert_verify_time.get("prone", 0.0) < 45.0):
            return
        frame = vision_tracker.get_latest_frame(annotated=True)
        msg = "CẢNH BÁO NGUY HIỂM: Phát hiện bé nằm sấp / úp mặt xuống đệm!"
        if alert_manager.trigger_event(
            event_type="prone",
            message=msg,
            frame=frame,
            extra_info={"Tư thế": "Nằm sấp (Nguy cơ ngạt)", "Trạng thái": "Cần kiểm tra ngay"}
        ):
            video_recorder.trigger_recording("prone", msg, on_complete_callback=handle_video_completion)

    def on_covered_face():
        if not license_manager.is_ai_enabled():
            return
        if not vision_tracker.baby_detected or getattr(vision_tracker, "baby_out_of_crib_confirmed", False):
            return
        frame = vision_tracker.get_latest_frame(annotated=True)
        # Chỉ kiểm tra cảnh báo nếu không bị Gemini dập báo động giả
        last_alert = gemini_verifier.last_alert_result.get("covered_face", {})
        if last_alert.get("is_dangerous") is False and (time.time() - gemini_verifier.last_alert_verify_time.get("covered_face", 0.0) < 45.0):
            print(f"[Main] 🛡️ Bỏ qua gửi Telegram do Gemini đã xác nhận an toàn: {last_alert.get('diagnosis_vi')}")
            return

        ai_note = last_alert.get("diagnosis_vi") or gemini_verifier.last_consultation.get("summary_vi", "Cần kiểm tra bé ngay!")
        msg = f"CẢNH BÁO KHẨN CẤP: Mặt bé bị che khuất! ({ai_note})"
        sleep_tracker.record_health_event("covered_face", msg, severity="WARNING")
        if alert_manager.trigger_event(
            event_type="covered_face",
            message=msg,
            frame=frame,
            extra_info={"Nguy cơ": "Ngạt thở do vật che mặt", "Chẩn đoán AI": ai_note}
        ):
            video_recorder.trigger_recording("covered_face", msg, on_complete_callback=handle_video_completion)

    def on_danger_zone():
        if not license_manager.is_ai_enabled():
            return
        if not vision_tracker.baby_detected or getattr(vision_tracker, "baby_out_of_crib_confirmed", False):
            return
        last_alert = gemini_verifier.last_alert_result.get("danger_zone", {})
        if last_alert.get("is_dangerous") is False and (time.time() - gemini_verifier.last_alert_verify_time.get("danger_zone", 0.0) < 45.0):
            print(f"[Main] 🛡️ Bỏ qua gửi Telegram danger_zone do Gemini xác nhận an toàn: {last_alert.get('diagnosis_vi')}")
            return
        frame = vision_tracker.get_latest_frame(annotated=True)
        msg = "CẢNH BÁO NGUY HIỂM: Bé đang lăn/di chuyển sát mép giường (nguy cơ ngã)!"
        sleep_tracker.record_health_event("danger_zone", msg, severity="WARNING")
        if alert_manager.trigger_event(
            event_type="danger_zone",
            message=msg,
            frame=frame,
            extra_info={"Vị trí": "Sát mép giường", "Hành động": "Bế hoặc chắn bé lại ngay"}
        ):
            video_recorder.trigger_recording("danger_zone", msg, on_complete_callback=handle_video_completion)

    def on_apnea():
        if not license_manager.is_ai_enabled():
            return
        if not config.get("breathing_monitor_enabled", True):
            return
        if not vision_tracker.baby_detected or getattr(vision_tracker, "baby_out_of_crib_confirmed", False):
            return
        last_alert = gemini_verifier.last_alert_result.get("apnea", {})
        if last_alert.get("is_dangerous") is False and (time.time() - gemini_verifier.last_alert_verify_time.get("apnea", 0.0) < 45.0):
            return
        frame = vision_tracker.get_latest_frame(annotated=True)
        msg = "CẢNH BÁO KHẨN CẤP: Không phát hiện nhịp thở lồng ngực bé quá 20 giây!"
        sleep_tracker.record_health_event("apnea", msg, severity="URGENT")
        if alert_manager.trigger_event(
            event_type="apnea",
            message=msg,
            frame=frame,
            extra_info={"Trạng thái": "Nguy cơ ngưng thở khi ngủ", "Hành động": "Kiểm tra bé ngay lập tức!"}
        ):
            video_recorder.trigger_recording("apnea", msg, on_complete_callback=handle_video_completion)

    active_cam_source = config.get("camera_index", 0)
    if config.get("camera_source_type") == "rtsp" and str(config.get("camera_rtsp_url", "")).strip():
        active_cam_source = str(config.get("camera_rtsp_url")).strip()

    vision_tracker = VisionTracker(
        model_path=YOLO_MODEL_PATH,
        camera_index=active_cam_source,
        width=config.get("camera_width", 1280),
        height=config.get("camera_height", 720),
        fps=config.get("fps", 15),
        motion_threshold=config.get("motion_threshold", 18.0),
        on_motion_callback=on_motion,
        on_prone_callback=on_prone,
        on_covered_face_callback=on_covered_face,
        on_danger_zone_callback=on_danger_zone,
        on_apnea_callback=on_apnea,
        frame_callback=video_recorder.add_video_frame,
        sleep_tracker=sleep_tracker,
        gemini_verifier=gemini_verifier,
        prone_alert_enabled=config.get("prone_alert_enabled", True),
        danger_zone_enabled=config.get("danger_zone_enabled", True),
        safe_zone_top=config.get("safe_zone_top", 0.08),
        safe_zone_bottom=config.get("safe_zone_bottom", config.get("danger_zone_y_percent", 0.98)),
        safe_zone_left=config.get("safe_zone_left", 0.01),
        safe_zone_right=config.get("safe_zone_right", config.get("danger_zone_x_percent", 0.99)),
        safe_zone_polygon=config.get("safe_zone_polygon"),
        covered_face_alert=config.get("covered_face_alert", True),
        breathing_monitor_enabled=config.get("breathing_monitor_enabled", True),
        cute_moments_enabled=config.get("cute_moments_enabled", True),
        moments_dir=os.path.join(BASE_DIR, "moments"),
        show_baby_box=config.get("show_baby_box", True),
        show_skeleton=config.get("show_skeleton", False),
        ai_enabled=ai_enabled
    )
    vision_tracker.surface_material_vi = config.get("crib_surface_material", "Vùng đệm an toàn")
    alert_manager.on_baby_out_of_crib_callback = vision_tracker.set_baby_out_of_crib

    # 3. Audio Cry, Cough & Choke Detector
    def on_cry(*args, **kwargs):
        if not license_manager.is_ai_enabled():
            return
        # Trích xuất Telemetry âm học (hỗ trợ cả dict và tuple cũ)
        if len(args) == 1 and isinstance(args[0], dict):
            telem = args[0]
            prob = float(telem.get("cry_probability", 0.5))
            volume = float(telem.get("volume", 0.02))
            top_label = telem.get("top_label", "Bé khóc")
        elif len(args) >= 3:
            prob, volume, top_label = args[0], args[1], args[2]
            telem = {
                "cry_probability": prob,
                "volume": volume,
                "volume_pct": round(volume * 100, 1),
                "continuous_seconds": 4.5,
                "duty_cycle_12s": 60.0,
                "recent_whimpers_60s": 1,
                "volume_trend": "ổn định",
                "top_label": top_label
            }
        else:
            return

        cur_cfg = load_config()

        # Multi-modal gate: Nếu camera xác định nôi trống và không có bé (Bé đã rời nôi / Ngoài giường),
        # triệt tiêu cảnh báo khóc giả lập tức để không làm phiền phụ huynh
        if (not vision_tracker.baby_detected) and (not getattr(vision_tracker, "adult_holding_baby", False)):
            return

        sleep_tracker.last_awake_evidence_time = time.time()

        # Tạo Bức Ảnh Ghép 4 Ô (Composite 4-Panel Mosaic: T-3.5s, T-1.5s, T-0s, Cận cảnh Mặt/Thân)
        mosaic_frame = vision_tracker.create_cry_audit_mosaic()

        # Thẩm định phân tích âm thanh & tư thế qua Trợ Lý Gemini
        verify_res = {}
        if gemini_verifier and gemini_verifier.is_ready():
            verify_res = gemini_verifier.verify_crying_alert(
                mosaic_frame,
                cry_telemetry=telem,
                baby_pose=vision_tracker.sleep_pose
            )
        else:
            is_urg = float(telem.get("continuous_seconds", 4.5)) >= 5.5
            verify_res = {
                "verified_by_gemini": False,
                "should_alert": is_urg,
                "is_real_distress": is_urg,
                "baby_state": "distress_crying" if is_urg else "physiological_fussing",
                "diagnosis_vi": f"Phát hiện tiếng khóc ({top_label})" if is_urg else "Bé ọ ẹ sinh lý trong giấc ngủ",
                "clinical_advice_vi": "Quan sát bé qua camera nếu cần",
                "confidence": 75
            }

        should_alert = verify_res.get("should_alert", True)
        diag_vi = verify_res.get("diagnosis_vi", f"Phát hiện tiếng khóc em bé ({top_label})")
        baby_state = verify_res.get("baby_state", "distress_crying")
        advice_vi = verify_res.get("clinical_advice_vi", "")

        # Nếu Gemini xác nhận không có em bé trong nôi (baby_present == False) -> Ngắt ngay trạng thái nôi!
        if verify_res.get("verified_by_gemini") and (verify_res.get("baby_present") is False or baby_state == "false_alarm"):
            print(f"[BabyGuard AI] 🚼 Gemini xác nhận nôi trống khi kiểm tra âm thanh: {diag_vi}")
            vision_tracker._apply_empty_crib_state(
                status_text="Bé không có trong nôi (AI Đã Xác Thực)",
                pose_text="Ngoài giường",
                hold_seconds=20.0
            )
            return

        # TRƯỜNG HỢP A: BÉ CHỈ Ọ Ẹ SINH LÝ / CỰA MÌNH REM / TỰ TRẤN AN (should_alert == False)
        if not should_alert:
            print(f"[BabyGuard AI] 👶 Gemini dập cảnh báo khóc giả: {diag_vi} [{baby_state}]")
            sleep_tracker.record_health_event("fussing", f"Bé ọ ẹ sinh lý: {diag_vi}", {
                "state": baby_state,
                "confidence": f"{verify_res.get('confidence', 90)}%",
                "continuous_sec": telem.get("continuous_seconds")
            }, severity="INFO")
            # Tự động mở mềm Tiếng Ồn Trắng / Nhạc Không Lời (từ 4%) để hỗ trợ bé ngủ sâu lại
            if (cur_cfg.get("auto_lullaby_on_cry", False) or cur_cfg.get("auto_soothing_enabled", False)) and not music_player.is_playing:
                track = cur_cfg.get("selected_lullaby", "Tieng_on_trang_White_Noise.wav")
                print(f"[BabyGuard AI] 🌊 Bé ọ ẹ chuyển giấc -> Mở mềm Tiếng Ồn Trắng hỗ trợ ngủ sâu: {track}")
                music_player.play_track(track, loop=True)
            return

        # TRƯỜNG HỢP B: BÉ THỰC SỰ ĐANG QUẤY KHÓC / ĐAU ĐỚN (should_alert == True)
        print(f"[BabyGuard AI] 🚨 Gemini XÁC THỰC BÉ KHÓC: {diag_vi} [{baby_state}]")

        if (cur_cfg.get("auto_lullaby_on_cry", False) or cur_cfg.get("auto_soothing_enabled", False)) and not music_player.is_playing:
            track = cur_cfg.get("selected_lullaby", "Tieng_on_trang_White_Noise.wav")
            print(f"[BabyGuard AI] 🌊 Bé khóc -> Khởi động mềm Tiếng Ồn Trắng / Nhạc không lời (từ 4%): {track}")
            music_player.play_track(track, loop=True)

        if not cur_cfg.get("cry_alert_enabled", True):
            return

        msg = f"CẢNH BÁO: {diag_vi}"
        sleep_tracker.record_health_event("cry", msg, {
            "confidence": f"{verify_res.get('confidence', int(prob*100))}%",
            "duration_seconds": telem.get("continuous_seconds", 5.0),
            "state": baby_state,
            "advice": advice_vi
        })

        extra_info = {
            "Đánh giá": diag_vi,
            "Trạng thái": baby_state,
            "Duy trì": f"{telem.get('continuous_seconds', 0.0)}s",
            "Âm lượng": f"{telem.get('volume_pct', round(volume*100, 1))}%",
            "Tư thế bé": vision_tracker.sleep_pose
        }
        if advice_vi:
            extra_info["Lời khuyên Nhi khoa"] = advice_vi

        # Gửi cảnh báo Telegram đính kèm BỨC ẢNH GHÉP 4 Ô để phụ huynh nhìn rõ toàn bộ diễn tiến!
        if alert_manager.trigger_event(
            event_type="cry",
            message=msg,
            frame=mosaic_frame,
            extra_info=extra_info
        ):
            video_recorder.trigger_recording("cry", msg, on_complete_callback=handle_video_completion)

    recent_cough_times = deque(maxlen=20)
    def on_cough(prob, volume, top_label):
        if not license_manager.is_ai_enabled():
            return
        cur_cfg = load_config()
        if not cur_cfg.get("cough_alert_enabled", True):
            return
        if (not vision_tracker.baby_detected) and (not getattr(vision_tracker, "adult_holding_baby", False)):
            return

        now = time.time()
        recent_cough_times.append(now)
        # Đếm số lần ho trong 30 giây gần nhất
        coughs_in_30s = sum(1 for t in recent_cough_times if (now - t) <= 30.0)

        # 1. Ghi nhận âm thầm vào Sổ Y Tế & Tab Nhi Khoa (Chuẩn BTS & CHEST đối chiếu 24h)
        msg_log = f"Bé ho bảo vệ đường thở ({top_label})"
        sleep_tracker.record_health_event(
            "cough",
            msg_log,
            {"confidence": f"{prob*100:.1f}%", "volume": f"{volume*100:.1f}%", "coughs_30s": coughs_in_30s},
            severity="INFO"
        )

        # 2. QUY ĐỊNH CẢNH BÁO BÁO ĐỘNG (Telegram / Loa ngoài):
        # Trẻ sơ sinh ho rải rác <= 10 lần/ngày là phản xạ sinh lý tự nhiên bình thường.
        # CHỈ kích hoạt báo động khi:
        # - Cơn ho dồn dập (Cough Cluster): >= 2 tiếng ho trong 30 giây (nghi trào ngược / sặc dịch)
        # - Hoặc tiếng ho rất mạnh bất thường (prob >= 0.70 và volume >= 0.035)
        is_cough_cluster = (coughs_in_30s >= 2)
        is_severe_cough = (prob >= 0.70 and volume >= 0.035)

        if not (is_cough_cluster or is_severe_cough):
            print(f"[BabyGuard AI] 💨 Bé vừa ho 1 tiếng sinh lý đơn lẻ ({top_label}, prob={prob*100:.1f}%) -> Đã ghi nhận Sổ Y Tế, không bắn chuông/báo động.")
            return

        frame = vision_tracker.get_latest_frame(annotated=True)
        alert_title = f"CẢNH BÁO: Bé ho dồn dập ({coughs_in_30s} lần trong 30s)!" if is_cough_cluster else f"CẢNH BÁO: Phát hiện bé ho mạnh ({top_label})!"
        if alert_manager.trigger_event(
            event_type="cough",
            message=alert_title,
            frame=frame,
            extra_info={
                "Phân loại": f"Cơn ho dồn dập ({coughs_in_30s} lần trong 30s)" if is_cough_cluster else "Tiếng ho mạnh đơn lẻ",
                "Độ tin cậy AI": f"{prob*100:.1f}%",
                "Âm lượng": f"{volume*100:.1f}%",
                "Hành động": "Quan sát xem bé có bị khẹc họng hoặc trào ngược sữa không"
            }
        ):
            video_recorder.trigger_recording("cough", alert_title, on_complete_callback=handle_video_completion)

    def on_choke(prob, volume, top_label):
        if not license_manager.is_ai_enabled():
            return
        cur_cfg = load_config()
        if not cur_cfg.get("choke_alert_enabled", True):
            return
        if (not vision_tracker.baby_detected) and (not getattr(vision_tracker, "adult_holding_baby", False)):
            return
        frame = vision_tracker.get_latest_frame(annotated=True)
        raw_frame = vision_tracker.get_latest_frame(annotated=False)
        check_frame = raw_frame if raw_frame is not None else frame
        diag_vi = f"Phát hiện dấu hiệu bé sặc sữa / ọc trớ ({top_label})"
        advice_vi = "Kiểm tra ngay: Nghiêng đầu bé sang một bên, vỗ lưng nhẹ hoặc dùng dụng cụ hút sạch sữa trớ"

        if gemini_verifier and gemini_verifier.is_ready() and check_frame is not None:
            v_res = gemini_verifier.verify_high_risk_alert(
                check_frame,
                alert_type="choke",
                local_reason=f"YAMNet phát hiện âm thanh nghi ngờ sặc/trớ ({top_label}, prob={prob*100:.1f}%, vol={volume*100:.1f}%). Hãy phân biệt Trớ sữa sinh lý lành tính (Happy Spitter) với Sặc sữa tắc nghẽn đường thở cấp cứu (Choking)."
            )
            if v_res.get("verified_by_gemini") and v_res.get("is_dangerous") is False:
                spit_diag = v_res.get("diagnosis_vi", "Trớ sữa sinh lý lành tính (Happy Spitter) hoặc âm thanh sinh lý")
                print(f"[BabyGuard AI] 🛡️ Gemini xác nhận không phải sặc cấp cứu: {spit_diag}")
                sleep_tracker.record_health_event(
                    "spit_up",
                    f"Trớ sữa sinh lý (Happy Spitter): {spit_diag}",
                    {"confidence": f"{v_res.get('confidence', 90)}%", "advice": v_res.get("first_aid_vi", "")},
                    severity="INFO"
                )
                return
            if v_res.get("diagnosis_vi"):
                diag_vi = v_res["diagnosis_vi"]
            if v_res.get("first_aid_vi"):
                advice_vi = v_res["first_aid_vi"]

        msg = f"CẢNH BÁO KHẨN: {diag_vi}!"
        sleep_tracker.record_health_event("choke", msg, {"confidence": f"{prob*100:.1f}%", "volume": f"{volume*100:.1f}%"}, severity="WARNING")
        if alert_manager.trigger_event(
            event_type="choke",
            message=msg,
            frame=frame,
            extra_info={
                "Độ tin cậy AI": f"{prob*100:.1f}%",
                "Âm lượng": f"{volume*100:.1f}%",
                "Hành động": advice_vi
            }
        ):
            video_recorder.trigger_recording("choke", msg, on_complete_callback=handle_video_completion)

    def on_whimper(whimper_entry):
        """Ghi nhận âm thầm tiếng ọ ẹ / trở mình sinh lý REM để đối chiếu quy chuẩn quốc tế (AAP/Nelson)."""
        if (not vision_tracker.baby_detected) or getattr(vision_tracker, "baby_out_of_crib_confirmed", False):
            return
        sleep_tracker.last_awake_evidence_time = time.time()
        msg = whimper_entry.get("note", "Bé ọ ẹ / trở mình (Sinh lý)")
        dur = whimper_entry.get("duration_seconds", 1.0)
        vol = whimper_entry.get("volume", 0.0)
        sleep_tracker.record_health_event(
            "whimper",
            msg,
            {"duration_seconds": dur, "volume": f"{vol*100:.1f}%"},
            severity="INFO"
        )
        alert_manager.trigger_event("whimper", msg, extra_info=whimper_entry)

    audio_detector = AudioCryDetector(
        model_path=YAMNET_MODEL_PATH,
        device_index=config.get("audio_device_index", None),
        cry_threshold=config.get("cry_threshold", 0.30),
        cough_threshold=config.get("cough_threshold", 0.45),
        choke_threshold=config.get("choke_threshold", 0.20),
        on_cry_callback=on_cry,
        on_cough_callback=on_cough,
        on_choke_callback=on_choke,
        on_whimper_callback=on_whimper,
        audio_callback=video_recorder.add_audio_samples,
        cry_alert_enabled=config.get("cry_alert_enabled", True),
        cough_alert_enabled=config.get("cough_alert_enabled", True),
        choke_alert_enabled=config.get("choke_alert_enabled", True),
        ai_enabled=ai_enabled
    )
    music_player.attach_audio_detector(audio_detector)
    vision_tracker.audio_detector = audio_detector

    # Liên kết chéo ngữ cảnh hệ sinh thái cho Bộ Thông Dịch 5 Nguyên Nhân Tiếng Khóc (v3.0)
    def _build_cry_context():
        try:
            import baby_profile
            cur_cfg = load_config()
            prof = baby_profile.calculate_exact_age_profile(cur_cfg.get("baby_birth_date", "2026-09-29"))
            care = alert_manager.get_care_log_summary() if hasattr(alert_manager, "get_care_log_summary") else {}
            awake_m = 0.0
            if sleep_tracker and sleep_tracker.current_state == "AWAKE" and getattr(sleep_tracker, "state_start_time", 0):
                awake_m = max(0.0, (time.time() - float(sleep_tracker.state_start_time)) / 60.0)
            return {
                "minutes_since_last_feed": care.get("minutes_since_last_feed"),
                "minutes_since_last_diaper": care.get("minutes_since_last_diaper"),
                "latest_temp_c": care.get("latest_temp_c"),
                "awake_minutes": round(awake_m, 1),
                "wake_window_max_m": prof["clinical_standards"]["wake_window_max_m"],
                "yawn_count_15m": getattr(vision_tracker, "yawn_count_15m", 0),
                "pain_score": getattr(vision_tracker, "pain_score_face", 0.0),
            }
        except Exception:
            return {}
    audio_detector.cry_context_provider = _build_cry_context

    # Start AI Workers
    vision_tracker.eco_camera_mode = config.get("eco_camera_mode", False)
    audio_detector.eco_camera_mode = config.get("eco_camera_mode", False)
    vision_tracker.start()
    audio_detector.start()

    port = config.get("web_port", 8080)
    host = config.get("web_host", "0.0.0.0")

    # 4. Remote Access Tunnel Manager (Cloudflare Quick Tunnel)
    _last_notified_tunnel_url = [None]
    def on_tunnel_ready(url):
        clean_url = str(url).strip().rstrip("/")
        if not clean_url or clean_url in ("https://babyguard.site", "http://babyguard.site"):
            clean_url = "https://cam.babyguard.site"
        alert_manager.update_config({"remote_access_url": clean_url})
        print(f"[BabyGuard AI] 🌐 Link xem từ xa (4G/5G) đã sẵn sàng: {clean_url}")
        if _last_notified_tunnel_url[0] != clean_url:
            _last_notified_tunnel_url[0] = clean_url
            msg = (
                "🍼 <b>BabyGuard AI đã kết nối & sẵn sàng bảo vệ bé 24/7!</b>\n"
                "<i>Ba mẹ bấm link bên dưới để xem camera mọi lúc mọi nơi (WiFi / 4G / 5G):</i>"
            )
            alert_manager.send_telegram_text(msg)

    tunnel_manager = TunnelManager(CONFIG_PATH, port=port, on_tunnel_ready=on_tunnel_ready)
    tunnel_manager.start()

    # 4.1 Auto Update Engine (Over-The-Air from official domain https://babyguard.site)
    auto_updater = AutoUpdateWorker(base_dir=BASE_DIR, alert_manager=alert_manager)
    auto_updater.start()

    # 5. Web Application
    app = create_app(
        vision_tracker, audio_detector, alert_manager, video_recorder,
        music_player, sleep_tracker, CONFIG_PATH,
        gemini_verifier=gemini_verifier, tunnel_manager=tunnel_manager
    )

    print(f"\n[BabyGuard AI] Dashboard running at: http://localhost:{port}")
    print(f"[BabyGuard AI] Local network IP access: http://0.0.0.0:{port}")
    print(f"[BabyGuard AI] Lưu trữ video quấn chiếu tại: {os.path.join(BASE_DIR, 'recordings')}")
    print(f"[BabyGuard AI] Thư mục nhạc ru: {MUSIC_DIR}")
    print("Nhấn Ctrl+C để dừng hệ thống.\n")

    def shutdown_handler(sig, frame):
        print("\n[BabyGuard AI] Đang tắt các tiến trình...")
        auto_updater.stop()
        tunnel_manager.stop()
        vision_tracker.stop()
        audio_detector.stop()
        music_player.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown_handler)
    signal.signal(signal.SIGTERM, shutdown_handler)

    is_headless = "--headless" in sys.argv or "--server-only" in sys.argv or os.environ.get("HEADLESS") == "1"

    if is_headless:
        try:
            uvicorn.run(app, host=host, port=port, log_level="warning")
        finally:
            auto_updater.stop()
            tunnel_manager.stop()
            vision_tracker.stop()
            audio_detector.stop()
            music_player.stop()
    else:
        # GUI Desktop Mode: Mở Cửa Sổ Ứng Dụng Độc Lập Native hoặc Trình Duyệt
        server_thread = threading.Thread(
            target=lambda: uvicorn.run(app, host=host, port=port, log_level="warning"),
            daemon=True
        )
        server_thread.start()

        # Đợi máy chủ Web sẵn sàng trên cổng 127.0.0.1:port (tối đa 10 giây) trước khi mở cửa sổ Webview
        import socket as _sock
        for _ in range(150):
            try:
                with _sock.create_connection(("127.0.0.1", int(port)), timeout=0.25):
                    break
            except Exception:
                time.sleep(0.15)

        try:
            try:
                import webview
                print("[BabyGuard AI] 🚀 Đang khởi chạy Cửa Sổ Ứng Dụng Độc Lập Native...")
                window = webview.create_window(
                    title="BabyGuard AI • Giám Sát An Toàn & Giấc Ngủ Cho Bé",
                    url=f"http://127.0.0.1:{port}/app",
                    width=1280,
                    height=820,
                    min_size=(960, 600),
                    text_select=False
                )
                webview.start()
            except Exception as e:
                print(f"[BabyGuard AI] ⚠️ Cửa sổ Webview không sẵn sàng ({e}), tự động mở Trình duyệt Web mặc định...")
                import webbrowser
                webbrowser.open(f"http://localhost:{port}/app")
                while True:
                    time.sleep(2)
        finally:
            auto_updater.stop()
            tunnel_manager.stop()
            vision_tracker.stop()
            audio_detector.stop()
            music_player.stop()


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    _is_headless_run = "--headless" in sys.argv or "--server-only" in sys.argv or os.environ.get("HEADLESS") == "1"
    try:
        main()
    except Exception as e:
        import traceback
        err_msg = traceback.format_exc()
        try:
            log_file = os.path.join(BASE_DIR, "babyguard_crash.log")
            with open(log_file, "w", encoding="utf-8") as f:
                f.write(err_msg)
        except Exception:
            pass
        if sys.platform == "win32" and not _is_headless_run:
            try:
                import ctypes
                ctypes.windll.user32.MessageBoxW(
                    0,
                    f"BabyGuard AI gặp lỗi khi khởi động:\n\n{str(e)}\n\nChi tiết lỗi đã được ghi vào tệp:\nbabyguard_crash.log",
                    "BabyGuard AI - Thông Báo Khởi Động",
                    0x10 | 0x0
                )
            except Exception:
                pass
        raise
