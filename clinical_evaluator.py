import sys
"""
BabyGuard AI - Unified Clinical Benchmark Evaluator & Cross-Module Care Synthesizer
Đối chiếu TOÀN DIỆN các thông số sinh học của bé (Hô hấp, Ho, Sặc/Trớ, Ọ ẹ,
Nằm nghiêng đầu chống bẹp đầu, Tư thế ngủ an toàn SIDS, Giấc ngủ & Tummy Time,
Tăng trưởng WHO & Lịch Tiêm chủng) theo chuẩn quốc tế:
  - WHO IMCI & WHO Child Growth Standards (2006)
  - AAP 2022 Safe Sleep & Plagiocephaly Guidelines
  - AASM Pediatric Sleep Architecture
  - BTS (Anh) & CHEST (Hoa Kỳ) Pediatric Cough Guidelines
  - AHA PALS Emergency Choking Protocol
  - Nelson Textbook of Pediatrics
"""

import os
import json
from datetime import datetime, date
import baby_profile

if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
    RESOURCE_DIR = getattr(sys, '_MEIPASS', BASE_DIR)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    RESOURCE_DIR = BASE_DIR

BENCHMARK_FILE = os.path.join(RESOURCE_DIR, "clinical_guidelines.json")
if not os.path.exists(BENCHMARK_FILE):
    BENCHMARK_FILE = os.path.join(BASE_DIR, "clinical_guidelines.json")

_CACHED_BENCHMARKS = None


def _load_benchmarks() -> dict:
    global _CACHED_BENCHMARKS
    if _CACHED_BENCHMARKS is not None:
        return _CACHED_BENCHMARKS
    if os.path.exists(BENCHMARK_FILE):
        try:
            with open(BENCHMARK_FILE, "r", encoding="utf-8") as f:
                _CACHED_BENCHMARKS = json.load(f)
                return _CACHED_BENCHMARKS
        except Exception as e:
            print(f"[ClinicalEvaluator] Lỗi đọc clinical_guidelines.json: {e}")
    return {}


def evaluate_whimper_count(count: int, age_days: int = 60) -> dict:
    """
    Đối chiếu số lần ọ ẹ / trở mình / giật mình sinh lý Moro trong 24h.
    Chuẩn AAP (American Academy of Pediatrics) & Nelson Textbook of Pediatrics.
    """
    count = max(0, int(count))
    if count <= 35:
        status = "NORMAL"
        status_vi = "Bình thường (Sinh lý REM lành tính)"
        badge_color = "success"
        badge_symbol = "🟢"
        if count == 0:
            clinical_meaning = "Bé có chu kỳ ngủ rất êm ái hoặc cữ theo dõi ngắn. Các tiếng ọ ẹ chuyển giấc ngắn là hoàn toàn bình thường."
        elif count < 15:
            clinical_meaning = f"Ghi nhận {count} lần ọ ẹ ngắn (< 4s). Bé tự trấn an (self-soothing) rất tốt, giấc ngủ ổn định."
        else:
            clinical_meaning = f"Ghi nhận {count} lần ọ ẹ ngắn (< 4s), nằm trong ngưỡng sinh lý 15 - 35 lần/ngày (pha ngủ động REM). Não bộ bé đang phát triển tích cực và tự nối giấc."
    elif 36 <= count <= 50:
        status = "BORDERLINE"
        status_vi = "Tăng nhẹ / Cần kiểm tra sự thoải mái & môi trường"
        badge_color = "warning"
        badge_symbol = "🟡"
        clinical_meaning = (
            f"Ghi nhận {count} lần ọ ẹ (vượt nhẹ ngưỡng trung bình 15 - 35 lần/24h). "
            f"Bé cựa mình nhiều hơn bình thường — ba mẹ nên kiểm tra: đầy hơi chướng bụng sau bú, tã ướt, "
            f"nhiệt độ phòng (chuẩn 24-26°C, độ ẩm 50-60%) hoặc quần áo/túi ngủ quá nóng."
        )
    else:
        status = "ELEVATED"
        status_vi = "Tăng cao / Cần phân biệt thở rên & theo dõi kỹ"
        badge_color = "danger"
        badge_symbol = "🔴"
        clinical_meaning = (
            f"Ghi nhận {count} lần ọ ẹ/rên rỉ (vượt ngưỡng > 50 lần/24h). Ba mẹ cần quan sát trực tiếp: "
            f"nếu bé thở rên liên tục theo từng nhịp thở ra (expiratory grunting), phập phồng cánh mũi, rút lõm lồng ngực hoặc sốt, hãy đưa bé đi khám Nhi ngay."
        )

    return {
        "count": count,
        "status": status,
        "status_vi": status_vi,
        "badge_color": badge_color,
        "badge_symbol": badge_symbol,
        "benchmark_range": "15 - 35 lần / 24h",
        "citation": "Chuẩn AAP & Nelson Pediatrics (Ngủ động REM)",
        "clinical_meaning_vi": clinical_meaning,
    }


