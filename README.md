# Novel Translator

Ứng dụng đọc, dịch và biên tập **Light Novel** cùng **Manga** sang tiếng Việt. Server chạy trên máy của bạn. Có hai khu vực riêng để đọc truyện và chỉnh sửa bản dịch.

**[Tải mã nguồn ZIP](https://github.com/beoneeee/novel-translator/archive/refs/heads/main.zip)** · **[Hướng dẫn sử dụng](HUONG-DAN-SU-DUNG.md)**

**Mới sử dụng?** Làm theo bốn bước bên dưới để chạy thử với một bộ truyện trống. Bạn có thể đọc truyện đã dịch và thử giao diện mà chưa cần khóa API.

## Bắt đầu trên Windows

Chuẩn bị **Python 3.11 bản 64-bit**, trình duyệt và mạng để cài thư viện lần đầu. Có thể tải trình cài từ [Python cho Windows](https://www.python.org/downloads/windows/). Chọn cài Python Launcher hoặc thêm Python vào PATH. Giao diện đã được đóng gói sẵn nên có thể chạy ngay sau bước cài Python và thư viện.

1. Giải nén toàn bộ ZIP vào một thư mục bạn có quyền ghi. Mở thư mục có `README.md` và `app`.
2. Nhấp đúp **CAI-DAT.cmd**. Chờ dòng `Da cai xong`. Trình cài tạo `.venv` và tạo `.env` nếu tệp này chưa tồn tại. Các ô khóa ban đầu đều trống.
3. Nhấp đúp **CHAY.cmd**. Khi thấy `Uvicorn running on`, mở **[http://127.0.0.1:8000](http://127.0.0.1:8000)** trên chính máy này. Dùng địa chỉ hiện trong cửa sổ nếu bạn đã đổi cổng hoặc bật HTTPS.
4. Chọn **Dịch truyện → Light Novel → Tạo bộ truyện đầu tiên**. Chọn **Mock** và model `mock` để thử. Mock tạo kết quả mô phỏng, không tính phí dịch.

Những lần sau chỉ cần mở **CHAY.cmd**. Giữ cửa sổ này mở trong lúc dùng. Để dừng, đợi tác vụ xong hoặc bấm **Hủy** trong ứng dụng, rồi nhấn **Ctrl+C** trong cửa sổ server. Nếu Windows hỏi xác nhận kết thúc, chọn **Y**. Đóng tab trình duyệt vẫn để server chạy.

## Chọn tính năng cần dùng

| Bạn muốn làm gì? | Cần chuẩn bị gì? |
| --- | --- |
| Đọc truyện hoặc thử giao diện | Cài cơ bản. Có thể nhập bản tiếng Việt sẵn có. |
| Dịch truyện chữ | Điền khóa riêng vào `.env` hoặc dùng mô hình Ollama đã có trên máy. Chọn Provider và Model trong bộ truyện. |
| Nhận dạng chữ manga | Dùng dịch vụ API và model hỗ trợ ảnh. Chọn model OCR trong bộ truyện và thử một trang trước. |
| Nhập chương từ trình duyệt | Tự cấu hình HTTPS tin cậy trên máy và nạp tiện ích `browser-extension`. Chi tiết trong [hướng dẫn](HUONG-DAN-SU-DUNG.md). |

**Quyền riêng tư và chi phí.** Gói cài đặt chỉ có `.env.example` trống. Mỗi người tự tạo khóa của mình. Khi dùng dịch vụ trực tuyến, văn bản, ngữ cảnh hoặc ảnh có thể được gửi cho nhà cung cấp và phát sinh phí. Với manga, **Đọc chữ (OCR)** gửi ảnh cho model nhận dạng. Bước dịch cũng có thể gửi ảnh nếu bật **Dịch kèm ảnh**. Hãy kiểm tra cả hai trước khi chạy hàng loạt.

## Trong ứng dụng có gì?

- **Light Novel** hỗ trợ nhập văn bản, TXT, EPUB, dịch từ tiếng Anh, Nhật, Trung hoặc Hàn, đối chiếu từng đoạn và xuất bản dịch dạng TXT.
- **Manga** hỗ trợ nhập ảnh, CBZ/ZIP và thư mục tải sẵn, đọc chữ, sửa khung thoại, kiểm tra bản dịch và xuất ảnh hoặc CBZ.
- **Biên tập** có hồ sơ riêng cho mỗi bộ, gồm văn phong, thuật ngữ, nhân vật, xưng hô và cảnh báo cần rà soát.
- **Đọc truyện** có mục lục, ghi nhớ tiến độ, đánh dấu và tùy chỉnh hiển thị. Truyện chữ có Sổ tay. Manga có lật trang và cuộn dọc.

## Cài bằng PowerShell nếu không dùng tệp CMD

Mở PowerShell trong thư mục có `requirements.txt` và chạy lần lượt các lệnh sau.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path -LiteralPath .env)) { Copy-Item -LiteralPath .env.example -Destination .env }
$env:NT_HOST = '127.0.0.1'
$env:NT_RELOAD = '0'
.\.venv\Scripts\python.exe -m app
```

## Dữ liệu và mã nguồn

| Đường dẫn | Nội dung |
| --- | --- |
| `data/` | Tự tạo khi dùng. Sao lưu cả thư mục này để giữ truyện, ảnh và tiến độ lưu trên server. |
| `app/` | Server FastAPI, nhà cung cấp AI, dịch, OCR và lưu trữ. `app/data/` chứa từ điển dùng chung. |
| `static/` và `ui/` | Giao diện đã đóng gói và mã nguồn thành phần giao diện. |
| `browser-extension/` | Mã tiện ích nhập truyện cho Chrome. |
| `tools/` và `tests/` | Công cụ đóng gói tiện ích và kiểm thử. |

Bản chia sẻ khởi đầu với thư viện trống. Giữ riêng `.env`, `data/`, `certs/`, bản sao lưu và tệp nhật ký. Nếu muốn gửi ứng dụng cho người khác, hãy gửi lại ZIP ban đầu.

## Dành cho người phát triển

- Kiểm thử bằng `.\.venv\Scripts\python.exe -m pytest tests -q`.
- Đóng gói lại tiện ích sau khi sửa bằng `.\.venv\Scripts\python.exe tools\package_importer_extension.py`.
- Khi sửa `ui/`, mở terminal tại đó và chạy lần lượt `npm ci`, `npm run typecheck` và `npm run build`. Người chỉ đọc và dịch truyện có thể bỏ qua bước này.
- Xem [ghi chú giao diện](ui/UPSTREAM.md) và [nguồn từ điển](app/data/README.md). Các tệp ghi công và giấy phép đi kèm được giữ trong thư mục tương ứng.
