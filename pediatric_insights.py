"""
BabyGuard AI v3.0 - Pediatric Longitudinal Insights Engine
Gồm 3 tính năng giá trị cao cho gia đình & thương mại:
  1. Dự báo Tuần Khủng Hoảng (Wonder Weeks — 10 bước nhảy vọt phát triển não bộ).
  2. Phân tích Xu hướng Bất thường 7 ngày (Anomaly Trend Engine — phát hiện sớm dấu hiệu sắp ốm).
  3. Xuất Hồ sơ Sức khỏe 1-Click (Print-to-PDF) chuyên nghiệp khi đưa bé đi khám Bác sĩ Nhi khoa.
"""

from datetime import datetime


# 10 Tuần Khủng Hoảng / Bước nhảy vọt phát triển (The Wonder Weeks — Van de Rijt & Plooij)
WONDER_WEEKS = [
    (1, 5, "Cảm nhận thế giới giác quan", "Bé bắt đầu nhìn rõ hơn, nhạy cảm hơn với ánh sáng/âm thanh và có thể mỉm cười xã hội đầu tiên."),
    (2, 8, "Thế giới của các quy luật", "Bé nhận ra các hình khối, âm thanh lặp lại, biết phát hiện bàn tay/bàn chân mình và bắt đầu gù 'a-gu'."),
    (3, 12, "Sự chuyển tiếp mượt mà", "Bé bắt đầu dõi theo vật chuyển động trơn tru, thay đổi cao độ giọng nói và thử kiểm soát cơ cổ tốt hơn."),
    (4, 19, "Chuỗi sự kiện liên kết", "Bé hiểu hành động nối tiếp (với tay -> chạm -> đồ chơi phát tiếng kêu), tập lật mạnh mẽ hơn."),
    (5, 26, "Thế giới của các mối quan hệ", "Bé nhận ra khoảng cách không gian và bắt đầu xuất hiện lo âu xa cách khi ba mẹ rời tầm mắt."),
    (6, 37, "Phân loại thế giới", "Bé phân biệt được nhóm sự vật (đồ ăn, thú cưng, người quen/người lạ), biết chỉ trỏ và tò mò mạnh."),
    (7, 46, "Trình tự các bước", "Bé hiểu làm việc theo thứ tự (xếp khối, đút thìa), bắt đầu bắt chước cử chỉ người lớn rõ rệt."),
    (8, 55, "Các chương trình hành động", "Bé hiểu mục tiêu linh hoạt (muốn lấy đồ chơi có nhiều cách tiếp cận), tập đi chập chững."),
    (9, 64, "Thế giới của các nguyên tắc", "Bé bắt đầu thử nghiệm giới hạn, hình thành cái tôi độc lập và bùng nổ cảm xúc."),
    (10, 75, "Hệ thống giá trị & bản sắc", "Bé phát triển trí tưởng tượng, biết nói nhiều cụm từ, hiểu cảm xúc của ba mẹ và bắt đầu biết chia sẻ."),
]


def get_wonder_week_status(total_days: int) -> dict:
    """Tính trạng thái Tuần Khủng Hoảng (Wonder Weeks) hiện tại hoặc sắp tới dựa theo ngày tuổi."""
    cur_week = round(float(total_days) / 7.0, 1)
    for leap_num, peak_week, title, desc in WONDER_WEEKS:
        start_d = (peak_week - 1) * 7
        end_d = (peak_week + 1) * 7
        if start_d <= total_days <= end_d:
            return {
                "status": "IN_LEAP",
                "badge": "🌊",
                "leap_number": leap_num,
                "peak_week": peak_week,
                "current_week": cur_week,
                "title_vi": f"Đang trong Tuần Khủng Hoảng #{leap_num} (Tuần {peak_week}): {title}",
                "detail_vi": f"Bé có thể bám ba mẹ, bú vặt hoặc gắt ngủ hơn bình thường vài ngày. Tin vui: {desc}",
            }
        if (start_d - 5) <= total_days < start_d:
            days_until = start_d - total_days
            return {
                "status": "UPCOMING",
                "badge": "🌤️",
                "leap_number": leap_num,
                "peak_week": peak_week,
                "current_week": cur_week,
                "title_vi": f"Sắp bước vào Tuần Khủng Hoảng #{leap_num} (còn {days_until} ngày): {title}",
                "detail_vi": f"Ba mẹ chuẩn bị tinh thần nếu vài ngày tới bé hơi khó tính/gắt ngủ hơn — đây là dấu hiệu não bộ nhảy vọt: {desc}",
            }

    # Tìm tuần tiếp theo gần nhất
    next_leap = None
    for leap_num, peak_week, title, desc in WONDER_WEEKS:
        if peak_week * 7 > total_days:
            next_leap = (leap_num, peak_week, title)
            break

    return {
        "status": "SUNNY",
        "badge": "☀️",
        "current_week": cur_week,
        "title_vi": f"Tuần nắng đẹp (Tuần thứ {cur_week:.0f}) — Tâm trạng ổn định",
        "detail_vi": (
            f"Bé đang ở giai đoạn êm ả, vui vẻ, dễ hợp tác ăn ngủ. "
            + (f"Bước nhảy vọt kế tiếp là Tuần #{next_leap[0]} (Tuần {next_leap[1]}: {next_leap[2]})." if next_leap else "")
        ),
    }