def evaluate_cough_count(count: int, age_days: int = 60) -> dict:
    """
    Đối chiếu số lần ho trong 24h.
    Chuẩn BTS (British Thoracic Society) & CHEST Pediatric Cough Consensus.
    """
    count = max(0, int(count))
    if count <= 10:
        status = "NORMAL"
        status_vi = "Bình thường (Phản xạ sinh lý sạch đường thở)"
        badge_color = "success"
        badge_symbol = "🟢"
        if count == 0:
            clinical_meaning = "Hệ thống không ghi nhận cơn ho nào trong chu kỳ 24h. Đường thở của bé thông thoáng, khỏe mạnh."
        else:
            clinical_meaning = (
                f"Ghi nhận {count} lần ho rải rác. Theo chuẩn Hội Lồng ngực Anh (BTS) & CHEST, "
                f"trẻ nhỏ ho ≤ 10 lần/ngày là phản xạ sinh lý tự nhiên để làm sạch bụi và dịch hầu họng."
            )
    elif 11 <= count <= 20:
        status = "BORDERLINE"
        status_vi = "Lưu tâm / Theo dõi trào ngược & vệ sinh mũi họng"
        badge_color = "warning"
        badge_symbol = "🟡"
        clinical_meaning = (
            f"Ghi nhận {count} cơn ho (vượt nhẹ ngưỡng sinh lý ≤ 10 lần/24h). Thường liên quan đến dịch mũi chảy xuống họng, "
            f"không khí khô/lạnh hoặc trào ngược dạ dày thực quản sinh lý (GER). Ba mẹ nên vệ sinh mũi bằng nước muối sinh lý 0.9%, "
            f"giữ độ ẩm phòng 50-60%, bế vác vỗ ợ hơi kỹ 15-20 phút SAU KHI BÚ (lúc thức) và đặt ngủ ngửa trên đệm phẳng 0 độ."
        )
    else:
        status = "ABNORMAL"
        status_vi = "Bất thường (> 20 lần/24h) / Cần khám Bác sĩ Nhi khoa"
        badge_color = "danger"
        badge_symbol = "🔴"
        clinical_meaning = (
            f"Ghi nhận {count} cơn ho (vượt ngưỡng an toàn > 20 lần/24h theo chuẩn BTS/CHEST). "
            f"Cần theo dõi sát nguy cơ viêm đường hô hấp trên, viêm tiểu phế quản hoặc trào ngược gây kích ứng họng. "
            f"Ba mẹ nên đo nhiệt độ, nghe xem bé có khò khè/rút lõm ngực hay bú kém không và cho bé đi khám Bác sĩ Nhi sớm."
        )

    return {
        "count": count,
        "status": status,
        "status_vi": status_vi,
        "badge_color": badge_color,
        "badge_symbol": badge_symbol,
        "benchmark_range": "≤ 10 lần / 24h (Rải rác)",
        "citation": "Chuẩn BTS (Anh) & CHEST (Hoa Kỳ)",
        "clinical_meaning_vi": clinical_meaning,
    }


def evaluate_choke_count(count: int, spit_up_count: int = 0) -> dict:
    """
    Đối chiếu cảnh báo sặc sữa cấp cứu (Choking) và phân biệt với Trớ sữa sinh lý (Happy Spitter / Regurgitation).
    Chuẩn AHA PALS & AAP 2022.
    """
    count = max(0, int(count))
    spit_up_count = max(0, int(spit_up_count))
    if count == 0:
        if spit_up_count == 0:
            status = "SAFE"
            status_vi = "0 sặc (âm thanh) • 0 trớ ghi nhận"
            badge_color = "success"
            badge_symbol = "🟢"
            clinical_meaning = "Không ghi nhận âm thanh sặc nghẹn cấp cứu (Choking). Lưu ý: trớ sữa nhẹ thường im lặng nên ba mẹ gõ /ghitro trên Telegram nếu thấy bé trớ để hệ thống theo dõi sát."
        elif spit_up_count <= 3:
            status = "SAFE"
            status_vi = f"An toàn (0 sặc • {spit_up_count} lần trớ sinh lý nhẹ)"
            badge_color = "success"
            badge_symbol = "🟢"
            clinical_meaning = (
                f"0 lần sặc cấp cứu; có {spit_up_count} lần trớ sữa sinh lý nhẹ (Happy Spitter). "
                f"Ba mẹ tiếp tục chia nhỏ cữ bú nếu cần, bế vác vỗ ợ hơi 15-20 phút sau bú và đặt ngủ ngửa trên đệm phẳng 0 độ."
            )
        else:
            status = "BORDERLINE"
            status_vi = f"Trớ sữa nhiều ({spit_up_count} lần) / Cần lưu ý trào ngược"
            badge_color = "warning"
            badge_symbol = "🟡"
            clinical_meaning = (
                f"0 lần sặc cấp cứu nhưng ghi nhận {spit_up_count} lần trớ sữa trong 24h. "
                f"Ba mẹ nên giảm tốc độ dòng sữa/đổi núm ti chảy chậm, vỗ ợ hơi giữa và sau cữ bú (15-20 phút), "
                f"theo dõi thêm nếu bé trớ vòi rồng hoặc chậm tăng cân."
            )
    else:
        status = "EMERGENCY"
        status_vi = f"Báo động khẩn cấp ({count} lần nguy cơ sặc sữa / Choking)"
        badge_color = "danger"
        badge_symbol = "🔴"
        clinical_meaning = (
            f"Hệ thống ghi nhận {count} dấu hiệu nghi Sặc sữa / tắc nghẽn đường thở (Choking). "
            f"Ba mẹ cần kiểm tra lại tư thế cho bú (đầu cao hơn thân), không cho bé bú nằm hoặc bú khi đang khóc quá mạnh, "
            f"luôn nghiêng đầu bé sang một bên nếu có sữa trào và nắm vững phác đồ sơ cứu 5 vỗ lưng : 5 ấn ngực của AHA."
        )

    return {
        "count": count,
        "spit_up_count": spit_up_count,
        "status": status,
        "status_vi": status_vi,
        "badge_color": badge_color,
        "badge_symbol": badge_symbol,
        "benchmark_range": "0 lần sặc cấp cứu (Choking)",
        "citation": "Chuẩn cấp cứu AHA PALS & AAP 2022",
        "clinical_meaning_vi": clinical_meaning,
    }


