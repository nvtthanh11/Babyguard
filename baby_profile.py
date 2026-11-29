"""
BabyGuard AI - Unified Baby Profile & Developmental Stage Hub (Single Source of Truth)
Cung cấp độ tuổi chính xác, chuẩn y khoa phân tầng theo tháng tuổi (WHO/AAP/AASM)
và đặc điểm tâm lý - phát triển thần kinh theo từng giai đoạn để đồng bộ 100% giữa:
  - Vision Detector & Sleep Tracker
  - Clinical Evaluator & Báo cáo 07:00 sáng
  - Gemini Verifier (Vision Sentinel & Morning Doctor)
  - Daily Story Tracker (Truyện, Lời dạy, Tâm lý & Thủ thỉ bên nôi)
"""

from datetime import date, datetime


def calculate_exact_age_profile(birth_date_str: str) -> dict:
    """Tính toán chính xác độ tuổi từ ngày sinh YYYY-MM-DD."""
    try:
        b_date = datetime.strptime(str(birth_date_str).strip(), "%Y-%m-%d").date()
    except Exception:
        b_date = date.today()

    today = date.today()
    total_days = max(0, (today - b_date).days)

    months = (today.year - b_date.year) * 12 + (today.month - b_date.month)
    if today.day < b_date.day:
        months -= 1
    months = max(0, months)

    # Tính số ngày lẻ sau mốc tháng tròn
    if months > 0:
        target_y = b_date.year + (b_date.month - 1 + months) // 12
        target_m = (b_date.month - 1 + months) % 12 + 1
        import calendar
        max_d = calendar.monthrange(target_y, target_m)[1]
        anniversary = date(target_y, target_m, min(b_date.day, max_d))
        rem_days = max(0, (today - anniversary).days)
    else:
        rem_days = total_days

    if months == 0:
        age_display = f"{total_days} ngày tuổi"
    elif rem_days == 0:
        age_display = f"{months} tháng tuổi ({total_days} ngày)"
    else:
        age_display = f"{months} tháng {rem_days} ngày ({total_days} ngày)"

    stage_info = get_developmental_stage(total_days, months)
    clinical_std = get_age_clinical_standards(total_days, months)

    return {
        "birth_date": b_date.isoformat(),
        "total_days": total_days,
        "months": months,
        "remaining_days": rem_days,
        "age_display": age_display,
        "age_stage": stage_info["stage_name_vi"],
        "stage_id": stage_info["stage_id"],
        "developmental_stage": stage_info,
        "clinical_standards": clinical_std,
    }


