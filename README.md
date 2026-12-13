# KaratChat

Ứng dụng chat riêng và chat nhóm của cộng đồng giá vàng KaratChat dùng FastAPI, WebSocket và MongoDB. Backend phục vụ giao diện tại `http://127.0.0.1:8000`.

## Chạy trên Windows

1. Cài MongoDB và bảo đảm `MONGO_URI` trong `backend/.env` trỏ đến database đang chạy.
2. Tạo file cấu hình riêng không được Git theo dõi:

   ```powershell
   Copy-Item backend\.env.local.example backend\.env.local
   code backend\.env.local
   ```

   Đặt `AUTH_SECRET` thành chuỗi ngẫu nhiên bền vững (có thể tạo bằng `.\backend\venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"`), chọn `ADMIN_USERNAME` và mật khẩu admin tối thiểu 8 ký tự. Giữ `ENVIRONMENT=development` khi phát triển; môi trường production bắt buộc có `AUTH_SECRET` và danh sách `CORS_ORIGINS` phải khớp chính xác với domain frontend. Không commit các giá trị bí mật vào Git. Admin được tạo tự động khi khởi động lần đầu; nếu tài khoản đó đã có trong database, mật khẩu hiện tại không bị ghi đè.

3. Khởi chạy:

   ```powershell
   .\backend\venv\Scripts\python.exe -m uvicorn main:app --app-dir backend --reload
   ```