def evaluate_respiration(bpm: float, age_months: int = 2, age_days: int = None, max_bpm: float = 0.0) -> dict:
    """
    Đối chiếu nhịp thở khi ngủ yên CHÍNH XÁC THEO ĐỘ TUỔI (Chuẩn WHO IMCI & AAP):
      - < 2 tháng (< 60 ngày): Bình thường 30 - 60 BPM | Thở nhanh > 60 BPM
      - 2 - 12 tháng:          Bình thường 25 - 50 BPM | Thở nhanh > 50 BPM
      - > 12 tháng:            Bình thường 20 - 40 BPM | Thở nhanh > 40 BPM
    """
    if age_days is None:
        age_days = max(0, int(age_months) * 30)
    std = baby_profile.get_age_clinical_standards(age_days, age_months)
    r_min = std["resp_min_bpm"]
    r_max = std["resp_max_bpm"]
    r_crit_low = std["resp_crit_low"]
    r_label = std["resp_label_vi"]

    bpm = round(float(bpm), 1)
    max_bpm = round(float(max_bpm or 0.0), 1)

    if bpm <= 0.0 or bpm < 15.0:
        status = "UNMEASURED"
        status_vi = "Chưa đủ mẫu đo quang học khi ngủ yên"
        badge_color = "secondary"
        badge_symbol = "⚪"
        clinical_meaning = f"Chưa đủ khung hình bé ngủ yên ổn định để đo quang học lồng ngực (Chuẩn tham chiếu: {r_label})."
    elif r_min <= bpm <= r_max:
        status = "NORMAL"
        status_vi = f"Nhịp thở chuẩn độ tuổi ({r_min:.0f} - {r_max:.0f} BPM)"
        badge_color = "success"
        badge_symbol = "🟢"
        clinical_meaning = f"Nhịp thở trung bình khi ngủ đạt {bpm} BPM, nằm hoàn hảo trong ngưỡng sinh lý {r_label}."
        if max_bpm > r_max + 8:
            clinical_meaning += f" (Có thời điểm dao động lên {max_bpm} BPM trong pha ngủ động REM hoặc lúc trở mình — cần đối chiếu thêm nếu kèm ho/sốt)."
    elif bpm > r_max:
        status = "TACHYPNEA"
        status_vi = f"Thở nhanh theo chuẩn WHO (> {r_max:.0f} BPM)"
        badge_color = "danger"
        badge_symbol = "🔴"
        clinical_meaning = (
            f"Nhịp thở trung bình đo được {bpm} BPM, vượt ngưỡng thở nhanh ({r_max:.0f} BPM) theo tiêu chuẩn WHO IMCI cho độ tuổi này. "
            f"Ba mẹ cần đếm thủ công nhịp thở trong 60 giây khi bé ngủ yên, kiểm tra nhiệt độ cơ thể và dấu hiệu rút lõm lồng ngực."
        )
    elif bpm >= r_crit_low:
        status = "BRADYPNEA"
        status_vi = f"Nhịp thở hơi chậm ({bpm} BPM < {r_min:.0f} BPM)"
        badge_color = "warning"
        badge_symbol = "🟡"
        clinical_meaning = f"Nhịp thở {bpm} BPM hơi thấp hơn ngưỡng trung bình {r_min:.0f} BPM khi ngủ sâu; ba mẹ quan sát trực tiếp cử động phập phồng lồng ngực của bé."
    else:
        status = "BRADYPNEA"
        status_vi = f"Nhịp thở thấp ({bpm} BPM) / Cần kiểm tra"
        badge_color = "warning"
        badge_symbol = "🟡"
        clinical_meaning = f"Chỉ số quang học {bpm} BPM thấp bất thường, có thể do chăn che ngực hoặc bé thở chậm — cần kiểm tra trực tiếp."

    return {
        "bpm": bpm,
        "min_normal": r_min,
        "max_normal": r_max,
        "status": status,
        "status_vi": status_vi,
        "badge_color": badge_color,
        "badge_symbol": badge_symbol,
        "benchmark_range": r_label,
        "citation": "Tổ chức Y tế Thế giới (WHO IMCI) & AAP",
        "clinical_meaning_vi": clinical_meaning,
    }


def evaluate_head_orientation(left_pct: int, center_pct: int, right_pct: int, total_seconds: float = 0.0) -> dict:
    """
    Đối chiếu tỷ lệ nằm nghiêng đầu (Plagiocephaly / Hội chứng bẹp đầu tư thế).
    Chuẩn Viện Hàn lâm Nhi khoa Hoa Kỳ (AAP): Nếu bé nghiêng 1 bên > 70% thời gian -> có nguy cơ bẹp đầu lệch.
    """
    total_seconds = float(total_seconds or 0.0)
    if total_seconds < 60.0:
        return {
            "left_pct": int(left_pct),
            "center_pct": int(center_pct),
            "right_pct": int(right_pct),
            "total_minutes": round(total_seconds / 60.0, 1),
            "status": "UNMEASURED",
            "status_vi": "Chưa đủ dữ liệu góc quay khuôn mặt (dưới 1 phút)",
            "badge_color": "secondary",
            "badge_symbol": "⚪",
            "dominant_side": None,
            "benchmark_range": "≤ 70% mỗi bên (Chuẩn AAP Plagiocephaly)",
            "citation": "Viện Hàn lâm Nhi khoa Hoa Kỳ (AAP) - Phòng ngừa Bẹp đầu Tư thế",
            "clinical_meaning_vi": "Camera chưa tích lũy đủ thời gian nhận diện hướng mặt rõ ràng trong chu kỳ qua. Ba mẹ vẫn nên chủ động xoay đổi hướng đầu bé đều hai bên giữa các cữ ngủ.",
        }

    dominant_side = None
    dominant_pct = 0
    if left_pct > 70 and left_pct >= right_pct:
        dominant_side = "Trái"
        opposite_side = "Phải"
        dominant_pct = left_pct
    elif right_pct > 70 and right_pct > left_pct:
        dominant_side = "Phải"
        opposite_side = "Trái"
        dominant_pct = right_pct
    else:
        opposite_side = ""

    if dominant_side is None:
        status = "NORMAL"
        status_vi = "Cân bằng tốt (Nguy cơ bẹp đầu thấp)"
        badge_color = "success"
        badge_symbol = "🟢"
        clinical_meaning = (
            f"Hướng đầu bé phân bổ hợp lý ({left_pct}% Trái • {center_pct}% Giữa • {right_pct}% Phải), "
            f"không vượt ngưỡng lệch 70% của AAP. Tiếp tục duy trì luân phiên đổi chiều đặt bé trong nôi."
        )
    elif dominant_pct <= 82:
        status = "BORDERLINE"
        status_vi = f"Lệch nhẹ sang {dominant_side} ({dominant_pct}%) / Cần luân phiên đổi hướng"
        badge_color = "warning"
        badge_symbol = "🟡"
        clinical_meaning = (
            f"Bé có xu hướng quay đầu sang {dominant_side} chiếm {dominant_pct}% thời gian (vượt ngưỡng khuyến nghị 70% của AAP). "
            f"Ba mẹ nên đổi chiều đầu-chân khi đặt bé nằm ngửa trong nôi và đặt đồ chơi/ánh sáng nhẹ ở phía {opposite_side} lúc thức để khuyến khích bé tự xoay cổ sang {opposite_side}."
        )
    else:
        status = "ELEVATED"
        status_vi = f"Lệch nhiều sang {dominant_side} ({dominant_pct}%) / Nguy cơ bẹp đầu (Plagiocephaly)"
        badge_color = "danger"
        badge_symbol = "🔴"
        clinical_meaning = (
            f"Bé nghiêng đầu sang {dominant_side} tới {dominant_pct}% thời gian (ngưỡng an toàn AAP ≤ 70%). "
            f"Nguy cơ cao gây bẹp đầu lệch (Positional Plagiocephaly) hoặc căng cơ cổ nhẹ (Torticollis). "
            f"Cần luân phiên đổi chiều nằm mỗi cữ ngủ, tăng cường Tummy Time khi thức, tuyệt đối KHÔNG dùng gối định hình/gối lõm trong nôi khi ngủ; nếu bé khó xoay cổ sang {opposite_side}, hãy báo Bác sĩ Nhi kiểm tra."
        )

    return {
        "left_pct": int(left_pct),
        "center_pct": int(center_pct),
        "right_pct": int(right_pct),
        "total_minutes": round(total_seconds / 60.0, 1),
        "status": status,
        "status_vi": status_vi,
        "badge_color": badge_color,
        "badge_symbol": badge_symbol,
        "dominant_side": dominant_side,
        "benchmark_range": "≤ 70% mỗi bên (Chuẩn AAP Plagiocephaly)",
        "citation": "Viện Hàn lâm Nhi khoa Hoa Kỳ (AAP 2022) - Positional Plagiocephaly",
        "clinical_meaning_vi": clinical_meaning,
    }


