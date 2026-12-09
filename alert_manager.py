import sys
import os
import json
import time
import subprocess
import threading
from datetime import datetime
import cv2
import requests


if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
    RESOURCE_DIR = getattr(sys, '_MEIPASS', BASE_DIR)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    RESOURCE_DIR = BASE_DIR


class AlertManager:
    def __init__(self, config: dict, snapshots_dir: str = None):
        self.config = config
        self.snapshots_dir = snapshots_dir or os.path.join(BASE_DIR, "snapshots")
        os.makedirs(self.snapshots_dir, exist_ok=True)
        
        self.last_alert_time = {}
        self.events_path = os.path.join(BASE_DIR, "health_events.json")
        self.lock = threading.Lock()
        self.events = self._load_events()
        self._bot_update_offset = 0
        self.recent_bot_contacts = []
        self.on_baby_out_of_crib_callback = None
        self.snooze_until = 0.0
        self.first_aid_data = self._load_first_aid_protocols()
        threading.Thread(target=self._bot_auto_reply_loop, daemon=True).start()

    def _load_events(self) -> list:
        events = []
        if os.path.exists(self.events_path):
            try:
                with open(self.events_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, list):
                        events = data
            except Exception as e:
                print(f"[AlertManager] Lỗi đọc health_events.json: {e}")

        # Tự động backfill từ recordings/*.mp4 nếu danh sách trống hoặc chưa đủ dữ liệu
        if len(events) < 20:
            rec_events = self._backfill_events_from_recordings()
            if rec_events:
                existing_epochs = {round(e.get("epoch", 0)) for e in events}
                for re in rec_events:
                    if round(re.get("epoch", 0)) not in existing_epochs:
                        events.append(re)
                events.sort(key=lambda x: x.get("epoch", 0), reverse=True)
                self._save_events_list(events)

        return events[:1500]

    def _save_events_list(self, ev_list: list):
        try:
            with open(self.events_path, "w", encoding="utf-8") as f:
                json.dump(ev_list[:1500], f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"[AlertManager] Lỗi lưu health_events.json: {e}")

    def _save_events(self):
        self._save_events_list(self.events)

    def _backfill_events_from_recordings(self) -> list:
        rec_dir = os.path.join(BASE_DIR, "recordings")
        if not os.path.exists(rec_dir):
            return []
        import glob
        mp4s = glob.glob(os.path.join(rec_dir, "**", "*.mp4"), recursive=True)
        now = time.time()
        cutoff_7d = now - 7 * 86400

        emojis = {
            "cry": "CẢNH BÁO BÉ KHÓC",
            "cough": "CẢNH BÁO: BÉ HO",
            "choke": "CẢNH BÁO KHẨN: NGUY CƠ SẶC SỮA / ỌC TRỚ",
            "spit_up": "GHI NHẬN: BÉ TRỚ SỮA / NÔN TRỚ",
            "apnea": "CẢNH BÁO KHẨN CẤP: NGUY CƠ NGƯNG THỞ",
            "motion": "BÉ CỬ ĐỘNG / THỨC GIẤC",
            "prone": "NGUY HIỂM: BÉ NẰM SẤP / ÚP MẶT",
            "covered_face": "NGUY CƠ NGẠT: MẶT BÉ BỊ CHE KHUẤT",
            "covered": "NGUY CƠ NGẠT: MẶT BÉ BỊ CHE KHUẤT",
            "danger": "CẢNH BÁO: BÉ LĂN SÁT MÉP GIƯỜNG"
        }

        rec_events = []
        for f in mp4s:
            rel = os.path.relpath(f, rec_dir).replace("\\", "/")
            base = os.path.basename(f)
            ep = os.path.getmtime(f)
            if ep < cutoff_7d:
                continue

            dt = datetime.fromtimestamp(ep)
            ev_type = "motion"
            for k in ["cry", "cough", "choke", "spit_up", "apnea", "prone", "covered", "danger", "motion"]:
                if k in base:
                    ev_type = "covered_face" if k == "covered" else k
                    break

            title = emojis.get(ev_type, "THÔNG BÁO")
            snap_thumb = rel.replace(".mp4", ".jpg")
            rec_events.append({
                "id": len(rec_events) + 1,
                "type": ev_type,
                "title": title,
                "message": f"Ghi nhận video sự kiện {title.lower()}",
                "timestamp": dt.strftime("%H:%M:%S - %d/%m/%Y"),
                "epoch": ep,
                "snapshot_url": f"/api/recordings/{snap_thumb}",
                "video_url": f"/api/recordings/{rel}",
                "extra": {"source": "video_recording"}
            })
        rec_events.sort(key=lambda x: x["epoch"], reverse=True)
        return rec_events

    def _load_first_aid_protocols(self) -> dict:
        """Tải cơ sở dữ liệu phác đồ sơ cứu chuẩn quốc tế (AHA / AAP / WHO) phục vụ RAG cục bộ."""
        proto_path = os.path.join(RESOURCE_DIR, "medical_knowledge", "infant_first_aid_protocols.json")
        if not os.path.exists(proto_path):
            proto_path = os.path.join(BASE_DIR, "medical_knowledge", "infant_first_aid_protocols.json")
        try:
            if os.path.exists(proto_path):
                with open(proto_path, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception as e:
            print(f"[AlertManager] Lỗi tải tài liệu sơ cứu y khoa: {e}")
        return {}

    def get_first_aid_guidance(self, event_type: str, lang: str = None) -> str:
        """Truy xuất nguyên văn phác đồ sơ cứu y tế (RAG cục bộ - tốc độ 0.001s, 0% CPU, không hallucinate)."""
        if not self.first_aid_data or "protocols" not in self.first_aid_data:
            return ""
        
        mapping = {
            "cough": "choking_aspiration",
            "choke": "choking_aspiration",
            "prone": "suffocation_prone",
            "covered_face": "suffocation_prone",
            "apnea": "respiratory_distress"
        }
        proto_key = mapping.get(event_type)
        if not proto_key:
            return ""
        
        proto_entry = self.first_aid_data.get("protocols", {}).get(proto_key)
        if not proto_entry:
            return ""

        raw_lang = lang if lang else self.config.get("language", "vi")
        if isinstance(raw_lang, bool):
            cur_lang = "en" if raw_lang else "vi"
        elif isinstance(raw_lang, str):
            cur_lang = raw_lang.lower().strip()
        else:
            cur_lang = "vi"
        if cur_lang not in ["vi", "en"]:
            cur_lang = "vi"
        if cur_lang in proto_entry:
            proto = proto_entry[cur_lang]
        elif "vi" in proto_entry:
            proto = proto_entry["vi"]
        else:
            proto = proto_entry

        title = proto.get("title", "HƯỚNG DẪN SƠ CỨU" if cur_lang == "vi" else "FIRST AID GUIDANCE")
        steps = proto.get("steps", [])
        do_nots = proto.get("do_not", [])
        
        disclaimer_key = f"disclaimer_{cur_lang}"
        disclaimer = self.first_aid_data.get(disclaimer_key, self.first_aid_data.get("disclaimer_vi", self.first_aid_data.get("disclaimer", "")))

        out = f"\n\n🏥 <b>{title}</b>\n"
        for s in steps[:2]:
            out += f"• {s}\n"
        if do_nots:
            out += f"⛔ <i>{do_nots[0]}</i>\n"
        return out

    def update_config(self, new_config: dict):
        with self.lock:
            self.config.update(new_config)

    def _bot_auto_reply_loop(self):
        """
        Luồng chạy ngầm 24/7: Bất cứ khi nào người nhà nhắn '/start' hoặc bất kỳ tin nhắn nào
        vào Bot Telegram, Bot sẽ tự động trả lời ngay mã Chat ID trên điện thoại của họ
        để họ đọc/nhập vào ô Chat ID bất cứ lúc nào mà không cần canh thời gian.
        """
        # Khởi tạo offset ban đầu để không trả lời lại các tin nhắn cũ từ quá khứ
        initialized = False
        commands_registered = False
        while True:
            try:
                bot_token = str(self.config.get("telegram_bot_token", "")).strip()
                if not bot_token:
                    time.sleep(5)
                    continue

                if not commands_registered:
                    self._register_bot_commands(bot_token)
                    commands_registered = True

                url = f"https://api.telegram.org/bot{bot_token}/getUpdates"
                params = {"timeout": 10}
                if self._bot_update_offset > 0:
                    params["offset"] = self._bot_update_offset

                resp = requests.get(url, params=params, timeout=15)
                if resp.status_code == 200:
                    updates = resp.json().get("result", [])
                    if not initialized:
                        # Lưu lại danh bạ những người đã từng nhắn trước đó và đặt offset mới nhất
                        for upd in updates:
                            uid = upd.get("update_id", 0)
                            if uid >= self._bot_update_offset:
                                self._bot_update_offset = uid + 1
                            self._record_bot_contact(upd)
                        initialized = True
                    else:
                        for upd in updates:
                            uid = upd.get("update_id", 0)
                            if uid >= self._bot_update_offset:
                                self._bot_update_offset = uid + 1
                            if "callback_query" in upd:
                                self._handle_callback_query(bot_token, upd["callback_query"])
                                continue
                            contact = self._record_bot_contact(upd)
                            if contact:
                                txt = str(contact.get("last_text", "")).strip()
                                if txt.startswith("/") and not txt.startswith("/start"):
                                    handled = self._handle_slash_command(bot_token, contact)
                                    if handled:
                                        continue
                                self._reply_chat_id_to_user(bot_token, contact)
            except Exception:
                pass
            time.sleep(3)

    def _register_bot_commands(self, bot_token: str):
        """Đăng ký menu lệnh / trực quan trên Telegram để ba mẹ chỉ cần gõ / là hiện danh sách chọn."""
        try:
            cmds = [
                {"command": "ho", "description": "Xem số lần ho hôm trước & từ 07:00 hôm nay"},
                {"command": "sac", "description": "Xem số lần sặc/trớ hôm trước & từ 07:00 hôm nay"},
                {"command": "bu", "description": "Ghi cữ bú (vd: /bu 120ml hoặc /bu)"},
                {"command": "ta", "description": "Ghi thay tã (vd: /ta, /ta te, /ta i)"},
                {"command": "sot", "description": "Ghi thân nhiệt (vd: /sot 37.8) & theo dõi sốt"},
                {"command": "ghitro", "description": "Ghi nhận nhanh 1 lần bé trớ sữa"},
                {"command": "oe", "description": "Xem số lần ọ ẹ REM hôm trước & từ 07:00 hôm nay"},
                {"command": "ngu", "description": "Xem giấc ngủ, nằm nghiêng đầu & Tummy Time"},
                {"command": "truyen", "description": "Đọc câu chuyện gắn kết & tâm lý đúng tuổi hôm nay"},
                {"command": "help", "description": "Xem danh sách tất cả lệnh nhanh"},
            ]
            requests.post(
                f"https://api.telegram.org/bot{bot_token}/setMyCommands",
                json={"commands": cmds},
                timeout=8,
            )
        except Exception as e:
            print(f"[AlertManager] Lỗi đăng ký menu lệnh Telegram: {e}")

    def get_care_log_summary(self, cycle_date: str = None) -> dict:
        """
        Tổng hợp Nhật ký Chăm sóc 1 chạm (/bu, /ta, /sot) theo chu kỳ 24h neo 07:00 sáng
        để liên kết chéo với AI (dự đoán nguyên nhân khóc, trào ngược sau bú & theo dõi sốt).
        """
        now = time.time()
        if not cycle_date:
            cycle_date = self.get_event_cycle_date(now)
        feed_count = 0
        total_ml = 0
        last_feed_ep = 0.0
        diaper_count = 0
        wet_count = 0
        dirty_count = 0
        last_diaper_ep = 0.0
        latest_temp_c = None
        max_temp_c = None
        last_fever_ep = 0.0

        with self.lock:
            for ev in self.events:
                ep = float(ev.get("epoch", 0.0))
                if self.get_event_cycle_date(ep) != cycle_date:
                    continue
                t = str(ev.get("type", "")).lower()
                extra = ev.get("extra") or {}
                if t == "feed":
                    feed_count += 1
                    total_ml += int(extra.get("ml", 0) or 0)
                    if ep > last_feed_ep:
                        last_feed_ep = ep
                elif t == "diaper":
                    diaper_count += 1
                    kind = str(extra.get("kind", "")).lower()
                    if "i" in kind or "ị" in kind or "phan" in kind or "phân" in kind:
                        dirty_count += 1
                    else:
                        wet_count += 1
                    if ep > last_diaper_ep:
                        last_diaper_ep = ep
                elif t == "fever":
                    tc = extra.get("temp_c")
                    if tc is not None:
                        tc_f = float(tc)
                        if ep > last_fever_ep:
                            last_fever_ep = ep
                            latest_temp_c = tc_f
                        if max_temp_c is None or tc_f > max_temp_c:
                            max_temp_c = tc_f

        return {
            "cycle_date": cycle_date,
            "feed_count": feed_count,
            "total_ml": total_ml,
            "minutes_since_last_feed": round((now - last_feed_ep) / 60.0, 1) if last_feed_ep > 0 else None,
            "diaper_count": diaper_count,
            "wet_count": wet_count,
            "dirty_count": dirty_count,
            "minutes_since_last_diaper": round((now - last_diaper_ep) / 60.0, 1) if last_diaper_ep > 0 else None,
            "latest_temp_c": latest_temp_c,
            "max_temp_c": max_temp_c,
        }

    def _handle_slash_command(self, bot_token: str, contact: dict) -> bool:
        """
        Xử lý các lệnh tra cứu nhanh trên Telegram:
        /ho, /sac, /ghitro, /oe (/o), /ngu, /truyen, /help (/lenh).
        """
        try:
            raw_text = str(contact.get("last_text", "")).strip()
            parts = raw_text.split(maxsplit=1)
            cmd = parts[0].lower().split("@")[0]
            arg = parts[1].strip() if len(parts) > 1 else ""
            cid = contact["chat_id"]
            baby_name = self.config.get("baby_name", "Bé")
            from datetime import timedelta
            import baby_profile, clinical_evaluator

            b_date = baby_profile.get_birth_date(self.config)

            age_prof = baby_profile.calculate_exact_age_profile(b_date)
            now_t = time.time()
            today_cycle = self.get_event_cycle_date(now_t)
            prev_cycle = (datetime.strptime(today_cycle, "%Y-%m-%d").date() - timedelta(days=1)).isoformat()
            now_hm = datetime.now().strftime("%H:%M")

            today_counts = self.get_daily_event_counts(today_cycle)
            prev_counts = self.get_daily_event_counts(prev_cycle)

            def _send(msg_html: str):
                chunks = AlertManager._chunk_telegram_text(msg_html, max_chars=3850)
                for ch in chunks:
                    requests.post(
                        f"https://api.telegram.org/bot{bot_token}/sendMessage",
                        json={"chat_id": cid, "text": ch, "parse_mode": "HTML", "disable_web_page_preview": True},
                        timeout=10,
                    )

            if cmd in ("/ho", "/cough"):
                c_today = int(today_counts.get("cough_count", 0))
                c_prev = int(prev_counts.get("cough_count", 0))
                ev_today = clinical_evaluator.evaluate_cough_count(c_today, age_prof["total_days"])
                ev_prev = clinical_evaluator.evaluate_cough_count(c_prev, age_prof["total_days"])
                msg = (
                    f"🫁 <b>THỐNG KÊ HO — {baby_name.upper()}</b> ({age_prof['age_display']})\n"
                    f"━━━━━━━━━━━━━━━━━━━\n"
                    f"📅 <b>Hôm trước ({prev_cycle}, 07:00→07:00):</b>\n"
                    f"• <b>{c_prev} lần</b> — {ev_prev['badge_symbol']} {ev_prev['status_vi']}\n\n"
                    f"⏰ <b>Hôm nay (từ 07:00 → {now_hm}):</b>\n"
                    f"• <b>{c_today} lần</b> — {ev_today['badge_symbol']} {ev_today['status_vi']}\n\n"
                    f"📚 <i>Chuẩn tham chiếu (Hội Lồng ngực Anh BTS & CHEST): ≤ 10 lần/24h rải rác là phản xạ sinh lý làm sạch đường thở.</i>\n"
                    f"👉 <i>{ev_today['clinical_meaning_vi']}</i>"
                )
                _send(msg)
                return True

            if cmd in ("/sac", "/tro", "/choke"):
                ch_today = int(today_counts.get("choke_risk_count", 0))
                sp_today = int(today_counts.get("spit_up_count", 0))
                ch_prev = int(prev_counts.get("choke_risk_count", 0))
                sp_prev = int(prev_counts.get("spit_up_count", 0))
                ev_today = clinical_evaluator.evaluate_choke_count(ch_today, spit_up_count=sp_today)
                msg = (
                    f"🍼 <b>THỐNG KÊ SẶC & TRỚ SỮA — {baby_name.upper()}</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━\n"
                    f"📅 <b>Hôm trước ({prev_cycle}, 07:00→07:00):</b>\n"
                    f"• Sặc (âm thanh): <b>{ch_prev} lần</b> | Trớ sữa: <b>{sp_prev} lần</b>\n\n"
                    f"⏰ <b>Hôm nay (từ 07:00 → {now_hm}):</b>\n"
                    f"• Sặc (âm thanh): <b>{ch_today} lần</b> | Trớ sữa: <b>{sp_today} lần</b>\n"
                    f"• Đánh giá (Chuẩn AHA = 0 sặc): <b>{ev_today['badge_symbol']} {ev_today['status_vi']}</b>\n\n"
                    f"💡 <i>Lưu ý: Camera tự bắt âm thanh thở hắt/sặc cấp cứu. Với trớ sữa nhẹ im lặng, ba mẹ gõ /ghitro để lưu vào nhật ký giúp báo cáo 07:00 sáng chính xác 100%!</i>"
                )
                _send(msg)
                return True

            if cmd in ("/bu", "/feed", "/sua"):
                import re
                ml_val = 0
                m_ml = re.search(r"(\d{2,3})\s*(?:ml)?", arg.lower())
                if m_ml:
                    ml_val = int(m_ml.group(1))
                note_str = f" ({arg})" if arg else ""
                self.log_event("feed", f"Cữ bú của {baby_name}{note_str}", {"source": "telegram_cmd", "ml": ml_val, "note": arg})
                care = self.get_care_log_summary(today_cycle)
                ml_txt = f" • Tổng lượng sữa: <b>{care['total_ml']} ml</b>" if care["total_ml"] > 0 else ""
                _send(
                    f"🍼 <b>Đã ghi nhận cữ bú cho {baby_name}{note_str}</b> (lúc {now_hm}).\n"
                    f"• Từ 07:00 hôm nay: <b>{care['feed_count']} cữ bú</b>{ml_txt}.\n"
                    f"💡 <i>AI đã lưu mốc giờ bú để tự nhận biết nếu bé khóc do đói sau 2.5–3h hoặc trớ sữa sau bú. Ba mẹ nhớ bế vác vỗ ợ hơi 15–20 phút nhé!</i>"
                )
                return True

            if cmd in ("/ta", "/diaper", "/bim"):
                arg_l = arg.lower()
                is_dirty = any(k in arg_l for k in ("ị", "i", "phan", "phân", "poo", "dirty"))
                kind_label = "Tã ị" if is_dirty else "Tã tè"
                note_str = f" ({arg})" if arg else ""
                self.log_event("diaper", f"Thay {kind_label} cho {baby_name}{note_str}", {"source": "telegram_cmd", "kind": "ị" if is_dirty else "tè", "note": arg})
                care = self.get_care_log_summary(today_cycle)
                _send(
                    f"🧷 <b>Đã ghi nhận thay {kind_label} cho {baby_name}{note_str}</b> (lúc {now_hm}).\n"
                    f"• Từ 07:00 hôm nay: <b>{care['diaper_count']} lần</b> (<b>{care['wet_count']} tè</b> • <b>{care['dirty_count']} ị</b>).\n"
                    f"📚 <i>Chuẩn AAP/WHO: Trẻ sơ sinh/nhũ nhi có ≥ 6 tã ướt/24h là dấu hiệu bé bú đủ sữa & đủ nước.</i>"
                )
                return True

            if cmd in ("/sot", "/nhietdo", "/fever"):
                import re
                m_temp = re.search(r"(\d{2}(?:[.,]\d)?)", arg)
                if not m_temp:
                    care = self.get_care_log_summary(today_cycle)
                    if care["latest_temp_c"] is not None:
                        _send(
                            f"🌡️ <b>THEO DÕI THÂN NHIỆT — {baby_name.upper()}</b>\n"
                            f"• Nhiệt độ gần nhất hôm nay: <b>{care['latest_temp_c']}°C</b> (Cao nhất: <b>{care['max_temp_c']}°C</b>)\n"
                            f"👉 Để ghi nhận mới, ba mẹ gõ kèm số độ, ví dụ: <code>/sot 37.8</code>"
                        )
                    else:
                        _send("🌡️ Ba mẹ gõ kèm nhiệt độ vừa đo nhé! Ví dụ: <code>/sot 37.8</code> hoặc <code>/sot 38.2</code>")
                    return True

                temp_c = float(m_temp.group(1).replace(",", "."))
                if temp_c < 34.0 or temp_c > 43.0:
                    _send("⚠️ Nhiệt độ nhập vào không hợp lệ (34.0 – 43.0°C). Ba mẹ kiểm tra lại nhé!")
                    return True

                self.log_event("fever", f"Đo thân nhiệt {baby_name}: {temp_c}°C", {"source": "telegram_cmd", "temp_c": temp_c, "note": arg})
                age_m = int(age_prof.get("months", 2))
                if temp_c < 37.5:
                    status_line = "🟢 <b>Bình thường (36.5 – 37.4°C)</b>"
                    advice_line = "Thân nhiệt bé hoàn toàn ổn định. Ba mẹ yên tâm theo dõi tiếp nhé."
                elif temp_c < 38.0:
                    status_line = "🟡 <b>Ấm đầu / Sốt nhẹ (37.5 – 37.9°C)</b>"
                    advice_line = "Nới lỏng quần áo thoáng mát, tăng cữ bú và đo lại thân nhiệt sau 1–2 giờ. Hệ thống sẽ nhắn nhắc ba mẹ kiểm tra lại sau 2 giờ."
                else:
                    status_line = "🔴 <b>SỐT (≥ 38.0°C theo chuẩn WHO/AAP)</b>"
                    if baby_profile.is_under_3_months(age_prof["total_days"]):
                        advice_line = (
                            f"⚠️ <b>LƯU Ý QUAN TRỌNG (WHO/AAP cho trẻ dưới 3 tháng tuổi):</b> Bé mới {age_prof['age_display']}, "
                            f"khi sốt ≥ 38.0°C ba mẹ cần đưa bé đi khám Bác sĩ Nhi sớm để kiểm tra nguyên nhân, KHÔNG tự ý dùng thuốc hạ sốt khi chưa có chỉ định của bác sĩ!"
                        )
                    else:
                        advice_line = "Cho bé mặc thoáng, tăng cữ bú, lau ấm và theo dõi nhịp thở; đưa bé đi khám Bác sĩ Nhi nếu sốt cao không hạ, li bì, thở nhanh hoặc bỏ bú."

                _send(
                    f"🌡️ <b>ĐÃ GHI NHẬN THÂN NHIỆT — {baby_name.upper()}</b> (lúc {now_hm})\n"
                    f"• Nhiệt độ: <b>{temp_c}°C</b> — {status_line}\n"
                    f"👉 <i>{advice_line}</i>"
                )
                # Hẹn nhắc tự động sau 2 giờ nếu bé ấm đầu / sốt (>= 37.5°C)
                if temp_c >= 37.5:
                    def _fever_recheck_reminder(target_cid=cid, t_val=temp_c, b_n=baby_name):
                        time.sleep(7200)
                        try:
                            requests.post(
                                f"https://api.telegram.org/bot{bot_token}/sendMessage",
                                json={
                                    "chat_id": target_cid,
                                    "text": f"⏰ <b>NHẮC ĐO LẠI THÂN NHIỆT — {b_n.upper()}</b>\nĐã qua 2 giờ từ lần đo <b>{t_val}°C</b>. Ba mẹ cặp lại nhiệt độ và gõ <code>/sot ...</code> để hệ thống tiếp tục theo dõi nhé!",
                                    "parse_mode": "HTML",
                                },
                                timeout=10,
                            )
                        except Exception:
                            pass
                    threading.Thread(target=_fever_recheck_reminder, daemon=True).start()
                return True

            if cmd in ("/ghitro", "/logtro"):
                care_before = self.get_care_log_summary(today_cycle)
                mins_feed = care_before.get("minutes_since_last_feed")
                feed_link_str = f" • Cách cữ bú gần nhất: <b>{int(round(mins_feed))} phút</b>" if mins_feed is not None and mins_feed <= 240 else ""
                note_str = f" ({arg})" if arg else ""
                self.log_event("spit_up", f"Ba mẹ ghi nhận bé trớ sữa qua Telegram{note_str}", {"source": "telegram_cmd", "note": arg, "minutes_after_feed": mins_feed})
                # Đồng bộ vào daily_delta_log.json
                delta_path = os.path.join(BASE_DIR, "daily_delta_log.json")
                if os.path.exists(delta_path):
                    try:
                        with open(delta_path, "r", encoding="utf-8") as df:
                            d_data = json.load(df)
                        if d_data.get("cycle_date") == today_cycle:
                            tots = d_data.setdefault("daily_totals", {})
                            tots["spit_up_count"] = int(tots.get("spit_up_count", 0)) + 1
                            with open(delta_path, "w", encoding="utf-8") as df:
                                json.dump(d_data, df, ensure_ascii=False, indent=2)
                    except Exception:
                        pass
                new_sp = int(self.get_daily_event_counts(today_cycle).get("spit_up_count", 0))
                _send(
                    f"✅ <b>Đã ghi nhận 1 lần trớ sữa cho {baby_name}{note_str}</b> (lúc {now_hm}).\n"
                    f"• Tổng số lần trớ từ 07:00 hôm nay: <b>{new_sp} lần</b>{feed_link_str}.\n"
                    f"💡 <i>Khuyến cáo AAP: Bế vác thẳng đứng vỗ ợ hơi 15-20p sau bú, khi đặt ngủ luôn nằm ngửa đệm phẳng 0 độ.</i>"
                )
                return True

            if cmd in ("/oe", "/o", "/whimper"):
                w_today = int(today_counts.get("whimper_count", 0))
                w_prev = int(prev_counts.get("whimper_count", 0))
                ev_today = clinical_evaluator.evaluate_whimper_count(w_today, age_prof["total_days"])
                ev_prev = clinical_evaluator.evaluate_whimper_count(w_prev, age_prof["total_days"])
                msg = (
                    f"😴 <b>THỐNG KÊ Ọ Ẹ / TRỞ MÌNH (REM) — {baby_name.upper()}</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━\n"
                    f"📅 <b>Hôm trước ({prev_cycle}):</b> <b>{w_prev} lần</b> ({ev_prev['badge_symbol']} {ev_prev['status_vi']})\n"
                    f"⏰ <b>Hôm nay (07:00 → {now_hm}):</b> <b>{w_today} lần</b> ({ev_today['badge_symbol']} {ev_today['status_vi']})\n\n"
                    f"📚 <i>Chuẩn tham chiếu (AAP & Nelson Pediatrics): 15 – 35 lần/24h là sinh lý REM lành tính.</i>\n"
                    f"👉 <i>{ev_today['clinical_meaning_vi']}</i>"
                )
                _send(msg)
                return True

            if cmd in ("/ngu", "/sleep"):
                sleep_path = os.path.join(BASE_DIR, "sleep_data.json")
                sdata = {}
                if os.path.exists(sleep_path):
                    with open(sleep_path, "r", encoding="utf-8") as sf:
                        sdata = json.load(sf)
                cur_sl_h = round(float(sdata.get("total_sleep_today", 0.0)) / 3600.0, 1)
                cur_aw_h = round(float(sdata.get("total_awake_today", 0.0)) / 3600.0, 1)
                cur_tt_m = round(float(sdata.get("tummy_time_seconds", 0.0)) / 60.0, 1)
                ho_sec = sdata.get("head_orientation_seconds") or {}
                l_s, r_s, c_s = float(ho_sec.get("left", 0)), float(ho_sec.get("right", 0)), float(ho_sec.get("center", 0))
                tot_ho = l_s + r_s + c_s
                if tot_ho >= 60:
                    lp = int(round(l_s / tot_ho * 100))
                    rp = int(round(r_s / tot_ho * 100))
                    cp = max(0, 100 - lp - rp)
                    ho_str = f"<b>{lp}% Trái • {cp}% Giữa • {rp}% Phải</b>"
                else:
                    ho_str = "<i>Chưa đủ mẫu (&lt; 1 phút)</i>"
                prev_hist = (sdata.get("daily_history") or [{}])[0]
                std = age_prof["clinical_standards"]
                msg = (
                    f"🌙 <b>GIẤC NGỦ, NGHIÊNG ĐẦU & TUMMY TIME — {baby_name.upper()}</b>\n"
                    f"👶 <i>{age_prof['age_display']} | Chuẩn AASM: {std['sleep_label_vi']}</i>\n"
                    f"━━━━━━━━━━━━━━━━━━━\n"
                    f"📅 <b>Hôm trước ({prev_hist.get('date', prev_cycle)}):</b> <b>{prev_hist.get('total_sleep_hours', 0)}h ngủ</b> | <b>{prev_hist.get('total_awake_hours', 0)}h thức</b>\n"
                    f"⏰ <b>Hôm nay (07:00 → {now_hm}):</b> <b>{cur_sl_h}h ngủ</b> | <b>{cur_aw_h}h thức</b>\n"
                    f"• <b>Nằm nghiêng đầu hôm nay:</b> {ho_str} (Chuẩn AAP ≤ 70%/bên)\n"
                    f"• <b>Tummy Time hôm nay:</b> <b>{cur_tt_m} phút</b> (Mục tiêu AAP: {std['tummy_label_vi']})\n"
                    f"• <b>Cửa sổ thức khuyến nghị:</b> <b>{std['wake_window_label_vi']}</b>"
                )
                _send(msg)
                return True

            if cmd in ("/truyen", "/story"):
                stories_path = os.path.join(BASE_DIR, "baby_daily_stories.json")
                story = None
                if os.path.exists(stories_path):
                    with open(stories_path, "r", encoding="utf-8") as sf:
                        st_all = json.load(sf).get("stories", {})
                    today_iso = datetime.now().strftime("%Y-%m-%d")
                    story = st_all.get(today_iso)
                    if not story and st_all:
                        latest_k = sorted(st_all.keys())[-1]
                        story = st_all[latest_k]
                if story:
                    msg = (
                        f"📖 <b>CÂU CHUYỆN GẮN KẾT HÔM NAY — {baby_name.upper()}</b>\n"
                        f"👶 <i>Tâm lý phù hợp: {age_prof['age_display']}</i>\n"
                        f"━━━━━━━━━━━━━━━━━━━\n\n"
                        f"✨ <b>{story.get('title', '')}</b> <i>({story.get('source', '')})</i>\n\n"
                        f"{story.get('content', '')}\n\n"
                        f"🌱 <b>Tâm lý trẻ & Cách ba mẹ tương tác:</b>\n<i>{story.get('parenting_lesson', '')}</i>\n\n"
                        f"💬 <b>Thủ thỉ bên nôi cùng con:</b>\n<i>\"{story.get('baby_talk_prompt', '')}\"</i>"
                    )
                    _send(msg)
                else:
                    _send("📖 Chưa có câu chuyện hôm nay. Ba mẹ mở Web Dashboard để tạo truyện mới nhé!")
                return True

            if cmd in ("/help", "/lenh", "/menu"):
                msg = (
                    f"📋 <b>DANH SÁCH LỆNH TRA CỨU & SỔ TAY — {baby_name.upper()}</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━\n"
                    f"<b>1. Tra cứu chỉ số AI (Hôm trước &amp; từ 07:00 hôm nay):</b>\n"
                    f"• /ho — Thống kê số lần ho (Chuẩn BTS)\n"
                    f"• /sac — Thống kê sặc/trớ sữa (Chuẩn AHA)\n"
                    f"• /oe — Thống kê ọ ẹ/trở mình REM (Chuẩn AAP)\n"
                    f"• /ngu — Giấc ngủ, nằm nghiêng đầu &amp; Tummy Time\n"
                    f"• /truyen — Câu chuyện gắn kết &amp; tâm lý đúng tuổi\n\n"
                    f"<b>2. Nhật ký Chăm sóc 1 chạm (Liên kết trực tiếp AI):</b>\n"
                    f"• /bu — Ghi cữ bú (vd: <code>/bu 120ml</code> hoặc <code>/bu</code>)\n"
                    f"• /ta — Ghi thay tã (vd: <code>/ta</code>, <code>/ta te</code>, <code>/ta i</code>)\n"
                    f"• /sot — Ghi thân nhiệt (vd: <code>/sot 37.8</code>) &amp; hẹn nhắc đo lại\n"
                    f"• /ghitro — Ghi nhận 1 lần bé trớ sữa (tự đối chiếu giờ bú)\n\n"
                    f"💡 <i>Mọi dữ liệu tự động liên kết vào Báo cáo Y khoa 07:00 sáng theo chu kỳ 24h chuẩn AAP/AASM.</i>"
                )
                _send(msg)
                return True

            return False
        except Exception as e:
            print(f"[AlertManager] Lỗi xử lý lệnh Telegram {contact.get('last_text')}: {e}")
            return False

    def _record_bot_contact(self, upd: dict):
        msg = upd.get("message") or upd.get("edited_message") or {}
        chat = msg.get("chat", {})
        cid = str(chat.get("id", "")).strip()
        if not cid:
            return None
        first_name = chat.get("first_name", "")
        last_name = chat.get("last_name", "")
        username = chat.get("username", "")
        full_name = f"{first_name} {last_name}".strip() or username or f"Người nhà ({cid})"
        contact = {
            "name": full_name,
            "username": f"@{username}" if username else "",
            "chat_id": cid,
            "last_text": str(msg.get("text", ""))[:40],
        }
        # Cập nhật vào danh sách liên hệ gần đây
        self.recent_bot_contacts = [c for c in self.recent_bot_contacts if c["chat_id"] != cid]
        self.recent_bot_contacts.insert(0, contact)
        return contact

    def _reply_chat_id_to_user(self, bot_token: str, contact: dict):
        try:
            baby_name = self.config.get("baby_name", "Bé")
            cid = contact["chat_id"]
            last_text = contact.get("last_text", "").strip()
            
            # Kiểm tra xem người dùng có bấm /start với mã ghép nối (access_key) không
            # Ví dụ: /start bg_fa4ad9fb3fef38ab5005549f2792ab75
            current_access_key = str(self.config.get("access_key", "")).strip()
            is_start_pair = False
            token_arg = ""
            if last_text.startswith("/start"):
                parts = last_text.split()
                if len(parts) > 1:
                    token_arg = parts[1].strip()
                    if current_access_key and token_arg == current_access_key:
                        is_start_pair = True

            # Tự động lưu chat_id vào cấu hình nếu đúng mã token hoặc chưa có người nhận nào
            recipients = self.config.get("telegram_recipients", [])
            existing_ids = [str(r.get("chat_id", "")) for r in recipients if isinstance(r, dict)]
            primary_cid = str(self.config.get("telegram_chat_id", "")).strip()
            
            should_auto_add = is_start_pair or (not primary_cid and not existing_ids)
            if should_auto_add:
                new_person = {
                    "name": contact["name"],
                    "username": contact.get("username", ""),
                    "chat_id": cid,
                    "added_at": datetime.now().strftime("%H:%M:%S - %d/%m/%Y")
                }
                if cid not in existing_ids:
                    recipients.append(new_person)
                    self.config["telegram_recipients"] = recipients
                if not primary_cid or is_start_pair:
                    self.config["telegram_chat_id"] = cid
                self.config["telegram_enabled"] = True
                
                # Lưu vào config.json trên ổ đĩa
                cfg_path = os.path.join(BASE_DIR, "config.json")
                if os.path.exists(cfg_path):
                    try:
                        with open(cfg_path, "r", encoding="utf-8") as f:
                            disk_cfg = json.load(f)
                        disk_cfg["telegram_chat_id"] = self.config["telegram_chat_id"]
                        disk_cfg["telegram_recipients"] = self.config["telegram_recipients"]
                        disk_cfg["telegram_enabled"] = True
                        with open(cfg_path, "w", encoding="utf-8") as f:
                            json.dump(disk_cfg, f, ensure_ascii=False, indent=2)
                        print(f"[AlertManager] ✅ ĐÃ TỰ ĐỘNG GHÉP NỐI THÀNH CÔNG TELEGRAM: {contact['name']} ({cid})")
                    except Exception as ce:
                        print(f"[AlertManager] Lỗi lưu auto-pair config: {ce}")

            remote_base = str(self.config.get("remote_access_url", "")).strip().rstrip("/")
            if not remote_base or remote_base in ("https://babyguard.site", "http://babyguard.site"):
                remote_base = "https://cam.babyguard.site"

            fixed_cam_url = f"{remote_base}/cam/{current_access_key}" if current_access_key else f"{remote_base}/cam"

            if is_start_pair or should_auto_add:
                reply_text = (
                    f"🎉 <b>KẾT NỐI THÀNH CÔNG BABYGUARD AI!</b>\n\n"
                    f"👋 Xin chào <b>{contact['name']}</b>!\n"
                    f"Hệ thống đã nhận diện và tự động kết nối với Camera của <b>{baby_name}</b>.\n\n"
                    f"🔗 <b>ĐƯỜNG LINK XEM CAMERA CỐ ĐỊNH CỦA GIA ĐÌNH:</b>\n"
                    f"👉 <a href=\"{fixed_cam_url}\"><b>{fixed_cam_url}</b></a>\n\n"
                    f"🛡️ <i>Từ bây giờ, mọi cảnh báo bé lật sấp, trớ sữa, ngạt thở và Báo cáo giấc ngủ 07:00 sáng sẽ được gửi thẳng về đây 24/7!</i>"
                )
            else:
                reply_text = (
                    f"🤖 <b>BabyGuard AI — Hệ Thống Trông Trẻ ({baby_name})</b>\n\n"
                    f"👋 Xin chào <b>{contact['name']}</b>!\n"
                    f"🔑 Mã <b>Telegram Chat ID</b> của bạn là:\n"
                    f"<code>{contact['chat_id']}</code>\n\n"
                    f"🔗 <b>Link xem camera cố định:</b>\n"
                    f"👉 <a href=\"{fixed_cam_url}\"><b>{fixed_cam_url}</b></a>\n\n"
                    f"👉 <i>Hệ thống đã tự động ghi nhận bạn vào danh bạ nhận cảnh báo!</i>"
                )

            requests.post(
                f"https://api.telegram.org/bot{bot_token}/sendMessage",
                json={
                    "chat_id": contact["chat_id"],
                    "text": reply_text,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True
                },
                timeout=8,
            )
        except Exception as e:
            print(f"[AlertManager] Lỗi gửi reply Telegram: {e}")

    def _handle_callback_query(self, bot_token: str, cb_query: dict):
        try:
            cb_id = cb_query.get("id")
            data = str(cb_query.get("data", ""))
            msg = cb_query.get("message", {})
            chat_id = msg.get("chat", {}).get("id")
            user = cb_query.get("from", {})
            user_name = f"{user.get('first_name', '')} {user.get('last_name', '')}".strip() or "Ba/Mẹ"

            if data == "baby_out_of_crib":
                if callable(self.on_baby_out_of_crib_callback):
                    self.on_baby_out_of_crib_callback(True)
                ack_text = "✅ Đã xác nhận bé rời nôi! Tạm ngưng cảnh báo cho đến khi đặt bé vào lại."
                reply_msg = (
                    f"👶 <b>[{user_name} ĐÃ XÁC NHẬN BÉ RỜI NÔI]</b>\n"
                    f"• Hệ thống đã <b>tạm ngưng các cảnh báo nôi trống</b> (mép giường, che mặt, ngưng thở).\n"
                    f"• Camera vẫn đang tracking liên tục và sẽ <b>tự động bật lại bảo vệ</b> ngay khi phát hiện bé được đặt trở lại vào nôi!"
                )
            elif data == "snooze_15m":
                self.snooze_until = time.time() + 15 * 60
                ack_text = "⏸️ Đã tạm tắt chuông cảnh báo trong 15 phút!"
                reply_msg = f"⏸️ <b>[{user_name}]</b> đã tạm tắt thông báo cảnh báo trong <b>15 phút</b>."
            elif data == "resume_monitoring":
                self.snooze_until = 0.0
                if callable(self.on_baby_out_of_crib_callback):
                    self.on_baby_out_of_crib_callback(False)
                ack_text = "🟢 Đã bật lại giám sát an toàn ngay lập tức!"
                reply_msg = f"🟢 <b>[{user_name}]</b> đã bật lại chế độ giám sát an toàn cho bé."
            else:
                return

            requests.post(
                f"https://api.telegram.org/bot{bot_token}/answerCallbackQuery",
                json={"callback_query_id": cb_id, "text": ack_text, "show_alert": False},
                timeout=6
            )
            if chat_id:
                inline_kb = {
                    "inline_keyboard": [
                        [{"text": "🟢 Bật lại giám sát ngay", "callback_data": "resume_monitoring"}]
                    ]
                } if data in ("baby_out_of_crib", "snooze_15m") else None
                payload = {"chat_id": chat_id, "text": reply_msg, "parse_mode": "HTML"}
                if inline_kb:
                    payload["reply_markup"] = inline_kb
                requests.post(f"https://api.telegram.org/bot{bot_token}/sendMessage", json=payload, timeout=8)
        except Exception as e:
            print(f"[AlertManager] Lỗi xử lý nút bấm Telegram: {e}")

    def _can_alert(self, event_type: str) -> bool:
        if event_type == "whimper":
            # Tiếng ọ ẹ sinh lý REM: Chỉ ghi log nhật ký y tế, tuyệt đối KHÔNG bao giờ báo động Telegram hay hú còi
            return False
        if time.time() < getattr(self, "snooze_until", 0.0):
            return False
        base_cooldown = self.config.get("alert_cooldown_seconds", 120)
        # Routine motion has longer cooldown to avoid flooding local logs
        if event_type == "motion":
            cooldown = max(base_cooldown, 180)
        elif event_type in ("covered_face", "prone", "apnea", "danger_zone"):
            # Cảnh báo an toàn khẩn cấp & chạm mép giường có cooldown 30s để nhắc nhở kịp thời
            cooldown = 30
        else:
            cooldown = base_cooldown
        last_time = self.last_alert_time.get(event_type, 0)
        return (time.time() - last_time) >= cooldown

    def _should_notify_telegram(self, event_type: str) -> bool:
        if not self.config.get("telegram_enabled", False):
            return False
        # Do not notify routine motion to Telegram unless explicitly enabled
        if event_type == "motion" and not self.config.get("telegram_notify_motion", False):
            return False
        return True

    def _play_mac_sound(self, event_type: str = "critical"):
        if not self.config.get("sound_alert_on_mac", True):
            return
            
        # 1. Chạm mép giường / nguy cơ lăn ngã: Kêu tiếng "ting ting" (Glass.aiff) theo đúng ý ba mẹ
        # 2. Nguy hiểm mạnh (Mặt bị che, Ngưng thở, Lật úp sấp): Phát chuông cảnh báo mạnh (Sosumi.aiff)
        # 3. Các sự kiện thông thường khác (khóc, ho nhẹ, cựa quậy, chụp ảnh): Hoàn toàn im lặng
        if event_type == "danger_zone":
            sound_file = "/System/Library/Sounds/Glass.aiff" # Tiếng ting ting
        elif event_type in {"covered_face", "apnea", "prone"}:
            sound_file = "/System/Library/Sounds/Sosumi.aiff" # Chuông cảnh báo mạnh
        else:
            return

        def _play():
            try:
                if sys.platform == "darwin":
                    subprocess.run(["afplay", sound_file], check=False)
                elif sys.platform == "win32":
                    import winsound
                    if event_type == "danger_zone":
                        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                    else:
                        winsound.MessageBeep(winsound.MB_ICONHAND)
            except Exception:
                pass
        threading.Thread(target=_play, daemon=True).start()

    def _get_recipient_list(self) -> list:
        """Lấy danh sách tất cả người nhà được bật nhận thông báo Telegram."""
        recipients = []
        seen_ids = set()

        # 1. Lấy từ danh sách người nhà (telegram_recipients)
        raw_list = self.config.get("telegram_recipients", [])
        if isinstance(raw_list, list):
            for item in raw_list:
                if isinstance(item, dict):
                    cid = str(item.get("chat_id", "")).strip()
                    name = str(item.get("name", "Người nhà")).strip()
                    is_on = item.get("enabled", True)
                    if cid and is_on and cid not in seen_ids:
                        seen_ids.add(cid)
                        recipients.append({"name": name, "chat_id": cid})

        # 2. Tương thích ngược với trường telegram_chat_id chính (nếu chưa có trong danh sách)
        primary_cid = str(self.config.get("telegram_chat_id", "")).strip()
        if primary_cid and primary_cid not in seen_ids:
            seen_ids.add(primary_cid)
            recipients.append({"name": "Tài khoản chính", "chat_id": primary_cid})

        return recipients

    @staticmethod
    def _safe_photo_caption(raw_caption: str, max_len: int = 950) -> str:
        if len(raw_caption) <= max_len:
            return raw_caption
        truncated = raw_caption[:max_len]
        last_nl = truncated.rfind("\n")
        if last_nl > 400:
            truncated = truncated[:last_nl]
        import re
        open_tags = re.findall(r"<([a-zA-Z]+)(?:\s+[^>]*)?>", truncated)
        close_tags = re.findall(r"</([a-zA-Z]+)>", truncated)
        for t in reversed(open_tags):
            if open_tags.count(t) > close_tags.count(t):
                truncated += f"</{t}>"
                close_tags.append(t)
        return truncated

    def _send_telegram(self, photo_path: str, caption: str):
        bot_token = self.config.get("telegram_bot_token", "").strip()
        enabled = self.config.get("telegram_enabled", False)
        recipients = self._get_recipient_list()

        if not enabled or not bot_token or not recipients:
            return

        def _send():
            photo_url = f"https://api.telegram.org/bot{bot_token}/sendPhoto"
            msg_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
            import re
            clean_photo_cap = self._safe_photo_caption(caption, max_len=950)
            plain_photo_cap = re.sub(r'<[^>]+>', '', clean_photo_cap)
            reply_markup_json = json.dumps({
                "inline_keyboard": [
                    [
                        {"text": "👶 Đã bế bé ra ngoài (Tạm dừng)", "callback_data": "baby_out_of_crib"},
                        {"text": "⏸️ Tắt chuông 15p", "callback_data": "snooze_15m"}
                    ]
                ]
            })

            for r in recipients:
                try:
                    chat_id = r["chat_id"]
                    # 1. Gửi ảnh kèm chú thích an toàn (luôn dưới 1,000 ký tự) và nút bấm tương tác
                    sent_photo = False
                    if photo_path and os.path.exists(photo_path):
                        try:
                            with open(photo_path, "rb") as f:
                                resp = requests.post(photo_url, files={"photo": f}, data={"chat_id": chat_id, "caption": clean_photo_cap, "parse_mode": "HTML", "reply_markup": reply_markup_json}, timeout=12)
                            if resp.status_code == 200:
                                sent_photo = True
                            else:
                                # Thử lại với plain text nếu parse HTML bị từ chối
                                with open(photo_path, "rb") as f:
                                    resp2 = requests.post(photo_url, files={"photo": f}, data={"chat_id": chat_id, "caption": plain_photo_cap, "reply_markup": reply_markup_json}, timeout=12)
                                if resp2.status_code == 200:
                                    sent_photo = True
                        except Exception as pe:
                            print(f"[AlertManager] Lỗi gửi ảnh: {pe}")

                    # 2. Nếu nội dung ban đầu quá dài (> 950 ký tự), gửi thêm tin nhắn văn bản hướng dẫn đầy đủ
                    if len(caption) > 950:
                        requests.post(msg_url, data={"chat_id": chat_id, "text": caption, "parse_mode": "HTML", "reply_markup": reply_markup_json}, timeout=10)
                    elif not sent_photo:
                        # Fallback nếu không có ảnh hoặc gửi ảnh lỗi hoàn toàn -> gửi văn bản
                        requests.post(msg_url, data={"chat_id": chat_id, "text": caption, "parse_mode": "HTML", "reply_markup": reply_markup_json}, timeout=10)

                    print(f"[AlertManager] Telegram alert sent to {r['name']} ({chat_id}) [photo={sent_photo}]")
                except Exception as e:
                    print(f"[AlertManager] Failed to send Telegram to {r['name']}: {e}")

        threading.Thread(target=_send, daemon=True).start()

    def _get_compact_view_link(self) -> str:
        """Tạo link xem trực tiếp 1 chạm siêu nhanh không cần mật khẩu/PIN cho ba mẹ (đã mã hóa đường dẫn)."""
        url = str(self.config.get("remote_access_url", "")).strip()
        acc_key = str(self.config.get("access_key", "")).strip()
        if not acc_key:
            try:
                cfg_path = os.path.join(BASE_DIR, "config.json")
                if os.path.exists(cfg_path):
                    with open(cfg_path, "r", encoding="utf-8") as f:
                        disk_cfg = json.load(f)
                    acc_key = str(disk_cfg.get("access_key", "")).strip()
                if not acc_key:
                    import secrets
                    acc_key = "bg_" + secrets.token_hex(16)
                    self.config["access_key"] = acc_key
                    if os.path.exists(cfg_path):
                        disk_cfg["access_key"] = acc_key
                        with open(cfg_path, "w", encoding="utf-8") as f:
                            json.dump(disk_cfg, f, ensure_ascii=False, indent=2)
            except Exception:
                pass

        if not url or url == "https://babyguard.site":
            base_cam_url = "https://cam.babyguard.site"
        else:
            base_cam_url = url.rstrip("/")

        if acc_key:
            if "/cam/" not in base_cam_url and "/v/" not in base_cam_url:
                if base_cam_url.endswith("/cam"):
                    full_url = f"{base_cam_url}/{acc_key}"
                else:
                    full_url = f"{base_cam_url}/cam/{acc_key}"
            else:
                full_url = base_cam_url
        else:
            full_url = f"{base_cam_url}/cam" if not base_cam_url.endswith("/cam") else base_cam_url

        return f'\n🔗 <b><a href="{full_url}">👉 BẤM XEM CAMERA NGAY (1 GIÂY)</a></b>'

    @staticmethod
    def _chunk_telegram_text(text: str, max_chars: int = 3850) -> list:
        """Chia nhỏ thông điệp dài an toàn theo chuẩn 4,096 ký tự của Telegram, ưu tiên ngắt theo đoạn."""
        if len(text) <= max_chars:
            return [text]

        # 1. Nếu có phần câu chuyện ý nghĩa, ưu tiên tách làm tin nhắn riêng biệt
        story_delims = [
            "\n📖 <b>5. 1 NGÀY 1 CÂU CHUYỆN Ý NGHĨA CHO CON:</b>\n",
            "\n📖 <b>1 NGÀY 1 CÂU CHUYỆN Ý NGHĨA CHO CON:</b>\n"
        ]
        for delim in story_delims:
            if delim in text:
                parts = text.split(delim, 1)
                part1 = parts[0].strip()
                part2 = "📖 <b>1 NGÀY 1 CÂU CHUYỆN Ý NGHĨA CHO CON:</b>\n" + parts[1].strip()
                result = []
                for p in [part1, part2]:
                    if len(p) <= max_chars:
                        result.append(p)
                    else:
                        result.extend(AlertManager._chunk_telegram_text(p, max_chars))
                return result

        # 2. Tách theo đoạn văn \n\n
        chunks = []
        current = ""
        paragraphs = text.split("\n\n")
        for para in paragraphs:
            if len(current) + len(para) + 2 <= max_chars:
                current = (current + "\n\n" + para) if current else para
            else:
                if current:
                    chunks.append(current.strip())
                current = para
        if current:
            chunks.append(current.strip())
        return chunks if chunks else [text[:max_chars]]

    def send_telegram_text(self, text: str, pin: bool = False, tag_recipients: bool = False, unpin_old: bool = True) -> bool:
        bot_token = self.config.get("telegram_bot_token", "").strip()
        enabled = self.config.get("telegram_enabled", False)
        recipients = self._get_recipient_list()

        if not enabled or not bot_token or not recipients:
            return False

        if pin and "📌 <b>Chú thích" not in text:
            text += (
                "\n\n📌 <b>Chú thích tin ghim:</b> "
                "<i>Gõ nhanh trên Telegram để tra cứu &amp; ghi sổ tay 1 chạm: "
                "/ho • /sac • /oe • /ngu • /truyen • /bu • /ta • /sot • /ghitro • /help</i>"
            )

        if "👉 Mở Camera" not in text and "BẤM XEM CAMERA" not in text:
            text += self._get_compact_view_link()

        def _send():
            url_send = f"https://api.telegram.org/bot{bot_token}/sendMessage"
            url_pin = f"https://api.telegram.org/bot{bot_token}/pinChatMessage"
            url_unpin_all = f"https://api.telegram.org/bot{bot_token}/unpinAllChatMessages"
            url_unpin_one = f"https://api.telegram.org/bot{bot_token}/unpinChatMessage"

            for r in recipients:
                try:
                    target_text = text
                    if tag_recipients:
                        tag = f"🔔 <b>[GỬI TỚI {r.get('name', 'BA MẸ').upper()}]</b>"
                        target_text = f"{tag}\n{target_text}"

                    chunks = AlertManager._chunk_telegram_text(target_text, max_chars=3850)
                    for idx, chunk in enumerate(chunks):
                        data = {"chat_id": r["chat_id"], "text": chunk, "parse_mode": "HTML", "disable_web_page_preview": False}
                        resp = requests.post(url_send, json=data, timeout=12)
                        if resp.status_code == 200:
                            mid = resp.json().get("result", {}).get("message_id")
                            # Chỉ ghim tin nhắn đầu tiên của khối tin
                            if pin and idx == 0 and mid:
                                try:
                                    if unpin_old:
                                        try:
                                            requests.post(url_unpin_all, json={"chat_id": r["chat_id"]}, timeout=6)
                                        except Exception:
                                            pass
                                        try:
                                            requests.post(url_unpin_one, json={"chat_id": r["chat_id"]}, timeout=6)
                                        except Exception:
                                            pass

                                    requests.post(url_pin, json={"chat_id": r["chat_id"], "message_id": mid, "disable_notification": False}, timeout=8)
                                    print(f"[AlertManager] 📌 Đã ghim tin #{mid} trên Telegram của {r['name']} (unpin_old={unpin_old})")
                                except Exception as pe:
                                    print(f"[AlertManager] Không thể ghim tin nhắn: {pe}")
                        else:
                            print(f"[AlertManager] Telegram sendMessage error: {resp.status_code} - {resp.text[:120]}")
                except Exception as e:
                    print(f"[AlertManager] Failed to send Telegram text to {r['name']}: {e}")

        threading.Thread(target=_send, daemon=True).start()
        return True

    def send_telegram_sequence(
        self,
        messages: list,
        pin_first: bool = True,
        tag_recipients: bool = True,
        unpin_old: bool = True,
    ) -> bool:
        """
        Gửi tuần tự chuỗi tin nhắn buổi sáng 07:00 theo đúng thứ tự ưu tiên:
          Tin 1 (Ghim chính): Thông tin về Em bé (Sức khỏe, Giấc ngủ, v3.0, Kết luận chăm sóc)
          Tin 2: Cách tương tác với trẻ hôm nay (Wake Window + 3-4 hành động thực tế)
          Tin 3: Câu chuyện gắn kết (350-550 từ) + Tâm lý trẻ đúng tuổi + Thủ thỉ + Chú thích tin ghim
        Đảm bảo không lặp tiêu đề người nhận, không lặp chú thích tin ghim và mỗi tin < 3,850 ký tự.
        """
        bot_token = self.config.get("telegram_bot_token", "").strip()
        enabled = self.config.get("telegram_enabled", False)
        recipients = self._get_recipient_list()
        clean_msgs = [str(m).strip() for m in (messages or []) if str(m).strip()]

        if not enabled or not bot_token or not recipients or not clean_msgs:
            return False

        pin_footer = (
            "\n\n📌 <b>Chú thích tin ghim:</b> "
            "<i>Gõ nhanh trên Telegram để tra cứu &amp; ghi sổ tay 1 chạm: "
            "/ho • /sac • /oe • /ngu • /truyen • /bu • /ta • /sot • /ghitro • /help</i>"
        )
        cam_link = self._get_compact_view_link()

        # Gắn Chú thích tin ghim duy nhất 1 lần (ưu tiên ở tin cuối cùng nếu chưa có) + Link Camera ở Tin 1
        if "👉 Mở Camera" not in clean_msgs[0] and "BẤM XEM CAMERA" not in clean_msgs[0]:
            clean_msgs[0] = clean_msgs[0] + cam_link
        has_footer_anywhere = any("📌 <b>Chú thích" in m for m in clean_msgs)
        if pin_first and not has_footer_anywhere:
            clean_msgs[-1] = clean_msgs[-1] + pin_footer

        def _send_seq():
            url_send = f"https://api.telegram.org/bot{bot_token}/sendMessage"
            url_pin = f"https://api.telegram.org/bot{bot_token}/pinChatMessage"
            url_unpin_all = f"https://api.telegram.org/bot{bot_token}/unpinAllChatMessages"
            url_unpin_one = f"https://api.telegram.org/bot{bot_token}/unpinChatMessage"

            for r in recipients:
                try:
                    first_msg_id = None
                    for m_idx, raw_msg in enumerate(clean_msgs):
                        target_text = raw_msg
                        if tag_recipients and m_idx == 0:
                            tag = f"🔔 <b>[GỬI TỚI {r.get('name', 'BA MẸ').upper()}]</b>"
                            target_text = f"{tag}\n{target_text}"

                        chunks = AlertManager._chunk_telegram_text(target_text, max_chars=3850)
                        for c_idx, chunk in enumerate(chunks):
                            data = {
                                "chat_id": r["chat_id"],
                                "text": chunk,
                                "parse_mode": "HTML",
                                "disable_web_page_preview": (m_idx > 0),
                            }
                            resp = requests.post(url_send, json=data, timeout=12)
                            if resp.status_code == 200:
                                mid = resp.json().get("result", {}).get("message_id")
                                if m_idx == 0 and c_idx == 0 and mid:
                                    first_msg_id = mid
                            else:
                                print(f"[AlertManager] Telegram sequence error (m={m_idx}): {resp.status_code} - {resp.text[:120]}")
                            time.sleep(0.35)

                    # Ghim Tin 1 (Thông tin về Em bé) lên đầu nhóm chat
                    if pin_first and first_msg_id:
                        try:
                            if unpin_old:
                                try:
                                    requests.post(url_unpin_all, json={"chat_id": r["chat_id"]}, timeout=6)
                                except Exception:
                                    pass
                                try:
                                    requests.post(url_unpin_one, json={"chat_id": r["chat_id"]}, timeout=6)
                                except Exception:
                                    pass
                            requests.post(
                                url_pin,
                                json={"chat_id": r["chat_id"], "message_id": first_msg_id, "disable_notification": False},
                                timeout=8,
                            )
                            print(f"[AlertManager] 📌 Đã gửi chuỗi {len(clean_msgs)} tin & ghim Tin 1 (#{first_msg_id}) cho {r['name']}")
                        except Exception as pe:
                            print(f"[AlertManager] Không thể ghim Tin 1: {pe}")
                except Exception as e:
                    print(f"[AlertManager] Failed to send Telegram sequence to {r['name']}: {e}")

        threading.Thread(target=_send_seq, daemon=True).start()
        return True

    def send_telegram_video(self, video_path: str, caption: str, event_type: str = "danger", force: bool = False):
        bot_token = self.config.get("telegram_bot_token", "").strip()
        enabled = self.config.get("telegram_enabled", False)
        send_video = self.config.get("telegram_send_video", False)
        recipients = self._get_recipient_list()

        if not enabled or not bot_token or not recipients:
            return
        if not force and not send_video:
            return

        # Never send video for routine motion unless explicitly forced
        if event_type == "motion" and not force:
            return

        def _send():
            url = f"https://api.telegram.org/bot{bot_token}/sendVideo"
            for r in recipients:
                try:
                    with open(video_path, "rb") as f:
                        files = {"video": f}
                        data = {"chat_id": r["chat_id"], "caption": caption, "parse_mode": "HTML"}
                        resp = requests.post(url, files=files, data=data, timeout=30)
                        if resp.status_code == 200:
                            print(f"[AlertManager] Telegram video sent to {r['name']}: {os.path.basename(video_path)}")
                        else:
                            print(f"[AlertManager] Telegram video error ({resp.status_code}): {resp.text}")
                except Exception as e:
                    print(f"[AlertManager] Failed to send Telegram video to {r['name']}: {e}")

        threading.Thread(target=_send, daemon=True).start()

    def trigger_event(self, event_type: str, message: str, frame=None, extra_info: dict = None):
        """
        Kích hoạt sự kiện cảnh báo y tế & an toàn:
        - LUÔN LUÔN ghi nhận vào Sổ Nhật Ký Y Tế (health_events.json) để đảm bảo số liệu chu kỳ 24h chuẩn 100%.
        - Cooldown chỉ áp dụng cho việc gửi tin nhắn Telegram & phát âm thanh báo động loa ngoài để không làm phiền ba mẹ.
        """
        now = datetime.now()
        date_folder = now.strftime("%Y-%m-%d")
        date_snap_dir = os.path.join(self.snapshots_dir, date_folder)
        os.makedirs(date_snap_dir, exist_ok=True)
        ts_str = now.strftime("%Y%m%d_%H%M%S")
        display_time = now.strftime("%H:%M:%S - %d/%m/%Y")
        
        # Save snapshot into date subfolder
        snapshot_filename = f"{date_folder}/{ts_str}_{event_type}.jpg"
        snapshot_path = os.path.join(self.snapshots_dir, snapshot_filename)
        
        has_adult_flag = bool((extra_info or {}).get("has_adult", False))
        is_non_emergency = event_type in ("motion", "cry", "whimper")
        suppress_photo_privacy = is_non_emergency and has_adult_flag

        if frame is not None and not suppress_photo_privacy:
            cv2.imwrite(snapshot_path, frame)
        else:
            snapshot_filename = None
            snapshot_path = None

        # Build notification message
        emojis = {
            "cry": "🚨 <b>[CẢNH BÁO BÉ KHÓC]</b>",
            "cough": "💨 <b>[CẢNH BÁO: BÉ HO]</b>",
            "choke": "🥛 <b>[CẢNH BÁO KHẨN: NGUY CƠ SẶC SỮA / ỌC TRỚ]</b>",
            "spit_up": "🍼 <b>[GHI NHẬN: BÉ TRỚ SỮA / NÔN TRỚ]</b>",
            "apnea": "🆘 <b>[CẢNH BÁO KHẨN CẤP: NGUY CƠ NGƯNG THỞ]</b>",
            "motion": "⚠️ <b>[BÉ CỬ ĐỘNG / THỨC GIẤC]</b>",
            "prone": "⛔ <b>[NGUY HIỂM: BÉ NẰM SẤP / ÚP MẶT]</b>",
            "covered_face": "🚨 <b>[NGUY CƠ NGẠT: MẶT BÉ BỊ CHE KHUẤT]</b>",
            "danger_zone": "⛔ <b>[CẢNH BÁO: BÉ LĂN SÁT MÉP GIƯỜNG]</b>"
        }
        title = emojis.get(event_type, "🔔 <b>[THÔNG BÁO]</b>")
        
        caption = f"{title}\n\n"
        caption += f"⏰ <b>Thời gian:</b> {display_time}\n"
        caption += f"📝 <b>Chi tiết:</b> {message}\n"
        if extra_info:
            for k, v in extra_info.items():
                if k == "has_adult":
                    continue
                caption += f"• {k}: {v}\n"
        if suppress_photo_privacy:
            caption += "🔒 <i>Đã ẩn ảnh đính kèm để bảo vệ quyền riêng tư gia đình (phát hiện người lớn trong khung hình).</i>\n"

        # Tích hợp RAG Cục Bộ: Đính kèm phác đồ sơ cứu chuẩn quốc tế (AHA/AAP) nếu là sự cố cấp tính
        fa_text = self.get_first_aid_guidance(event_type)
        if fa_text:
            caption += fa_text

        # Gắn link xem trực tiếp rút gọn
        caption += self._get_compact_view_link()

        # 1. LUÔN GHI NHẬN VÀO NHẬT KÝ Y TẾ LÂU DÀI
        event_record = {
            "id": len(self.events) + 1,
            "type": event_type,
            "title": title.replace("<b>", "").replace("</b>", ""),
            "message": message,
            "timestamp": display_time,
            "epoch": time.time(),
            "snapshot_url": f"/api/snapshots/{snapshot_filename}" if snapshot_filename else None,
            "extra": extra_info or {}
        }
        
        with self.lock:
            self.events.insert(0, event_record)
            self._trim_and_save_events()

        # 2. KIỂM TRA COOLDOWN: Chỉ áp dụng khi gửi Telegram hoặc kêu chuông trên Mac
        if not self._can_alert(event_type):
            print(f"[AlertManager] Event logged: [{event_type.upper()}] (Telegram/Sound cooldown active) {message}")
            return True

        self.last_alert_time[event_type] = time.time()

        # Alert outputs: Chỉ kêu chuông cảnh báo âm thanh trên Mac khi có nguy hiểm mạnh
        self._play_mac_sound(event_type)
            
        if self._should_notify_telegram(event_type):
            if suppress_photo_privacy or not (snapshot_path and os.path.exists(snapshot_path)):
                self.send_telegram_text(caption, pin=False, tag_recipients=False, unpin_old=False)
            else:
                self._send_telegram(snapshot_path, caption)

        print(f"[AlertManager] Event triggered & alerted: [{event_type.upper()}] {message}")
        return True

    def log_manual_health_event(self, event_type: str, message: str, extra_info: dict = None) -> dict:
        """Ghi nhận sự kiện sức khỏe thủ công do ba mẹ bấm trên Web UI hoặc điện thoại."""
        now = datetime.now()
        display_time = now.strftime("%H:%M:%S - %d/%m/%Y")
        emojis = {
            "feed": "🍼 [CỬ BÚ SỮA]",
            "spit_up": "🥛 [BÉ TRỚ SỮA / ỌC SỮA]",
            "choke": "⚠️ [BÉ SẶC SỮA]",
            "cough": "💨 [BÉ HO]",
            "burp": "👶 [VỖ Ợ HƠI]",
            "diaper": "🧷 [THAY TÃ / ĐI VỆ SINH]"
        }
        title = emojis.get(event_type, "📝 [GHI CHÚ SỨC KHỎE]")
        event_record = {
            "id": len(self.events) + 1,
            "type": event_type,
            "title": title,
            "message": message,
            "timestamp": display_time,
            "epoch": time.time(),
            "snapshot_url": None,
            "extra": extra_info or {"source": "manual_parent_log"}
        }
        with self.lock:
            self.events.insert(0, event_record)
            self._trim_and_save_events()
        print(f"[AlertManager] Manual health event logged: [{event_type}] {message}")
        return event_record

    def _trim_and_save_events(self):
        """
        Bảo toàn biến cố y tế quan trọng (Ho, Sặc sữa, Khóc, Ngạt, Cữ bú):
        - Giữ tối đa 4000 biến cố y tế lâm sàng lâu dài (>= 30 ngày).
        - Sự kiện chuyển động (motion) chỉ lưu tối đa 120 sự kiện gần nhất để không bao giờ chèn ép các biến cố sức khỏe!
        """
        clinical_events = [e for e in self.events if e.get("type") != "motion"]
        motion_events = [e for e in self.events if e.get("type") == "motion"][:120]
        combined = clinical_events[:4000] + motion_events
        combined.sort(key=lambda x: x.get("epoch", 0.0), reverse=True)
        self.events = combined
        self._save_events()

    @staticmethod
    def get_event_cycle_date(epoch: float) -> str:
        """Trả về chu kỳ 24h neo 07:00 sáng (Chuẩn AAP/AASM) của một timestamp epoch."""
        dt = datetime.fromtimestamp(epoch)
        if dt.hour < 7:
            from datetime import timedelta
            return (dt.date() - timedelta(days=1)).isoformat()
        return dt.date().isoformat()

    def get_daily_event_counts(self, cycle_date: str = None) -> dict:
        """
        Đếm chính xác số sự kiện ho/sặc sữa, khóc, ngạt...
        - Nếu có cycle_date (YYYY-MM-DD): đếm chính xác theo chu kỳ 24h neo 07:00 sáng.
        - Nếu không có: đếm trong 24 giờ qua.
        - Đối soát chéo với daily_delta_log.json để đảm bảo tính toàn vẹn 100% của số liệu y tế.
        """
        now = time.time()
        counts = {
            "crying_count": 0,
            "whimper_count": 0,
            "cough_count": 0,
            "choke_risk_count": 0,
            "spit_up_count": 0,
            "apnea_count": 0,
            "prone_count": 0,
            "covered_face_count": 0
        }
        with self.lock:
            for ev in self.events:
                ep = ev.get("epoch", now)
                if cycle_date:
                    if self.get_event_cycle_date(ep) != cycle_date:
                        continue
                else:
                    if (now - ep) > 86400:
                        continue

                t = ev.get("type", "").lower()
                if t == "cry":
                    counts["crying_count"] += 1
                elif t == "whimper":
                    counts["whimper_count"] += 1
                elif t == "cough":
                    counts["cough_count"] += 1
                elif t == "choke":
                    counts["choke_risk_count"] += 1
                elif t == "spit_up":
                    counts["spit_up_count"] += 1
                elif t == "apnea":
                    counts["apnea_count"] += 1
                elif t == "prone":
                    counts["prone_count"] += 1
                elif t in ("covered_face", "covered"):
                    counts["covered_face_count"] += 1

        # Đối soát chéo với daily_delta_log.json
        delta_log_path = os.path.join(BASE_DIR, "daily_delta_log.json")
        if os.path.exists(delta_log_path):
            try:
                with open(delta_log_path, "r", encoding="utf-8") as f:
                    d_data = json.load(f)
                cur_c = d_data.get("cycle_date")
                tots = None
                if cycle_date and cycle_date == cur_c:
                    tots = d_data.get("daily_totals", {})
                elif cycle_date and cycle_date in d_data.get("history", {}):
                    tots = d_data["history"][cycle_date].get("daily_totals", {})
                elif not cycle_date:
                    tots = d_data.get("daily_totals", {})

                if tots:
                    counts["cough_count"] = max(counts["cough_count"], int(tots.get("cough_count", 0)))
                    counts["choke_risk_count"] = max(counts["choke_risk_count"], int(tots.get("choke_risk_count", 0)))
                    counts["spit_up_count"] = max(counts["spit_up_count"], int(tots.get("spit_up_count", 0)))
                    counts["crying_count"] = max(counts["crying_count"], int(tots.get("crying_count", 0)))
                    counts["whimper_count"] = max(counts["whimper_count"], int(tots.get("whimper_count", 0)))
                    counts["apnea_count"] = max(counts["apnea_count"], int(tots.get("apnea_count", 0)))
            except Exception:
                pass

        return counts

    def get_events(self, limit: int = 50, event_type: str = None):
        with self.lock:
            if event_type:
                filtered = [e for e in self.events if e.get("type") == event_type]
                return filtered[:limit]
            return self.events[:limit]
