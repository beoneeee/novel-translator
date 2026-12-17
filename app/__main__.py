"""Chạy:
    python -m app          chỉ máy này mở được (http://127.0.0.1:8000)
    python -m app --lan    cho điện thoại / máy khác cùng Wi-Fi mở được; in sẵn đường dẫn cần gõ trên điện thoại

Mặc định server tự khởi động lại khi code trong app/ thay đổi (không cần tắt/bật tay sau mỗi lần cập nhật).
Lưu ý: tự khởi động lại sẽ dừng tác vụ dịch đang chạy (phần đã dịch vẫn được lưu, bấm "Dịch tiếp" để làm nốt).
Tắt tính năng này: đặt biến môi trường NT_RELOAD=0.
"""
import os
import socket
import sys
from pathlib import Path

import uvicorn

from .config import BASE_DIR, load_dotenv


def lan_ip() -> str | None:
    """Địa chỉ của máy trong mạng nội bộ (không gửi dữ liệu đi đâu: UDP connect chỉ để hệ điều hành chọn card mạng)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.0.1", 9))
            ip = s.getsockname()[0]
            return None if ip.startswith("127.") else ip
    except OSError:
        return None


def port_busy(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


if __name__ == "__main__":
    load_dotenv(BASE_DIR / ".env")
    # cửa sổ lệnh không dùng UTF-8 (cp1258...): in tiếng Việt không được thì thay ký tự, không làm sập server
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    lan ="--lan" in sys.argv[1:]
    host = "0.0.0.0" if lan else os.environ.get("NT_HOST", "127.0.0.1")
    port = int(os.environ.get("NT_PORT", "8000"))
    cert = os.environ.get("NT_SSL_CERTFILE")
    key = os.environ.get("NT_SSL_KEYFILE")
    if bool(cert) != bool(key):
        sys.exit("Cần đặt cả NT_SSL_CERTFILE và NT_SSL_KEYFILE để bật HTTPS.")
    scheme = "https" if cert else "http"
    if port_busy(port):
        print(f"\n[!] Cổng {port} đang có server khác chạy (có thể là server cũ chưa tắt hẳn).")
        print("    Đóng hẳn terminal đang chạy server cũ (biểu tượng thùng rác) rồi chạy lại lệnh này.\n")
        sys.exit(1)
    if host != "127.0.0.1":
        ip = lan_ip()
        print("\n  Mở trên máy này:      %s://127.0.0.1:%d" % (scheme, port))
        if ip:
            print("  Mở trên điện thoại:   %s://%s:%d   (điện thoại phải cùng Wi-Fi)" % (scheme, ip, port))
        if not cert:
            print("  Đọc offline trên điện thoại cần HTTPS. Xem mục PWA trong README.")
        print("  Lưu ý: app không có mật khẩu, chỉ nên dùng --lan ở Wi-Fi nhà.\n", flush=True)
    reload = os.environ.get("NT_RELOAD", "1") != "0"
    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        reload=reload,
        ssl_certfile=cert,
        ssl_keyfile=key,
        # chỉ theo dõi mã nguồn, không theo dõi thư mục data/ (ghi chương, ảnh không làm server khởi động lại)
        reload_dirs=[str(Path(__file__).resolve().parent)] if reload else None,
    )