def evaluate_safe_sleep_posture(prone_count: int = 0, covered_face_count: int = 0, age_months: int = 2) -> dict:
    """
    Đối chiếu an toàn tư thế ngủ (Lật sấp / Che mặt) theo chuẩn AAP 2022 Safe Sleep (Phòng ngừa SIDS).
    """
    prone_count = max(0, int(prone_count or 0))
    covered_face_count = max(0, int(covered_face_count or 0))
    total_incidents = prone_count + covered_face_count

    if total_incidents == 0:
        status = "SAFE"
        status_vi = "An toàn tuyệt đối (0 lần lật sấp / che mặt)"
        badge_color = "success"
        badge_symbol = "🟢"
        clinical_meaning = "Không ghi nhận tình huống bé nằm sấp hay bị chăn/vật lạ che mặt khi ngủ. Môi trường ngủ đạt chuẩn ABC của AAP."
    else:
        status = "WARNING" if total_incidents <= 2 else "DANGER"
        badge_color = "warning" if total_incidents <= 2 else "danger"
        badge_symbol = "🟡" if total_incidents <= 2 else "🔴"
        parts = []
        if prone_count > 0:
            parts.append(f"{prone_count} lần nằm sấp")
        if covered_face_count > 0:
            parts.append(f"{covered_face_count} lần che mặt")
        status_vi = f"Cần lưu ý an toàn nôi ({', '.join(parts)})"
        clinical_meaning = (
            f"Ghi nhận {', '.join(parts)} trong chu kỳ 24h (chuẩn an toàn AAP SIDS: 0 lần). "
            f"Ba mẹ cần rà soát lại không gian nôi: dọn sạch chăn rời, gối, thú bông; chuyển sang túi ngủ (sleep sack) vừa vặn "
            f"và ngừng quấn chũn bó tay ngay nếu bé có dấu hiệu tập lẫy."
        )

    return {
        "prone_count": prone_count,
        "covered_face_count": covered_face_count,
        "status": status,
        "status_vi": status_vi,
        "badge_color": badge_color,
        "badge_symbol": badge_symbol,
        "benchmark_range": "0 lần lật sấp / che mặt khi ngủ (Chuẩn AAP SIDS)",
        "citation": "Viện Hàn lâm Nhi khoa Hoa Kỳ (AAP 2022) - Safe Sleep Guidelines",
        "clinical_meaning_vi": clinical_meaning,
    }


