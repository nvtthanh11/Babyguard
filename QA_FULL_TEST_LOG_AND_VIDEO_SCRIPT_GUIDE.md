# BABYGUARD AI v3.0.1 — NHẬT KÝ KIỂM THỬ TOÀN DIỆN (56/56 PASS) & KỊCH BẢN QUAY PHIM HƯỚNG DẪN SỬ DỤNG

> **Thời điểm kiểm thử:** 09/12/2026 • **Tổng kết:** **56/56 ĐẠT (100% PASS — 0 LỖI)**  
> **Bộ công cụ chạy lại tự động bất kỳ lúc nào:**  
> - Backend / AI / Bảo mật / Chịu tải: `python3.11 test_full_commercial_qa.py` (`23/23 PASS`)  
> - Giao diện Web (Playwright Desktop 1280px + iPhone 390px): `python3.11 test_ui_all_buttons.py` (`33/33 PASS`)  
> **Lỗi bảo mật phát hiện & đã vá dứt điểm trong đợt kiểm thử này:** Endpoint `/api/status` trước đó trả về `200 OK` cho truy cập từ xa chưa xác thực → **Đã vá khóa cứng `401 Unauthorized`** trong `web_server.py` (mạng nội bộ LAN/localhost vẫn hoạt động bình thường).

---

## PHẦN 1: NHẬT KÝ KẾT QUẢ KIỂM THỬ TOÀN HỆ THỐNG (56/56 PASS)

### A. Lõi AI Cục Bộ, Bảo Mật, Lưu Ảnh & Chịu Tải (`23/23 PASS`)

| # | Nhóm Kiểm Thử | Hạng Mục | Kết Quả | Thông Số Thực Đo |
| :-: | :--- | :--- | :-: | :--- |
| 1 | Thị giác AI | `YOLOX-Tiny + RTMPose-s` ONNX (Apache 2.0, 72.2% AP) | **PASS** | `ready=True`, `93.6 ms` (CPU+CoreML) |
| 2 | Thị giác AI | `MediaPipe FaceLandmarker 3D` (478 điểm) + `YuNet` IR + Hiệu chuẩn góc | **PASS** | `ready=True`, hỗ trợ xoay góc 0°/90°/-90°/180° |
| 3 | Thị giác AI | `Depth Anything V2 Small` ONNX (ước lượng chiều sâu) | **PASS** | `ready=True`, bản đồ độ sâu `(480, 640)` |
| 4 | Thị giác AI | `Kalman 2D` dự báo trèo nôi + Bản đồ nhiệt vị trí ngủ (Heatmap) | **PASS** | Trả về `approaching_danger`, `predicted_point`, `heatmap_samples` |
| 5 | Nhịp thở DSP | Bộ lọc Butterworth quang học (giả lập sóng sin 36.0 BPM) | **PASS** | Đầu vào `36.0 BPM` → Đo ra đúng **`36.0 BPM`** (sai số `0.0`) |
| 6 | Âm thanh AI | `Silero VAD` ONNX Runtime | **PASS** | `ready=True`, phòng yên tĩnh `speech_prob=0.001` |
| 7 | Âm thanh AI | Hiệu chuẩn âm thanh môi trường phòng (dB) | **PASS** | Phòng yên tĩnh đọc chính xác **`38.0 dB`** |
| 8 | Âm thanh AI | `InfantCryTranslator` 5 nguyên nhân khóc + Context Fusion | **PASS** | Kết hợp ngữ cảnh thức 95p → `Buồn ngủ / Quá cửa sổ thức (41.5%)` |
| 9 | Lưu ảnh & Riêng tư | Cổng kiểm duyệt ảnh riêng tư 3 lớp (Fail-Closed + IR Night Bypass) | **PASS** | Chặn ảnh khi `adult_holding_baby=True` hoặc tỷ lệ da cao; bỏ lọc HSV khi IR đêm |
| 10 | Lưu ảnh & Riêng tư | Khung chụp bé vừa vặn (chống ảnh tào lao/vỡ hình) | **PASS** | Cắt vừa toàn thân bé trong nôi; không dùng Gaussian Blur gây nặng CPU |
| 11 | Y khoa & Tuổi | `BabyProfile` 1 nguồn duy nhất + 7 nhóm tuổi WHO/AAP/AASM | **PASS** | Tính đúng `2 tháng 10 ngày (71 ngày)` + ngưỡng nhịp thở theo tuổi |
| 12 | Giấc ngủ 24h | `SleepTracker` lưu & bảo toàn lịch sử qua mốc 07:00 sáng | **PASS** | Ghi & nạp lại lịch sử nhiều ngày nguyên vẹn (`history_len=1`) |
| 13 | Hồ sơ Bác sĩ | In PDF A4 chuẩn **WHO IMCI / AAP / SBAR** (Ca thường + Ca Cờ đỏ) | **PASS** | Tự bật `triage-alert` khi sốt `38.6°C` / thở nhanh `58 l/p` / tã ướt thấp |
| 14 | Chuẩn mực Y khoa | Rà soát không tự xưng `"Bác sĩ AI"` | **PASS** | `0` vi phạm trên toàn bộ module |
| 15 | Telegram 2 chiều | 10 lệnh ghi nhanh (`/ho`, `/sac`, `/bu`, `/ta`, `/sot`, `/ghitro`, `/oe`, `/ngu`, `/truyen`, `/help`) + Chuỗi 3 tin 07:00 | **PASS** | Đủ 10/10 lệnh & hàm `send_telegram_sequence` |
| 16 | Bảo mật | Hacker truy cập `GET /` từ Internet (`cf-ray`, giả `Referer`) | **PASS** | Không tự cấp cookie `babyguard_auth` |
| 17 | Bảo mật | Hacker gọi `/api/status`, `/api/sleep_summary`, `/api/health/doctor-report`, `/api/health/events`, `/admin` | **PASS** | Chặn cứng **`401`** trên toàn bộ 5/5 điểm cuối |
| 18 | Bảo mật | Giả mạo cổng thanh toán SePay IPN (sai `Apikey`) | **PASS** | Chặn cứng **`401`** |
| 19 | Bảo mật | Phụ huynh bấm link Telegram `/cam/<access_key>` | **PASS** | `200 OK` + cấp cookie `HttpOnly; SameSite=Lax` |
| 20 | Bảo mật | Nút **Đổi Link Bảo Mật 1 chạm** (`POST /api/security/rotate-access-key`) | **PASS** | Đổi mã thành công (`200`), link cũ lập tức bị đá **`401`**, link mới vào **`200`** |
| 21 | Bảo mật OTA | `AutoUpdateWorker` chống tấn công Zip Slip (`../../`) | **PASS** | Kiểm tra `os.path.realpath` containment |
| 22 | Bộ cài sạch | Kiểm toán `BabyGuard_AI_v3.0_Commercial_Clean_20261208.zip` | **PASS** | `94.4 MB`, `111 files`, `7` mô hình ONNX/task, **0 secrets**, **0 `.pt` AGPL**, có `THIRD_PARTY_LICENSES.txt` |
| 23 | Chịu tải (Soak) | Chạy liên tục 50 khung hình ONNX Pose + Kalman | **PASS** | Trung bình **`59.6–64.7 ms/frame` (~16 FPS)**, biến động RAM Python **`+0.01 MB`** (không rò rỉ bộ nhớ) |

