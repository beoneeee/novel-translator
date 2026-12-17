"""Serve only the public iPhone installation files, never the private certificate keys.

Run after generating certs/lan.pem and certs/ca/rootCA.pem:
    python tools/serve_iphone_setup.py --host-ip 192.168.1.100
"""
import argparse
from functools import partial
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import plistlib
import ssl
import uuid

ROOT = Path(__file__).resolve().parents[1]


def installation_files(host_ip: str, https_port: int = 8000) -> dict:
    pem = (ROOT / "certs/ca/rootCA.pem").read_text(encoding="ascii")
    certificate = ssl.PEM_cert_to_DER_cert(pem)
    profile = {
        "PayloadContent": [{
            "PayloadCertificateFileName": "NovelTranslator-RootCA.cer",
            "PayloadContent": certificate,
            "PayloadDescription": "Tin cậy HTTPS cho Novel Translator trong mạng nội bộ của bạn.",
            "PayloadDisplayName": "Novel Translator – Chứng chỉ Wi-Fi nhà",
            "PayloadIdentifier": "local.noveltranslator.rootca",
            "PayloadType": "com.apple.security.root",
            "PayloadUUID": str(uuid.uuid4()),
            "PayloadVersion": 1,
        }],
        "PayloadDisplayName": "Novel Translator – HTTPS nội bộ",
        "PayloadDescription": "Chỉ chứa chứng chỉ gốc HTTPS của máy tính chạy Novel Translator. Không quản lý thiết bị.",
        "PayloadIdentifier": "local.noveltranslator.https",
        "PayloadOrganization": "Novel Translator Local",
        "PayloadRemovalDisallowed": False,
        "PayloadType": "Configuration",
        "PayloadUUID": str(uuid.uuid4()),
        "PayloadVersion": 1,
    }
    app_url = f"https://{host_ip}:{https_port}"
    page = f"""<!doctype html><html lang="vi"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Cài Novel Translator trên iPhone</title>
<style>body{{font:17px/1.65 system-ui;margin:24px auto;padding:0 20px;max-width:650px;background:#f6f6f3;color:#1d1d1b}}
h1{{font-size:26px}}a{{color:#2f6f5e}}.button{{display:inline-block;background:#2f6f5e;color:white;padding:12px 18px;border-radius:8px;text-decoration:none}}
li{{margin-bottom:16px}}small{{color:#6b6b66}}</style>
<h1>Đọc truyện khi máy tính tắt</h1><p>Mở trang này bằng <b>Safari</b>, trên iPhone cùng Wi-Fi với máy tính.</p>
<ol><li><a class="button" href="/novel-translator.mobileconfig">Tải hồ sơ chứng chỉ</a><br>Chọn <b>Cho phép</b> khi được hỏi tải hồ sơ.</li>
<li>Mở <b>Cài đặt → Đã tải về hồ sơ</b> (hoặc <b>Cài đặt chung → VPN &amp; Quản lý thiết bị</b>).
Chọn <b>Novel Translator – HTTPS nội bộ → Cài đặt</b>, nhập mật mã iPhone và xác nhận.
Hồ sơ do máy tính tự tạo nên iPhone có thể báo “Chưa được ký”; hồ sơ chỉ cài chứng chỉ, không quản lý thiết bị.</li>
<li>Mở <b>Cài đặt → Cài đặt chung → Giới thiệu → Cài đặt tin cậy chứng nhận</b>.
Bật tin cậy đầy đủ cho chứng chỉ <b>mkcert</b> vừa cài và xác nhận.</li>
<li>Quay lại Safari, <a class="button" href="{escape(app_url)}">Mở Novel Translator</a>.
Địa chỉ là <b>{escape(app_url)}</b>. Trang phải mở mà không có cảnh báo chứng chỉ.</li>
<li>Chọn <b>Chia sẻ → Thêm vào MH chính</b>. Mở app từ biểu tượng mới,
chọn bộ truyện → <b>Tải truyện về máy</b>. Giữ app mở đến khi tải xong.</li>
<li>Bật chế độ máy bay, đóng/mở lại app và kiểm tra đọc chương, xem ảnh. Bật lại Wi-Fi để đồng bộ tiến độ.</li></ol>
<p><small>Chỉ cài chứng chỉ này trên thiết bị của bạn. Chứng chỉ cho phép tin cậy HTTPS do máy tính của bạn ký.
Trang cài đặt chỉ cung cấp chứng chỉ công khai; không cung cấp khóa riêng hay API key.</small></p>
<p><a href="/rootCA.cer">Tải chứng chỉ .cer riêng</a> (nếu không dùng hồ sơ).</p></html>"""
    return {
        "/": ("text/html; charset=utf-8", page.encode("utf-8")),
        "/novel-translator.mobileconfig": ("application/x-apple-aspen-config", plistlib.dumps(profile)),
        "/rootCA.cer": ("application/x-x509-ca-cert", certificate),
    }


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, files, **kwargs):
        self.files = files
        super().__init__(*args, **kwargs)

    def do_GET(self):
        item = self.files.get(self.path.split("?", 1)[0])
        if not item:
            self.send_error(404)
            return
        mime, content = item
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(content)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host-ip", required=True)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--https-port", type=int, default=8000)
    args = parser.parse_args()
    files = installation_files(args.host_ip, args.https_port)
    public_dir = ROOT / "certs/iphone"
    public_dir.mkdir(parents=True, exist_ok=True)
    for route, (_, content) in files.items():
        (public_dir / (route[1:] or "index.html")).write_bytes(content)
    print(f"iPhone setup: http://{args.host_ip}:{args.port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", args.port), partial(Handler, files=files)).serve_forever()