4. Mở `http://127.0.0.1:8000`, đăng nhập admin hoặc đăng ký tài khoản chat mới bằng số điện thoại. Trong **Hồ sơ cá nhân**, có thể cập nhật số điện thoại; mở **Tìm bạn** để tìm đúng số. Người tìm thấy được lưu vào **Danh bạ** và có thể mở trò chuyện ngay hoặc gửi lời mời kết bạn; lời mời có thể được chấp nhận/từ chối. Số điện thoại không hiển thị trong hồ sơ của người khác. Có thể tạo nhóm, mời tài khoản đã đăng ký, xem lịch sử và trò chuyện realtime; mọi tin nhắn nhóm được lưu cùng cơ chế thành viên của nhóm. Trang quản trị dùng đường dẫn `/admin.html`.
5. Trong chat, chọn **Chơi game** để mở Game Center ở tab mới; có thể chọn Xếp gạch, Cờ caro, Oẳn tù tì hoặc Đấu vui mà vẫn giữ tab chat và nhạc YouTube đang phát. Trong trình phát nhạc cũng có nút **Chơi game ở tab mới**. Hai người chơi đăng nhập bằng hai tài khoản ở hai trình duyệt/thiết bị và cùng nhấn **Tìm trận**; caro chơi lần lượt, oẳn tù tì chơi BO3, đấu vui là trò phản xạ với nhân vật hoạt hình (không có đánh nhau thật). Xếp gạch hỗ trợ phím mũi tên và Space; trên điện thoại có nút cảm ứng.
6. Trong một cuộc trò chuyện riêng, chọn **Thế giới đôi** để xem địa danh và tiến trình chung. Tin nhắn và trận game đã hoàn thành góp điểm mở cột mốc; kỷ niệm chỉ được lưu khi người dùng chủ động ghim từ tin nhắn hoặc tự nhập. Mỗi người chỉ có thể xóa kỷ niệm do mình tạo.
7. Trong nhóm chat, chọn **🪞 Đổi góc nhìn** để tạo tình huống và suy nghĩ ban đầu. Hệ thống giao mỗi thành viên một vai riêng; phản hồi chỉ hiện với chính người viết cho đến khi tất cả thành viên gửi, sau đó cả nhóm cùng xem suy nghĩ ban đầu, các câu trả lời, giả định/rủi ro, từ khóa lặp và những hướng nhìn khác nhau. Bản đồ được tổng hợp bằng quy tắc minh bạch, không dùng AI hoặc đưa lời khuyên thay người dùng.
8. Chọn **🎵 Nhạc** trong chat để mở trình phát cá nhân. Dán link HTTPS của video hoặc playlist YouTube, hoặc tìm video trực tiếp trong mục **Khám phá YouTube** rồi phát ngay/thêm vào danh sách. Tìm kiếm cần bật YouTube Data API v3 trong Google Cloud, tạo API key giới hạn cho API này và đặt `YOUTUBE_API_KEY=...` trong `backend/.env.local`, sau đó khởi động lại backend; không gửi khóa vào trình duyệt hoặc commit lên Git. Thư viện lưu nhiều playlist, yêu thích và lịch sử phát riêng trong trình duyệt theo tài khoản; hàng đợi có thể kéo-thả, trộn ngẫu nhiên và lặp. Đóng/thu nhỏ trình phát sẽ chuyển sang mini-player nổi; có thanh tua và phím tắt Space, mũi tên trái/phải, Ctrl+mũi tên trái/phải. Rạp xem chung hiển thị người đang tham gia và đồng bộ chuyển bài/điều khiển. Video được phát trực tiếp từ YouTube, không tải lên máy chủ chat hay tự chia sẻ với người đang trò chuyện.
9. Có thể gửi ảnh PNG/JPEG/GIF/WebP hoặc video MP4/WebM tối đa 20 MB bằng nút đính kèm; dùng nút 📷 trong khung chat để chụp ảnh hoặc quay video có âm thanh rồi xem lại trước khi gửi. Cần cấp quyền camera và micro khi được hỏi; camera hoạt động trên HTTPS hoặc localhost. Tệp được giới hạn kích thước, kiểm tra chữ ký định dạng và chỉ thành viên của cuộc trò chuyện chứa tệp mới xem được.
10. Chọn nút 😊 cạnh ô nhập tin nhắn để mở bảng emoji; nhấn emoji để chèn tại vị trí con trỏ rồi gửi như tin nhắn bình thường.
11. Bên dưới tin nhắn, chọn **☺ Phản ứng** để thả 👍, ❤️, 😂, 😮, 😢 hoặc 🙏. Phản ứng được lưu theo tin nhắn, đồng bộ realtime và có thể nhấn lại để gỡ hoặc chọn emoji khác để đổi.
12. Ghim cuộc trò chuyện bằng biểu tượng ☆, theo dõi tin chưa đọc qua huy hiệu trong danh sách và tiêu đề tab; khi mở trò chuyện, ứng dụng cập nhật trạng thái đã đọc. Tin nhắn riêng hiển thị đã gửi/đã nhận/đã xem; nhóm hiển thị số thành viên đã xem. Chọn **⌕** để tìm nội dung trong phòng hiện tại, có thể lọc theo người gửi và ngày. Dùng **Trả lời** dưới tin nhắn để giữ ngữ cảnh. Nếu WebSocket tạm ngắt, ứng dụng tự kết nối lại với thời gian chờ tăng dần; mỗi tài khoản giới hạn tối đa 8 tin trong 10 giây để giảm spam.
13. Trong một cuộc trò chuyện riêng, mở **🐾 Thú cưng chung** để cùng nhận nuôi mèo, cún, thỏ, rồng hoặc capybara. Bé đi dạo qua lại và nhún nhảy trong sân khi thức, thở và mơ khi ngủ; có nhu cầu no bụng, năng lượng, vui vẻ và sạch sẽ thay đổi nhẹ theo thời gian. Bé ngủ theo múi giờ nơi nhận nuôi, phản ứng theo tâm trạng và cập nhật trạng thái trực tiếp. Hai bạn có thể cho ăn, chơi, vuốt ve và chải lông. Nếu lâu không vào, nhu cầu chỉ giảm tới ngưỡng an toàn — bé không bệnh, không chết và không mất tiến trình.

Trong cuộc trò chuyện riêng, mở **🎵 Nhạc**, phát video YouTube rồi chọn **Mời nghe/xem chung**. Đối phương cần chọn **Tham gia**; sau đó cả hai mở cùng video và đồng bộ phát, tạm dừng hoặc tua trong lúc đang kết nối. YouTube phát trực tiếp trên từng thiết bị nên mỗi máy cần truy cập được YouTube; trình duyệt có thể yêu cầu người tham gia tự bấm Play để bật âm thanh. Nếu video không cho nhúng hoặc mạng chặn YouTube, khung phát trên máy đó không thể hiển thị video; trạng thái báo lỗi được giữ nguyên thay vì bị ghi đè bởi tín hiệu đồng bộ, và có thể dùng **Mở trên YouTube**. Chất lượng và kích thước hình ảnh có thể khác theo thiết bị/mạng. Danh sách phát cá nhân không bị chia sẻ.