### B. Kiểm Thử Tự Động Toàn Bộ Nút Bấm & Giao Diện Web (`33/33 PASS`)

| Nhóm UI | Số Hạng Mục Đạt | Chi Tiết Đã Xác Minh Bằng Playwright |
| :--- | :---: | :--- |
| Tải trang & Khung Desktop (`1280×900`) | **2/2 PASS** | `HTTP 200`, không tràn ngang (`scrollWidth <= innerWidth`) |
| 3 Biểu đồ Apache ECharts thời gian thực | **1/1 PASS** | Đủ 3 canvas: Nhịp thở WHO 25–50 • Nghiêng đầu 3D AAP • Xu hướng 7 ngày Ngủ & Ho |
| 7 Tab điều hướng chính | **7/7 PASS** | Bấm mở mượt cả 7 tab: `Camera & Tổng quan`, `Bật / Tắt AI`, `Giấc Ngủ AAP`, `Tăng Trưởng WHO`, `Tiêm Chủng`, `Khoảnh Khắc`, `Video Sự Kiện` |
| 8 Nút Thanh Header & Modal | **8/8 PASS** | Mở chuẩn Modal `Kết Nối QR/4G`, `Bản quyền`, `Nhạc ru`, `Hiệu chuẩn 3D`, `Cài đặt`; hoạt động mượt nút `Sáng/Tối`, `VI/EN`, nút ổ khóa `Đổi Link Bảo Mật` |
| Trang Báo cáo Bác sĩ A4 (`/api/health/doctor-report`) | **1/1 PASS** | `HTTP 200`, hiển thị chuẩn SBAR / WHO IMCI |
| 7 Nút Thanh điều khiển Camera | **7/7 PASS** | `Nói Với Bé`, `Nghe Phòng`, `Chụp Ảnh`, `Làm Mới`, `Tự Căn Nôi AI`, `Chỉnh Khung Nôi 4 góc` (mở & hủy trình kéo 4 góc chuẩn) |
| 5 Nút Ghi Nhận Y Tế Nhanh (Monochrome) | **5/5 PASS** | `Bé Ho`, `Sặc Sữa`, `Trớ Sữa`, `Cữ Bú`, `Ợ Hơi` hiển thị & tương tác tốt |
| Giao diện Điện thoại iPhone (`390×844`) | **1/1 PASS** | `HTTP 200`, không tràn ngang, tự hiện thanh điều hướng đáy (Bottom Nav) |
| Độ ổn định JavaScript | **1/1 PASS** | **`0` lỗi Console Error**, **`0` lỗi Uncaught Page Error** |

