# BABYGUARD AI v3.0 — HỒ SƠ ĐẦY ĐỦ TÍNH NĂNG, BẢO MẬT, QUYỀN RIÊNG TƯ & BẢN QUYỀN THƯƠNG MẠI

> **Phiên bản tài liệu:** v3.0 Commercial Release Candidate (Cập nhật ngày 08/12/2026)  
> **Phạm vi áp dụng:** Phân phối thương mại B2C (Windows / macOS / Linux) & Chuyển giao công nghệ B2B  
> **Tên miền chính thức:** `https://babyguard.site` (Trang giới thiệu & tải bộ cài) • `https://cam.babyguard.site` (Cổng xem từ xa qua Cloudflare Tunnel)

---

## 1. TRẠNG THÁI TRIỂN KHAI HIỆN TẠI (CỤC BỘ VS HỆ THỐNG PUBLIC)

- **Trên máy phát triển cục bộ (`/Volumes/SSD/WORK/baby_monitor`, nhánh `main`):** Đã hoàn thiện, kiểm thử tự động (17/17 bài test bảo mật & chức năng đạt) và lưu sạch **15 commit** nâng cấp v3.0 (mới nhất: `d446bbe`).
- **Trên hệ thống Public (`GitHub origin/main`, `babyguard.site`, OTA `version.json`):** **Chưa đẩy lên** (vẫn đang giữ bản `v2.1.0` và bộ cài cũ ngày 15/11 trong `docs/download/`) để chờ phê duyệt cuối cùng trước khi phát hành chính thức.
- **Các bước để xuất bản chính thức lên hệ thống:**
  1. Chạy lại `build_clean_release.py` để đóng gói file ZIP thương mại v3.0 sạch mới nhất (đã gồm giao diện Monochrome Obsidian + PDF SBAR).
  2. Thay thế các file cài đặt cũ trong `docs/download/*.zip` bằng bộ cài sạch v3.0 (loại bỏ hoàn toàn mọi file cấu hình/bí mật cũ).
  3. Cập nhật `version.json` lên `3.0.0`, cập nhật trang bán hàng `docs/index.html` và `git push origin main`.

---

## 2. DANH MỤC ĐẦY ĐỦ TÍNH NĂNG HỆ THỐNG BABYGUARD AI v3.0

### 2.1. Lõi Thị Giác AI Cục Bộ (100% Edge Vision — ONNX Runtime)
Chạy trực tiếp trên CPU máy tính phổ thông (Windows 10/11 i3/i5 4–8GB RAM, macOS, Linux), không yêu cầu GPU rời:
- **Nhận diện Tư thế & An toàn Nôi (`YOLOX-Tiny` + `RTMPose-s` ONNX, 72.2% COCO AP):**
  - Phát hiện tư thế nằm ngửa, nằm nghiêng, **lật sấp nguy hiểm** (nguy cơ SIDS), che mặt/trùm chăn, trèo ra khỏi vùng an toàn.
  - Theo dõi **Cột mốc Vận động (Motor Milestones)** và thời gian tập nằm sấp **Tummy Time**.
- **Phân tích Khuôn mặt 3D & Góc Nghiêng Đầu (`MediaPipe FaceLandmarker` 478 điểm + 52 ARKit Blendshapes + `YuNet ONNX` hỗ trợ ban đêm hồng ngoại):**
  - Đo góc nghiêng đầu 3D (Trái / Giữa / Phải %) theo khuyến nghị phòng chống bẹt đầu của **AAP (American Academy of Pediatrics)**.
  - Tự động bù góc lắp đặt camera (`mount_preset`, `spine_angle`, `neutral_yaw_deg`) thông qua công cụ **Hiệu chuẩn góc Camera 3D**.
  - Nhận diện biểu cảm (ngáp buồn ngủ, mỉm cười, nhăn mặt khó chịu) và mở mắt/nhắm mắt.
  - Hỗ trợ chế độ **hồng ngoại ban đêm (IR Monochrome)** — tự động bỏ qua bộ lọc màu da HSV khi thiếu sáng.