def evaluate_sleep_and_tummy(
    total_sleep_h: float,
    tummy_mins: float,
    age_days: int = 60,
    age_months: int = 2,
    camera_offline_h: float = 0.0,
) -> dict:
    """
    Đối chiếu thời lượng ngủ & Tummy Time theo đúng độ tuổi (AASM & AAP).
    """
    std = baby_profile.get_age_clinical_standards(age_days, age_months)
    s_min = std["sleep_min_hours"]
    s_max = std["sleep_max_hours"]
    tt_min = std["tummy_target_min_m"]
    tt_max = std["tummy_target_max_m"]

    total_sleep_h = round(float(total_sleep_h or 0.0), 1)
    tummy_mins = round(float(tummy_mins or 0.0), 1)
    camera_offline_h = round(max(0.0, float(camera_offline_h or 0.0)), 1)

    # Nếu camera tắt nhiều (> 6h), không kết luận bé thiếu ngủ vì bé có thể ngủ ngoài vùng camera
    if camera_offline_h > 6.0:
        sleep_status = "PARTIAL"
        sleep_status_vi = f"Ghi nhận {total_sleep_h}h ngủ (Camera tạm tắt ~{camera_offline_h}h)"
        sleep_badge = "🔵"
        sleep_meaning = (
            f"Camera ghi nhận {total_sleep_h}h ngủ trong khoảng thời gian theo dõi (do máy tính/camera tạm tắt ~{camera_offline_h}h). "
            f"Mục tiêu tổng giấc ngủ 24h cho độ tuổi này theo AASM là {s_min:.0f} - {s_max:.0f} giờ (Cửa sổ thức: {std['wake_window_label_vi']})."
        )
    elif total_sleep_h >= s_min - 1.5:
        sleep_status = "NORMAL"
        sleep_status_vi = f"Đạt chuẩn AASM ({total_sleep_h}h / chuẩn {s_min:.0f}-{s_max:.0f}h)"
        sleep_badge = "🟢"
        sleep_meaning = f"Tổng thời gian ngủ {total_sleep_h}h nằm trong ngưỡng khuyến nghị {s_min:.0f} - {s_max:.0f}h/ngày của AASM & AAP."
    else:
        sleep_status = "LOW"
        sleep_status_vi = f"Ngủ ít hơn chuẩn ({total_sleep_h}h / chuẩn {s_min:.0f}-{s_max:.0f}h)"
        sleep_badge = "🟡"
        sleep_meaning = (
            f"Tổng giấc ngủ ghi nhận {total_sleep_h}h thấp hơn mục tiêu {s_min:.0f} - {s_max:.0f}h/ngày của AASM. "
            f"Ba mẹ nên canh Cửa sổ thức ({std['wake_window_label_vi']}) để cho bé đi ngủ sớm hơn, tránh quá mệt (overtired)."
        )

    if tummy_mins >= tt_min:
        tt_status = "NORMAL"
        tt_badge = "🟢"
        tt_status_vi = f"Đạt mục tiêu AAP ({tummy_mins}p / chuẩn {tt_min}-{tt_max}p)"
    elif tummy_mins > 0:
        tt_status = "BORDERLINE"
        tt_badge = "🟡"
        tt_status_vi = f"Cần tập thêm ({tummy_mins}p / mục tiêu {tt_min}-{tt_max}p)"
    else:
        tt_status = "UNRECORDED"
        tt_badge = "⚪"
        tt_status_vi = f"Chưa ghi nhận qua camera (Mục tiêu AAP: {tt_min}-{tt_max}p/ngày)"

    return {
        "sleep_hours": total_sleep_h,
        "sleep_status": sleep_status,
        "sleep_status_vi": sleep_status_vi,
        "sleep_badge": sleep_badge,
        "sleep_benchmark": std["sleep_label_vi"],
        "sleep_meaning_vi": sleep_meaning,
        "wake_window_label": std["wake_window_label_vi"],
        "tummy_minutes": tummy_mins,
        "tummy_status": tt_status,
        "tummy_badge": tt_badge,
        "tummy_status_vi": tt_status_vi,
        "tummy_benchmark": std["tummy_label_vi"],
    }


