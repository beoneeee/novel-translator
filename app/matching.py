"""Chọn thuật ngữ và nhân vật liên quan tới đoạn văn đang dịch (giữ prompt gọn)."""
from __future__ import annotations

import re
from functools import lru_cache

from .config import CJK
from .models import Character, GlossaryEntry


@lru_cache(maxsize=4096)
def _word_pattern(needle: str):
    return re.compile(rf"(?<!\w){re.escape(needle)}(?!\w)", re.IGNORECASE)


# chữ thường của cả chương được dùng lại cho hàng trăm thuật ngữ: chuỗi Python tự nhớ hash nên tra cache rẻ
_lower = lru_cache(maxsize=512)(str.lower)


def _contains(text: str, needle: str, lang: str) -> bool:
    if not needle:
        return False
    if lang in CJK:
        return needle in text
    # Tiếng Anh: khớp nguyên từ, không phân biệt hoa thường. Lọc nhanh bằng so chuỗi con (điều kiện cần),
    # chỉ chạy regex chậm khi chương thật sự chứa chuỗi đó: dò 200 thuật ngữ × 400 chương từ ~20 s còn < 1 s
    if _lower(needle) not in _lower(text):
        return False
    return _word_pattern(needle).search(text) is not None


def match_glossary(
    text: str, entries: list[GlossaryEntry], lang: str, limit: int = 120
) -> list[GlossaryEntry]:
    hits = [e for e in entries if _contains(text, e.source, lang)]
    hits.sort(key=lambda e: (-len(e.source), e.source))
    return hits[:limit]


def match_characters(
    text: str, chars: list[Character], lang: str, limit: int = 40
) -> list[Character]:
    out = []
    for c in chars:
        names = [c.name_src, *c.aliases]
        if any(_contains(text, n, lang) for n in names):
            out.append(c)
    return out[:limit]
