import json
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

os.environ["BABYGUARD_DISABLE_BG_POLLERS"] = "1"

from fastapi.testclient import TestClient

from announcement_manager import AnnouncementManager, RenewalReminderManager
from gemini_verifier import GeminiHybridVerifier
from license_manager import LicenseManager, generate_license_key
import web_server
from web_server import create_app


class DummyVisionTracker:
    def __init__(self):
        self.ai_enabled = True
        self.ptz_controller = None
        self.trajectory_tracker = None
        self.baby_detected = False
        self.last_baby_box = None
        self.safe_zone_left = 0.1
        self.safe_zone_top = 0.1
        self.safe_zone_right = 0.9
        self.safe_zone_bottom = 0.9
        self.sleep_pose = "supine"

    def get_status(self):
        return {
            "ai_enabled": self.ai_enabled,
            "adult_holding": False,
            "room_brightness": 120.0,
            "room_light_status_vi": "Ánh sáng dịu",
            "night_enhance_active": False,
            "is_yawning": False,
            "yawn_count_15m": 0,
            "is_in_pain": False,
            "pain_score": 0.0,
            "head_orientation_vi": "Chính giữa",
            "motor_milestones": [],
            "trajectory": {},
        }

    def get_latest_frame(self, annotated=False):
        return None


class DummyAudioDetector:
    def __init__(self):
        self.ai_enabled = True

    def get_status(self):
        return {
            "ai_enabled": self.ai_enabled,
            "is_crying": False,
            "ambient_db": 32.0,
            "noise_too_loud": False,
            "noise_status_vi": "Yên tĩnh",
            "cry_translation": None,
        }


class DummyAlertManager:
    def __init__(self):
        self.send_telegram_text = MagicMock(return_value=True)

    def get_daily_event_counts(self):
        return {"cough_count": 0, "cry_count": 0}

    def get_care_log_summary(self):
        return {"feeding_count": 0, "diaper_count": 0}


class DummyVideoRecorder:
    def get_status(self):
        return {"recording": False}


class DummyMusicPlayer:
    def get_status(self):
        return {"playing": False, "track": None}

    def get_playlist(self):
        return []

    def play_track(self, filename, loop=True, volume=None, adaptive_mic=None):
        return True


class DummySleepTracker:
    def __init__(self):
        self.total_sleep_today = 3600.0
        self.daily_history = []
        self.daily_ai_report = None

    def get_summary(self, adult_holding=False, is_crying=False):
        return {"total_sleep_hours": 1.0, "state": "awake"}

    def get_head_orientation_stats(self):
        return {}