def analyze_7day_anomaly_trend(current_cough: int, current_sleep_h: float, daily_history: list) -> dict:
    """
    So sánh hôm nay với trung bình 7 ngày gần nhất của chính bé (Personal Baseline Anomaly Detection).
    Giúp phát hiện sớm xu hướng sắp ốm / giảm ngủ đột ngột.
    """
    hist = [d for d in (daily_history or [])[:7] if isinstance(d, dict)]
    if len(hist) < 3:
        return {
            "has_baseline": False,
            "alerts": [],
            "summary_vi": "Đang tích lũy dữ liệu tối thiểu 3–7 ngày để tạo đường chuẩn sinh học riêng của bé.",
        }

    avg_cough = sum(int(d.get("cough_count", 0) or 0) for d in hist) / float(len(hist))
    valid_sleeps = [float(d.get("total_sleep_hours", 0.0) or 0.0) for d in hist if float(d.get("total_sleep_hours", 0.0) or 0.0) >= 3.0]
    avg_sleep = (sum(valid_sleeps) / float(len(valid_sleeps))) if valid_sleeps else 0.0

    alerts = []
    if current_cough >= 12 and current_cough >= max(8.0, avg_cough * 2.2):
        alerts.append({
            "icon": "📈",
            "title": "Ho tăng đột biến so với trung bình 7 ngày",
            "detail": f"Hôm nay {current_cough} lần ho so với trung bình 7 ngày trước ({avg_cough:.1f} lần/ngày). Ba mẹ lưu ý kiểm tra thân nhiệt và đường thở bé.",
        })
    if avg_sleep >= 6.0 and current_sleep_h >= 2.0 and current_sleep_h < (avg_sleep * 0.65):
        alerts.append({
            "icon": "📉",
            "title": "Thời lượng ngủ giảm rõ rệt so với 7 ngày trước",
            "detail": f"Ghi nhận {current_sleep_h:.1f}h ngủ (trung bình 7 ngày qua là {avg_sleep:.1f}h/ngày). Có thể bé đang khó chịu, mọc răng hoặc vào Tuần Khủng Hoảng.",
        })

    return {
        "has_baseline": True,
        "days_count": len(hist),
        "avg_cough_7d": round(avg_cough, 1),
        "avg_sleep_7d": round(avg_sleep, 1),
        "alerts": alerts,
        "summary_vi": (
            f"Đường chuẩn 7 ngày của bé: Trung bình {avg_sleep:.1f}h ngủ/ngày • {avg_cough:.1f} lần ho/ngày."
            + (f" Phát hiện {len(alerts)} biến động đáng chú ý." if alerts else " Nhịp sinh học ổn định.")
        ),
    }