def synthesize_care_conclusions(
    health_eval: dict,
    age_profile: dict = None,
    growth_data: dict = None,
    vaccine_info: dict = None,
    wonder_week: dict = None,
    trend_7d: dict = None,
    care_log: dict = None,
    env_stats: dict = None,
    face_3d_stats: dict = None,
) -> dict:
    """
    BỘ TỔNG HỢP LIÊN KẾT CHÉO (Cross-Module Pediatric Synthesizer):
    Kết nối Hô hấp (Ho/Nhịp thở) + Tiêu hóa (Sặc/Trớ) + Nằm nghiêng đầu + Tư thế ngủ +
    Giấc ngủ & Tummy Time + Tăng trưởng WHO + Lịch Tiêm chủng + v3.0 (Wonder Weeks,
    Xu hướng 7 ngày, Sổ tay /bu /ta /sot, Môi trường dB/Ánh sáng, Face 3D Pain/Yawn)
    -> Đưa ra kết luận chăm sóc & danh sách cụ thể những điểm Ba Mẹ CẦN ĐỂ Ý NHẤT hôm nay.
    """
    import baby_profile as _bp

    priority_watches = []  # [{"level": "CRITICAL"|"WARNING"|"INFO", "icon": "🔴"|"🟡"|"🟢", "title": ..., "detail": ...}]
    care_actions = []

    cg = health_eval.get("cough", {})
    ck = health_eval.get("choke", {})
    rp = health_eval.get("respiration", {})
    wh = health_eval.get("whimper", {})
    ho = health_eval.get("head_orientation", {})
    sp = health_eval.get("safe_sleep", {})
    st = health_eval.get("sleep_tummy", {})

    std = (age_profile or {}).get("clinical_standards") or _bp.get_age_clinical_standards(
        int((age_profile or {}).get("total_days", 60)),
        int((age_profile or {}).get("months", 2)),
    )
    tummy_label = st.get("tummy_benchmark") or std["tummy_label_vi"]
    total_days = int((age_profile or {}).get("total_days", 60))

    has_resp_issue = (
        cg.get("status") in ("ABNORMAL", "BORDERLINE")
        or rp.get("status") == "TACHYPNEA"
    )

    # 1. LIÊN KẾT CHÉO: TIÊM CHỦNG ↔ HÔ HẤP / SỨC KHỎE
    if vaccine_info:
        due_vacs = vaccine_info.get("due_or_overdue_vaccines") or []
        recent_vacs = vaccine_info.get("recently_injected_vaccines") or []

        if due_vacs and has_resp_issue:
            vac_names = ", ".join([v.get("name", "") for v in due_vacs[:3]])
            priority_watches.append({
                "level": "CRITICAL",
                "icon": "🔴",
                "title": "Khám sàng lọc hô hấp TRƯỚC KHI tiêm chủng",
                "detail": (
                    f"Hôm nay bé đang đến hạn tiêm ({vac_names}) NHƯNG hệ thống ghi nhận dấu hiệu hô hấp cần lưu ý "
                    f"({cg.get('count', 0)} lần ho; nhịp thở {rp.get('bpm', 0)} BPM). Ba mẹ nhớ báo rõ tình trạng ho/hô hấp "
                    f"cho bác sĩ khám sàng lọc trước tiêm để quyết định tiêm hay dời lịch an toàn."
                ),
            })
            care_actions.append("Đo thân nhiệt và báo bác sĩ khám sàng lọc đường hô hấp trước khi cho bé đi tiêm các mũi đến hạn.")
        elif due_vacs:
            vac_names = ", ".join([v.get("name", "") for v in due_vacs[:3]])
            priority_watches.append({
                "level": "WARNING",
                "icon": "🟡",
                "title": f"Lịch tiêm chủng đến hạn ({len(due_vacs)} mũi)",
                "detail": f"Các mũi đến hạn: {vac_names}. Thể trạng hô hấp hiện ổn định — ba mẹ sắp xếp đưa bé đi tiêm sớm và theo dõi 48h sau tiêm.",
            })

        if recent_vacs:
            rec_names = ", ".join([v.get("name", "") for v in recent_vacs[:2]])
            priority_watches.append({
                "level": "WARNING",
                "icon": "🟡",
                "title": "Theo dõi phản ứng sau tiêm chủng (48-72h)",
                "detail": f"Bé vừa tiêm {rec_names} gần đây. Nếu thấy bé ọ ẹ/quấy hơn hoặc ngủ li bì, ba mẹ cặp nhiệt độ thường xuyên, chườm mát vết tiêm và tăng cữ bú.",
            })
            care_actions.append("Theo dõi thân nhiệt mỗi 4 giờ và vết tiêm của bé trong 48-72h sau tiêm.")

    # 2. HÔ HẤP & SẶC / TRỚ SỮA
    if ck.get("status") == "EMERGENCY":
        priority_watches.append({
            "level": "CRITICAL",
            "icon": "🔴",
            "title": f"Nguy cơ sặc sữa ({ck.get('count', 0)} lần)",
            "detail": ck.get("clinical_meaning_vi", ""),
        })
        care_actions.append("Cho bé bú tư thế đầu cao hơn thân, kiểm tra cỡ núm ti và bế vác vỗ ợ hơi kỹ 15-20 phút sau mỗi cữ bú.")

    if rp.get("status") == "TACHYPNEA":
        priority_watches.append({
            "level": "CRITICAL",
            "icon": "🔴",
            "title": f"Nhịp thở nhanh ({rp.get('bpm', 0)} BPM > chuẩn {rp.get('max_normal', 50):.0f} BPM)",
            "detail": rp.get("clinical_meaning_vi", ""),
        })
        care_actions.append("Đếm lại nhịp thở thủ công trong 60 giây khi bé ngủ yên; đưa đi khám nếu bé thở nhanh kèm rút lõm ngực hoặc sốt.")

    if cg.get("status") == "ABNORMAL":
        priority_watches.append({
            "level": "CRITICAL",
            "icon": "🔴",
            "title": f"Tần suất ho cao ({cg.get('count', 0)} lần / chuẩn ≤ 10 lần)",
            "detail": cg.get("clinical_meaning_vi", ""),
        })
        care_actions.append("Vệ sinh mũi bằng nước muối sinh lý 0.9%, giữ phòng 24-26°C & độ ẩm 50-60%, và cho bác sĩ Nhi nghe phổi kiểm tra.")
    elif cg.get("status") == "BORDERLINE":
        priority_watches.append({
            "level": "WARNING",
            "icon": "🟡",
            "title": f"Ho tăng nhẹ ({cg.get('count', 0)} lần / chuẩn ≤ 10 lần)",
            "detail": cg.get("clinical_meaning_vi", ""),
        })
        care_actions.append("Nhỏ mũi nước muối sinh lý trước khi bú/ngủ và vỗ ợ hơi kỹ 15-20 phút sau bú để giảm kích ứng họng do trào ngược.")

    # 3. LIÊN KẾT CHÉO: NẰM NGHIÊNG ĐẦU (PLAGIOCEPHALY) ↔ TUMMY TIME
    if ho.get("status") in ("ELEVATED", "BORDERLINE"):
        dom = ho.get("dominant_side", "")
        opp = "Phải" if dom == "Trái" else "Trái"
        priority_watches.append({
            "level": "CRITICAL" if ho.get("status") == "ELEVATED" else "WARNING",
            "icon": ho.get("badge_symbol", "🟡"),
            "title": f"Lệch hướng quay đầu sang {dom} ({ho.get('left_pct') if dom == 'Trái' else ho.get('right_pct')}%)",
            "detail": ho.get("clinical_meaning_vi", ""),
        })
        care_actions.append(
            f"Đổi chiều đầu-chân khi đặt bé ngủ ngửa và đặt đồ chơi/nguồn sáng phía {opp} lúc bé thức; "
            f"tăng thời gian Tummy Time ({tummy_label}) để giảm áp lực lên xương sọ."
        )

    # 4. AN TOÀN GIẤC NGỦ (LẬT SẤP / CHE MẶT) ↔ GIAI ĐOẠN PHÁT TRIỂN
    if sp.get("status") in ("WARNING", "DANGER"):
        priority_watches.append({
            "level": "CRITICAL" if sp.get("status") == "DANGER" else "WARNING",
            "icon": sp.get("badge_symbol", "🟡"),
            "title": sp.get("status_vi", "Lưu ý an toàn tư thế ngủ"),
            "detail": sp.get("clinical_meaning_vi", ""),
        })
        care_actions.append("Kiểm tra nôi theo quy tắc ABC của AAP: không chăn gối rời, nệm phẳng 0 độ, ngừng quấn tay nếu bé sắp biết lật.")

    # 5. Ọ Ẹ TĂNG NHẸ/CAO HOẶC TRỚ SỮA NHIỀU ↔ TĂNG TRƯỞNG
    if wh.get("status") in ("BORDERLINE", "ELEVATED"):
        priority_watches.append({
            "level": "WARNING" if wh.get("status") == "BORDERLINE" else "CRITICAL",
            "icon": wh.get("badge_symbol", "🟡"),
            "title": f"Ọ ẹ / cựa mình nhiều ({wh.get('count', 0)} lần / chuẩn 15-35)",
            "detail": wh.get("clinical_meaning_vi", ""),
        })
        care_actions.append("Kiểm tra nhiệt độ phòng (24-26°C), tã ẩm và massage bụng chiều kim đồng hồ giúp bé dễ chịu khi ngủ.")

    if ck.get("spit_up_count", 0) >= 4:
        w_st = (growth_data or {}).get("weight_status", "")
        detail_reflux = ck.get("clinical_meaning_vi", "")
        if "nhẹ cân" in str(w_st).lower() or "chậm" in str(w_st).lower():
            detail_reflux += " Do cân nặng bé đang cần theo dõi thêm, ba mẹ nên trao đổi với bác sĩ Nhi về tình trạng trào ngược (GERD)."
        priority_watches.append({
            "level": "WARNING",
            "icon": "🟡",
            "title": f"Trớ sữa nhiều ({ck.get('spit_up_count', 0)} lần/24h)",
            "detail": detail_reflux,
        })

    # 5b. TÍCH HỢP CHỈ SỐ v3.0: SỐT (/sot), XU HƯỚNG 7 NGÀY, MÔI TRƯỜNG PHÒNG (dB), FACE 3D (PAIN) & WONDER WEEKS
    if care_log:
        max_temp = care_log.get("max_temp_c") or care_log.get("latest_temp_c")
        if max_temp is not None:
            try:
                temp_f = float(max_temp)
                if temp_f >= 38.0:
                    if _bp.is_under_3_months(total_days):
                        priority_watches.insert(0, {
                            "level": "CRITICAL",
                            "icon": "🔴",
                            "title": f"SỐT {temp_f:.1f}°C ở trẻ dưới 3 tháng tuổi (Chuẩn WHO/AAP)",
                            "detail": (
                                f"Thân nhiệt cao nhất ghi nhận {temp_f:.1f}°C. Theo khuyến cáo WHO/AAP cho trẻ dưới 3 tháng tuổi, "
                                "khi bé sốt ≥ 38.0°C cần đưa đi khám Bác sĩ Nhi sớm để đánh giá nguyên nhân, không tự ý dùng thuốc hạ sốt."
                            ),
                        })
                        care_actions.insert(0, "Đưa bé khám Bác sĩ Nhi sớm khi sốt ≥ 38.0°C ở trẻ < 3 tháng tuổi; giữ thoáng mát và tăng cữ bú.")
                    else:
                        priority_watches.append({
                            "level": "CRITICAL" if temp_f >= 38.5 else "WARNING",
                            "icon": "🔴" if temp_f >= 38.5 else "🟡",
                            "title": f"Ghi nhận sốt {temp_f:.1f}°C trong chu kỳ 24h",
                            "detail": "Theo dõi thân nhiệt mỗi 2–4 giờ, tăng cữ bú bù dịch và đưa bé khám nếu sốt cao không hạ, li bì hoặc thở nhanh.",
                        })
                        care_actions.append("Theo dõi thân nhiệt định kỳ, mặc thoáng mát và tăng cữ bú bù nước cho bé.")
                elif temp_f >= 37.5:
                    priority_watches.append({
                        "level": "WARNING",
                        "icon": "🟡",
                        "title": f"Ấm đầu / Sốt nhẹ ({temp_f:.1f}°C)",
                        "detail": "Nới lỏng quần áo, kiểm tra nhiệt độ phòng (24–26°C) và đo lại thân nhiệt sau 1–2 giờ.",
                    })
            except Exception:
                pass

    if trend_7d and trend_7d.get("alerts"):
        for ta in (trend_7d.get("alerts") or [])[:2]:
            priority_watches.append({
                "level": "WARNING",
                "icon": ta.get("icon", "📈"),
                "title": ta.get("title", "Biến động so với đường chuẩn 7 ngày"),
                "detail": ta.get("detail", ""),
            })

    if env_stats:
        amb_db = float(env_stats.get("ambient_db", 0.0) or 0.0)
        loud_mins = float(env_stats.get("noise_loud_minutes", 0.0) or 0.0)
        is_loud = bool(env_stats.get("noise_too_loud", False)) or amb_db > 55.0 or loud_mins >= 15.0
        if is_loud:
            loud_desc = f"{amb_db:.0f} dB" + (f" (ồn > 55 dB trong ~{loud_mins:.0f}p)" if loud_mins > 0 else "")
            priority_watches.append({
                "level": "WARNING",
                "icon": "🔊",
                "title": f"Độ ồn phòng ngủ cao ({loud_desc} / chuẩn AAP ≤ 50 dB)",
                "detail": "Môi trường ồn trên 55 dB dễ làm bé giật mình nông giấc và giảm thời lượng ngủ sâu NREM.",
            })
            care_actions.append("Giảm độ ồn phòng ngủ xuống dưới 50 dB (đặt máy tiếng ồn trắng cách nôi ≥ 2m nếu dùng).")

    if face_3d_stats:
        pain_peak = float(face_3d_stats.get("pain_peak", face_3d_stats.get("pain_score", 0.0)) or 0.0)
        is_pain = bool(face_3d_stats.get("is_in_pain", False)) or pain_peak >= 0.6
        if is_pain:
            priority_watches.append({
                "level": "WARNING",
                "icon": "😣",
                "title": f"Biểu cảm nhăn mặt khó chịu / đau tăng cao (chỉ số {pain_peak:.2f})",
                "detail": "Camera 3D ghi nhận biểu cảm nhăn mặt kéo dài. Ba mẹ kiểm tra đầy hơi/colic, tã ẩm, nhiệt độ phòng hoặc dấu hiệu mọc răng/sau tiêm.",
            })

    if wonder_week and wonder_week.get("status") == "IN_LEAP":
        priority_watches.append({
            "level": "INFO",
            "icon": wonder_week.get("badge", "🌊"),
            "title": wonder_week.get("title_vi", "Đang trong Tuần Khủng Hoảng (Wonder Weeks)"),
            "detail": wonder_week.get("detail_vi", ""),
        })

    # 6. NẾU TẤT CẢ ĐỀU ỔN ĐỊNH -> ĐƯA RA HƯỚNG DẪN CHỦ ĐỘNG THEO ĐỘ TUỔI
    if not priority_watches:
        priority_watches.append({
            "level": "INFO",
            "icon": "🟢",
            "title": "Các chỉ số sinh học đều trong ngưỡng an toàn",
            "detail": "Hô hấp, giấc ngủ, hướng quay đầu và độ an toàn nôi của bé đều ổn định theo chuẩn AAP/WHO/BTS.",
        })

    if age_profile:
        dev = age_profile.get("developmental_stage", {})
        if len(care_actions) < 3 and dev.get("safety_milestone_watch_vi"):
            care_actions.append(dev["safety_milestone_watch_vi"])
        if len(care_actions) < 3 and st.get("tummy_status") in ("BORDERLINE", "UNRECORDED"):
            care_actions.append(f"Duy trì tập Tummy Time khi bé thức vui ({tummy_label}) và luân phiên đổi hướng đầu khi ngủ.")

    # Deduplicate care_actions keeping order
    dedup_actions = []
    for a in care_actions:
        if a and a not in dedup_actions:
            dedup_actions.append(a)

    return {
        "priority_watches": priority_watches[:5],
        "care_actions": dedup_actions[:4],
    }


