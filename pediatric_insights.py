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

    rows_html = ""
    for d in (daily_history or [])[:10]:
        ho = d.get("head_orientation") or {}
        ho_txt = f"{ho.get('left_pct', '-')}%T / {ho.get('right_pct', '-')}%P" if ho.get("has_data") else "—"
        rows_html += (
            f"<tr>"
            f"<td>{d.get('date', '')}</td>"
            f"<td>{d.get('total_sleep_hours', 0)}h</td>"
            f"<td>{d.get('cough_count', 0)}</td>"
            f"<td>{d.get('choke_risk_count', 0)} / {d.get('spit_up_count', 0)}</td>"
            f"<td>{d.get('avg_bpm', 0) or '—'}</td>"
            f"<td>{ho_txt}</td>"
            f"<td>{d.get('tummy_time_minutes', 0)}p</td>"
            f"</tr>"
        )
    if not rows_html:
        rows_html = "<tr><td colspan='7' style='text-align:center;color:#64748b'>Chưa có dữ liệu lịch sử nhiều ngày</td></tr>"

    due_vacs = (vaccine_sched or {}).get("due_or_overdue_vaccines") or []
    vac_txt = ", ".join([v.get("name", "") for v in due_vacs[:4]]) if due_vacs else "Đã hoàn thành các mũi đến hạn"
    temp_txt = f"{care_log.get('latest_temp_c')}°C (Cao nhất: {care_log.get('max_temp_c')}°C)" if care_log.get("latest_temp_c") else "Chưa ghi nhận sốt"

    return f"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="UTF-8">
<title>Hồ sơ Sức khỏe — {baby_name}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; color: #0f172a; margin: 24px auto; max-width: 820px; line-height: 1.5; }}
  .header {{ display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 2px solid #0f172a; padding-bottom: 12px; margin-bottom: 18px; }}
  .title {{ font-size: 20px; font-weight: 800; margin: 0; }}
  .sub {{ font-size: 12px; color: #475569; margin-top: 4px; }}
  .btn-print {{ background: #0f172a; color: #fff; border: none; padding: 8px 16px; border-radius: 8px; cursor: pointer; font-weight: 600; font-size: 13px; }}
  .grid {{ display: grid; grid-template-columns: repeat(2, 1fr); gap: 12px; margin-bottom: 18px; }}
  .card {{ border: 1px solid #cbd5e1; border-radius: 10px; padding: 12px 14px; background: #f8fafc; }}
  .card h3 {{ font-size: 12px; text-transform: uppercase; letter-spacing: 0.05em; color: #475569; margin: 0 0 6px 0; }}
  .card p {{ margin: 3px 0; font-size: 13px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; margin-top: 8px; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 7px 8px; text-align: center; }}
  th {{ background: #f1f5f9; font-weight: 700; }}
  .footer {{ margin-top: 20px; font-size: 11px; color: #64748b; border-top: 1px solid #e2e8f0; padding-top: 10px; }}
  @media print {{ .btn-print {{ display: none; }} body {{ margin: 0; }} }}
</style>
</head>
<body>
  <div class="header">
    <div>
      <h1 class="title">HỒ SƠ THEO DÕI SỨC KHỎE &amp; GIẤC NGỦ — {baby_name.upper()}</h1>
      <div class="sub">Độ tuổi: <b>{age_profile.get('age_display', '')}</b> • Ngày sinh: {age_profile.get('birth_date', '')} • Xuất lúc: {now_str}</div>
    </div>
    <button class="btn-print" onclick="window.print()">🖨️ In / Lưu PDF</button>
  </div>

  <div class="grid">
    <div class="card">
      <h3>📈 Tăng trưởng (Chuẩn WHO)</h3>
      <p>Cân nặng: <b>{w_kg} kg</b> • Chiều cao: <b>{h_cm} cm</b></p>
      <p>Đánh giá: {w_st}</p>
    </div>
    <div class="card">
      <h3>🍼 Nhật ký 24h gần nhất (/bu, /ta, /sot)</h3>
      <p>Cữ bú: <b>{care_log.get('feed_count', 0)} cữ</b> ({care_log.get('total_ml', 0)} ml) • Tã: <b>{care_log.get('wet_count', 0)} tè / {care_log.get('dirty_count', 0)} ị</b></p>
      <p>Thân nhiệt: <b>{temp_txt}</b></p>
    </div>
    <div class="card">
      <h3>💉 Lịch Tiêm Chủng</h3>
      <p>Hoàn thành: <b>{(vaccine_sched or {}).get('completion_pct', 0)}%</b></p>
      <p>Cần lưu ý: <b>{vac_txt}</b></p>
    </div>
    <div class="card">
      <h3>🌊 Xu hướng 7 ngày &amp; Wonder Weeks</h3>
      <p>{trend_7d.get('summary_vi', '')}</p>
      <p>{wonder_week.get('badge', '')} <b>{wonder_week.get('title_vi', '')}</b></p>
    </div>
  </div>

  <h3 style="font-size:13px; text-transform:uppercase; color:#334155; margin-bottom:6px;">📊 Lịch sử theo dõi 10 ngày gần nhất (Chu kỳ 24h neo 07:00 sáng)</h3>
  <table>
    <thead>
      <tr>
        <th>Ngày</th>
        <th>Giấc ngủ</th>
        <th>Số lần ho</th>
        <th>Sặc / Trớ</th>
        <th>Nhịp thở (BPM)</th>
        <th>Nghiêng đầu</th>
        <th>Tummy Time</th>
      </tr>
    </thead>
    <tbody>
      {rows_html}
    </tbody>
  </table>

  <div class="footer">
    <b>Lưu ý tham khảo:</b> Hồ sơ này được hệ thống BabyGuard AI tổng hợp tự động từ dữ liệu camera, âm thanh và nhật ký của gia đình để hỗ trợ Bác sĩ chuyên khoa Nhi nắm nhanh lịch sử theo dõi tại nhà. BabyGuard AI không phải là thiết bị y tế chẩn đoán.
  </div>
</body>
</html>"""