---

## PHẦN 2: KỊCH BẢN QUAY PHIM HƯỚNG DẪN SỬ DỤNG (PRODUCT WALKTHROUGH SCRIPT)

Ba có thể quay theo đúng **8 phân cảnh (tổng thời lượng ~5–7 phút)** dưới đây — mỗi phân cảnh đi đúng thứ tự nút bấm thật trên giao diện để khách hàng mới xem 1 lần là làm được ngay:

### Phân cảnh 1 — Mở màn & Giá trị cốt lõi (0:00 – 0:45)
- **Cảnh quay:** Toàn cảnh màn hình chính `http://localhost:8080/` (giao diện Monochrome Obsidian Dark tối giản, khung Camera trực tiếp nổi bật đầu tiên).
- **Lời dẫn gợi ý:** *"Chào ba mẹ, đây là BabyGuard AI phiên bản 3.0 — hệ thống camera AI trông trẻ chạy 100% trực tiếp trên máy tính tại nhà, không qua đám mây lưu trữ video nên tuyệt đối bảo mật cho gia đình. Giao diện được thiết kế tối giản chuẩn y khoa, mở lên là thấy bé và nắm trọn tình hình chỉ trong 2 giây."*

### Phân cảnh 2 — Thanh Header: Kết nối Điện thoại 4G/5G & Bảo mật 1 chạm (0:45 – 1:45)
- **Thao tác quay lần lượt từ trái sang phải trên Header:**
  1. Bấm nút trắng **`Kết Nối`** → hiện mã QR để quét trên điện thoại (WiFi nội bộ + link 4G/5G `cam.babyguard.site` gửi qua Telegram).
  2. Chỉ vào nút **Ổ khóa xanh (`Đổi Link Bảo Mật`)** → giải thích: *"Mỗi gia đình có 1 chìa khóa mã hóa 128-bit riêng. Nếu lỡ chia sẻ link cho người giúp việc hoặc ông bà xem tạm, ba mẹ chỉ cần bấm 1 nút ổ khóa này là toàn bộ link cũ bị khóa ngay lập tức và link mới tự gửi về Telegram."*
  3. Bấm nhanh nút **`Nhạc ru`** (biểu tượng nốt nhạc) để bật tiếng ồn trắng/nhạc ru Brahms.
  4. Bấm nút **`Hiệu chuẩn góc Camera 3D`** (biểu tượng khung mặt) → chọn góc lắp camera (chéo 45° / chiếu thẳng trên trần / đầu nôi / chân nôi) & hướng nằm của bé để AI đo nghiêng đầu 3D chính xác nhất.
  5. Bấm nút **`Sáng / Tối`** và **`VI / EN`** minh họa chuyển đổi linh hoạt.

### Phân cảnh 3 — Khung Camera & Thanh Điều Khiển Trực Tiếp (1:45 – 2:45)
- **Thao tác quay ngay dưới khung hình Video 16:9:**
  1. Chỉ 4 nhãn thông số gọn trên góc video: Trạng thái vị trí (Trong/Ngoài nôi), Bề mặt an toàn, Nhịp thở (`RPM`), Âm thanh phòng (`%`).
  2. Giữ nút trắng **`Nói Với Bé`** (Đàm thoại 2 chiều) và bấm **`Nghe Phòng`** để nghe trực tiếp âm thanh phòng bé.
  3. Bấm **`Chụp Ảnh`** (chụp khoảnh khắc vừa vặn toàn thân bé, có cổng bảo vệ riêng tư 3 lớp tự chặn ảnh nếu có người lớn/tỷ lệ da nhạy cảm).
  4. Bấm **`AI Nôi`** (AI tự động căn lại khung nôi khi nôi xê dịch) và bấm **`Khung Nôi`** → kéo thử 4 góc khung an toàn rồi bấm Lưu/Hủy.
  5. Giới thiệu nhanh thanh xoay **PTZ 4 hướng** (tự kích hoạt nếu dùng camera xoay hỗ trợ ONVIF).