class TestFreeCameraAndAnnouncements(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.config_path = os.path.join(self.tmp_dir.name, "config.json")
        with open(self.config_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "baby_name": "Bé Siu",
                    "baby_birth_date": "2026-09-05",
                    "baby_gender": "boy",
                    "language": "vi",
                    "family_pin": "888888",
                    "require_pin": False,
                    "telegram_enabled": True,
                    "telegram_bot_token": "123456:TEST_TOKEN",
                    "telegram_chat_id": "999999",
                },
                f,
                ensure_ascii=False,
            )

        self.vision = DummyVisionTracker()
        self.audio = DummyAudioDetector()
        self.alert = DummyAlertManager()
        self.recorder = DummyVideoRecorder()
        self.music = DummyMusicPlayer()
        self.sleep = DummySleepTracker()

        self.app = create_app(
            vision_tracker=self.vision,
            audio_detector=self.audio,
            alert_manager=self.alert,
            video_recorder=self.recorder,
            music_player=self.music,
            sleep_tracker=self.sleep,
            config_path=self.config_path,
            gemini_verifier=None,
            tunnel_manager=None,
        )
        # Isolate AnnouncementManager state to temp dir so tests never touch production state
        self.ann_state_path = os.path.join(self.tmp_dir.name, "announcements_state.json")
        self.app.state.announcement_manager._state_path = self.ann_state_path
        self.app.state.announcement_manager.seen_telegram_ids = []
        self.app.state.announcement_manager.dismissed_ids = []
        self.app.state.announcement_manager.cached_announcements = []
        self.app.state.announcement_manager.last_checked = "2026-12-11T00:00:00+00:00"

        self.client = TestClient(self.app, client=("127.0.0.1", 50000))

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_01_expired_trial_free_camera_mode_locks_pro_and_keeps_free_endpoints(self):
        expired_status = {
            "valid": False,
            "ai_enabled": False,
            "mode": "FREE_STANDARD_CAMERA",
            "status": "trial_expired_free_camera",
            "tier": "FREE_CAMERA",
            "days_left": 0,
            "machine_id": "TEST-MACHINE",
        }
        with patch.object(LicenseManager, "is_ai_enabled", return_value=False), patch.object(
            LicenseManager, "get_status", return_value=expired_status
        ):
            # 1. Free endpoints MUST remain HTTP 200
            r_status = self.client.get("/api/status")
            self.assertEqual(r_status.status_code, 200)
            self.assertFalse(self.vision.ai_enabled)
            self.assertFalse(self.audio.ai_enabled)

            r_pair = self.client.get("/api/pairing-info")
            self.assertEqual(r_pair.status_code, 200)

            r_ann = self.client.get("/api/announcements")
            self.assertEqual(r_ann.status_code, 200)

            # 2. Pro endpoints MUST return HTTP 403 JSON with status=pro_required
            pro_calls = [
                (
                    "talkback",
                    self.client.post(
                        "/api/talkback",
                        files={"audio_file": ("voice.webm", b"fake-audio", "audio/webm")},
                    ),
                ),
                (
                    "lullaby",
                    self.client.post(
                        "/api/music/play",
                        json={"filename": "Tieng_on_trang_White_Noise.wav"},
                    ),
                ),
                ("daily_story", self.client.get("/api/daily-story")),
                ("daily_story_refresh", self.client.post("/api/daily-story/refresh")),
                ("daily_story_pin", self.client.post("/api/daily-story/pin-telegram")),
                ("sleep_analyze_ai", self.client.post("/api/sleep/analyze-ai")),
                ("sleep_pin", self.client.post("/api/sleep/pin-telegram")),
                ("insights_v3", self.client.get("/api/insights/v3")),
                ("auto_calibrate", self.client.post("/api/gemini/auto-calibrate")),
                ("audit_tracking", self.client.post("/api/gemini/audit-tracking")),
            ]
            for name, resp in pro_calls:
                with self.subTest(endpoint=name):
                    self.assertEqual(resp.status_code, 403, f"{name} returned {resp.status_code}: {resp.text}")
                    body = resp.json()
                    self.assertEqual(body.get("status"), "pro_required")
                    self.assertEqual(body.get("mode"), "FREE_STANDARD_CAMERA")
                    self.assertTrue(body.get("feature"))
                    self.assertTrue(body.get("error"))

            # 3. Doctor report MUST return HTTP 403 clean HTML page in VI & EN
            r_doc_vi = self.client.get("/api/health/doctor-report?lang=vi")
            self.assertEqual(r_doc_vi.status_code, 403)
            self.assertIn("text/html", r_doc_vi.headers.get("content-type", ""))
            self.assertIn("Camera Thường", r_doc_vi.text)
            self.assertIn('href="/"', r_doc_vi.text)

            r_doc_en = self.client.get("/api/health/doctor-report?lang=en")
            self.assertEqual(r_doc_en.status_code, 403)
            self.assertIn("Free Standard Camera Mode", r_doc_en.text)
            self.assertIn('href="/"', r_doc_en.text)

    def test_02_active_trial_allows_daily_story_and_doctor_report(self):
        trial_status = {
            "valid": True,
            "ai_enabled": True,
            "mode": "AI_PRO_TRIAL",
            "status": "trial",
            "tier": "TRIAL",
            "days_left": 14,
            "machine_id": "TEST-MACHINE",
        }
        with patch.object(LicenseManager, "is_ai_enabled", return_value=True), patch.object(
            LicenseManager, "get_status", return_value=trial_status
        ):
            r_story = self.client.get("/api/daily-story")
            self.assertEqual(r_story.status_code, 200)
            self.assertTrue(r_story.json().get("success"))

            r_doc = self.client.get("/api/health/doctor-report?lang=vi")
            self.assertEqual(r_doc.status_code, 200)
            self.assertIn("<html", r_doc.text.lower())

            self.assertTrue(self.vision.ai_enabled)
            self.assertTrue(self.audio.ai_enabled)

    def test_03_announcements_telegram_once_no_duplicates_and_dismiss(self):
        mock_payload = {
            "announcements": [
                {
                    "id": "ann-tet-2026",
                    "active": True,
                    "send_telegram": True,
                    "title_vi": "Cập nhật BabyGuard v3.1",
                    "title_en": "BabyGuard v3.1 Update",
                    "message_vi": "Đã bổ sung chế độ Camera Thường miễn phí vĩnh viễn.",
                    "message_en": "Added Free Standard Camera Mode forever.",
                    "cta_url": "https://babyguard.site/changelog",
                },
                {
                    "id": "ann-banner-only",
                    "active": True,
                    "send_telegram": False,
                    "title_vi": "Mẹo đặt góc camera",
                    "title_en": "Camera Angle Tip",
                    "message_vi": "Đặt camera nghiêng 35 độ nhìn rõ toàn bộ nôi.",
                    "message_en": "Tilt camera 35 degrees to cover the whole crib.",
                    "cta_url": "https://babyguard.site/guide",
                },
                {
                    "id": "ann-inactive",
                    "active": False,
                    "send_telegram": True,
                    "title_vi": "Đã tắt",
                    "message_vi": "Không hiển thị",
                },
            ]
        }

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = mock_payload

        cfg = {
            "language": "vi",
            "telegram_bot_token": "123456:TEST_TOKEN",
            "telegram_chat_id": "999999",
        }
        mock_alert = MagicMock()
        mock_alert.send_telegram_text.return_value = True

        ann_mgr = self.app.state.announcement_manager

        with patch("announcement_manager.requests.get", return_value=mock_resp):
            # Poll 1: pushes Telegram EXACTLY ONCE for ann-tet-2026
            visible_1 = ann_mgr.check_and_broadcast(cfg, alert_manager=mock_alert)
            self.assertEqual([x["id"] for x in visible_1], ["ann-tet-2026", "ann-banner-only"])
            self.assertEqual(mock_alert.send_telegram_text.call_count, 1)
            sent_msg = mock_alert.send_telegram_text.call_args[0][0]
            self.assertIn("📢 BabyGuard: Cập nhật BabyGuard v3.1", sent_msg)
            self.assertIn("🔗 https://babyguard.site/changelog", sent_msg)

            # Poll 2: 0 duplicate Telegram pushes
            visible_2 = ann_mgr.check_and_broadcast(cfg, alert_manager=mock_alert)
            self.assertEqual([x["id"] for x in visible_2], ["ann-tet-2026", "ann-banner-only"])
            self.assertEqual(mock_alert.send_telegram_text.call_count, 1)

        # Verify GET /api/announcements returns both active items
        r_get_1 = self.client.get("/api/announcements")
        self.assertEqual(r_get_1.status_code, 200)
        ids_before = [x["id"] for x in r_get_1.json()["announcements"]]
        self.assertEqual(ids_before, ["ann-tet-2026", "ann-banner-only"])

        # Dismiss ann-tet-2026 via API
        r_dismiss = self.client.post("/api/announcements/dismiss", json={"id": "ann-tet-2026"})
        self.assertEqual(r_dismiss.status_code, 200)
        self.assertTrue(r_dismiss.json().get("success"))

        # Verify GET /api/announcements hides dismissed item
        r_get_2 = self.client.get("/api/announcements")
        self.assertEqual(r_get_2.status_code, 200)
        ids_after = [x["id"] for x in r_get_2.json()["announcements"]]
        self.assertEqual(ids_after, ["ann-banner-only"])


    def test_04_billing_create_order_and_paid_auto_activates_pro(self):
        self.vision.ai_enabled = False
        self.audio.ai_enabled = False

        # 1. POST /api/billing/create-order forwards machine_id and returns VietQR order
        mock_create_resp = MagicMock()
        mock_create_resp.status_code = 200
        mock_create_resp.json.return_value = {
            "order_code": "BG199TEST01",
            "qr_url": "https://img.vietqr.io/image/MB-1550107316004-compact2.png?amount=199000&addInfo=BG199TEST01",
            "amount": 199000,
            "bank_code": "MB",
            "account_no": "1550107316004",
            "account_name": "NGUYEN VU TRUONG THANH",
            "transfer_memo": "BG199TEST01",
        }

        with patch("web_server.requests.post", return_value=mock_create_resp) as mock_post:
            r_create = self.client.post(
                "/api/billing/create-order",
                json={"plan_key": "bg_annual", "email": "parent@example.com"},
            )
            self.assertEqual(r_create.status_code, 200)
            body = r_create.json()
            self.assertEqual(body["order_code"], "BG199TEST01")
            self.assertEqual(body["transfer_memo"], "BG199TEST01")
            self.assertEqual(body["amount"], 199000)
            called_url = mock_post.call_args[0][0]
            called_json = mock_post.call_args[1]["json"]
            self.assertTrue(called_url.endswith("/api/babyguard/billing/create-order"))
            self.assertEqual(called_json["plan_key"], "bg_annual")
            self.assertEqual(called_json["machine_id"], self.app.state.license_manager.machine_id)

        # 2. GET /api/billing/order/{code} auto-activates Pro when server returns paid + license_key
        mid = self.app.state.license_manager.machine_id
        real_key = generate_license_key(mid, tier="PRO_ANNUAL", days_valid=365)

        mock_order_resp = MagicMock()
        mock_order_resp.status_code = 200
        mock_order_resp.json.return_value = {
            "order_code": "BG199TEST01",
            "status": "paid",
            "license_key": real_key,
        }

        with patch("license_manager.CONFIG_PATH", self.config_path), patch("web_server.requests.get", return_value=mock_order_resp), patch.object(
            self.app.state.license_manager,
            "activate_key",
            wraps=self.app.state.license_manager.activate_key,
        ) as spy_activate:
            r_order = self.client.get("/api/billing/order/BG199TEST01")
            self.assertEqual(r_order.status_code, 200)
            odata = r_order.json()
            self.assertEqual(odata["status"], "paid")
            self.assertTrue(odata.get("activated"))
            spy_activate.assert_called_once_with(real_key)
            self.assertTrue(self.vision.ai_enabled)
            self.assertTrue(self.audio.ai_enabled)
            self.assertEqual(self.alert.send_telegram_text.call_count, 1)
            self.assertIn("✅ Gia hạn BabyGuard Pro thành công!", self.alert.send_telegram_text.call_args[0][0])

            # Polling again does not duplicate Telegram confirmation
            r_order_2 = self.client.get("/api/billing/order/BG199TEST01")
            self.assertEqual(r_order_2.status_code, 200)
            self.assertEqual(self.alert.send_telegram_text.call_count, 1)

        # Verify /api/license/status now reflects activated Pro mode
        r_lic = self.client.get("/api/license/status")
        self.assertEqual(r_lic.status_code, 200)
        self.assertEqual(r_lic.json().get("status"), "activated")
        self.assertTrue(r_lic.json().get("ai_enabled"))

    def test_05_renewal_reminder_sends_once_for_days_left_3_no_duplicates(self):
        state_file = os.path.join(self.tmp_dir.name, "renewal_reminders.json")
        mgr = RenewalReminderManager(state_path=state_file)

        mock_lm = MagicMock()
        mock_lm.get_status.return_value = {
            "valid": True,
            "ai_enabled": True,
            "mode": "AI_PRO_TRIAL",
            "status": "trial",
            "tier": "TRIAL",
            "days_left": 3,
            "is_lifetime": False,
        }
        mock_alert = MagicMock()
        mock_alert.send_telegram_text.return_value = True

        # First check at days_left=3 sends exactly once
        sent_1 = mgr.check_and_notify(mock_lm, alert_manager=mock_alert)
        self.assertTrue(sent_1)
        self.assertEqual(mock_alert.send_telegram_text.call_count, 1)
        msg = mock_alert.send_telegram_text.call_args[0][0]
        self.assertIn("⏰ BabyGuard: Gói trải nghiệm/Pro của bé còn 3 ngày.", msg)
        self.assertIn("29.000đ/tháng", msg)
        self.assertIn("199.000đ/năm", msg)
        self.assertTrue(os.path.exists(state_file))

        # Second check does not duplicate
        sent_2 = mgr.check_and_notify(mock_lm, alert_manager=mock_alert)
        self.assertFalse(sent_2)
        self.assertEqual(mock_alert.send_telegram_text.call_count, 1)

        # Reloading from persisted renewal_reminders.json also does not duplicate
        mgr_reloaded = RenewalReminderManager(state_path=state_file)
        sent_3 = mgr_reloaded.check_and_notify(mock_lm, alert_manager=mock_alert)
        self.assertFalse(sent_3)
        self.assertEqual(mock_alert.send_telegram_text.call_count, 1)

        # Lifetime license never triggers reminder
        mock_lm.get_status.return_value = {"days_left": 0, "is_lifetime": True, "tier": "LIFETIME"}
        self.assertFalse(mgr_reloaded.check_and_notify(mock_lm, alert_manager=mock_alert))

    def test_06_gemini_server_proxy_fallback_and_disables_idle_audit(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "", "BABYGUARD_BILLING_SERVER": "https://app.sharethings.top"}):
            verifier = GeminiHybridVerifier({"gemini_api_key": "", "gemini_enabled": True})
            self.assertTrue(verifier.use_server_proxy)
            self.assertTrue(verifier.is_ready())
            # Idle auto-audit disabled when on shared server proxy
            self.assertFalse(verifier.should_run_tracking_audit(need_initial_crib_calib=True))
            self.assertFalse(verifier.should_run_tracking_audit(pose_changed=True))

            mock_proxy_resp = MagicMock()
            mock_proxy_resp.status_code = 200
            mock_proxy_resp.json.return_value = {
                "text": '{"verified": true}',
                "model": "gemini-2.5-flash-proxy",
            }
            with patch("gemini_verifier.requests.post", return_value=mock_proxy_resp) as mock_post:
                resp = verifier._call_gemini_resilient("Kiểm tra cảnh báo bé", call_type="alert_verify")
                self.assertEqual(resp.text, '{"verified": true}')
                called_url = mock_post.call_args[0][0]
                called_payload = mock_post.call_args[1]["json"]
                self.assertTrue(called_url.endswith("/api/babyguard/ai-proxy"))
                self.assertTrue(bool(called_payload.get("machine_id")))
                self.assertEqual(called_payload.get("call_type"), "alert_verify")

            # Entering a personal key disables server proxy and switches back to direct Google mode
            with patch.object(verifier, "_probe_key_health_async", return_value=None):
                verifier.update_config({"gemini_api_key": "AIzaSyPersonalKeyExample12345678", "gemini_enabled": True})
                self.assertFalse(verifier.use_server_proxy)

if __name__ == "__main__":
    unittest.main()