def render_doctor_visit_html_report(
    baby_name: str,
    age_profile: dict,
    growth_eval: dict,
    vaccine_sched: dict,
    daily_history: list,
    care_log: dict,
    trend_7d: dict,
    wonder_week: dict,
) -> str:
    """
    Xuất Hồ sơ Sức khỏe Nhi khoa 1 trang chuẩn in A4 / Lưu PDF (1-Click Doctor Visit Report)
    để Ba Mẹ mang theo khi đưa bé đi khám Bác sĩ Nhi hoặc tiêm chủng.
    """
    now_str = datetime.now().strftime("%H:%M — %d/%m/%Y")
    rec = (growth_eval or {}).get("latest_record") or {}
    w_kg = rec.get("weight_kg", "Chưa nhập")
    h_cm = rec.get("height_cm", "Chưa nhập")
    w_st = (growth_eval or {}).get("weight_status", "Đang cập nhật")
    h_st = (growth_eval or {}).get("height_status", "")

    # WHO IMCI Pediatric Triage Red-Flag Evaluation (Age-specific)
    total_days = int((age_profile or {}).get("total_days", 90) or 90)
    age_months = total_days / 30.4375
    if age_months < 2:
        rr_ref = "30–60 l/p"
        rr_high = 60
    elif age_months < 12:
        rr_ref = "25–50 l/p"
        rr_high = 50
    else:
        rr_ref = "20–40 l/p"
        rr_high = 40

    red_flags = []
    max_temp = care_log.get("max_temp_c")
    if max_temp is not None:
        try:
            if float(max_temp) >= 38.0:
                red_flags.append(f"Sốt ghi nhận: {max_temp}°C (ngưỡng cần đánh giá ≥ 38.0°C)")
        except Exception:
            pass

    latest_hist = (daily_history or [{}])[0] if daily_history else {}
    latest_bpm = latest_hist.get("avg_bpm") or 0
    if latest_bpm and float(latest_bpm) >= rr_high:
        red_flags.append(f"Nhịp thở trung bình cao: {latest_bpm} l/p (ngưỡng thở nhanh WHO IMCI ≥ {rr_high} l/p)")

    if (trend_7d or {}).get("has_alert"):
        red_flags.append(trend_7d.get("summary_vi", "Xu hướng 7 ngày có biến động cần lưu ý"))

    wet_24h = int(care_log.get("wet_count", 0) or 0)
    dirty_24h = int(care_log.get("dirty_count", 0) or 0)
    feed_24h = int(care_log.get("feed_count", 0) or 0)
    ml_24h = int(care_log.get("total_ml", 0) or 0)
    if feed_24h > 0 and wet_24h < 4:
        red_flags.append(f"Lượng tã ướt 24h thấp ({wet_24h} tã) — cần đánh giá tình trạng dịch (AAP ≥ 6 tã/24h)")

    if red_flags:
        triage_class = "triage-alert"
        triage_title = "CẦN BÁC SĨ LƯU Ý (WHO IMCI TRIAGE FLAGS)"
        triage_body = "<ul class='flag-list'>" + "".join(f"<li>{f}</li>" for f in red_flags) + "</ul>"
    else:
        triage_class = "triage-ok"
        triage_title = "SÀNG LỌC CẤP TÍNH (WHO IMCI): KHÔNG GHI NHẬN CỜ ĐỎ TRONG 24H QUA"
        triage_body = f"<p>Nhịp thở trong giới hạn tham chiếu theo tuổi ({rr_ref}), không ghi nhận sốt ≥ 38.0°C hoặc biến động bất thường cấp tính.</p>"

    rows_html = ""
    for d in (daily_history or [])[:10]:
        ho = d.get("head_orientation") or {}
        ho_txt = f"{ho.get('left_pct', '-')}% T / {ho.get('center_pct', '-')}% G / {ho.get('right_pct', '-')}% P" if ho.get("has_data") else "—"
        rows_html += (
            f"<tr>"
            f"<td>{d.get('date', '')}</td>"
            f"<td>{d.get('total_sleep_hours', 0)} h</td>"
            f"<td>{d.get('avg_bpm', 0) or '—'}</td>"
            f"<td>{d.get('cough_count', 0)}</td>"
            f"<td>{d.get('choke_risk_count', 0)} / {d.get('spit_up_count', 0)}</td>"
            f"<td>{ho_txt}</td>"
            f"<td>{d.get('tummy_time_minutes', 0)} phút</td>"
            f"</tr>"
        )
    if not rows_html:
        rows_html = "<tr><td colspan='7' style='text-align:center;color:#64748b'>Chưa có dữ liệu lịch sử nhiều ngày</td></tr>"

    due_vacs = (vaccine_sched or {}).get("due_or_overdue_vaccines") or []
    vac_txt = ", ".join([v.get("name", "") for v in due_vacs[:4]]) if due_vacs else "Đã hoàn thành các mũi đến hạn"
    temp_txt = f"{care_log.get('latest_temp_c')}°C (Cao nhất 24h: {care_log.get('max_temp_c')}°C)" if care_log.get("latest_temp_c") else "Không sốt / Chưa đo"
    aasm_sleep = "14–17h" if age_months < 4 else ("12–16h" if age_months < 12 else "11–14h")

    return f"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="UTF-8">