def evaluate_full_daily_health(
    whimper_count: int,
    cough_count: int,
    choke_count: int,
    avg_bpm: float,
    age_days: int = 60,
    spit_up_count: int = 0,
    age_months: int = None,
    max_bpm: float = 0.0,
    head_orientation: dict = None,
    prone_count: int = 0,
    covered_face_count: int = 0,
    total_sleep_hours: float = 0.0,
    tummy_minutes: float = 0.0,
    camera_offline_hours: float = 0.0,
    age_profile: dict = None,
    growth_data: dict = None,
    vaccine_info: dict = None,
    wonder_week: dict = None,
    trend_7d: dict = None,
    care_log: dict = None,
    env_stats: dict = None,
    face_3d_stats: dict = None,
) -> dict:
    """
    Tổng hợp TOÀN DIỆN bảng đối chiếu quy chuẩn quốc tế cho báo cáo nhi khoa 24h
    và tạo Kết luận Chăm sóc Liên kết chéo (Cross-Module Care Plan).
    """
    import baby_profile as _bp
    if age_months is None:
        if isinstance(age_profile, dict) and age_profile.get("months") is not None:
            age_months = int(age_profile["months"])
        else:
            age_months = max(0, int(age_days) // 30)

    whimper_eval = evaluate_whimper_count(whimper_count, age_days)
    cough_eval = evaluate_cough_count(cough_count, age_days)
    choke_eval = evaluate_choke_count(choke_count, spit_up_count=spit_up_count)
    resp_eval = evaluate_respiration(avg_bpm, age_months=age_months, age_days=age_days, max_bpm=max_bpm)

    ho = head_orientation or {}
    head_eval = evaluate_head_orientation(
        left_pct=int(ho.get("left_pct", 33)),
        center_pct=int(ho.get("center_pct", 34)),
        right_pct=int(ho.get("right_pct", 33)),
        total_seconds=float(ho.get("total_seconds", 0.0)),
    )
    safe_sleep_eval = evaluate_safe_sleep_posture(
        prone_count=prone_count,
        covered_face_count=covered_face_count,
        age_months=age_months,
    )
    sleep_tummy_eval = evaluate_sleep_and_tummy(
        total_sleep_h=total_sleep_hours,
        tummy_mins=tummy_minutes,
        age_days=age_days,
        age_months=age_months,
        camera_offline_h=camera_offline_hours,
    )

    # Kiểm tra sốt >= 38.0°C trong care_log
    fever_critical = False
    if care_log:
        mt = care_log.get("max_temp_c") or care_log.get("latest_temp_c")
        try:
            if mt is not None and float(mt) >= 38.0 and (_bp.is_under_3_months(age_days) or float(mt) >= 38.5):
                fever_critical = True
        except Exception:
            pass

    # Đánh giá chung toàn bộ thể trạng
    overall_status = "TỐT"
    overall_color = "success"
    if (
        fever_critical
        or choke_eval["status"] == "EMERGENCY"
        or cough_eval["status"] == "ABNORMAL"
        or resp_eval["status"] == "TACHYPNEA"
        or whimper_eval["status"] == "ELEVATED"
        or head_eval["status"] == "ELEVATED"
        or safe_sleep_eval["status"] == "DANGER"
    ):
        overall_status = "CẦN CHÚ Ý Y TẾ"
        overall_color = "danger"
    elif (
        whimper_eval["status"] == "BORDERLINE"
        or cough_eval["status"] == "BORDERLINE"
        or choke_eval["status"] == "BORDERLINE"
        or head_eval["status"] == "BORDERLINE"
        or safe_sleep_eval["status"] == "WARNING"
        or bool((trend_7d or {}).get("alerts"))
    ):
        overall_status = "THEO DÕI & CHĂM SÓC THÊM"
        overall_color = "warning"

    result = {
        "whimper": whimper_eval,
        "cough": cough_eval,
        "choke": choke_eval,
        "respiration": resp_eval,
        "head_orientation": head_eval,
        "safe_sleep": safe_sleep_eval,
        "sleep_tummy": sleep_tummy_eval,
        "overall_status": overall_status,
        "overall_color": overall_color,
    }
    result["care_conclusions"] = synthesize_care_conclusions(
        result,
        age_profile=age_profile,
        growth_data=growth_data,
        vaccine_info=vaccine_info,
        wonder_week=wonder_week,
        trend_7d=trend_7d,
        care_log=care_log,
        env_stats=env_stats,
        face_3d_stats=face_3d_stats,
    )
    return result
