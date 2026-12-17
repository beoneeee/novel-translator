"""Nhập truyện: giải mã file (UTF-8/GBK/Shift-JIS/EUC-KR) và tự tách chương."""
from __future__ import annotations

import re
import unicodedata

from .chunker import split_paragraphs

# Các dạng tiêu đề chương phổ biến: 第12章 / 第十二話 / Chapter 12 / 제12화 / 12화 / Chương 12
CHAPTER_HEADING_RE = re.compile(
    r"^\s*("
    r"第\s*[0-9０-９一二三四五六七八九十百千零〇两]+\s*[章话話回节節卷]"
    r"|chapter\s+\d+"
    r"|chương\s+\d+"
    r"|ch\.?\s*\d+"
    r"|제\s*\d+\s*[화장편]"
    r"|\d+\s*[화장]"
    r"|prologue|epilogue|プロローグ|エピローグ|序章|楔子|番外"
    r")[^\n]{0,80}$",
    re.IGNORECASE,
)

_ENCODINGS = {
    "zh": ["gb18030", "big5"],
    "ja": ["cp932", "euc-jp"],
    "ko": ["cp949"],
    "en": ["cp1252"],
    "vi": ["cp1258"],   # file tiếng Việt lưu bằng Windows-1258
}


def decode_bytes(data: bytes, lang: str = "en") -> str:
    """Giải mã rồi chuẩn hoá NFC: file Windows-1258 (và chữ chép từ một số trang web) lưu dấu tiếng Việt
    dạng tách rời "ơ" + dấu huyền; gộp lại để hiển thị và so khớp thuật ngữ đúng."""
    return unicodedata.normalize("NFC", _decode(data, lang))


def _decode(data: bytes, lang: str) -> str:
    """Thử UTF-8 trước, sau đó các bảng mã cũ theo ngôn ngữ nguồn."""
    for enc in ["utf-8-sig", "utf-16"] if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ["utf-8-sig"]:
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    for enc in _ENCODINGS.get(lang, []) + ["gb18030", "cp932", "cp949"]:
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def split_chapters(text: str) -> list[tuple[str, list[str]]]:
    """Tách một văn bản dài thành [(tiêu đề, [đoạn...]), ...] theo dòng tiêu đề chương.

    Nếu không tìm thấy tiêu đề nào, trả về một chương duy nhất không có tiêu đề.
    """
    paras = split_paragraphs(text)
    chapters: list[tuple[str, list[str]]] = []
    title, body = "", []
    found = False
    for p in paras:
        if len(p) <= 90 and CHAPTER_HEADING_RE.match(p):
            if found or body:
                chapters.append((title, body))
            title, body, found = p, [], True
        else:
            body.append(p)
    if found or body:
        chapters.append((title, body))
    # bỏ chương rỗng (ví dụ tiêu đề liền nhau)
    return [(t, b) for t, b in chapters if b]


def guess_number(filename: str) -> int | None:
    m = re.search(r"(\d+)", filename)
    return int(m.group(1)) if m else None
