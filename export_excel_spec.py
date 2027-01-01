import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

wb = openpyxl.Workbook()
ws = wb.active
ws.title = "BabyGuard_Full_Features"

headers = [
    "STT",
    "Tên Tính Năng",
    "1. AI Local Xác Định Như Thế Nào?\n(Giải thích dễ hiểu)",
    "2. Biến Local Chính\n(Trường nhận True/False hoặc Số)",
    "3. Gemini Thực Hiện Như Thế Nào?\n(Gửi mấy tấm hình? Câu lệnh hỏi gì?)",
    "4. Trường JSON Gemini Trả Về\n(Khớp với Biến Local để Bắn/Chặn)",
    "5. Khi Nào BẮN Thông Báo?",
    "6. Khi Nào CHẶN Thông Báo / Ngắt Đo?",
    "7. Lưu Trữ Dữ Liệu Ở Đâu?\n(File lưu trữ)"
]

ws.append(headers)

header_fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
header_font = Font(name="Arial", size=11, bold=True, color="FFFFFF")
thin_border = Border(
    left=Side(style="thin", color="CBD5E1"),
    right=Side(style="thin", color="CBD5E1"),
    top=Side(style="thin", color="CBD5E1"),
    bottom=Side(style="thin", color="CBD5E1")
)

for col_num in range(1, len(headers) + 1):
    cell = ws.cell(row=1, column=col_num)
    cell.fill = header_fill
    cell.font = header_font
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    cell.border = thin_border
ws.row_dimensions[1].height = 40