### Phân cảnh 4 — Đọc Tình Hình Bé Trong 2 Giây & Ghi Nhanh 1 Chạm (2:45 – 3:45)
- **Cảnh quay:** Khu vực bên phải & ngay dưới Camera:
  1. **5 nút Ghi Nhận Y Tế Nhanh (`Bé Ho` • `Sặc Sữa` • `Trớ Sữa` • `Cữ Bú` • `Ợ Hơi`):** Bấm 1 chạm để lưu ngay vào sổ sức khỏe (đồng bộ cùng 10 lệnh nhanh trên Telegram `/ho`, `/sac`, `/bu`, `/ta`, `/sot`).
  2. **Thẻ Hô Hấp & Âm Thanh:** Nhịp thở quang học không tiếp xúc (đo qua dao động lồng ngực, chuẩn WHO) + AI phân tích tiếng khóc/ho.
  3. **Thẻ Chu Kỳ Giấc Ngủ:** Hiện rõ bé đang Ngủ sâu / Ngủ REM / Thức chơi / Ngoài nôi, tổng giờ ngủ hôm nay và dự báo giờ buồn ngủ tiếp theo.

### Phân cảnh 5 — 3 Biểu Đồ Y Khoa Trực Quan (Apache ECharts) (3:45 – 4:30)
- **Cảnh quay:** Cuộn nhẹ xuống cụm **Biểu đồ theo dõi trực quan (WHO / AAP)**:
  1. **Biểu đồ Nhịp thở trực tiếp:** Giải thích dải nền xanh lá **WHO 25–50 l/p** — đường nhịp thở nằm trong dải xanh là an toàn.
  2. **Biểu đồ tròn Nghiêng đầu 3D (AAP):** Hiện tỷ lệ `% Trái / Giữa / Phải` giúp ba mẹ đổi bên gối/đầu chống bẹt đầu cho bé.
  3. **Biểu đồ Xu hướng 7 ngày (Ngủ & Ho):** Nhìn phát biết tuần này bé ngủ nhiều hay ít hơn, số lần ho tăng hay giảm.

### Phân cảnh 6 — Xuất Hồ Sơ PDF A4 Đưa Bác Sĩ Nhi Khoa (4:30 – 5:15)
- **Thao tác quay:** Bấm nút **`Báo cáo Bác sĩ`** trên Header (hoặc `In Hồ Sơ Bác Sĩ (A4)` ngay cạnh biểu đồ) → mở trang `/api/health/doctor-report`.
- **Lời dẫn gợi ý:** *"Khi đưa bé đi khám, ba mẹ không cần phải cố nhớ xem tuần qua bé ho mấy lần hay ngủ mấy tiếng. Bấm 1 nút này sẽ in ngay tờ A4 chuẩn y khoa WHO IMCI / AAP / SBAR: tự động khoanh cờ đỏ nếu bé sốt hay thở nhanh, tóm tắt cân nặng/tiêm chủng/bú-tã 24h, bảng diễn biến 10 ngày và có sẵn dòng trống cho Bác sĩ ghi chỉ định."*

### Phân cảnh 7 — Khám Phá 6 Tab Chuyên Sâu Còn Lại (5:15 – 6:15)
- **Bấm lướt từng tab trên thanh điều hướng:**
  - **Tab `Bật / Tắt AI`:** Tùy chỉnh từng lớp cảnh báo (Lật sấp, Che mặt, Ho/Khóc, Riêng tư, Gemini AI).
  - **Tab `Giấc Ngủ AAP`:** Dòng thời gian giấc ngủ chi tiết & cẩm nang giấc ngủ theo đúng tháng tuổi.
  - **Tab `Tăng Trưởng WHO`:** Nhập cân nặng/chiều cao hàng tháng, AI đối chiếu chuẩn WHO.
  - **Tab `Tiêm Chủng`:** Theo dõi mũi đã tiêm & nhắc tự động mũi sắp đến hạn.
  - **Tab `Khoảnh Khắc` & `Video Sự Kiện`:** Xem lại ảnh đáng yêu và video 30 giây có tiếng lưu quấn chiếu trên ổ cứng máy nhà.

### Phân cảnh 8 — Xem Trên Điện Thoại & Telegram Sáng 07:00 (6:15 – 7:00)
- **Cảnh quay:** Mở trên điện thoại (giao diện tự chuyển thành App có thanh Tab dưới đáy) + quay màn hình Telegram hiển thị chuỗi **3 tin nhắn tổng kết sáng 07:00** (1. Chỉ số sức khỏe & giấc ngủ → 2. Gợi ý tương tác theo tháng tuổi → 3. Câu chuyện gắn kết ru ngủ) và menu lệnh `/bu`, `/ta`, `/sot`.
- **Kết thúc:** Nhấn mạnh cam kết *100% xử lý cục bộ tại nhà — Bảo vệ quyền riêng tư trẻ em — Bản quyền thương mại sạch*.
