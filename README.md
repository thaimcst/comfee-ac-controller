# Comfee AC Controller (Wi-Fi/LAN & UART)

Phần mềm web chạy nội bộ trên máy tính hoặc Raspberry Pi để điều khiển máy lạnh **Comfee (nền Midea)** từ trình duyệt điện thoại và máy tính trong cùng mạng Wi-Fi.

## Tính năng chính

- **Hỗ trợ cả 2 giao thức kết nối**:
  - **Wi-Fi / LAN**: Dò tìm tự động qua UDP cổng `6445` / `20086` và điều khiển qua TCP cổng `6444` bằng thư viện `msmart-ng` (hỗ trợ cả giao thức V2 và V3 có mã hóa `8370` + Token/Key).
  - **UART (Serial 9600 8N1)**: Giao tiếp trực tiếp bằng khung nhị phân `AA ...` chuẩn Midea/Comfee có kiểm tra XOR, CRC-8 (Dallas/Maxim) và checksum bù hai.
- **Chế độ Giả lập (Demo/Mock)**: Tích hợp sẵn 2 máy lạnh mô phỏng vật lý nhiệt độ và sinh khung UART thật để thử toàn bộ tính năng ngay khi chưa đấu nối phần cứng.
- **Quản lý nhiều máy lạnh**: Lưu cấu hình, trạng thái và lịch sử nhiệt độ bền vững trong SQLite (`data/comfee_ac.db`).
- **Hẹn giờ đếm ngược & Lịch chạy theo tuần**: Tự động bật/tắt, đổi chế độ, nhiệt độ, tốc độ quạt, chế độ ngủ êm/ECO theo khung giờ định sẵn.
- **Biểu đồ nhiệt độ phòng & ngoài trời**: Theo dõi xu hướng nhiệt độ phòng, ngoài trời, nhiệt độ đặt và tỷ lệ thời gian chạy trong 1 giờ / 6 giờ / 24 giờ / 7 ngày.
- **Bộ phân tích khung UART (Protocol Lab)**: Xem trực tiếp gói TX/RX và kiểm tra/giải mã bất kỳ chuỗi hex `AA ...` hoặc phản hồi `C0` nào.

## Cài đặt & Khởi chạy

Yêu cầu Python 3.10+.

```bash
cd comfee-ac-controller
pip install -r requirements.txt
python3 run.py
```

Sau khi chạy, mở trình duyệt tại:
- Trên chính máy chạy server: `http://localhost:8000`
- Trên điện thoại cùng mạng Wi-Fi: `http://<IP-máy-tính>:8000` (địa chỉ được in sẵn khi khởi chạy `run.py`).

## Lưu ý kết nối phần cứng

### 1. Wi-Fi / LAN (V3)
- Bấm **+ Thêm / Dò máy → Dò Wi-Fi / LAN** để quét máy trong mạng.
- Với máy dùng giao thức V3, có thể nhập tài khoản Midea / MSmartHome / NetHome Plus một lần khi dò tìm (hoặc chạy `msmart-ng discover`) để lấy `Token` và `Key`, sau đó điều khiển hoàn toàn cục bộ không cần Cloud.

### 2. UART (9600 8N1)
- Cổng dongle máy lạnh Comfee chạy ở mức **5V**, tốc độ **9600 baud, 8N1**.
- Mạch ESP32 / ESP8266 chạy logic **3.3V** → **bắt buộc dùng mạch chuyển mức logic (5V ↔ 3.3V)**.
- **Luôn ngắt cầu dao điện máy lạnh trước khi đấu nối dây UART.**

## Chạy kiểm thử tự động

```bash
pytest -v
```