def get_age_clinical_standards(total_days: int, months: int) -> dict:
    """
    Trả về bảng thông số y khoa chuẩn quốc tế (WHO IMCI, AAP 2022, AASM)
    chính xác theo đúng ngày tuổi / tháng tuổi của bé.
    """
    # 1. Chuẩn Nhịp thở WHO IMCI
    if total_days < 60:  # < 2 tháng tuổi (Sơ sinh)
        resp_min, resp_max = 30.0, 60.0
        resp_crit_low, resp_crit_high = 20.0, 60.0
        resp_label = "30 - 60 BPM (Chuẩn sơ sinh < 2 tháng WHO IMCI)"
    elif months < 12:  # 2 - 11 tháng tuổi (Nhũ nhi)
        resp_min, resp_max = 25.0, 50.0
        resp_crit_low, resp_crit_high = 18.0, 50.0
        resp_label = "25 - 50 BPM (Chuẩn nhũ nhi 2-12 tháng WHO IMCI)"
    else:  # >= 12 tháng tuổi (Trẻ nhỏ)
        resp_min, resp_max = 20.0, 40.0
        resp_crit_low, resp_crit_high = 15.0, 40.0
        resp_label = "20 - 40 BPM (Chuẩn trẻ 1-5 tuổi WHO IMCI)"

    # 2. Chuẩn Giấc ngủ (AASM/AAP) & Cửa sổ thức (Wake Window)
    if months < 1:
        sleep_min_h, sleep_max_h = 14.0, 17.0
        ww_min_m, ww_max_m = 45, 60
        tummy_min_m, tummy_max_m = 5, 15
        naps_desc = "4 - 6 giấc ngày ngắn"
    elif months <= 2:
        sleep_min_h, sleep_max_h = 14.0, 17.0
        ww_min_m, ww_max_m = 60, 90
        tummy_min_m, tummy_max_m = 15, 30
        naps_desc = "4 - 5 giấc ngày"
    elif months <= 4:
        sleep_min_h, sleep_max_h = 13.0, 16.0
        ww_min_m, ww_max_m = 75, 120
        tummy_min_m, tummy_max_m = 30, 60
        naps_desc = "3 - 4 giấc ngày"
    elif months <= 7:
        sleep_min_h, sleep_max_h = 12.0, 15.0
        ww_min_m, ww_max_m = 120, 180
        tummy_min_m, tummy_max_m = 45, 60
        naps_desc = "2 - 3 giấc ngày"
    elif months <= 11:
        sleep_min_h, sleep_max_h = 12.0, 15.0
        ww_min_m, ww_max_m = 150, 240
        tummy_min_m, tummy_max_m = 60, 90
        naps_desc = "2 giấc ngày"
    else:
        sleep_min_h, sleep_max_h = 11.0, 14.0
        ww_min_m, ww_max_m = 240, 360
        tummy_min_m, tummy_max_m = 60, 120
        naps_desc = "1 - 2 giấc ngày"

    return {
        "resp_min_bpm": resp_min,
        "resp_max_bpm": resp_max,
        "resp_crit_low": resp_crit_low,
        "resp_crit_high": resp_crit_high,
        "resp_label_vi": resp_label,
        "sleep_min_hours": sleep_min_h,
        "sleep_max_hours": sleep_max_h,
        "sleep_label_vi": f"{sleep_min_h:.0f} - {sleep_max_h:.0f} giờ / 24h (Chuẩn AASM & AAP)",
        "wake_window_min_m": ww_min_m,
        "wake_window_max_m": ww_max_m,
        "wake_window_label_vi": f"{ww_min_m} - {ww_max_m} phút",
        "tummy_target_min_m": tummy_min_m,
        "tummy_target_max_m": tummy_max_m,
        "tummy_label_vi": f"{tummy_min_m} - {tummy_max_m} phút / ngày (Chuẩn AAP)",
        "naps_desc_vi": naps_desc,
    }