Trong chat riêng hoặc nhóm, chọn **📹 Gọi**, cho phép dùng camera/micro rồi người nhận chọn tham gia. Cuộc gọi hỗ trợ tắt/bật camera và micro, chia sẻ màn hình, từ chối và kết thúc; tối đa 4 người cùng tham gia một cuộc gọi nhóm. Video và âm thanh truyền trực tiếp giữa các trình duyệt bằng WebRTC, không đi qua máy chủ chat. Trình duyệt yêu cầu **HTTPS** để truy cập camera/micro trên thiết bị khác (localhost được phép dùng HTTP). Cấu hình STUN hiện tại hỗ trợ một số kết nối; nếu các thiết bị ở những mạng khác nhau và không kết nối được thì cần triển khai HTTPS và máy chủ TURN riêng.

Nếu chưa cấu hình `ADMIN_USERNAME` và `ADMIN_PASSWORD`, các chức năng chat vẫn chạy nhưng trang quản trị bị vô hiệu hóa. Ở môi trường phát triển, nếu chưa cấu hình `AUTH_SECRET`, máy chủ tạo khóa tạm thời và phiên đăng nhập sẽ mất khi backend khởi động lại. Không dùng cấu hình đó khi triển khai production.

## Kiểm tra

```powershell
.\backend\venv\Scripts\python.exe -m unittest discover -s backend\tests
```

`GET /api/health` kiểm tra trạng thái kết nối MongoDB.

## Dùng máy khác trong cùng mạng Wi-Fi

Đây là cách chia sẻ trong mạng nội bộ, không tạo website công khai trên Internet:

1. Kết nối cả hai máy vào cùng mạng Wi-Fi đáng tin cậy. Nếu Windows đang đánh dấu Wi-Fi là **Public**, chỉ chuyển sang **Private** khi đó là mạng gia đình/trường học mà bạn tin cậy.
2. Trên máy chủ chạy ứng dụng, mở PowerShell tại thư mục dự án và khởi động backend để lắng nghe kết nối trong mạng:

   ```powershell
   .\backend\venv\Scripts\python.exe -m uvicorn main:app --app-dir backend --host 0.0.0.0 --port 8000
   ```

3. Nếu Windows Firewall chặn kết nối, mở PowerShell **Run as administrator** và thêm luật chỉ cho phép thiết bị trong mạng nội bộ:

   ```powershell
   New-NetFirewallRule -DisplayName "KaratChat - LAN" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8000 -Profile Private -RemoteAddress LocalSubnet
   ```

4. Trên máy chủ, tìm địa chỉ IPv4:

   ```powershell
   Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.InterfaceAlias -eq "Wi-Fi" -and $_.IPAddress -notlike "169.254.*" } | Select-Object -ExpandProperty IPAddress
   ```

   Trên máy khác, mở `http://DIA-CHI-IP:8000` (ví dụ `http://10.0.0.25:8000`). Máy chủ cần bật và backend phải tiếp tục chạy. Nếu Wi-Fi cấp IP mới, hãy tra lại địa chỉ.

Không tạo port forwarding trên router và không mở luật firewall cho mọi mạng: hướng dẫn này chỉ dành cho cùng một mạng nội bộ. Muốn chia sẻ qua Internet cần triển khai lên dịch vụ host riêng; chưa có dịch vụ công khai nào được tạo.

## Nâng cấp 09/12/2026

Các phần dưới đây được bổ sung trên nền tính năng sẵn có (chat riêng/nhóm, reaction, sửa/thu hồi tin, ghim cuộc trò chuyện, presence, tự kết nối lại với backoff, giới hạn 8 tin/10 giây):

