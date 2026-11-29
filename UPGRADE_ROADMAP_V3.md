# BabyGuard AI v3.0 — Lộ Trình Nâng Cấp Thương Mại & Chuyển Giao (Đã Chốt)

> **Mục tiêu cốt lõi:** (1) Báo siêu chính xác & nhiều thông tin y khoa nhất cho bé; (2) Chạy mượt trên 95% máy tính Windows phổ thông (i3/i5, 4–8GB RAM, không GPU rời), bộ cài gọn ~120–150MB; (3) Sạch 100% bản quyền thương mại (MIT / Apache 2.0 / BSD) để bán lẻ & chuyển giao B2B.
> **Đã loại bỏ theo yêu cầu Ba:** Không làm thêm Đàm thoại 2 chiều & Hát ru giọng thu âm (đã có đàm thoại 2 chiều).

---

## Đợt 1 — Lõi Chính Xác, Quỹ Đạo Dự Đoán & Môi Trường Phòng Ngủ
1. **Dự đoán Quỹ đạo & Cảnh báo sắp ra khỏi nôi (`ByteTrack` + `Kalman Filter`, MIT, thuần NumPy):**
   - Tính vector vận tốc $(v_x, v_y)$ của bé, vẽ đường quỹ đạo dự báo trước 2–3 giây và báo động **trước khi** bé lăn/bò ra mép giường.
2. **Nâng cấp Khuôn mặt 3D (`MediaPipe FaceLandmarker`, 478 điểm + 52 biểu cảm, Apache 2.0):**
   - Mở/nhắm mắt chuẩn xác; phát hiện **ngáp buồn ngủ sớm (`jawOpen`)**; thang điểm **nét mặt đau/khó chịu (PIPP/FLACC)**; đo **góc nghiêng đầu 3D** (chống bẹp đầu Plagiocephaly); tự động bắt nụ cười.
   - Giữ `face_detection_yunet.onnx` làm lớp dự phòng tự động ban đêm khi thiếu sáng.
3. **Nhịp thở chuẩn hóa (`Optical Flow` + `SciPy Butterworth` + `SQI`) & Cảnh báo Ngưng thở (> 15–20s):**
   - Loại bỏ nhiễu khi bé cựa quậy, đối chiếu động đúng độ tuổi từ `baby_profile.py`.
4. **Giám sát Môi trường Phòng ngủ & Nhìn đêm thông minh:**
   - Đo độ sáng phòng (kênh độ chói OpenCV) cảnh báo ánh sáng đêm ảnh hưởng Melatonin.
   - Đo độ ồn nền `dB` (NumPy RMS) cảnh báo theo chuẩn AAP (`< 50 dB`).
   - Nhìn đêm `Adaptive CLAHE` (OpenCV, ~1ms) lọc nhiễu & tăng độ rõ trong phòng tối.

## Đợt 2 — Chuẩn Hóa 100% ONNX Thương Mại (Sạch Pháp Lý & Nhẹ Máy Windows)
5. **Thay `YOLOv8n-pose` (AGPL-3.0, ~50% AP) → `RTMDet-nano` + `RTMPose-s` (ONNX, Apache 2.0, 72.2% AP):**
   - Chính xác hơn +21%, nhẹ phép tính hơn 13 lần, chạy mượt > 15–20 FPS trên CPU Windows thường.
   - Gỡ bỏ `torch`, `torchvision`, `ultralytics`, `ai-edge-litert` khỏi bản đóng gói khách hàng; chạy thuần **1 lõi `onnxruntime` (MIT)** cho cả hình ảnh + âm thanh (`silero_vad.onnx`, `yamnet.onnx`, `depth_anything_v2_small.onnx`).
   - Giảm dung lượng bộ cài Windows từ ~500MB–2.2GB xuống **~120–150MB**.

## Đợt 3 — AI Thông Dịch Tiếng Khóc, Liên Kết Y Khoa 7 Ngày & Tiện Ích Thương Mại
6. **AI Thông dịch 5 nguyên nhân tiếng khóc (ONNX + Context Fusion):**
   - Phân loại 5 nguyên nhân (**Đói / Đau bụng-đầy hơi / Cần vỗ ợ hơi / Tã ướt-Khó chịu / Buồn ngủ**) kết hợp chéo với Wake Window + Ngáp/Đau MediaPipe + Nhật ký bú/tã.
7. **Nhật ký Chăm sóc 1 chạm qua Telegram (`/bu`, `/ta`, `/sot`, `/ghitro`) liên kết trực tiếp AI:**
   - Lưu cữ bú, thay tã, nhiệt độ sốt vào hệ sinh thái để tăng độ chính xác dự đoán tiếng khóc, theo dõi trào ngược và nhắc cặp nhiệt độ khi bé sốt.
8. **Phân tích Xu hướng bất thường 7 ngày & Dự báo Tuần Khủng Hoảng (Wonder Weeks):**
   - So sánh hôm nay với trung bình 7 ngày trước của chính bé (phát hiện sớm dấu hiệu sắp ốm/mọc răng).
   - Tự động báo trước các tuần nhảy vọt phát triển (Wonder Weeks) theo ngày sinh.
9. **Cột mốc Vận động (Milestone Auto-Logger) & Bản đồ nhiệt giấc ngủ (Sleep Heatmap):**
   - Tự ghi nhận cột mốc lật/Tummy Time/ngồi/đứng + vẽ bản đồ nhiệt vị trí ngủ trong đêm.
10. **Xuất Hồ sơ Sức khỏe PDF 1-Click cho Bác sĩ Nhi khoa:**
    - Xuất file PDF 1 trang tổng hợp 7–14 ngày (WHO growth, ho, trớ, nhịp thở, giấc ngủ, tiêm chủng).
11. **Đa Camera (USB + RTSP WiFi), Bộ cài 1-Click (.exe/.dmg) & Kiến trúc Module/API chuẩn B2B:**
    - Sẵn sàng mở rộng bán lẻ đại trà và chuyển giao trọn gói cho công ty phần mềm.
