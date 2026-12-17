"""Tách văn bản thành đoạn và gom thành các chunk để gửi cho mô hình."""
from __future__ import annotations

import re

Item = tuple[int, str]  # (id đoạn, nội dung). id 0 dành cho tiêu đề chương.


def split_paragraphs(text: str) -> list[str]:
    """Mỗi dòng không rỗng là một đoạn (truyện web thường xuống dòng giữa các đoạn)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("　", " ")
    out = []
    for line in text.split("\n"):
        line = line.strip()
        if line:
            out.append(line)
    return out


def chunk_items(items: list[Item], max_chars: int) -> list[list[Item]]:
    """Gom các đoạn liên tiếp thành chunk ≤ max_chars. Không bao giờ cắt giữa đoạn."""
    chunks: list[list[Item]] = []
    cur: list[Item] = []
    size = 0
    for it in items:
        n = len(it[1])
        if cur and size + n > max_chars:
            chunks.append(cur)
            cur, size = [], 0
        cur.append(it)
        size += n
    if cur:
        chunks.append(cur)
    return chunks


_FENCE_RE = re.compile(r"^\s*```[a-zA-Z]*\s*$")
_NUM_RE = re.compile(r"^\s*\[(\d+)\]\s?(.*)$")
# Thẻ bao của prompt mà mô hình đôi khi chép lại vào cuối câu trả lời (vd `</source>`).
_WRAPPERS = (
    "source|following_context|recent_translation|glossary|characters|story_graph|"
    "previous_chapters_summary|spelling_review|manga_bubbles|translation|output"
)
_WRAPPER_RE = re.compile(rf"\s*</?(?:{_WRAPPERS})(?:\s[^>]*)?>\s*$", re.I)


def format_numbered(items: list[Item]) -> str:
    return "\n".join(f"[{i}] {t}" for i, t in items)


def parse_numbered(text: str) -> dict[int, str]:
    """Đọc output dạng `[n] nội dung`. Bỏ qua lời dẫn trước đoạn đầu và hàng rào ```."""
    out: dict[int, str] = {}
    cur: int | None = None
    for line in text.splitlines():
        if _FENCE_RE.match(line):
            continue
        line = _WRAPPER_RE.sub("", line)
        m = _NUM_RE.match(line)
        if m:
            cur = int(m.group(1))
            out[cur] = m.group(2).strip()
        elif cur is not None and line.strip():
            out[cur] = (out[cur] + "\n" + line.strip()).strip()
    return out
