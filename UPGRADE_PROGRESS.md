# 📊 TIẾN ĐỘ NÂNG CẤP TOÀN DIỆN BABYGUARD AI (5 PHA)

Cập nhật lần cuối: 2026-11-06

## 🔒 PHA 1: VÁ LỖ HỔNG BẢO MẬT WEB SERVER & ĐẠT 98+/100 ĐIỂM VSCANNER
- [x] **Mục 1.1**: Thêm Middleware 7 Security Headers chuẩn OWASP vào `web_server.py` (Grade F -> Grade A).
- [x] **Mục 1.2**: Bọc xác thực bắt buộc (`is_request_authenticated`) & chống Path Traversal trong `web_server.py`.
- [x] **Mục 1.3**: Thêm Rate Limiting, Security Audit Logging & Khóa Webhook SePay (`web_server.py`, `docs/index.html`).

## 🔌 PHA 2: NỐI DÂY CÁC TÍNH NĂNG BỊ BỎ SÓT & CHỐT CHẶN CHỐNG BÁO ĐỘNG GIẢ
- [x] **Mục 2.1**: Sửa lỗi đếm vọt Ho & Sặc sữa do tiếng rặn sinh lý và tiếng nói chuyện (`audio_detector.py` & `main.py`).
- [x] **Mục 2.2**: Kết nối đầy đủ các cài đặt và hàm bị sót (`web_server.py`, `main.py`, `vision_detector.py`).

## 🩺 PHA 3: CHUẨN HÓA ĐO LƯỜNG GIẤC NGỦ, NHỊP THỞ, TĂNG TRƯỞNG WHO & KHUYẾN CÁO AAP
- [x] **Mục 3.1**: Sửa lỗi đếm nhầm "Ngủ động REM" thành "Thức" (`sleep_tracker.py`).
- [x] **Mục 3.2**: Bỏ giá trị gán cứng `38.5 BPM` cho Nhịp thở (`vision_detector.py`, `web_server.py`, `sleep_tracker.py`, `gemini_verifier.py`).
- [x] **Mục 3.3**: Nội suy chuẩn tăng trưởng WHO theo từng ngày tuổi, Tốc độ tăng cân (g/ngày) & Chuẩn hóa khuyến cáo AAP (`growth_tracker.py`, `clinical_evaluator.py`, `gemini_verifier.py`, `sleep_tracker.py`).

## 🌟 PHA 4: BỔ SUNG 4 TÍNH NĂNG TRACKING Y KHOA MỚI TĂNG ĐỘ UY TÍN & AN TOÀN
- [x] **Mục 4.1**: Tracking Cân bằng Hướng quay đầu chống Bẹp đầu lệch (Head Orientation Balance) (`vision_detector.py` & `sleep_tracker.py`).
- [x] **Mục 4.2**: Tracking & Bấm giờ tự động "Tummy Time" (Tập nằm sấp khi thức có ba mẹ giám sát) (`vision_detector.py` & `sleep_tracker.py`).
- [x] **Mục 4.3**: Phân biệt "Thở chu kỳ sơ sinh (Periodic Breathing)" vs "Ngưng thở (Apnea)" & Kiểm toán an toàn lòng nôi (`vision_detector.py` & `gemini_verifier.py`).

## ✅ PHA 5: KIỂM ĐỊNH ĐẦU-CUỐI (VERIFICATION & CLEANUP)
- [x] **Mục 5.1**: Chạy `python3.11 -m py_compile` cho tất cả các file `.py` trong dự án.
- [x] **Mục 5.2**: Chạy test thử hàm đánh giá tăng trưởng WHO, bộ đếm giấc ngủ, bộ đánh giá lâm sàng và middleware 7 Security Headers.
- [x] **Mục 5.3**: Đánh dấu `[x]` toàn bộ trong `UPGRADE_PROGRESS.md` và in bảng tổng kết bàn giao cho Ba của bé A Siu.