- **Đo Nhịp Thở Quang Học Không Tiếp Xúc (Contactless Optical Breathing DSP):**
  - Tách dao động vi mô vùng lồng ngực bằng bộ lọc thông dải Butterworth (25–75 nhịp/phút), xử lý cân bằng sáng CLAHE trước bước DSP, đối chiếu ngưỡng an toàn theo đúng tháng tuổi (**WHO / AASM**).
- **Ước lượng Chiều sâu (`Depth Anything V2 Small ONNX`) & Dự báo Quỹ đạo (`2D Kalman Trajectory Tracker`):**
  - Dự báo sớm nguy cơ bé di chuyển tới mép nôi/vùng nguy hiểm.
  - Ghi nhận **Bản đồ nhiệt vị trí ngủ (Sleep Heatmap)**.
- **Khung Nôi An Toàn Thông Minh:** Tự động căn chỉnh khung nôi khi nôi xê dịch + cho phép phụ huynh kéo tay 4 góc khung trên điện thoại/máy tính.

### 2.2. Lõi Âm Thanh AI Cục Bộ (100% Edge Audio — ONNX Runtime)
- **Lọc Giọng & Tiếng Ồn (`Silero VAD ONNX`) + Phân loại Âm thanh (`YAMNet ONNX Runtime`):**
  - Phát hiện tức thì tiếng **khóc, ho, sặc/trớ, ọ ẹ sinh lý REM** (tự động phân biệt ọ ẹ REM ngắn để tránh báo động giả lúc nửa đêm).
  - Đo cường độ âm thanh phòng theo chuẩn **dB thực tế** (38–44 dB cho phòng yên tĩnh).
- **Bộ Phân Loại 5 Nguyên Nhân Tiếng Khóc (Cry Translator + Context Fusion):**
  - Kết hợp đặc trưng âm học với ngữ cảnh gần nhất (cữ bú, thời gian thức, nhiệt độ/tã) để gợi ý nguyên nhân: *Đói • Buồn ngủ • Khó chịu/Tã • Đau bụng/Ợ hơi • Cần bế ẵm*.
- **Dỗ Bé Tự Động & Đàm Thoại 2 Chiều:**
  - Nói chuyện trực tiếp từ điện thoại về phòng bé (Intercom 2 chiều).
  - Tự động hoặc thủ công phát **Nhạc ru / Tiếng ồn trắng (White Noise / Brahms Lullaby)**.

### 2.3. Hệ Sinh Thái Theo Dõi Nhi Khoa & Gắn Kết Gia Đình
- **Hồ sơ Tuổi Chính Xác Một Nguồn Duy Nhất (`baby_profile.py`):**
  - Tính chính xác tháng + ngày tuổi; tự động ánh xạ sang **7 nhóm tuổi lâm sàng** theo chuẩn **WHO, AAP, AASM, BTS, CHEST, AHA**.
  - **Cam kết chuẩn mực:** Hệ thống tuyệt đối không tự xưng là *"Bác sĩ AI"* hay thay thế chẩn đoán y khoa.
- **Theo Dõi Giấc Ngủ Chuẩn AAP/AASM (Chu kỳ 24h neo 07:00 sáng):**
  - Phân tách Ngủ sâu / Ngủ REM / Thức chơi / Ngoài nôi; bảo toàn toàn bộ dữ liệu lịch sử khi chuyển ngày lúc 07:00 sáng.
- **Sổ Đo Tăng Trưởng WHO & Sổ Tiêm Chủng:**
  - Đối chiếu cân nặng/chiều cao theo chuẩn WHO; nhắc lịch đo định kỳ và nhắc các mũi tiêm chủng đến hạn.
- **Phân Tích Dọc (`pediatric_insights.py`):**
  - Theo dõi tuần phát triển **Wonder Weeks**, phát hiện bất thường xu hướng **7 ngày** (giảm giờ ngủ bất thường, tăng tần suất ho).