features = [
    [
        "1",
        "Tracking Em Bé Trong Nôi\n(Mặt + Khung Xương + Khung Nôi 3D)",
        "Quét qua 2 tầng kiểm tra liên tiếp:\n"
        "• Tầng 1 (Tìm mặt): Dùng YuNet quét mặt bé (nằm dọc 0° hoặc xoay ngang 90°) xem có nằm bên trong Khung Nôi hay không.\n"
        "• Tầng 2 (Tìm khung xương): Nếu bé quay mặt đi hoặc nằm sấp, AI kiểm tra Khung Xương 17 khớp (bắt buộc đủ 2 vai sơ sinh + đầu/tai hoặc hông/chân) xem có nằm trong Khung Nôi hay không.\n"
        "• Loại trừ người lớn: Vai hoặc cơ thể quá to -> Đánh dấu là Người lớn chứ không nhận nhầm là bé.\n"
        "=> Thỏa mãn Tầng 1 HOẶC Tầng 2 là xác nhận CÓ BÉ trong nôi.",
        "• baby_detected: True / False (Có bé trong nôi hay không)\n"
        "• in_crib_zone: True / False (Bé nằm trong viền nôi an toàn)\n"
        "• is_near_edge: True / False (Bé bò/lăn sát mép nôi)\n"
        "• has_adult: True / False (Có người lớn trong phòng/bên cạnh)\n"
        "• baby_out_of_crib_confirmed: True / False (Ba mẹ bấm nút xác nhận bé đã rời nôi)",
        "• Khi nào gọi: Sau khi khởi động 5s, khi bé đổi tư thế giữ yên 10s, hoặc định kỳ 20s–120s khi rảnh Quota Free.\n"
        "• Số lượng hình: 1 tấm hình toàn cảnh (đã vẽ sẵn viền nôi xanh lá và khung em bé hiện tại).\n"
        "• Câu lệnh hỏi Gemini:\n"
        "1. Trong nôi có em bé thật không hay là nệm trống/chăn gối/người lớn?\n"
        "2. Bé đang thức hay đang ngủ?\n"
        "3. Khung theo dõi bé và 4 góc nôi đã ôm trọn tấm đệm chưa, nếu lệch hãy trả về tọa độ chuẩn.",
        "• \"baby_present\": true / false\n"
        "  -> Khớp trực tiếp biến baby_detected (Nếu false: ép baby_detected=False, ngắt đo nhịp thở về 0, khóa 20s).\n"
        "• \"is_baby_awake\": true / false\n"
        "  -> Khớp vào trạng thái giấc ngủ: true = Thức (AWAKE), false = Ngủ (ASLEEP).\n"
        "• \"tracking_accurate\": true/false & \"true_baby_box\": [4 tọa độ]\n"
        "  -> Chỉnh lại khung bao người bé trên màn hình.\n"
        "• \"crib_zone_accurate\": true/false & \"true_safe_zone_polygon\": [4 góc]\n"
        "  -> Tự động nới rộng 4 góc khung nôi ôm trọn đệm bé.",
        "• Bình thường chỉ cập nhật trạng thái lên Web (\"Đang ngủ ngoan\" / \"Đang thức\" / \"Bé không có trong nôi\").\n"
        "• Chỉ BẮN Telegram khi:\n"
        "  + Bé di chuyển vượt ra ngoài mép nôi (is_near_edge = True) liên tục ~0.8s VÀ Gemini xác nhận nguy hiểm ngã.\n"
        "  + Hoặc khi bé thức giấc cựa quậy mạnh (nếu bật tùy chọn báo thức giấc).",
        "CHẶN thông báo & NGẮT theo dõi khi:\n"
        "1. Cả Tầng 1 (Mặt) và Tầng 2 (Khung xương) đều không thấy bé trong nôi (baby_detected = False).\n"
        "2. Gemini trả về \"baby_present\": false (khóa trạng thái nôi trống 20s).\n"
        "3. Ba mẹ đã bấm nút \"Xác nhận bé rời nôi\" trên Telegram hoặc Web (baby_out_of_crib_confirmed = True).",
        "• config.json: Lưu tọa độ 4 góc nôi (safe_zone_polygon).\n"
        "• sleep_data.json: Lưu trạng thái ASLEEP/AWAKE/OUT và tổng giờ ngủ/thức trong ngày."
    ],
    [
        "2",
        "Đo Nhịp Thở Quang Học & Cảnh Báo Ngưng Thở / Thở Nhanh\n(Breathing & Apnea)",
        "• Bước 1: Dựa vào khung xương cơ thể bé để đặt 1 ô đo phập phồng ngay trên lồng ngực/bụng (nếu nằm ngửa) hoặc lưng/mạn sườn (nếu bé quay mặt đi / nằm nghiêng).\n"
        "• Bước 2: Theo dõi biến thiên vi mô của lồng ngực trong 8 giây (lọc nhiễu cảm biến ISO) và tính ra số nhịp thở mỗi phút (BPM).\n"
        "• Bước 3: Phát hiện bất thường nếu lồng ngực đứng im hoàn toàn quá 20 giây (Ngưng thở - Apnea) HOẶC thở dồn dập > 60 nhịp/phút suốt 30 giây (Thở nhanh - Tachypnea).",
        "• breathing_monitor_enabled: True / False (Bật/tắt đo nhịp thở)\n"
        "• breathing_bpm: Số thực (Ví dụ 42.0; khi bé ra ngoài tự động về 0.0)\n"
        "• breathing_status: Chuỗi chữ (\"Thở đều\", \"Ngoài giường\", \"Đang cử động\", \"Cảnh báo ngưng thở\")\n"
        "• tachypnea_sustained_seconds: Số giây thở nhanh liên tục\n"
        "• periodic_breathing_count: Số lần thở chu kỳ sơ sinh (nghỉ thở sinh lý ngắn 5-10s)",
        "• Khi nào gọi: Khi phát hiện lồng ngực bất động >= 20s HOẶC thở nhanh > 60 BPM suốt >= 30s.\n"
        "• Số lượng hình: 1 tấm hình ghép từ 4 bức ảnh:\n"
        "  + Ô 1: Cách đây 2 giây\n"
        "  + Ô 2: Cách đây 1 giây\n"
        "  + Ô 3: Toàn cảnh hiện tại\n"
        "  + Ô 4: Phóng to cận cảnh 100% độ nét gốc vùng Mũi - Miệng - Lồng ngực bé.\n"
        "• Câu lệnh hỏi Gemini: So sánh lồng ngực/bụng qua 3 mốc thời gian và nhìn cận cảnh Ô 4 xem bé có thật sự bị ngưng thở/suy hô hấp nguy hiểm không, hay chỉ ngủ sâu thở êm hoặc bé đã ra ngoài?",
        "• \"baby_present\": true / false\n"
        "  -> Nếu false (nôi trống): Ép baby_detected = False, breathing_bpm = 0.0, hủy cảnh báo.\n"
        "• \"is_dangerous\": true / false\n"
        "  -> Nếu true: Đổi breathing_status = \"Ngưng thở (Đã xác thực AI)\" -> BẮN BÁO ĐỘNG KHẨN CẤP!\n"
        "  -> Nếu false: Dập báo giả (bé vẫn thở bình thường), chuyển về \"Thở đều (Bình thường)\", khóa báo lặp lại trong 35s.\n"
        "• \"diagnosis_vi\": Chuỗi chữ chẩn đoán chi tiết để gửi Telegram.",
        "BẮN báo động khẩn cấp (Gửi Telegram kèm ảnh + Hú còi máy Mac + Quay video 15s) khi:\n"
        "1. Đang có bé trong nôi (baby_detected = True).\n"
        "2. Lồng ngực bất động >= 20s (hoặc thở nhanh > 60 BPM suốt 30s).\n"
        "3. Gemini xem ảnh 4 ô xác nhận \"baby_present\": true VÀ \"is_dangerous\": true.",
        "CHẶN thông báo & ĐƯA NHỊP THỞ VỀ 0 khi:\n"
        "1. Bé không có trong nôi (baby_detected = False) hoặc người lớn đang bế -> breathing_bpm = 0.0 ngay lập tức.\n"
        "2. Bé đang cử động/đạp chân tay -> breathing_bpm = 0.0, trạng thái \"Đang cử động\".\n"
        "3. Bé nghỉ thở ngắn 5-10s rồi tự thở lại -> Ghi nhận \"Thở chu kỳ sơ sinh lành tính\", không báo động đỏ.\n"
        "4. Gemini xác nhận \"is_dangerous\": false.",
        "• sleep_data.json & daily_delta_log.json: Lưu nhịp thở trung bình (avg_bpm, min_bpm, max_bpm), số lần ngưng thở (apnea_count) và số lần thở chu kỳ.\n"
        "• logs/events.json: Lưu lịch sử cảnh báo."
    ],
    [
        "3",
        "Phát Hiện Mặt Bị Che Khuất / Nguy Cơ Ngạt Thở\n(Covered Face / Airway Obstruction)",
        "Khi đang có bé trong nôi, AI Local giám sát vùng mũi miệng qua 2 cách:\n"
        "• Cách 1 (Theo khung xương): Thấy cơ thể bé trong nôi nhưng vùng đầu bỗng mất hẳn màu da (bị khăn/chăn/gối trùm kín) liên tục >= 15 frames (~1.2s).\n"
        "• Cách 2 (Theo khuôn mặt): Vùng tam giác Mũi - Miệng bị mất màu da và xuất hiện vật cản (vải chăn, thú bông) đè lên liên tục >= 15 frames.",
        "• covered_face_alert: True / False (Bật/tắt tính năng)\n"
        "• covered_face_frame_count: Số nguyên (Đếm số frame liên tiếp bị che; chạm 15 là kích hoạt Gemini)\n"
        "• covered_face_active: True / False (True = Đang bị che mặt nguy hiểm, đổi viền nôi trên màn hình sang màu ĐỎ)",
        "• Khi nào gọi: Ngay khi đếm đủ 15 frame liên tiếp (~1.2s) nghi vùng mũi miệng bị che.\n"
        "• Số lượng hình: 1 tấm hình ghép 4 ô (T-2s, T-1s, Hiện tại, và Ô 4 phóng to 100% cận cảnh Mũi - Miệng - Cằm).\n"
        "• Câu lệnh hỏi Gemini: Nhìn kỹ Ô 3 và Ô phóng to số 4 xem chăn, gối, khăn có đang trùm/chắn trực tiếp lên MŨI và MIỆNG gây cản trở đường thở không? Hay mũi miệng bé vẫn lộ rõ thông thoáng còn gối chỉ nằm cạnh sườn?",
        "• \"baby_present\": true / false\n"
        "  -> Nếu false (báo giả do vừa bế bé đi): Hủy cảnh báo, gán baby_detected = False.\n"
        "• \"is_dangerous\": true / false & \"airway_clear\": true / false\n"
        "  -> Nếu is_dangerous = true: Gán covered_face_active = True -> BẮN BÁO ĐỘNG KHẨN CẤP!\n"
        "  -> Nếu is_dangerous = false (mũi miệng vẫn thoáng, airway_clear = true): Tắt báo động, khóa chặn báo giả trong 35s.\n"
        "• \"diagnosis_vi\": Lời giải thích vật gì đang che mặt để gửi Telegram.",
        "BẮN thông báo khẩn cấp (Telegram kèm ảnh 4 ô + Hú còi máy Mac + Quay video 15s) khi:\n"
        "1. Có bé trong nôi (baby_detected = True).\n"
        "2. Vùng mũi-miệng mất màu da liên tục >= 15 frames (~1.2s).\n"
        "3. Gemini soi ảnh cận cảnh Ô số 4 xác nhận \"is_dangerous\": true (mũi miệng thật sự bị che kín).",
        "CHẶN thông báo khi:\n"
        "1. Không có bé trong nôi (không quét màu da trên nệm trống khi bé đã ra ngoài).\n"
        "2. Gemini nhìn cận cảnh thấy mũi miệng vẫn lộ rõ thông thoáng (airway_clear = true).\n"
        "3. Ba mẹ đang đứng bên cạnh chăm sóc hoặc đã bấm nút \"Xác nhận bé rời nôi\".",
        "• daily_delta_log.json & sleep_data.json: Cộng dồn covered_face_count theo từng khung giờ trong ngày.\n"
        "• logs/events.json: Lưu bản ghi sự kiện kèm ảnh bằng chứng."
    ],
    [
        "4",
        "Phát Hiện Bé Nằm Sấp Nguy Cơ Ngạt\n(Prone Sleep Alert)",
        "Dựa vào Khung Xương 17 điểm của bé:\n"
        "• Khi mặt bé úp thẳng xuống mặt đệm: Điểm mũi và 2 mắt không nhìn thấy (hoặc conf rất thấp), nhưng 2 vai và lưng úp xuống đệm.\n"
        "• AI Local tính toán góc xoay cơ thể; nếu phát hiện tư thế nằm sấp (Prone) duy trì liên tục >= 35 frames (~2.5s) mà không có người lớn ở cạnh.",
        "• prone_alert_enabled: True / False (Bật/tắt cảnh báo nằm sấp)\n"
        "• prone_frame_count: Số nguyên (Đếm số frame nằm sấp liên tục; chạm 35 là kích hoạt)\n"
        "• sleep_pose: Chuỗi chữ (\"Nằm ngửa\", \"Nằm nghiêng\", \"Nằm sấp (Nguy cơ ngạt)\")\n"
        "• tummy_time_active: True / False (Bé tập nằm sấp khi thức có người lớn giám sát)",
        "• Khi nào gọi: Khi bé nằm sấp liên tục 2.5s mà không có người lớn ở cạnh.\n"
        "• Số lượng hình: 1 tấm hình ghép 4 ô (T-2s, T-1s, Hiện tại, Cận cảnh tư thế đầu/mũi bé).\n"
        "• Câu lệnh hỏi Gemini: Bé có đang úp mặt thẳng đứng xuống mặt đệm làm nghẹt đường thở không? Hay bé nằm nghiêng quay đầu sang bên thở bình thường?",
        "• \"baby_present\": true / false\n"
        "• \"is_dangerous\": true / false\n"
        "  -> Nếu true (bé úp mặt thẳng xuống đệm): Gán sleep_pose = \"Nằm sấp (Nguy cơ ngạt)\" -> BẮN BÁO ĐỘNG!\n"
        "  -> Nếu false (bé nằm nghiêng quay đầu thở được): Dập báo giả, khóa 45s.\n"
        "• \"diagnosis_vi\": Mô tả tư thế thực tế gửi Telegram.",
        "BẮN thông báo (Telegram + Còi hú Mac + Quay video) khi:\n"
        "1. Có bé trong nôi (baby_detected = True).\n"
        "2. Bé nằm sấp >= 2.5 giây.\n"
        "3. Không có người lớn ở cạnh (nếu có người lớn ở cạnh khi thức -> chuyển sang ghi nhận bài tập Tummy Time).\n"
        "4. Gemini xác nhận úp mặt nguy hiểm (is_dangerous = True).",
        "CHẶN thông báo khi:\n"
        "1. Bé nằm nghiêng một bên, đầu quay sang ngang thở bình thường.\n"
        "2. Có Ba mẹ đang ngồi cạnh chơi cùng bé (Tummy Time).\n"
        "3. Bé đã được bế ra khỏi nôi.",
        "• sleep_data.json: Lưu số lần nằm sấp và thời lượng tập Tummy Time trong ngày.\n"
        "• logs/events.json: Lưu lịch sử cảnh báo."
    ],
    [
        "5",
        "Phân Biệt Tiếng Bé Khóc Thật vs Ọ Ẹ Sinh Lý REM\n(Cry vs Whimper / Fussing)",
        "Sử dụng AI Âm học YAMNet (mô hình nhận diện âm thanh của Google) phân tích âm thanh Micro:\n"
        "• Đo xác suất tiếng khóc (cry_probability >= 0.30) và thời gian khóc duy trì (continuous_seconds).\n"
        "• Nếu chỉ ọ ẹ vài tiếng ngắn 1-3 giây rồi im lặng: Xếp vào Tiếng ọ ẹ sinh lý (Whimper).\n"
        "• Nếu khóc to liên tục >= 4.5 giây: Nghi ngờ bé khóc thật sự, kích hoạt tạo ảnh ghép gửi Gemini.",
        "• cry_alert_enabled: True / False (Bật/tắt báo khóc)\n"
        "• is_crying: True / False (Trạng thái bé đang khóc)\n"
        "• continuous_seconds: Số thực (Độ dài chuỗi âm thanh khóc liên tục, ví dụ 5.2s)\n"
        "• cry_telemetry: Dict chứa âm lượng, độ dài, tần suất ọ ẹ trong 60s",
        "• Khi nào gọi: Khi tiếng khóc kéo dài >= 4.5 giây liên tục và có bé trong nôi.\n"
        "• Số lượng hình: 1 tấm hình ghép 4 ô (T-3.5s trước khi khóc, T-1.5s lúc bắt đầu cựa quậy, T-0s lúc khóc đỉnh điểm, Ô 4 cận cảnh mặt và thân bé).\n"
        "• Câu lệnh hỏi Gemini (kèm dữ liệu âm học): Phân biệt bé đang khóc thật sự đau đớn/cần dỗ (True Distress Crying) hay bé chỉ đang cựa mình/ọ ẹ sinh lý trong giấc ngủ động REM (Active REM Sleep) rồi tự ngủ lại?",
        "• \"baby_present\": true / false\n"
        "  -> Nếu false (tiếng ồn bên ngoài khi nôi trống): Hủy ngay, không báo phiền.\n"
        "• \"should_alert\": true / false & \"is_real_distress\": true / false\n"
        "  -> Nếu true (khóc thật): BẮN THÔNG BÁO TELEGRAM KÈM ẢNH 4 Ô, bật nhạc ru tự động.\n"
        "  -> Nếu false (ọ ẹ sinh lý): CHẶN BÁO ĐỘNG, ghi nhận vào mục ọ ẹ giấc ngủ, tự động bật êm Tiếng Ồn Trắng (từ 4%) để ru bé ngủ lại mà không đánh thức Ba mẹ.\n"
        "• \"baby_state\": Chuỗi (\"active_rem_sleep\", \"distress_crying\", \"hunger_crying\"...)\n"
        "• \"clinical_advice_vi\": Lời khuyên nhi khoa (ví dụ: Để bé tự ngủ lại / Nên vào kiểm tra bỉm).",
        "BẮN thông báo Telegram khi:\n"
        "1. Đang có bé trong nôi.\n"
        "2. Tiếng khóc liên tục >= 4.5s.\n"
        "3. Gemini thẩm định trả về \"should_alert\": true (Bé khóc ngặt, co quắp tay chân, thức tỉnh hẳn).",
        "CHẶN thông báo khi:\n"
        "1. Bé chỉ nhăn mặt, ọ ẹ ngắn vài giây rồi tự mút tay ngủ tiếp (chuẩn sinh lý giấc ngủ REM theo AAP) -> Gemini trả về \"should_alert\": false.\n"
        "2. Nôi trống không có bé (tiếng tivi, tiếng người lớn nói chuyện bên ngoài).\n"
        "3. Đang trong thời gian Cooldown giữa 2 lần báo khóc (mặc định 60-120s).",
        "• daily_delta_log.json: Lưu số phút khóc (crying_minutes), số lần khóc (crying_count) và số lần ọ ẹ sinh lý (whimper_count).\n"
        "• logs/events.json: Lưu lịch sử tiếng khóc."
    ],
    [
        "6",
        "Phát Hiện Bé Ho & Cảnh Báo Cụm Ho Dồn Dập\n(Cough Detection & Cluster Alert)",
        "Dùng AI YAMNet nhận diện âm thanh tiếng ho đặc trưng của trẻ sơ sinh:\n"
        "• Xác suất ho (cough_probability >= 0.25).\n"
        "• Bộ giám sát Cụm biến động (DailyDeltaTracker) theo dõi số cơn ho trong từng khung giờ (01:00-02:00, 02:00-03:00...).\n"
        "• Nếu phát hiện >= 3 tiếng ho dồn dập trong vòng 30 phút: Đánh giá nguy cơ kích ứng phế quản hoặc trào ngược dạ dày.",
        "• cough_alert_enabled: True / False (Bật/tắt cảnh báo ho)\n"
        "• cough_count: Số nguyên (Tổng số lần ho trong ngày)\n"
        "• has_cluster_anomaly: True / False (Phát hiện cụm ho dồn dập bất thường)",
        "• Tính năng ho chạy phân tích âm học cục bộ theo thời gian thực (đáp ứng tức thì không tốn quota).\n"
        "• Định kỳ vào 07:00 sáng hôm sau, toàn bộ cụm ho được gửi lên Gemini cùng Báo Cáo Sức Khỏe để đối chiếu chuẩn Hội Lồng ngực Anh (BTS) và Hiệp hội Ngực Hoa Kỳ (CHEST).",
        "• Trong báo cáo sáng, Gemini trả về đánh giá y khoa:\n"
        "  + Số lần ho <= 10 lần/ngày rải rác: Đạt chuẩn phản xạ bảo vệ đường thở sinh lý.\n"
        "  + Cụm ho dồn dập: Nhắc nhở nguy cơ trào ngược sữa hoặc nghẹt mũi.",
        "BẮN thông báo Telegram khi:\n"
        "• Phát hiện tiếng ho đơn lẻ (nếu bật chế độ báo ho).\n"
        "• BẮN CẢNH BÁO MỨC ĐỘ CAO (HIGH) khi xuất hiện cụm ho dồn dập >= 3 lần trong 30 phút.",
        "CHẶN thông báo khi:\n"
        "• Nôi trống không có bé.\n"
        "• Đang trong thời gian Cooldown giữa các cảnh báo âm thanh.",
        "• daily_delta_log.json: Lưu cough_count theo từng giờ và tổng ngày.\n"
        "• sleep_data.json: Lưu vào lịch sử sức khỏe 14 ngày."
    ],
    [
        "7",
        "Phân Biệt Sặc Sữa Cấp Cứu vs Trớ Sữa Sinh Lý\n(Choke Hazard vs Happy Spitter)",
        "• Bước 1: YAMNet phát hiện âm thanh nghi ngờ sặc/trớ/nôn ọe (choke_probability >= 0.20).\n"
        "• Bước 2: Chụp ảnh gửi ngay lên Gemini để phân biệt rõ 2 tình trạng y khoa:\n"
        "  + Sặc sữa cấp cứu (Choking): Sữa trào ồ ạt, bé tím tái, ưỡn người, tắc nghẽn đường thở nguy hiểm.\n"
        "  + Trớ sữa sinh lý lành tính (Happy Spitter): Bé chỉ ọc nhẹ khóe miệng, sắc mặt hồng hào, đường thở thông thoáng.",
        "• choke_alert_enabled: True / False (Bật/tắt cảnh báo)\n"
        "• choke_risk_count: Số nguyên (Chỉ đếm số lần sặc sữa cấp cứu thực sự)\n"
        "• spit_up_count: Số nguyên (Số lần trớ sữa sinh lý lành tính - tách biệt hoàn toàn)",
        "• Khi nào gọi: Ngay khi phát hiện âm thanh nghi sặc sữa.\n"
        "• Số lượng hình: 1 tấm ảnh chụp hiện tại của bé.\n"
        "• Câu lệnh hỏi Gemini: Phân biệt rõ đây là Sặc sữa tắc nghẽn đường thở cấp cứu (Choking) hay chỉ là Trớ sữa sinh lý lành tính (Happy Spitter)? Hướng dẫn xử lý sơ cứu tương ứng.",
        "• \"is_dangerous\": true / false\n"
        "  -> Nếu true (Sặc sữa thật): BẮN BÁO ĐỘNG ĐỎ KHẨN CẤP, cộng choke_risk_count.\n"
        "  -> Nếu false (Trớ sữa sinh lý): Chỉ ghi nhận spit_up_count, không hú còi làm phụ huynh hoảng loạn.\n"
        "• \"first_aid_vi\": Hướng dẫn sơ cứu nhi khoa (nghiêng đầu bé sang bên, vỗ lưng nhẹ...).\n"
        "• \"diagnosis_vi\": Lời giải thích tình trạng để gửi Telegram.",
        "BẮN thông báo khẩn cấp (Telegram + Loa Mac + Hướng dẫn sơ cứu) khi:\n"
        "• Gemini xác nhận đúng là Sặc sữa cấp cứu (\"is_dangerous\": true).",
        "CHẶN báo động đỏ khi:\n"
        "• Gemini xác nhận bé chỉ trớ sữa sinh lý lành tính (Happy Spitter) -> Chuyển sang ghi nhận nhật ký êm dịu.\n"
        "• Nôi trống không có bé.",
        "• daily_delta_log.json: Lưu riêng biệt choke_risk_count (chuẩn: 0 lần) và spit_up_count.\n"
        "• logs/events.json: Lưu lịch sử sự kiện."
    ],
    [
        "8",
        "Theo Dõi Chu Kỳ Giấc Ngủ & Cửa Sổ Thức\n(Sleep Cycle & Wake Window Predictor)",
        "Tính toán dựa trên Mật độ vận động cử động (Activity Density) trong cửa sổ 60s:\n"
        "• Nhận diện Ngủ (ASLEEP): Bé nằm yên tĩnh liên tục (vận động < 4.0px, mật độ < 12%) trong 12-18 giây.\n"
        "• Nhận diện Thức (AWAKE): Bé vận động liên tục với mật độ >= 40% trong 90s, hoặc có tiếng khóc thật, hoặc Gemini xác nhận mở mắt.\n"
        "• Phân chia pha ngủ: Tính tỷ lệ Ngủ sâu (NREM) vs Ngủ động (REM/mơ/giật mình Moro sinh lý).\n"
        "• Dự đoán Cửa Sổ Thức (Wake Window): Căn cứ theo tháng tuổi (ví dụ 1 tháng tuổi: 35-90 phút) để đếm ngược nhắc nhở cữ ngủ tiếp theo.",
        "• current_state: \"ASLEEP\" (Đang ngủ) | \"AWAKE\" (Đang thức) | \"OUT\" (Ngoài nôi)\n"
        "• total_sleep_today: Số giây tổng thời gian ngủ trong ngày\n"
        "• total_awake_today: Số giây tổng thời gian thức trong ngày\n"
        "• wake_window_countdown_minutes: Số phút đếm ngược còn lại của cữ thức\n"
        "• deep_sleep_pct / rem_sleep_pct: Phần trăm ngủ sâu / ngủ nông",
        "• Giám sát ngầm: Mỗi khi Gemini audit tracking (audit_local_tracking), Gemini trả về \"is_baby_awake\" để đồng bộ chính xác.\n"
        "• Báo cáo tổng kết 07:00 sáng: Gửi toàn bộ dữ liệu 24h lên Gemini để đối chiếu chuẩn Viện Hàn lâm Nhi khoa Hoa Kỳ (AAP) & AASM.",
        "• \"is_baby_awake\": true / false\n"
        "  -> Đồng bộ trực tiếp vào current_state (\"AWAKE\" hoặc \"ASLEEP\").\n"
        "• Báo cáo 07:00 sáng trả về:\n"
        "  + \"headline_vi\": Tiêu đề tổng kết đêm qua\n"
        "  + \"summary_vi\": Đánh giá chất lượng giấc ngủ đối chiếu chuẩn AAP\n"
        "  + \"schedule_advice_vi\": Lời khuyên điều chỉnh cữ thức/ngủ hôm nay\n"
        "  + \"scientific_citations_vi\": Trích nguồn y khoa chính thống (AAP, WHO).",
        "BẮN thông báo Telegram khi:\n"
        "• Bé thức quá Cửa Sổ Thức tối đa (Over-tired, ví dụ thức quá 90 phút ở trẻ 1 tháng tuổi) -> Nhắc Ba mẹ cho bé vào giấc.\n"
        "• Đúng 07:00 sáng hàng ngày: Tự động gửi và GHIM Báo Cáo Giấc Ngủ & Sức Khỏe 24h lên Telegram.",
        "CHẶN cộng giờ ngủ/thức ảo khi:\n"
        "• Bé không có trong nôi (current_state = \"OUT\") -> Ngừng bấm giờ ngủ/thức của nôi, tránh ghi nhận sai lệch khi bé được bế ra phòng khách.",
        "• sleep_data.json: Lưu toàn bộ cữ ngủ (sessions), lịch sử 14 ngày (daily_history), bảng phân tích AAP.\n"
        "• config.json: Lưu độ tuổi của bé (baby_age_months, baby_birth_date)."
    ],
    [
        "9",
        "Theo Dõi Hướng Quay Đầu Chống Bẹp Đầu Lệch\n(Plagiocephaly Prevention - Chuẩn AAP)",
        "Nhận diện hướng nghiêng của đầu bé qua YuNet và 5 điểm mốc Mắt - Mũi - Tai:\n"
        "• Xác định đầu bé đang: Nghiêng Trái (left), Nghiêng Phải (right) hay Chính Giữa (center).\n"
        "• Tích lũy thời gian bé nghiêng theo từng hướng trong suốt các cữ ngủ của chu kỳ 24h.\n"
        "• Tính tỷ lệ % thời gian quay đầu sang từng bên.",
        "• head_orientation: \"left\" | \"right\" | \"center\"\n"
        "• head_orientation_seconds: {\"left\": giây, \"right\": giây, \"center\": giây}\n"
        "• head_orientation_vi: \"Nghiêng Trái\" | \"Nghiêng Phải\" | \"Chính giữa\"",
        "Gửi số liệu tỷ lệ % nghiêng đầu trong Báo Cáo 07:00 Sáng để Gemini phân tích nguy cơ bẹp đầu tư thế (Plagiocephaly) theo khuyến cáo của AAP.",
        "Gemini trả về lời khuyên trong báo cáo sáng:\n"
        "• Nếu thời gian nghiêng một bên chiếm ưu thế quá 65%: Nhắc Ba mẹ chủ động đổi chiều đặt đầu bé ở cữ ngủ tiếp theo.",
        "Gửi kèm trong Báo Cáo Sức Khỏe 07:00 Sáng ghim trên Telegram.",
        "Chỉ đo khi bé đang trong trạng thái NGỦ (ASLEEP). Khi bé thức hoặc ra ngoài nôi -> Không tích lũy.",
        "• sleep_data.json: Lưu head_orientation_seconds trong ngày."
    ],
    [
        "10",
        "Tự Động Bấm Giờ Tập Nằm Sấp Có Giám Sát\n(Tummy Time Tracker - Chuẩn AAP)",
        "Tự động nhận diện khi thỏa mãn cả 3 yếu tố:\n"
        "1. Bé nằm sấp (Prone).\n"
        "2. Bé đang thức và vận động (smoothed_motion >= 2.5).\n"
        "3. Có Ba mẹ / người lớn ở cạnh giám sát (has_adult = True hoặc vừa ở cạnh < 15s).\n"
        "=> Tự động kích hoạt đồng hồ đếm giây Tummy Time thay vì báo động nguy hiểm.",
        "• tummy_time_active: True / False\n"
        "• tummy_time_seconds: Số thực (Tổng số giây tập nằm sấp trong ngày)\n"
        "• sleep_pose: \"🏋️ Đang tập Tummy Time (Có Ba mẹ giám sát)\"",
        "Gửi tổng số phút tập trong ngày vào Báo Cáo 07:00 Sáng để Gemini đối chiếu mục tiêu vận động thể chất của AAP (10-20 phút/ngày ở trẻ 1 tháng tuổi).",
        "Gemini trả về đánh giá mức độ đạt chuẩn vận động thể chất và gợi ý các bài tập massage, vận động phù hợp.",
        "Hiển thị trực tiếp thời gian tập trên Web Dashboard và tổng kết vào Báo cáo 07:00 sáng.",
        "Ngắt đếm giờ khi bé mệt nằm yên (tránh ngủ quên nằm sấp) hoặc khi người lớn rời đi quá 15s (lúc này chuyển sang chế độ cảnh báo nằm sấp an toàn).",
        "• sleep_data.json: Lưu tummy_time_seconds trong ngày."
    ],
    [
        "11",
        "Nhiếp Ảnh Gia AI Tự Chụp Khoảnh Khắc Đáng Yêu\n(AI Photographer & Smart Auto-Crop)",
        "• Điều kiện Local kích hoạt: Phải thấy rõ khuôn mặt bé (YuNet conf >= 0.65) nằm 100% trong khung nôi, tư thế an toàn, bé không khóc, không bị che mặt, và đã qua thời gian giãn cách (mặc định 12 phút/lần).\n"
        "• Cắt ảnh và tăng cường sáng: Cắt khung chân dung, tự động bù sáng ban đêm (Night Sight / CLAHE) nếu phòng tối, kiểm tra độ nét laplacian_var >= 30.0.",
        "• cute_moments_enabled: True / False (Bật/tắt tính năng)\n"
        "• last_moment_time: Timestamp lần chụp gần nhất\n"
        "• pending_moment_eval: True / False (Đang chờ Gemini chấm điểm)",
        "• Gửi 1 tấm ảnh chân dung của bé lên Gemini.\n"
        "• Câu lệnh (Prompt): Đóng vai trò Giám khảo Nhiếp ảnh & Giám sát Riêng tư:\n"
        "1. Em bé có phải là chủ thể chính trung tâm không?\n"
        "2. Biểu cảm bé có đáng yêu (cười, ngáp, mút tay, ngủ thiên thần) và không bị nhòe mờ không?\n"
        "3. Có vướng người lớn ăn mặc nhạy cảm hoặc đồ vật bừa bộn không? Nếu có thể cắt riêng em bé, hãy trả về tọa độ clean_crop_box.",
        "• \"approved\": true / false (Chỉ lưu vào album khi true, điểm thẩm mỹ score >= 7)\n"
        "• \"clean_crop_box\": [xmin, ymin, xmax, ymax] (Tọa độ cắt bỏ phần người lớn/đồ vật thừa, chỉ giữ lại riêng bé)\n"
        "• \"caption_vi\": Câu chú thích ngọt ngào ấm áp do AI tự sáng tác\n"
        "• \"aesthetic_score\": Điểm thẩm mỹ 1-10.",
        "BẮN ảnh kèm Caption ngọt ngào qua Telegram (nếu bật gửi khoảnh khắc) và lưu vào Album Khoảnh Khắc trên Web.",
        "TỪ CHỐI LƯU ẢNH khi:\n"
        "1. Ảnh không có mặt bé hoặc mặt bé bị tối/mờ nhòe rung lắc.\n"
        "2. Bé đang khóc mếu dữ dội hoặc thay tã.\n"
        "3. Người lớn nằm chiếm trọn khung hình hoặc trang phục không chỉnh tề không thể cắt tách riêng.",
        "• moments/YYYY-MM-DD/: Lưu file ảnh .jpg đã cắt chuẩn.\n"
        "• moments/moments_meta.json: Lưu caption_vi, điểm thẩm mỹ, thời gian chụp."
    ],
    [
        "12",
        "Tự Động Mở Nhạc Ru & Tiếng Ồn Trắng Khi Bé Khóc\n(Auto-Lullaby & Closed-Loop Mic Calibration)",
        "• Kích hoạt tự động khi bé ọ ẹ chuyển cữ hoặc bắt đầu khóc.\n"
        "• Vận hành cơ chế Closed-Loop (Vòng lặp kín): Bắt đầu mở nhạc ở mức rất nhỏ (4%), sau đó đo âm lượng micro thực tế trong phòng để tăng dần âm lượng nhạc ru tương ứng, giúp trấn an bé nhưng không làm chói tai.",
        "• auto_lullaby_on_cry: True / False\n"
        "• is_playing: True / False (Đang phát nhạc)\n"
        "• current_volume: Mức âm lượng loa hiện tại (0.04 -> max_volume)",
        "Không cần gọi Gemini để phát nhạc (chạy cục bộ 100% bằng afplay trên Mac để phản hồi ngay lập tức trong 0.2s).",
        "Không áp dụng.",
        "Tự động phát nhạc qua loa máy Mac khi bé cựa quậy quấy khóc.",
        "Tự động dừng khi bé ngủ yên trở lại hoặc khi Ba mẹ bấm nút Tắt Nhạc trên Web/Telegram.",
        "• Thư mục music/: Chứa các bài nhạc ru không lời và file Tieng_on_trang_White_Noise.wav.\n"
        "• config.json: Lưu bài nhạc được chọn, âm lượng trần tối đa (lullaby_max_volume)."
    ],
    [
        "13",
        "Đàm Thoại 2 Chiều Từ Xa\n(Two-Way Audio Talkback)",
        "Ba mẹ ở ngoài đường (kết nối 4G/5G qua điện thoại) bấm giữ nút Micro trên Web để nói chuyện trực tiếp với bé qua loa máy tính ở nhà.",
        "Không áp dụng biến trạng thái AI (Đây là kênh truyền âm thanh WebRTC / FFmpeg).",
        "Không gọi Gemini (Âm thanh truyền thẳng từ Web xuống loa máy tính qua FFmpeg chuyển đổi định dạng và afplay).",
        "Không áp dụng.",
        "Phát trực tiếp giọng nói của Ba mẹ ra loa máy Mac tại nhà ngay khi bấm gửi.",
        "Chỉ người có mã PIN truy cập hoặc đường dẫn mã hóa mới được quyền nói.",
        "Tệp âm thanh tạm /tmp/talkback_in.webm tự động xóa ngay sau khi phát xong."
    ],
    [
        "14",
        "Kết Nối Camera IP Wifi 360 & Tự Động Xoay Theo Bé\n(ONVIF PTZ & Auto-Tracking)",
        "• Tự động dò tìm cổng điều khiển ONVIF PTZ (80, 2020, 8000, 8899...) khi nhập link RTSP.\n"
        "• Nếu camera có motor xoay: Bật cụm nút điều hướng 4 chiều + nút Home trên Web.\n"
        "• Auto-Tracking: Khi bé di chuyển lệch khỏi trung tâm khung hình > 22%, tự động gửi lệnh ContinuousMove nhích camera bám theo bé.",
        "• ptz_supported: True / False (Camera có motor xoay hay không)\n"
        "• ptz_auto_tracking: True / False (Bật/tắt tự động xoay bám theo bé)\n"
        "• camera_type: \"usb\" | \"rtsp_fixed\" | \"onvif_ptz\"",
        "Không gọi Gemini cho lệnh xoay (lệnh xoay gửi trực tiếp qua giao thức mạng nội bộ SOAP ONVIF để đảm bảo tốc độ xoay tức thì < 50ms).",
        "Không áp dụng.",
        "Gửi lệnh xoay camera khi Ba mẹ bấm nút điều hướng trên Web hoặc khi Auto-Tracking phát hiện bé lệch tâm.",
        "Khóa nút xoay (làm mờ nút) khi camera đang dùng là Webcam USB cố định hoặc camera góc cố định không có motor.",
        "• config.json: Lưu camera_source_type, camera_rtsp_url, ptz_auto_tracking."
    ],
    [
        "15",
        "Xem Camera Từ Xa Qua 4G/5G Không Cần Mở Cổng Modem\n(Cloudflare Quick Tunnel & One-Click Link)",
        "Khởi chạy tiến trình đám mây bảo mật Cloudflare Tunnel tạo đường link HTTPS công khai duy nhất dẫn về máy tính ở nhà mà không cần cấu hình IP tĩnh hay mở cổng modem (NAT Port).",
        "• tunnel_active: True / False\n"
        "• remote_access_url: Chuỗi URL (Ví dụ: https://cam.babyguard.site)",
        "Không gọi Gemini.",
        "Không áp dụng.",
        "Tự động gửi link xem từ xa về Telegram của Ba mẹ mỗi khi khởi động hệ thống.",
        "Chỉ cho phép xem camera khi truy cập qua đường dẫn kèm Access Token mã hóa hoặc đã xác thực mã PIN.",
        "• logs/tunnel.log: Lưu vết kết nối đường hầm đám mây."
    ],
    [
        "16",
        "Sổ Nhật Ký Tăng Trưởng Thể Chất Chuẩn WHO\n(Pediatric Growth & WHO Standards)",
        "Ba mẹ nhập Chiều cao, Cân nặng, Vòng đầu của bé.\n"
        "Hệ thống tự động nội suy đường cong tăng trưởng chuẩn của Tổ chức Y tế Thế giới (WHO) theo đúng số ngày tuổi và giới tính của bé.",
        "• weight_kg / height_cm / head_circ_cm: Số thực\n"
        "• weight_status / length_status: Nhãn đánh giá (\"Nằm trong ngưỡng an toàn chuẩn WHO\"...)\n"
        "• growth_velocity: Tốc độ tăng cân (g/ngày) và tăng chiều cao (cm/tháng)",
        "Gửi số đo lần này đối chiếu với số đo lần trước lên Gemini cùng Bảng chuẩn WHO.",
        "• \"growth_status_badge\": Huy hiệu đánh giá thể trạng\n"
        "• \"velocity_evaluation_vi\": Đánh giá tốc độ tăng cân/chiều cao\n"
        "• \"recommendations_vi\": 3 lời khuyên dinh dưỡng cụ thể (lượng sữa ml/ngày, cữ bú, vitamin D3, tắm nắng...)\n"
        "• \"doctor_quote_vi\": Lời động viên an tâm cho Ba mẹ.",
        "Hiển thị bảng biểu đồ trên Web và gửi phân tích chi tiết vào Telegram khi Ba mẹ lưu số đo mới.",
        "Không áp dụng.",
        "• baby_growth.json: Lưu lịch sử toàn bộ các lần cân đo.\n"
        "• baby_growth_ai.json: Lưu kết quả phân tích dinh dưỡng của Gemini."
    ],
    [
        "17",
        "Sổ Theo Dõi Lịch Tiêm Chủng Quốc Gia & Nhắc Hẹn\n(Vaccine Schedule & Reminder)",
        "Tự động đối chiếu ngày sinh của bé với Danh mục Tiêm chủng Mở rộng Quốc gia & Tiêm chủng Dịch vụ của Bộ Y tế theo từng mốc tuổi (Sơ sinh, 2 tháng, 3 tháng, 4 tháng, 6 tháng, 9 tháng, 12 tháng...).",
        "• vaccine_id: Mã mũi tiêm (lao_bcg, viem_gan_b, 6_trong_1...)\n"
        "• completed: True / False (Đã tiêm hay chưa)\n"
        "• is_overdue: True / False (Đã quá hạn tiêm hay chưa)",
        "Không cần gọi Gemini để tính lịch tiêm (tính toán toán học chuẩn xác theo ngày sinh). Gemini chỉ tham gia tổng hợp cảnh báo mũi tiêm sắp đến hạn vào Báo Cáo 07:00 Sáng.",
        "Đưa thông báo mũi tiêm đến hạn vào đầu tin nhắn Báo Cáo Buổi Sáng trên Telegram.",
        "BẮN thông báo nhắc nhở lên Telegram trước 7 ngày khi bé bước vào mốc tiêm chủng mới hoặc khi có mũi tiêm bị quá hạn.",
        "Tự động tắt nhắc nhở khi Ba mẹ tích chọn \"Đã tiêm\".",
        "• baby_vaccines.json: Lưu danh sách mũi tiêm, trạng thái hoàn thành và ngày tiêm thực tế."
    ],
    [
        "18",
        "1 Ngày 1 Câu Chuyện Ý Nghĩa & Lời Dạy Con\n(Daily Meaningful Story & Parenting Lesson)",
        "Hệ thống lưu trữ tuyển tập các câu chuyện ý nghĩa, bài học nhân cách và lời thủ thỉ ấm áp dành cho con.",
        "• today_story: Dict chứa tiêu đề, nội dung câu chuyện, bài học dạy con và câu thủ thỉ yêu thương",
        "Mỗi buổi sáng, Gemini biên soạn hoặc tuyển chọn câu chuyện phù hợp với từng giai đoạn phát triển của bé.",
        "• \"title\": Tên câu chuyện\n"
        "• \"content\": Nội dung ngắn gọn ấm áp\n"
        "• \"parenting_lesson\": Bài học dạy con nhẹ nhàng\n"
        "• \"baby_talk_prompt\": Câu thủ thỉ mẫu để Ba mẹ nói chuyện với con.",
        "Được ghim trang trọng vào Mục số 5 của Báo Cáo Buổi Sáng gửi lên Telegram lúc 07:00.",
        "Không gửi lặp lại câu chuyện cũ trong vòng 30 ngày.",
        "• sleep_data.json: Lưu câu chuyện hôm nay trong daily_ai_report.\n"
        "• logs/daily_story_history.json: Lưu lịch sử các câu chuyện đã gửi."
    ],
    [
        "19",
        "Bảo Mật 2 Lớp (PIN Code & Link Mã Hóa 1 Chạm)\n(Security Headers OWASP & Access Control)",
        "• Khi ở cùng mạng WiFi nhà: Bấm link truy cập trực tiếp Dashboard.\n"
        "• Khi truy cập từ xa qua link 4G/5G: Hệ thống kiểm tra Access Key bí mật đính kèm trong link hoặc yêu cầu nhập Mã PIN bảo mật 4-6 số.\n"
        "• Tự động đính kèm 7 lớp bảo mật OWASP chặn đứng tấn công web.",
        "• is_request_authenticated: True / False (Yêu cầu hợp lệ hay không)\n"
        "• access_token: Chuỗi mã hóa bí mật",
        "Không gọi Gemini.",
        "Không áp dụng.",
        "Gửi cảnh báo Telegram nếu phát hiện IP lạ cố tình dò mã PIN sai quá 5 lần liên tiếp.",
        "Chặn toàn bộ lệnh xem trộm camera, xoay camera hoặc xóa dữ liệu đối với người lạ không có mật khẩu.",
        "• config.json: Lưu access_token và web_pin_code.\n"
        "• logs/security_audit.log: Lưu nhật ký bảo mật truy cập."
    ],
    [
        "20",
        "Nút 'Xác Nhận Bé Đã Rời Nôi' Khóa Cảnh Báo Nôi Trống\n(Manual Baby Out-of-Crib Silence)",
        "Nút bấm một chạm có sẵn trên cả màn hình Web và bàn phím tương tác của Telegram Bot:\n"
        "• Khi Ba mẹ bế bé ra ngoài chơi hoặc tắm rửa: Bấm nút này để chủ động báo cho hệ thống biết bé đã rời nôi.",
        "• baby_out_of_crib_confirmed: True / False\n"
        "• sleep_pose: \"Ngoài giường (Đã xác nhận)\"\n"
        "• baby_status: \"Ba mẹ xác nhận bé đã rời nôi • Chờ bé vào lại\"\n"
        "• breathing_bpm: 0.0",
        "Không cần gọi Gemini khi bấm nút (xử lý tức thì tại máy Local).",
        "Không áp dụng.",
        "Gửi tin nhắn xác nhận trên Telegram: \"Đã tạm dừng các cảnh báo nôi. Hệ thống sẽ tự động bật lại khi bé được đặt vào nôi.\"",
        "Khóa 100% các cảnh báo: Che mặt, Lăn mép nôi, Ngưng thở, Nằm sấp và ĐƯA NHỊP THỞ VỀ 0.0 cho đến khi camera thấy rõ mặt hoặc khung xương bé được đặt trở lại vào nôi.",
        "• Trạng thái được duy trì trong bộ nhớ VisionTracker và SleepTracker."
    ]
]

for r_idx, row_data in enumerate(features, start=2):
    ws.append(row_data)
    ws.row_dimensions[r_idx].height = 210
    fill_color = "F8FAFC" if r_idx % 2 == 0 else "FFFFFF"
    row_fill = PatternFill(start_color=fill_color, end_color=fill_color, fill_type="solid")
    for c_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=r_idx, column=c_idx)
        cell.fill = row_fill
        cell.border = thin_border
        if c_idx == 1:
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.font = Font(name="Arial", size=11, bold=True)
        elif c_idx == 2:
            cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
            cell.font = Font(name="Arial", size=10, bold=True, color="0F172A")
        else:
            cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
            cell.font = Font(name="Arial", size=10, color="1E293B")

col_widths = [6, 26, 42, 36, 44, 44, 38, 38, 32]
for i, w in enumerate(col_widths, start=1):
    col_letter = openpyxl.utils.get_column_letter(i)
    ws.column_dimensions[col_letter].width = w

ws.freeze_panes = "C2"
out_path = "/Volumes/SSD/WORK/baby_monitor/BabyGuard_Full_Features_Specification.xlsx"
wb.save(out_path)
print("SUCCESS:", out_path)
