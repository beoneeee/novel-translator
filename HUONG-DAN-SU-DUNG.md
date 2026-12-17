# Hướng dẫn sử dụng Novel Translator

Nếu chưa cài, mở [README](README.md) và làm theo phần **Bắt đầu trên Windows**. Hướng dẫn này dùng địa chỉ mặc định [http://127.0.0.1:8000](http://127.0.0.1:8000). Thư viện ban đầu trống để bạn tự thêm truyện.

## 1. Thử một chương miễn phí

1. Chạy **CHAY.cmd** và mở địa chỉ hiện trong cửa sổ server.
2. Trên thanh trên cùng, chọn **Dịch truyện → Light Novel**. Bấm **Tạo bộ truyện đầu tiên** hoặc nút tạo bộ mới.
3. Đặt tên `Chuyến xe cuối`, chọn ngôn ngữ gốc **English**, Provider **Mock** và Model `mock`. Bấm **Tạo**.
4. Vào **Chương → Thêm chương**. Chọn phần dán văn bản, đặt số chương là `1` rồi dán hai đoạn mẫu bên dưới. Để trống lựa chọn bản dịch tiếng Việt có sẵn và bấm **Thêm**.

   > The last bus stopped in front of the old library.
   >
   > Linh held up a blue umbrella and waved.

5. Bấm **Dịch** bên cạnh chương vừa thêm. Mở chương để xem kết quả, rồi chuyển sang **Đọc truyện → Light Novel** và chọn lại bộ đó.

**Mock chỉ mô phỏng.** Bạn có thể thử lưu, sửa và đọc chương. Muốn có bản tiếng Việt thật, tiếp tục phần 2 và thử trên một chương mới. Nếu thử lại chương đã xử lý bằng Mock, hãy chọn dịch lại và kiểm tra các chỉnh sửa trước khi xác nhận.

## 2. Kết nối dịch vụ dịch

Mỗi người dùng khóa của chính mình. Bạn chỉ cần cấu hình dịch vụ sẽ dùng.

1. Dừng server bằng **Ctrl+C**. Mở tệp `.env` nằm cùng thư mục với `CHAY.cmd` bằng Notepad hoặc VS Code. Nếu thiếu, sao chép `.env.example` thành `.env`. Hãy bật hiển thị phần mở rộng để tránh tên `.env.txt`.
2. Tìm dòng của nhà cung cấp trong bảng dưới và dán khóa ngay sau dấu `=`. Nếu dòng bắt đầu bằng `#`, xóa dấu đó để kích hoạt. Lưu tệp với mã hóa UTF-8.
3. Mở lại **CHAY.cmd**. Khi tạo bộ, chọn đúng **Provider** và **Model**. Với bộ đã tạo, mở phần cài đặt của bộ, đổi hai trường này rồi bấm **Lưu cài đặt**. Chỉ chọn model mà tài khoản của bạn sử dụng được.
4. Thử một chương ngắn, kiểm tra kết quả và chi phí của dịch vụ trước khi chọn nhiều chương.

| Provider | Biến cần điền trong `.env` |
| --- | --- |
| Google Gemini | `GEMINI_API_KEY` |
| OpenAI | `OPENAI_API_KEY` |
| Claude | `ANTHROPIC_API_KEY` |
| OpenAI-compatible | `COMPAT_BASE_URL` và `COMPAT_API_KEY` nếu dịch vụ yêu cầu |
| Ollama | Chạy Ollama và tải sẵn model trên máy. Đặt `OLLAMA_HOST` nếu dùng địa chỉ khác mặc định. |
| Mock | Để trống các khóa. |

Khi dùng dịch vụ trực tuyến, đoạn văn, văn cảnh và các thông tin liên quan của bộ truyện có thể được gửi đi. Hãy giữ kín `.env`. Không đưa tệp này vào Git, ảnh chụp màn hình hoặc file chia sẻ.

## 3. Nhập và biên tập Light Novel

- **Dán văn bản hoặc nhập TXT** trong **Chương → Thêm chương**. Kiểm tra số chương, tiêu đề và việc xuống đoạn trước khi lưu.
- **Nhập EPUB** bằng cách chọn tệp, chờ màn hình xem trước, chọn các chương cần lấy rồi kiểm tra số chương trước khi nhập.
- **Đã có bản tiếng Việt** thì chọn **Bản dịch tiếng Việt có sẵn, giữ nguyên** khi nhập. Dùng lựa chọn này cho các chương đầu đã dịch rồi, sau đó nhập những chương còn lại bằng ngôn ngữ gốc.
- **Giữ tên và cách xưng hô nhất quán** bằng cách thêm tên riêng vào **Thuật ngữ**, rà lại **Nhân vật**, ghi bối cảnh và giọng văn trong phần văn phong. Duyệt từ mới sau một vài chương đầu rồi mới dịch hàng loạt.
- **Rà bản dịch** bằng chế độ **Sửa** trong chương để đối chiếu từng đoạn. Kiểm tra **Cảnh báo** trước khi thay một cụm từ ở nhiều chương. Khi mạng bị ngắt, bấm **Dịch tiếp** để hoàn thành phần còn thiếu.
- **Xuất bản dịch** bằng mục **Tải về .txt** trong menu của chương. Bản TXT không chứa toàn bộ cấu hình và bộ thuật ngữ của truyện.

## 4. Nhập và dịch Manga

1. Chọn **Dịch truyện → Manga**, tạo bộ và chọn ngôn ngữ gốc, hướng đọc, nhà cung cấp cùng model hỗ trợ ảnh. Có thể đặt **Model OCR riêng** trong **Cài đặt manga**.
2. Vào **Chương → Thêm chương**, chọn ảnh rời hoặc ZIP/CBZ, kiểm tra thứ tự rồi bấm **Nhập ảnh**. Với nhiều tệp CBZ/ZIP, kiểm tra số chương và các chương trùng trong bảng xem trước. Có thể lưu đường dẫn thư mục tải sẵn, chẳng hạn thư mục FMD2, rồi bấm **Quét thư mục**.
3. Lần đầu, bỏ chọn **Đọc chữ sau khi nhập** và **Dịch luôn** để chủ động kiểm tra ảnh. Nếu ảnh đã là bản Việt, đánh dấu **Ảnh đã có chữ tiếng Việt** ngay lúc nhập. Bạn có thể đọc ảnh đó trực tiếp.
4. Với ảnh tiếng nước ngoài, bấm **Đọc chữ** để nhận dạng lời thoại bằng API. Mở **Sửa khung** và kiểm tra chữ gốc, thứ tự đọc, khung thừa hoặc sót. Có thể kéo, đổi kích thước hoặc đọc lại một khung.
5. Bấm **Dịch**, so sánh bản gốc và bản dịch, chỉnh chữ trong khung rồi đọc thử ở kích thước màn hình thực tế. Từ chương có thể xuất trang PNG hoặc tải cả chương dưới dạng CBZ.

**Ảnh và chi phí.** Nhận dạng chữ gửi ảnh cho nhà cung cấp. Dịch là một bước riêng. Bộ manga mới có thể bật sẵn **Dịch kèm ảnh** để hỗ trợ nhận diện người nói. Tắt tùy chọn này nếu chỉ muốn gửi văn bản ở bước dịch. Thao tác đó không ngăn gửi ảnh khi bấm **Đọc chữ**. Đọc lại trang hoặc khung có thể phát sinh lượt gọi mới.

## 5. Nhập từ đường dẫn web

Nhập trực tiếp TXT, EPUB, ảnh và CBZ/ZIP hoạt động với cấu hình mặc định. Hãy dùng các nguồn mà bạn được phép truy cập và sử dụng.

- Với nguồn MangaDex, mở **Từ MangaDex** trong bộ manga, dán liên kết bộ hoặc chương, chọn ngôn ngữ, kiểm tra chương cần lấy và tùy chọn dịch trước khi tải. Tính năng này phụ thuộc vào khả năng truy cập nguồn.
- Tiện ích Chrome dùng cho **Nhập từ link** yêu cầu **HTTPS tin cậy trên cùng máy**. Bản tải về không có chứng chỉ riêng. Chỉ dùng khi bạn đã có chứng chỉ hợp lệ cho `127.0.0.1` hoặc `localhost` và khóa tương ứng. Đặt đường dẫn trong `NT_SSL_CERTFILE` và `NT_SSL_KEYFILE` ở `.env`, rồi mở lại server.
- Mở `chrome://extensions`, bật **Developer mode**, chọn **Load unpacked** và trỏ tới thư mục `browser-extension` chứa `manifest.json`. Mở tiện ích, điền địa chỉ HTTPS của server và bấm **Kết nối**. Giữ tab kết nối mở rồi nhập đường dẫn chương trong ứng dụng. Nếu chưa thiết lập HTTPS, bạn vẫn có thể nhập bằng tệp.

## 6. Đọc, lưu và tắt ứng dụng

Trong **Đọc truyện**, chọn đúng **Light Novel** hoặc **Manga** rồi mở mục lục hoặc **Đọc tiếp**. Với truyện chữ, chọn một đoạn để ghi chú và xem lại trong **Sổ tay**. Với manga, chọn hướng lật trang hoặc cuộn dọc. Muốn nhập hoặc sửa chương, chuyển về **Dịch truyện**.

**Để sao lưu**, đợi tác vụ hoàn tất, đóng server và sao chép cả thư mục `data` cạnh `app` ra nơi riêng. Nếu đã đặt `NT_DATA_DIR`, sao lưu thư mục đó. Khi chuyển máy, cài ứng dụng trước, dừng server, giữ bản sao dữ liệu trên máy đích nếu có rồi đặt lại thư mục dữ liệu đúng vị trí. Tự cấu hình lại `.env` trên máy mới. `app/data` là từ điển đi kèm ứng dụng.

**Để tắt**, nhấn **Ctrl+C** trong cửa sổ đang chạy server. Đóng tab trình duyệt vẫn để tiến trình và tác vụ đang làm tiếp tục chạy. Lần sau chỉ cần mở **CHAY.cmd**.

## 7. Xử lý sự cố

| Hiện tượng | Cách xử lý |
| --- | --- |
| Không tìm thấy `py` hoặc `python` | Cài Python 3.11 64-bit kèm launcher, đóng cửa sổ cũ và chạy lại **CAI-DAT.cmd**. |
| Báo thiếu thư viện hoặc `No module named ...` | Chạy lại **CAI-DAT.cmd** trong thư mục đã giải nén, kiểm tra kết nối mạng và đợi báo thành công. Tệp `.env` đã có được giữ lại. |
| Trình duyệt không vào được | Kiểm tra cửa sổ **CHAY.cmd**. Dùng chính xác địa chỉ ở dòng `Uvicorn running on`. Mặc định dùng `http`. |
| Cổng 8000 đã có server | Thử mở trang đang chạy. Nếu cần một phiên riêng, đặt `NT_PORT=8001` trong `.env` rồi mở lại server và dùng cổng mới. |
| Báo thiếu khóa hoặc lỗi 401/403 | Kiểm tra tên tệp `.env`, tên biến, Provider và quyền dùng model, rồi khởi động lại server. |
| Lỗi 429 hoặc hết hạn mức | Kiểm tra hạn mức và chi phí trong tài khoản dịch vụ. Khi dùng được trở lại, chọn **Dịch tiếp**. |
| Không tìm thấy truyện | Kiểm tra đúng khu Light Novel/Manga, thư mục dữ liệu và **Thùng rác** trong xưởng dịch. |
| Chữ manga sai hoặc thiếu khung | Kiểm tra ngôn ngữ gốc, model hỗ trợ ảnh và cờ ảnh đã có tiếng Việt. Dùng **Sửa khung** để chỉnh từng vùng trước khi dịch lại. |