def get_developmental_stage(total_days: int, months: int) -> dict:
    """
    Phân tầng tâm lý phát triển & ngôn ngữ kể chuyện chính xác theo độ tuổi.
    Giúp câu chuyện, bài học dạy con, tâm lý trẻ và lời thủ thỉ luôn khớp 100% với độ tuổi của bé.
    """
    if months <= 3:
        return {
            "stage_id": "newborn_0_3m",
            "stage_name_vi": "Giai đoạn 0–3 tháng: Sơ sinh & Gắn kết Giác quan (Tam cá nguyệt thứ 4)",
            "milestones_vi": (
                "Nhận diện giọng nói và gương mặt ba mẹ ở khoảng cách 20-30cm; bắt đầu mỉm cười xã hội (Social Smile) "
                "từ tuần thứ 6-8; phát âm gù nhẹ 'a-gu' (Cooing); tập giữ cổ khi nằm sấp (Tummy Time); "
                "đang hoàn thiện nhịp sinh học ngày-đêm và phản xạ tự trấn an."
            ),
            "psychology_focus_vi": (
                "Gắn kết an toàn (Secure Attachment - thuyết John Bowlby) & Phản hồi 'Giao bóng - Đáp bóng' (Serve-and-Return của ĐH Harvard). "
                "Ở tuổi này bé CHƯA hiểu khái niệm đạo đức trừu tượng, vĩ nhân hay chia sẻ đồ chơi; điều não bộ bé cần nhất là "
                "cảm giác thế giới này an toàn, giọng nói trầm ấm nhịp nhàng (Parentese) và ánh mắt yêu thương của ba mẹ."
            ),
            "story_style_vi": (
                "Truyện ru ngắn nhẹ nhàng, giàu nhạc điệu/vần điệu êm ái (220 - 320 từ), hình ảnh gần gũi ấm áp "
                "(giọt nắng ban mai, làn gió mát, đám mây bông, chú chim nhỏ trong tổ ấm, vòng tay ba mẹ). "
                "TUYỆT ĐỐI KHÔNG có xung đột bi thương, chết chóc, dạy đạo lý phức tạp hay giai thoại vĩ nhân (Newton/Edison...)."
            ),
            "parenting_actions_vi": (
                "Giao tiếp bằng mắt ở khoảng cách 20-30cm; mỉm cười và đáp lại ngay mỗi khi bé gù 'a-gu'; "
                "đọc truyện bằng giọng trầm bổng chậm rãi (Parentese); massage nhẹ nhàng sau tắm; "
                "tập Tummy Time 15-30 phút/ngày chia làm nhiều cữ ngắn khi bé thức vui."
            ),
            "safety_milestone_watch_vi": (
                "Chuẩn bị bước vào giai đoạn tập lẫy (2.5 - 4 tháng): luôn đặt nằm ngửa ngủ trên đệm phẳng 0 độ, "
                "không để chăn gối/thú bông rời trong nôi, theo dõi dấu hiệu bé bắt đầu nghiêng người để ngừng quấn chũn tay kịp thời."
            ),
        }
    elif months <= 6:
        return {
            "stage_id": "sensory_4_6m",
            "stage_name_vi": "Giai đoạn 4–6 tháng: Khám phá Giác quan & Tập Lật/Cầm Nắm",
            "milestones_vi": (
                "Biết cười thành tiếng, tập lẫy lật ngửa-sấp, với tay cầm nắm đồ vật, đưa lên miệng khám phá, "
                "phản ứng vui thích với âm thanh tượng thanh và trò chơi 'Ú òa'."
            ),
            "psychology_focus_vi": (
                "Phát triển nhận thức Nguyên nhân – Kết quả (Cause & Effect) và tăng cường kết nối thính giác – vận động. "
                "Bé bắt đầu nhận ra tiếng cười và cử động của mình tạo ra phản hồi vui vẻ từ ba mẹ."
            ),
            "story_style_vi": (
                "Truyện ngắn vui tươi, sinh động (260 - 380 từ) có nhiều từ tượng thanh gần gũi "
                "(tí tách, ríu rít, ú òa, lạch bạch) để ba mẹ đọc diễn cảm kèm biểu cảm khuôn mặt cho bé cười theo."
            ),
            "parenting_actions_vi": (
                "Đọc truyện kết hợp thay đổi cao độ giọng và biểu cảm khuôn mặt; chơi trò 'Ú òa'; "
                "cho bé chạm vào các chất liệu an toàn (vải mềm, sách vải sột soạt); cổ vũ bé mỗi khi cố gắng lật hoặc với đồ."
            ),
            "safety_milestone_watch_vi": (
                "Giai đoạn cao điểm tập lật: BẮT BUỘC ngừng quấn chũn bó tay, hạ thấp đáy nôi nếu cần, "
                "giữ mặt đệm trống hoàn toàn để bé không bị úp mặt vào vật mềm khi tự lật trong lúc ngủ."
            ),
        }
    elif months <= 12:
        return {
            "stage_id": "explorer_7_12m",
            "stage_name_vi": "Giai đoạn 7–12 tháng: Ngồi, Bò & Vượt qua Lo âu Xa cách",
            "milestones_vi": (
                "Ngồi vững, tập bò, vịn đứng, bập bẹ 'ba-ba/ma-ma', hiểu tên mình và các từ quen thuộc, "
                "bắt đầu xuất hiện tâm lý lo âu xa cách (Separation Anxiety) và nhận thức sự tồn tại của vật thể (Object Permanence)."
            ),
            "psychology_focus_vi": (
                "Xây dựng niềm tin rằng 'Ba mẹ luôn ở đây và luôn quay lại bên con'. "
                "Kích thích ngôn ngữ thụ động qua việc gọi tên sự vật xung quanh và đồng hành cùng cảm xúc sợ người lạ."
            ),
            "story_style_vi": (
                "Truyện ấm áp, cấu trúc lặp lại dễ nhớ (300 - 420 từ) xoay quanh gia đình, các bạn thú nhỏ thân thiện, "
                "khẳng định tình yêu thương và sự trở về an toàn của ba mẹ."
            ),
            "parenting_actions_vi": (
                "Chỉ tranh và gọi tên rõ ràng các con vật/đồ vật; luôn chào tạm biệt nhẹ nhàng khi rời phòng "
                "(không trốn đi bất ngờ) để giảm lo âu xa cách; khen ngợi nỗ lực tập ngồi/tập bò của con."
            ),
            "safety_milestone_watch_vi": (
                "Bé đã biết bò và vịn đứng: hạ đáy nôi xuống mức thấp nhất, kiểm tra vùng nguy hiểm mép giường/thanh chắn, "
                "loại bỏ vật nhỏ dễ gây hóc sặc."
            ),
        }
    elif months <= 24:
        return {
            "stage_id": "toddler_13_24m",
            "stage_name_vi": "Giai đoạn 1–2 tuổi: Tập Đi, Bùng nổ Ngôn ngữ & Tự lập Sơ khai",
            "milestones_vi": (
                "Chập chững đi/chạy, nói được nhiều từ đơn và cụm từ ngắn, bắt đầu có cái tôi riêng, "
                "biết bắt chước hành động của người lớn và trải nghiệm cảm xúc mạnh (vui, bực bội, ăn vạ nhẹ)."
            ),
            "psychology_focus_vi": (
                "Gọi tên cảm xúc (Emotion Labeling) và hỗ trợ nhu cầu tự lập an toàn (tự xúc ăn, tự chọn sách). "
                "Trẻ học qua bắt chước gương mẫu của cha mẹ hơn là lời răn dạy dài dòng."
            ),
            "story_style_vi": (
                "Truyện sinh động, câu văn ngắn gọn rõ ràng (320 - 450 từ) về các tình huống hàng ngày của trẻ nhỏ: "
                "biết nói cảm ơn/xin lỗi, vượt qua nỗi sợ bóng tối, dọn đồ chơi, yêu thương ông bà cha mẹ."
            ),
            "parenting_actions_vi": (
                "Cùng con gọi tên cảm xúc ('Con đang buồn/giận phải không?'); trao cho con những lựa chọn nhỏ có giới hạn; "
                "đặt câu hỏi tương tác đơn giản trong lúc đọc truyện ('Bạn gấu đang làm gì thế con?')."
            ),
            "safety_milestone_watch_vi": (
                "Bé hiếu động, có thể trèo khỏi nôi: chú ý an toàn mép giường, ổ điện và vật sắc nhọn khi bé thức dậy sớm."
            ),
        }
    else:
        return {
            "stage_id": "preschool_24m_plus",
            "stage_name_vi": "Giai đoạn Trên 2 tuổi: Phát triển Nhân cách, EQ & Tư duy Tưởng tượng",
            "milestones_vi": (
                "Nói câu dài, đặt nhiều câu hỏi 'Tại sao?', giàu trí tưởng tượng, biết chơi cùng bạn bè, "
                "hiểu các khái niệm đạo đức cơ bản như trung thực, kiên trì, chia sẻ và lòng biết ơn."
            ),
            "psychology_focus_vi": (
                "Nuôi dưỡng Trí tuệ Cảm xúc (EQ), tư duy phản biện, khả năng đồng cảm và bản lĩnh tự tin (Growth Mindset) "
                "thông qua các câu chuyện giàu tính biểu tượng và đối thoại mở cùng cha mẹ."
            ),
            "story_style_vi": (
                "Truyện giàu chất văn học (350 - 500 từ): ngụ ngôn Aesop, cổ tích giàu nhân văn, giai thoại vĩ nhân, "
                "có tình huống thử thách và bài học rõ ràng để ba mẹ trò chuyện sâu cùng con."
            ),
            "parenting_actions_vi": (
                "Sau khi đọc truyện, đặt câu hỏi mở để con tự suy nghĩ ('Nếu là bạn Thỏ, con sẽ làm gì?'); "
                "khen ngợi sự nỗ lực và lòng tử tế trong đời sống hàng ngày; thực hành chia sẻ và biết ơn cùng con."
            ),
            "safety_milestone_watch_vi": (
                "Duy trì giờ đi ngủ cố định, hạn chế màn hình ít nhất 1 giờ trước ngủ để bảo vệ chất lượng giấc ngủ sâu."
            ),
        }