- **Hồ Sơ Khám Nhi Khoa 1 Trang A4 Chuẩn Y Khoa (`/api/health/doctor-report`):**
  - Thiết kế chuyên biệt dành cho **Bác sĩ Nhi khoa** theo cấu trúc **WHO IMCI / AAP Bright Futures / SBAR**:
    1. Thanh sàng lọc cờ đỏ cấp tính theo đúng tháng tuổi (WHO IMCI: thở nhanh, sốt ≥ 38.0°C, tã ướt < 4–6/24h, xu hướng ho bất thường).
    2. 4 khối dữ liệu lâm sàng: Nhân trắc WHO • Hô hấp & Thân nhiệt • Dinh dưỡng & Bài tiết 24h (Intake/Output) • Tiêm chủng.
    3. Bảng diễn biến dọc 10 ngày gần nhất (Giấc ngủ, Nhịp thở TB, Ho, Sặc/Trớ, Nghiêng đầu 3D, Tummy Time).
    4. Khung **Ghi chú đánh giá & Chỉ định của Bác sĩ Nhi khoa** (in trắng đen sạch sẽ, không emoji).
- **1 Ngày 1 Câu Chuyện Gắn Kết:**
  - Sinh câu chuyện ru ngủ 350–550 từ kèm tâm lý lứa tuổi và lời thủ thỉ yêu thương bên nôi.

### 2.4. Telegram Bot 2 Chiều & Thông Báo Thông Minh
- **Chuỗi Báo Cáo Sáng 07:00 Gồm 3 Tin Nhắn Tách Bạch (chống quá tải & chống lỗi giới hạn 4096 ký tự):**
  1. Tổng hợp tình hình bé + toàn bộ chỉ số v3.0 (Giấc ngủ, Nhịp thở, Ho/Sặc, Nghiêng đầu 3D, Tummy Time, Wonder Weeks, Xu hướng 7 ngày).
  2. Hướng dẫn tương tác & chăm sóc trong ngày theo đúng tháng tuổi.
  3. Câu chuyện gắn kết + Góc tâm lý lứa tuổi.
- **10 Lệnh Ghi Nhanh 1 Chạm (Slash Commands + Menu `setMyCommands`):** `/ho`, `/sac`, `/bu`, `/ta`, `/sot`, `/ghitro`, `/oe`, `/ngu`, `/truyen`, `/help` — đồng bộ trực tiếp vào sổ sức khỏe và Hồ sơ PDF Bác sĩ.

### 2.5. Giao Diện Web Thương Mại (`shadcn/ui` Monochrome Obsidian Dark)
- **Thiết kế tối giản cao cấp:** Nền Obsidian `#09090B` / `#111114`, viền 1px `#27272A`, 100% icon vector `Lucide` 1.5px, không emoji màu mè, dịu mắt ban đêm.
- **Bố cục ưu tiên Camera & 1-Glance:** Mở ra thấy ngay Camera trực tiếp 16:9 sạch sẽ, thanh điều khiển gọn (Đàm thoại • Nghe phòng • Chụp ảnh • Làm mới • Toàn màn hình • AI Căn nôi • Khung nôi • PTZ ONVIF), 5 nút Ghi nhận y tế nhanh đơn sắc, và **3 Biểu đồ Apache ECharts thời gian thực** (*Nhịp thở WHO 25–50 • Nghiêng đầu 3D AAP • Xu hướng 7 ngày Ngủ & Ho*).
- **Responsive Mobile-First:** Tự động chuyển thành giao diện App với thanh điều hướng đáy trên điện thoại.

---

## 3. KIẾN TRÚC BẢO MẬT ĐA LỚP (SECURITY ARCHITECTURE)

Toàn bộ các lỗ hổng nghiêm trọng (P0) đã được kiểm toán và vá triệt để, đạt **17/17 bài kiểm thử bảo mật tự động**:

| Lớp Bảo Mật | Cơ Chế Triển Khai Thực Tế | Rủi Ro Được Ngăn Chặn |
| :--- | :--- | :--- |
| **1. Khóa Truy Cập Từ Xa 128-bit** | Mỗi máy khách tự sinh 1 mã `access_key` ngẫu nhiên duy nhất (`bg_<32 ký tự hex>`). Link Telegram có dạng `https://cam.babyguard.site/cam/<access_key>`. So sánh bằng `hmac.compare_digest`. | Chặn tuyệt đối người lạ dò link hoặc truy cập chéo giữa các khách hàng. |
| **2. Chặn Cứng Truy Cập Công Cộng** | Truy cập trực tiếp `GET /` từ Internet (qua Cloudflare header `cf-ray`, `cf-connecting-ip`, `x-forwarded-for`) **không bao giờ tự cấp cookie**. Đã gỡ bỏ hoàn toàn cơ chế tin cậy `Referer`. Bảo vệ toàn bộ `/video_feed`, `/admin`, và 25+ API y tế/video/nhật ký (trả về `401 Unauthorized`). | Chặn xem lén camera, đánh cắp hồ sơ y tế/nhật ký trẻ em từ bên ngoài. |
| **3. Cookie Phiên An Toàn** | Cookie `babyguard_auth` gắn cờ `HttpOnly=True`, `SameSite=Lax`. | Chống đánh cắp phiên đăng nhập qua XSS và chống tấn công CSRF. |
| **4. Thu Hồi Link 1 Chạm (Key Rotation)** | Nút ổ khóa trên thanh tiêu đề gọi `POST /api/security/rotate-access-key` (yêu cầu đã xác thực): sinh mã 128-bit mới, vô hiệu hóa ngay lập tức mọi link/thiết bị từng chia sẻ trước đó và tự gửi link mới về Telegram gia đình. | Xử lý tức thì khi lỡ chia sẻ link cho người khác hoặc đổi người trông trẻ. |
| **5. Bảo Mật Cổng Thanh Toán SePay** | Endpoint `/api/sepay/ipn` xác thực bắt buộc chữ ký `Authorization: Apikey <secret>` bằng so sánh hằng thời gian (`hmac.compare_digest`). | Chống giả mạo giao dịch kích hoạt bản quyền trái phép. |
| **6. Chống Tấn Công OTA Zip Slip** | `auto_updater.py` kiểm tra `os.path.realpath` của mọi đường dẫn tệp bên trong gói cập nhật trước khi giải nén, từ chối mọi đường dẫn thoát khỏi thư mục ứng dụng. | Chống ghi đè tệp hệ thống tùy ý qua gói cập nhật giả mạo. |
| **7. Đóng Gói Thương Mại Sạch** | Script `build_clean_release.py` tự động loại trừ 100% tệp bí mật (`config.json`, `sepay_config.json`, `.env`, API key, token Telegram, dữ liệu cá nhân, bản ghi thử nghiệm) khỏi bộ cài khách hàng. | Đảm bảo không rò rỉ khóa bí mật hay dữ liệu cá nhân của nhà phát triển. |

---

## 4. CHÍNH SÁCH QUYỀN RIÊNG TƯ & KHÔNG VI PHẠM NGƯỜI DÙNG

BabyGuard AI v3.0 được thiết kế theo nguyên tắc **Privacy-by-Design (Riêng tư từ thiết kế)**, tuân thủ **Nghị định 13/2023/NĐ-CP của Chính phủ Việt Nam (PDPD)** về bảo vệ dữ liệu cá nhân nhạy cảm của trẻ em dưới 16 tuổi:

1. **Kiến Trúc Local-First — Không Có Đám Mây Lưu Trữ Video Khách Hàng:**
   - 100% luồng video, âm thanh, ảnh chụp kỷ niệm, nhật ký giấc ngủ và hồ sơ sức khỏe được xử lý và lưu trữ **cục bộ ngay trên máy tính tại nhà của gia đình**.
   - Nhà phát triển **không vận hành máy chủ lưu trữ video/ảnh của khách hàng**, không thể xem lén camera và không có quyền truy cập vào dữ liệu của bất kỳ gia đình nào.
