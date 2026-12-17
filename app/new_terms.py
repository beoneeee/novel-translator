"""Filter new-term suggestions against saved decisions and earlier translated chapters."""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from .matching import _contains
from .models import NewTerm
from .storage import Store


_PUNCT = str.maketrans({'’': "'", '‘': "'", '‐': '-', '‑': '-', '‒': '-', '–': '-', '—': '-', '−': '-'})
_DASH_RE, _SPACE_RE = re.compile(r'\s*-\s*'), re.compile(r'\s+')


def term_key(text: str) -> str:
    # hàm thuần, được gọi hàng chục nghìn lần với cùng tên thuật ngữ (kiểm tra đề xuất sửa, từ mới):
    # chuỗi ngắn đi qua cache; văn bản dài (cả chương) thì tính thẳng, không giữ trong cache
    text = text or ''
    return _term_key_cached(text) if len(text) <= 200 else _term_key(text)


def _term_key(text: str) -> str:
    text = unicodedata.normalize('NFKC', text).casefold().translate(_PUNCT)
    return _SPACE_RE.sub(' ', _DASH_RE.sub('-', text)).strip().strip('"“”')


_term_key_cached = lru_cache(maxsize=65536)(_term_key)


def known_term_keys(store: Store, sid: str, *, approved_only: bool = False) -> set[str]:
    names = []
    for g in store.get_glossary(sid):
        names.extend([g.source, g.target, *g.variants])
    for c in store.get_characters(sid):
        names.extend([c.name_src, c.name_vi, *c.aliases])
    for e in store.get_graph(sid).entities:
        if not approved_only or e.locked:
            names.extend([e.name_vi, *e.names_src, *e.aliases_vi])
    return {key for name in names if (key := term_key(name))}


# văn bản gốc đã chuẩn hóa của từng chương đã dịch, cache theo (mtime_ns, size) của file chương:
# mở bộ truyện vài trăm chương không phải đọc lại toàn bộ JSON mỗi lần
_TEXT_CACHE: dict[str, tuple] = {}


class TranslatedHistory:
    def __init__(self, store: Store, sid: str, before: float | None = None):
        self.lang = store.get_series(sid).source_lang
        self.chapters = []
        self.first = {}
        for meta in store.list_chapters(sid):
            if not meta.translated or (before is not None and meta.number >= before):
                continue
            f = store._chapter_path(sid, meta.id)
            try:
                st = f.stat()
            except FileNotFoundError:
                continue
            sig, hit = (st.st_mtime_ns, st.st_size), _TEXT_CACHE.get(str(f))
            if hit and hit[0] == sig:
                self.chapters.append((hit[1], hit[2]))
                continue
            chapter = store.get_chapter(sid, meta.id)
            text = '\n'.join(([chapter.title_src] if chapter.title_vi else [])
                             + [p.src for p in chapter.paragraphs if p.vi and p.src])
            entry = (chapter.number, term_key(text))
            _TEXT_CACHE[str(f)] = (sig, *entry)
            self.chapters.append(entry)

    def appeared_before(self, source: str, number: float | None) -> bool:
        if number is None:
            return False
        key = term_key(source)
        if key not in self.first:
            # cả hai đã chuẩn hóa (casefold) nên "có chuỗi con" là điều kiện cần: lọc nhanh bằng `in`
            # rồi mới chạy regex khớp nguyên từ (chậm) trên số ít chương thật sự chứa chuỗi đó
            self.first[key] = next((n for n, text in self.chapters
                                    if key in text and _contains(text, key, self.lang)), None)
        found = self.first[key]
        return found is not None and found < number


def reconcile_pending(store: Store, sid: str, items: list[NewTerm],
                      history: TranslatedHistory | None = None) -> list[NewTerm]:
    """Keep review records, resolving obsolete pending entries without touching translations.

    GET callers only receive this reconciled view. The next detector save persists it;
    a read must not overwrite decisions made concurrently by a translation job.
    """
    if not any(n.status == 'pending' for n in items):
        return items
    approved = known_term_keys(store, sid, approved_only=True)
    history = history or TranslatedHistory(store, sid)
    claimed = {term_key(n.source): n for n in items if n.status != 'pending'}
    for n in sorted((n for n in items if n.status == 'pending'), key=lambda n: float(n.first_ch or 0)):
        key = term_key(n.source)
        if key in approved:
            n.status = 'accepted'
        elif key in claimed:
            n.status = 'dismissed'
            survivor = claimed[key]
            survivor.chapters = list(dict.fromkeys([*survivor.chapters, *n.chapters]))
        elif history.appeared_before(n.source, n.first_ch):
            n.status = 'dismissed'
        else:
            claimed[key] = n
    return items