- **Refresh token:** đăng nhập trả thêm `refresh_token` (7 ngày, claim `typ=refresh`, tách bạch với access token 12 giờ). `POST /api/auth/refresh` đổi cặp token mới; frontend tự làm mới access token khi gặp 401 rồi thử lại yêu cầu một lần trước khi đăng xuất. Token cũ không có claim `typ` vẫn được chấp nhận làm access token.
- **Giới hạn đăng nhập sai:** tối đa 5 lần sai / 60 giây cho mỗi tài khoản, vượt quá trả HTTP 429; đăng nhập đúng sẽ xóa bộ đếm.
- **Phân trang tin nhắn:** `GET /api/messages/{room}` và `GET /api/groups/{group_id}/messages` nhận `limit` (mặc định 50/100) và con trỏ `before` (lấy tin cũ hơn tin có `_id` đó). Giao diện có nút **↑ Tải tin nhắn cũ hơn** giữ nguyên vị trí cuộn.
- **Ghim tin nhắn:** trong menu ⋯ của mỗi tin chọn **📌 Ghim / Bỏ ghim** (WebSocket `pin_message` → broadcast `pin_update`); thanh **Tin đã ghim** phía trên khung chat bấm để nhảy tới tin; `GET /api/messages/{room}/pinned` trả danh sách tin đã ghim. Thu hồi tin sẽ tự bỏ ghim.
- **Đang nhập (typing):** WebSocket `typing` được máy chủ chuyển tiếp trong phòng; giao diện hiện “X đang nhập…” và tự ẩn sau 4 giây.
- **Heartbeat WebSocket:** client gửi `ping` mỗi 25 giây, máy chủ trả `pong` để phát hiện kết nối chết lặng sớm hơn.
- **Giao diện sáng/tối:** nút ☀️/🌙 ở thanh điều hướng bên trái, lựa chọn lưu trong `localStorage` (`chat_theme`) và được áp dụng trước khi trang vẽ để không nhấp nháy.
- **Docker:** `docker compose up --build` chạy app + MongoDB 8 (copy `.env.example` thành `.env` và đặt `AUTH_SECRET` trước).

Kiểm tra: `python -m unittest discover -s backend/tests` (có thêm `UpgradeDec2026Tests` cho refresh token và giới hạn đăng nhập).

## Tích hợp Bot Giá Vàng (MVP)

Phòng **Tín hiệu giá vàng** (`gold-signals`) là phòng chat công khai cho mọi tài khoản: bot hệ thống **Bot Giá Vàng** (`goldbot`) tự đăng giá, dự báo và cảnh báo từ ứng dụng Phân tích giá vàng, mọi người đang mở phòng sẽ nhận realtime qua WebSocket như tin chat thường. Tài khoản bot được backend tự tạo khi khởi động hoặc ở tín hiệu đầu tiên; bot không đăng nhập bằng mật khẩu và không hiện trong danh sách người dùng.

Luồng: ứng dụng giá vàng gọi `POST /api/bot/gold-signal` với header `X-Bot-Secret` → backend kiểm tra secret → lưu tin (sender `goldbot`, kèm `title`, `signal_type`, `source`) → broadcast WebSocket tới phòng `gold-signals` → giao diện hiển thị tin bot nổi bật (nhãn **BOT**, viền vàng, tiêu đề in đậm).

**Đặt secret hai bên cho khớp:**

- Backend chat: biến môi trường `BOT_SECRET` (khi chạy Docker: trong file `.env` copy từ `.env.example`; khi chạy trực tiếp: đặt trong `backend/.env`). Để trống/không đặt = bot bị tắt, endpoint trả 503.
- Ứng dụng giá vàng: cấu hình cùng một giá trị `BOT_SECRET` (và địa chỉ backend chat) ở phía app vàng. Hai giá trị phải giống hệt nhau; sai hoặc thiếu header → 401 và không tạo tin.

Tạo secret: `python -c "import secrets; print(secrets.token_urlsafe(32))"`

**Gọi thử bằng curl:**

```bash
curl -X POST http://127.0.0.1:8000/api/bot/gold-signal \
  -H "Content-Type: application/json" \
  -H "X-Bot-Secret: <BOT_SECRET của backend chat>" \
  -d '{"type": "price", "title": "Giá SJC hôm nay", "body": "Mua 132.000.000 · Bán 136.000.000 ₫/lượng", "room": "gold-signals", "source": "gold-app"}'
```

`type` nhận `price` | `forecast` | `alert`. Thành công trả `200 {"ok": true, "message_id": "..."}`. Bot chỉ được đăng vào phòng `gold-signals` (phòng khác → 400).