2. **Cổng Kiểm Duyệt Ảnh Riêng Tư 3 Lớp (Fail-Closed Photo Privacy Gatekeeper):**
   - Trước khi gửi ảnh cảnh báo hoặc lưu ảnh khoảnh khắc, hệ thống tự động rà soát tư thế/tỷ lệ da/sự hiện diện của người lớn trong khung hình; nếu phát hiện nguy cơ lộ hình ảnh nhạy cảm của phụ huynh (ví dụ lúc đang cho bé bú hoặc thay đồ), hệ thống tự động **chặn gửi ảnh (fail-closed)** và chỉ gửi tin nhắn văn bản.
   - Khung ảnh bé được cắt ở mức **vừa vặn toàn thân bé trong nôi** (không zoom quá sát mặt gây vỡ hình, không dùng Gaussian Blur toàn khung gây quá tải CPU).
3. **Minh Bạch & Quyền Tự Quyết Với AI Cloud (Tùy Chọn):**
   - Tính năng xác minh cảnh báo nâng cao qua Gemini AI hoàn toàn **tùy chọn (Opt-in)** — phụ huynh có quyền bật/tắt bất kỳ lúc nào trong tab *Bật / Tắt AI* và chỉ sử dụng API key do chính người dùng kiểm soát.
4. **Không Theo Dõi, Không Quảng Cáo, Không Bán Dữ Liệu:**
   - Ứng dụng không cài đặt trình theo dõi hành vi (analytics tracker), không chèn quảng cáo, không thu thập hay chia sẻ dữ liệu cho bên thứ ba.
   - Phụ huynh có toàn quyền xuất dữ liệu (PDF A4) hoặc xóa vĩnh viễn toàn bộ thư mục lưu trữ cục bộ bất kỳ lúc nào.
5. **Minh Bạch Y Tế (Không Gây Hiểu Nhầm Chẩn Đoán):**
   - Mọi thông số hiển thị và bản in PDF đều đính kèm tuyên bố rõ ràng: BabyGuard AI là công cụ hỗ trợ theo dõi tại nhà dựa trên tiêu chuẩn tham chiếu của WHO/AAP/AASM, **không phải thiết bị y tế chẩn đoán** và không thay thế khám trực tiếp bởi Bác sĩ chuyên khoa Nhi.

---

## 5. KIỂM TOÁN BẢN QUYỀN THƯ VIỆN & MÔ HÌNH AI (100% AN TOÀN THƯƠNG MẠI)

Bộ cài thương mại BabyGuard AI v3.0 sử dụng **100% giấy phép mã nguồn mở thân thiện thương mại (MIT / Apache 2.0 / BSD / ISC)** — **KHÔNG chứa bất kỳ thành phần GPL hay AGPL-3.0 nào** (đã loại bỏ hoàn toàn `ultralytics`, trọng số YOLOv8 `.pt` và `PyTorch`).

### 5.1. Thư Viện Python Backend (`requirements.txt`)

| Thư Viện | Mục Đích Sử Dụng | Giấy Phép | Quyền Thương Mại (Đóng Gói & Bán) |
| :--- | :--- | :--- | :--- |
| `onnxruntime` | Lõi suy luận AI cục bộ (Vision + Audio) | **MIT** | Cho phép thương mại tự do, không cần mở mã nguồn |
| `rtmlib` | Chạy YOLOX-Tiny & RTMPose-s trên ONNX | **Apache 2.0** | Cho phép thương mại tự do, bảo vệ bằng sáng chế |
| `mediapipe` | Nhận diện 478 điểm khuôn mặt 3D & Blendshapes | **Apache 2.0** | Cho phép thương mại tự do |
| `opencv-python` | Xử lý hình ảnh, CLAHE, DSP quang học | **Apache 2.0** | Cho phép thương mại tự do |
| `numpy` | Tính toán ma trận & tín hiệu số | **BSD-3-Clause** | Cho phép thương mại tự do |
| `scipy` | Bộ lọc tín hiệu Butterworth đo nhịp thở | **BSD-3-Clause** | Cho phép thương mại tự do |
| `pillow` | Xử lý ảnh & cắt khung an toàn | **MIT-CMU (HPND)** | Cho phép thương mại tự do |
| `sounddevice` | Thu âm thanh thời gian thực đa nền tảng | **MIT** | Cho phép thương mại tự do |
| `fastapi` | Máy chủ Web & REST API | **MIT** | Cho phép thương mại tự do |
| `uvicorn` | ASGI Server hiệu năng cao | **BSD-3-Clause** | Cho phép thương mại tự do |
| `jinja2` | Render giao diện HTML | **BSD-3-Clause** | Cho phép thương mại tự do |
| `python-multipart` | Xử lý upload form/audio | **Apache 2.0** | Cho phép thương mại tự do |
| `requests` | Gọi API Telegram / OTA / SePay | **Apache 2.0** | Cho phép thương mại tự do |
| `google-genai` | SDK kết nối Gemini AI (tùy chọn) | **Apache 2.0** | Cho phép thương mại tự do |
| `pywebview` | Cửa sổ ứng dụng Desktop nhẹ | **BSD-3-Clause** | Cho phép thương mại tự do |

