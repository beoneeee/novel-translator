"""Cấu hình chung: đường dẫn dữ liệu, đọc .env, danh sách ngôn ngữ."""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path) -> None:
    """Đọc file .env đơn giản (KEY=VALUE), không ghi đè biến môi trường đã có."""
    if os.environ.get("NT_SKIP_DOTENV") == "1" or not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


load_dotenv(BASE_DIR / ".env")

DATA_DIR = Path(os.environ.get("NT_DATA_DIR", BASE_DIR / "data"))
STATIC_DIR = BASE_DIR / "static"

# Ngôn ngữ nguồn được hỗ trợ
LANGUAGES = {
    "en": "English",
    "ja": "Japanese",
    "zh": "Chinese",
    "ko": "Korean",
}

# Ngôn ngữ CJK không có khoảng trắng giữa từ → khớp chuỗi con, chunk nhỏ hơn
CJK = {"ja", "zh", "ko"}

DEFAULT_CHUNK_CHARS = {"en": 4000, "ja": 1500, "zh": 1500, "ko": 1800}