<title>Pediatric Home Telemetry Summary — {baby_name}</title>
<style>
  @page {{ size: A4; margin: 14mm 14mm 14mm 14mm; }}
  * {{ box-sizing: border-box; }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
    color: #09090b;
    background: #ffffff;
    margin: 20px auto;
    max-width: 820px;
    font-size: 12px;
    line-height: 1.45;
  }}
  .top-bar {{
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    border-bottom: 2px solid #09090b;
    padding-bottom: 10px;
    margin-bottom: 12px;
  }}
  .doc-kicker {{ font-size: 10px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; color: #52525b; }}
  .doc-title {{ font-size: 18px; font-weight: 800; margin: 2px 0 4px 0; letter-spacing: -0.01em; }}
  .meta-row {{ font-size: 11.5px; color: #3f3f46; }}
  .btn-print {{
    background: #09090b; color: #ffffff; border: none; padding: 8px 14px;
    border-radius: 6px; cursor: pointer; font-weight: 600; font-size: 12px;
  }}
  .btn-print:hover {{ background: #27272a; }}
  .triage-ok {{
    border: 1px solid #d4d4d8; border-left: 4px solid #18181b;
    background: #fafafa; padding: 9px 12px; margin-bottom: 12px;
  }}
  .triage-alert {{
    border: 1px solid #fca5a5; border-left: 4px solid #dc2626;
    background: #fef2f2; padding: 9px 12px; margin-bottom: 12px;
  }}
  .triage-title {{ font-size: 11px; font-weight: 800; letter-spacing: 0.04em; text-transform: uppercase; margin: 0 0 4px 0; }}
  .triage-ok p, .triage-alert p {{ margin: 0; font-size: 11.5px; color: #27272a; }}
  .flag-list {{ margin: 4px 0 0 16px; padding: 0; font-size: 11.5px; color: #991b1b; }}
  .section-h {{
    font-size: 11px; font-weight: 800; text-transform: uppercase; letter-spacing: 0.06em;
    color: #18181b; border-bottom: 1px solid #d4d4d8; padding-bottom: 3px; margin: 14px 0 8px 0;
  }}
  .grid-2 {{ display: grid; grid-template-columns: repeat(2, 1fr); gap: 10px; }}
  .box {{ border: 1px solid #d4d4d8; border-radius: 6px; padding: 9px 11px; background: #ffffff; }}
  .box h4 {{ font-size: 10.5px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em; color: #52525b; margin: 0 0 6px 0; }}
  .kv {{ display: flex; justify-content: space-between; gap: 8px; padding: 2px 0; border-bottom: 1px dotted #e4e4e7; font-size: 11.5px; }}
  .kv:last-child {{ border-bottom: none; }}
  .kv span:first-child {{ color: #52525b; }}
  .kv span:last-child {{ font-weight: 600; color: #09090b; text-align: right; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 11.5px; margin-top: 6px; font-variant-numeric: tabular-nums; }}
  th, td {{ border: 1px solid #d4d4d8; padding: 5px 6px; text-align: center; }}
  th {{ background: #f4f4f5; font-weight: 700; font-size: 10.5px; text-transform: uppercase; color: #27272a; }}
  .notes-box {{ border: 1px solid #d4d4d8; border-radius: 6px; padding: 10px 12px; margin-top: 12px; }}
  .notes-line {{ border-bottom: 1px dotted #a1a1aa; height: 20px; }}
  .footer {{
    margin-top: 14px; font-size: 10px; color: #52525b;
    border-top: 1px solid #d4d4d8; padding-top: 8px; line-height: 1.4;
  }}
  @media print {{
    .btn-print {{ display: none !important; }}
    body {{ margin: 0; max-width: 100%; }}
  }}
</style>
</head>
<body>
  <div class="top-bar">
    <div>
      <div class="doc-kicker">Pediatric Home Monitoring Summary • SBAR / WHO IMCI / AAP Standard</div>
      <h1 class="doc-title">HỒ SƠ TÓM TẮT THEO DÕI NHI KHOA TẠI NHÀ</h1>
      <div class="meta-row">
        Bệnh nhi: <b>{baby_name.upper()}</b> &nbsp;|&nbsp;
        Tuổi: <b>{age_profile.get('age_display', '')}</b> &nbsp;|&nbsp;
        Ngày sinh: <b>{age_profile.get('birth_date', '')}</b> &nbsp;|&nbsp;
        Xuất báo cáo: <b>{now_str}</b>
      </div>
    </div>
    <button class="btn-print" onclick="window.print()">In / Lưu PDF (A4)</button>
  </div>

  <!-- SBAR SECTION 1: SITUATION / TRIAGE -->
  <div class="{triage_class}">
    <div class="triage-title">{triage_title}</div>
    {triage_body}
  </div>

  <!-- SBAR SECTION 2: CLINICAL SUMMARY GRID -->
  <div class="section-h">1. Dữ liệu Lâm sàng &amp; Nhân trắc (WHO / AAP / AASM)</div>
  <div class="grid-2">
    <div class="box">
      <h4>Nhân trắc &amp; Tăng trưởng (WHO Child Growth)</h4>
      <div class="kv"><span>Cân nặng hiện tại</span><span>{w_kg} kg</span></div>
      <div class="kv"><span>Chiều dài / Chiều cao</span><span>{h_cm} cm</span></div>
      <div class="kv"><span>Đánh giá chuẩn WHO</span><span>{w_st}{(' • ' + h_st) if h_st else ''}</span></div>
      <div class="kv"><span>Giai đoạn phát triển</span><span>{wonder_week.get('title_vi', 'Bình thường')}</span></div>
    </div>

    <div class="box">
      <h4>Hô hấp &amp; Thân nhiệt (WHO IMCI)</h4>
      <div class="kv"><span>Ngưỡng nhịp thở tham chiếu</span><span>{rr_ref}</span></div>
      <div class="kv"><span>Nhịp thở TB gần nhất</span><span>{latest_bpm if latest_bpm else '—'} lần/phút</span></div>
      <div class="kv"><span>Thân nhiệt 24h</span><span>{temp_txt}</span></div>
      <div class="kv"><span>Xu hướng 7 ngày</span><span>{trend_7d.get('summary_vi', 'Ổn định')}</span></div>
    </div>

    <div class="box">
      <h4>Dinh dưỡng &amp; Bài tiết 24h (Intake / Output)</h4>
      <div class="kv"><span>Số cữ bú / Tổng lượng sữa</span><span>{feed_24h} cữ ({ml_24h} ml)</span></div>
      <div class="kv"><span>Tã ướt (Nước tiểu)</span><span>{wet_24h} tã / 24h</span></div>
      <div class="kv"><span>Tã bẩn (Phân)</span><span>{dirty_24h} lần / 24h</span></div>
      <div class="kv"><span>Khuyến nghị giấc ngủ (AASM)</span><span>{aasm_sleep} / 24h</span></div>
    </div>

    <div class="box">
      <h4>Tiêm chủng (EPI / VNVC)</h4>
      <div class="kv"><span>Tỷ lệ hoàn thành theo tuổi</span><span>{(vaccine_sched or {}).get('completion_pct', 0)}%</span></div>
      <div class="kv"><span>Mũi đến hạn / Cần lưu ý</span><span>{vac_txt}</span></div>
      <div class="kv"><span>Nguồn dữ liệu theo dõi</span><span>Camera quang học AI + Nhật ký phụ huynh</span></div>
    </div>
  </div>

  <!-- SBAR SECTION 3: LONGITUDINAL TELEMETRY -->
  <div class="section-h">2. Diễn biến Dọc 10 Ngày Gần Nhất (Chu kỳ 24h neo 07:00 sáng)</div>
  <table>
    <thead>
      <tr>
        <th>Ngày</th>
        <th>Tổng giấc ngủ</th>
        <th>Nhịp thở TB (BPM)</th>
        <th>Số lần ho</th>
        <th>Sặc / Trớ</th>
        <th>Nghiêng đầu 3D (AAP)</th>
        <th>Tummy Time</th>
      </tr>
    </thead>
    <tbody>
      {rows_html}
    </tbody>
  </table>

  <!-- SECTION 4: PHYSICIAN NOTES -->
  <div class="notes-box">
    <div style="font-size:10.5px; font-weight:700; text-transform:uppercase; color:#52525b; margin-bottom:4px;">
      3. Ghi chú đánh giá &amp; Chỉ định của Bác sĩ Nhi khoa (Physician Assessment &amp; Plan)
    </div>
    <div class="notes-line"></div>
    <div class="notes-line"></div>
    <div class="notes-line"></div>
  </div>

  <div class="footer">
    <b>Tuyên bố giới hạn y tế (Clinical Disclaimer):</b> Bản tóm tắt này được tổng hợp tự động từ hệ thống giám sát tại nhà BabyGuard AI (quang học không tiếp xúc, phân tích âm thanh và nhật ký phụ huynh) nhằm cung cấp dữ liệu tham chiếu hỗ trợ Bác sĩ chuyên khoa Nhi trong quá trình thăm khám. Hệ thống không phải là thiết bị y tế chẩn đoán và không thay thế khám lâm sàng trực tiếp.
  </div>
</body>
</html>"""