### 5.2. Mô Hình AI Đóng Gói Trong Bản Thương Mại (`models/*.onnx`, `*.task`)

| Mô Hình AI | Tác Vụ | Giấy Phép | Tình Trạng Trong Bản Thương Mại |
| :--- | :--- | :--- | :--- |
| `yolox_tiny.onnx` | Phát hiện đối tượng / em bé | **Apache 2.0** | Đóng gói chính thức |
| `rtmpose_s.onnx` | Ước lượng 17 khớp xương tư thế (72.2% COCO AP) | **Apache 2.0** | Đóng gói chính thức |
| `face_landmarker.task` | MediaPipe 478 điểm khuôn mặt 3D + 52 biểu cảm | **Apache 2.0** | Đóng gói chính thức |
| `face_detection_yunet.onnx` | Phát hiện khuôn mặt ban đêm / hồng ngoại | **MIT** | Đóng gói chính thức |
| `depth_anything_v2_small.onnx` | Ước lượng chiều sâu vật cản / chăn gối | **Apache 2.0** | Đóng gói chính thức |
| `silero_vad.onnx` | Phát hiện hoạt động giọng nói (VAD) | **MIT** | Đóng gói chính thức |
| `yamnet.onnx` | Phân loại âm thanh khóc / ho / sặc | **Apache 2.0** | Đóng gói chính thức |
| *`yolov8n.pt` / `ultralytics`* | *Lõi cũ (AGPL-3.0)* | ***AGPL-3.0*** | **ĐÃ LOẠI BỎ 100% khỏi `requirements.txt` và bộ đóng gói `build_clean_release.py`** |

### 5.3. Thư Viện Giao Diện Frontend

| Thư Viện | Mục Đích | Giấy Phép | Quyền Thương Mại |
| :--- | :--- | :--- | :--- |
| `Tailwind CSS` | Hệ thống CSS tiện ích | **MIT** | Cho phép thương mại tự do |
| `Lucide Icons` | Bộ icon vector 1.5px tối giản | **ISC** | Cho phép thương mại tự do |
| `Apache ECharts` | Biểu đồ y khoa tương tác thời gian thực | **Apache 2.0** | Cho phép thương mại tự do |
| `PeerJS` | Đàm thoại / kết nối WebRTC P2P | **MIT** | Cho phép thương mại tự do |
| `html5-qrcode` | Quét mã QR ghép nối điện thoại | **Apache 2.0** | Cho phép thương mại tự do |
| `Google Fonts (Inter / Plus Jakarta Sans)` | Phông chữ giao diện | **SIL OFL 1.1** | Cho phép nhúng & thương mại tự do |

> **Lưu ý tuân thủ khi phát hành (Attribution Notice):** Các giấy phép MIT, Apache 2.0, BSD-3 và ISC đều cho phép kinh doanh, đóng gói mã nguồn đóng và chuyển giao B2B hoàn toàn hợp pháp; nhà phát triển chỉ cần đính kèm 1 tệp `THIRD_PARTY_LICENSES.txt` liệt kê tên các thư viện và giữ nguyên thông báo bản quyền trong bộ cài (không bắt buộc mở mã nguồn BabyGuard AI).

---

*Tài liệu được kiểm chứng trực tiếp trên mã nguồn nhánh `main` (commit `d446bbe`) của dự án BabyGuard AI v3.0.*
