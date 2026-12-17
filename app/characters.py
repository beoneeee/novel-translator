"""Danh sách nhân vật thay cho Knowledge graph.

- Nhân vật mới + mô tả ngắn được AI thêm trong bước "báo từ mới" sau mỗi chương (không thêm lượt gọi).
- Tần suất xuất hiện ĐẾM TRÊN MÁY: tên gốc / biệt danh có trong bản gốc của chương nào (chương chỉ có
  bản Việt thì tìm tên Việt). Không tốn token, luôn đúng với dữ liệu hiện tại.
- Arc truyện: người dùng khai báo, hoặc AI chia từ tiêu đề + tóm tắt chương, có thể kèm thông tin lấy từ một trang web.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from html.parser import HTMLParser

from .matching import _contains
from .models import Arc, Character
from .new_terms import term_key
from .storage import BadRequest, Store

MAIN_LIMIT = 8            # tối đa số nhân vật "chính"
lock = threading.RLock()  # thêm từ tác vụ dịch và sửa từ giao diện có thể chạy cùng lúc
_HONORIFIC = re.compile(r"(?:[-\s](?:san|chan|kun|sama|dono|senpai|sensei|tan|nee|nii))$", re.I)
_GENERIC = {term_key(x) for x in ('Vua','Nữ hoàng','Ma Vương','Thánh Nữ','Dũng Sĩ','Công chúa','Hoàng tử')}

def duplicate_candidates(chars: list[Character], counts: dict[str,int] | None = None) -> list[dict]:
    counts=counts or {}
    def names(c): return list(dict.fromkeys([c.name_src,c.name_vi,*c.aliases]))
    def norm(s):
        value=term_key(s)
        while True:
            shorter=_HONORIFIC.sub('',value).strip()
            if shorter==value:return value
            value=shorter
    candidates=[]
    for i,a in enumerate(chars):
        for b in chars[i+1:]:
            pairs=[(x,y) for x in names(a) if x.strip() for y in names(b) if y.strip()]
            match=None
            for x,y in pairs:
                nx,ny=norm(x),norm(y)
                if len(nx)<=2 or len(ny)<=2 or nx in _GENERIC or ny in _GENERIC:continue
                if nx==ny:match=('Kính ngữ hoặc tên trùng nhau',100)
                elif re.search(r'(?<!\w)'+re.escape(nx)+r'(?!\w)',ny) or re.search(r'(?<!\w)'+re.escape(ny)+r'(?!\w)',nx):match=('Một tên nằm đủ trong tên còn lại',85)
                if match:break
            if not match:continue
            score_a,score_b=counts.get(a.id,0),counts.get(b.id,0)
            keep,other=(a,b) if (score_a,len(max(names(a),key=len))) >= (score_b,len(max(names(b),key=len))) else (b,a)
            candidates.append({'keep':keep.id,'other':other.id,'reason':match[0],'score':match[1]})
    return candidates

def duplicates(store: Store, sid: str) -> list[dict]:
    dismissed={tuple(sorted(pair)) for pair in store.get_character_dismissed(sid)}
    chars=store.get_characters(sid)
    counts={cid:len(nums) for cid,nums in presence(store,sid,chars).items()}
    return [pair for pair in duplicate_candidates(chars,counts) if tuple(sorted((pair['keep'],pair['other']))) not in dismissed]

# ---------------- thống kê xuất hiện ----------------
# file chương → (chữ ký file, chữ ký danh sách tên, tập id nhân vật có mặt)
_PRESENCE: dict[str, tuple] = {}


def names_of(c: Character) -> list[str]:
    return [n for n in dict.fromkeys([c.name_src.strip(), *[a.strip() for a in c.aliases]]) if n]


def presence(store: Store, sid: str, chars: list[Character]) -> dict[str, list[float]]:
    """id nhân vật → danh sách số chương có mặt (tăng dần)."""
    lang = store.get_series(sid).source_lang
    sig_names = hashlib.sha1(json.dumps([(c.id, names_of(c), c.name_vi) for c in chars], ensure_ascii=False).encode()).hexdigest()
    out: dict[str, list[float]] = {c.id: [] for c in chars}
    if not chars:
        return out
    for meta in store.list_chapters(sid):
        path = store._chapter_path(sid, meta.id)
        try:
            st = path.stat(); sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            continue
        hit = _PRESENCE.get(str(path))
        if hit and hit[0] == sig and hit[1] == sig_names:
            found = hit[2]
        else:
            ch = store.get_chapter(sid, meta.id)
            src = '\n'.join([ch.title_src, *[p.src for p in ch.paragraphs if p.src]])
            vi = '\n'.join([ch.title_vi, *[p.vi for p in ch.paragraphs if p.vi and not p.src]])
            found = set()
            for c in chars:
                if any(_contains(src, n, lang) for n in names_of(c)) or (
                        vi.strip() and c.name_vi.strip() and _contains(vi, c.name_vi.strip(), 'en')):
                    found.add(c.id)
            _PRESENCE[str(path)] = (sig, sig_names, found)
        for cid in found:
            out[cid].append(meta.number)
    return out


def overview(store: Store, sid: str) -> dict:
    chars = store.get_characters(sid)
    seen = presence(store, sid, chars)
    rows = []
    for c in chars:
        nums = seen.get(c.id, [])
        rows.append({**c.model_dump(), 'present': nums, 'count': len(nums),
                     'first': nums[0] if nums else c.first_ch, 'last': nums[-1] if nums else c.first_ch})
    # phân hạng theo số chương có mặt: chính = nhóm đầu, thường xuất hiện = từ 5% số chương (ít nhất 3)
    total = sum(1 for m in store.list_chapters(sid) if m.total)
    ranked = sorted(rows, key=lambda r: -r['count'])
    main_ids = {r['id'] for r in ranked[:MAIN_LIMIT] if r['count'] >= 3}
    frequent = max(3, round(total * 0.05))
    for r in rows:
        r['tier'] = 'main' if r['id'] in main_ids else 'frequent' if r['count'] >= frequent else 'minor'
    cfg = store.get_series(sid)
    return {'characters': rows, 'arcs': [a.model_dump() for a in store.get_arcs(sid)],
            'tracking': bool(cfg.track_characters), 'detect_new_terms': cfg.detect_new_terms, 'chapters': total}


# ---------------- thêm / gộp ----------------
def find_character(chars: list[Character], name: str) -> Character | None:
    key = term_key(name)
    if not key:
        return None
    return next((c for c in chars if key in {term_key(n) for n in names_of(c)} or key == term_key(c.name_vi)), None)


def add_detected(store: Store, sid: str, items: list[dict], chapter_number) -> int:
    """Nhân vật AI báo trong bước dò từ mới. Tên khác của nhân vật đã có → thêm vào biệt danh."""
    added = 0
    with lock:
        chars = store.get_characters(sid)
        changed = False
        for d in items:
            src, vi = str(d.get('source', '')).strip(), str(d.get('used', '')).strip()
            if not src:
                continue
            alias_of = str(d.get('alias_of', '') or '').strip()
            owner = find_character(chars, alias_of) if alias_of else None
            if owner:
                if not find_character([owner], src):
                    owner.aliases.append(src); changed = True
                continue
            if find_character(chars, src):
                continue
            chars.append(Character(name_src=src, name_vi=vi, auto=True, first_ch=chapter_number,
                                    gender=_clip(d.get('gender'), 20), description=_clip(d.get('description'), 300),
                                    faction=_clip(d.get('faction'), 120),notes=[{'ch':chapter_number,'text':_clip(d.get('description'),300)}] if d.get('description') else []))
            added += 1; changed = True
        if changed:
            store.save_characters(sid, chars)
    return added


def from_glossary(store: Store, sid: str) -> int:
    """Tạo nhân vật từ các mục thuật ngữ loại Tên (không gọi AI)."""
    with lock:
        chars = store.get_characters(sid)
        added = 0
        for g in store.get_glossary(sid):
            if g.kind != 'name' or not g.source.strip() or find_character(chars, g.source):
                continue
            chars.append(Character(name_src=g.source.strip(), name_vi=g.target.strip(), aliases=[],
                                   description=g.note.strip()[:300], auto=True))
            added += 1
        if added:
            store.save_characters(sid, chars)
        return added


def merge(store: Store, sid: str, keep: str, other: str) -> Character:
    if keep == other:
        raise BadRequest('Chọn hai nhân vật khác nhau để gộp')
    with lock:
        chars = store.get_characters(sid)
        a = next((c for c in chars if c.id == keep), None)
        b = next((c for c in chars if c.id == other), None)
        if not a or not b:
            raise BadRequest('Không tìm thấy nhân vật cần gộp')
        for n in names_of(b) + ([b.name_vi] if b.name_vi and b.name_vi != a.name_vi else []):
            if n not in names_of(a) and term_key(n) != term_key(a.name_vi):
                a.aliases.append(n)
        if a.description and b.description and a.description != b.description:
            a.description=(a.description+'\n\n'+b.description)[:2000]
        elif not a.description:a.description=b.description
        a.notes=list({json.dumps(n,ensure_ascii=False,sort_keys=True):n for n in [*a.notes,*b.notes]}.values())
        a.locked=a.locked or b.locked
        for field in ('gender', 'faction', 'speech_style', 'address', 'name_vi'):
            if not getattr(a, field).strip() and getattr(b, field).strip():
                setattr(a, field, getattr(b, field))
        if b.first_ch is not None and (a.first_ch is None or b.first_ch < a.first_ch):
            a.first_ch = b.first_ch
        store.save_characters(sid, [c for c in chars if c.id != other])
        return a


def rename_from_term(store: Store, sid: str, source: str, target: str) -> None:
    """Chốt cách dịch một tên ở mục Từ mới → nhân vật cùng tên gốc (chưa sửa tay) dùng tên đó."""
    with lock:
        chars = store.get_characters(sid)
        c = find_character(chars, source)
        if c and not c.locked and term_key(c.name_src) == term_key(source) and c.name_vi != target:
            c.name_vi = target
            store.save_characters(sid, chars)


def _clip(v, n: int) -> str:
    v = str(v or '').strip()
    return '' if v.lower() in {'không rõ', 'unknown', 'n/a', '-'} and n <= 20 else v[:n]


# ---------------- AI cập nhật mô tả ----------------
DESCRIBE_SYSTEM = """\
You keep a short character list for a {src_name} light novel being translated into Vietnamese.
For each character you get the current note and a few recent excerpts ([src] original / [vi] translation).
Update what the excerpts show. Return ONLY a JSON array, one object per character:
{{"id": "<id>", "gender": "<nam|nữ|không rõ>", "description": "<1–2 câu tiếng Việt: là ai, vai trò, quan hệ chính TÍNH ĐẾN đoạn trích mới nhất>",
  "faction": "<vùng đất / quốc gia / phe, tiếng Việt, rỗng nếu chưa rõ>"}}
Rules: base everything on the excerpts and current note; do not invent; keep Vietnamese names exactly as the translation writes them.
"""


def describe_evidence(store: Store, sid: str, chars: list[Character], seen: dict, per_char: int = 3) -> str:
    lang = store.get_series(sid).source_lang
    blocks = []
    for c in chars:
        lines = [f"### id={c.id} | {c.name_vi or c.name_src} ({', '.join(names_of(c))})",
                 f"note: giới tính={c.gender or '?'}; phe={c.faction or '?'}; mô tả={c.description or '(chưa có)'}"]
        taken = 0
        for number in reversed(seen.get(c.id, [])):
            if taken >= per_char:
                break
            ch = store.get_chapter(sid, store.chapter_id(number))
            for p in ch.paragraphs:
                hit = any(_contains(p.src or '', n, lang) for n in names_of(c)) or (
                    not p.src and c.name_vi and _contains(p.vi or '', c.name_vi, 'en'))
                if hit and p.vi:
                    lines.append(f"[ch {number}] " + (f"[src] {p.src[:400]} " if p.src else '') + f"[vi] {p.vi[:400]}")
                    taken += 1
                    break
        blocks.append('\n'.join(lines))
    return '\n\n'.join(blocks)


async def describe(store: Store, sid: str, ids: list[str]) -> dict:
    from .providers import complete_for
    from .translator import LANGUAGES, _parse_json_array

    cfg = store.get_series(sid)
    chars = store.get_characters(sid)
    picked = [c for c in chars if c.id in set(ids) and not c.locked][:15]
    if not picked:
        raise BadRequest('Không có nhân vật nào để cập nhật (nhân vật đã sửa tay được giữ nguyên).')
    seen = presence(store, sid, chars)
    res = await complete_for(cfg, system=DESCRIBE_SYSTEM.format(src_name=LANGUAGES.get(cfg.source_lang, cfg.source_lang)),
                             user=describe_evidence(store, sid, picked, seen), temperature=0.2, max_tokens=4000, task='characters')
    updates = {str(d.get('id')): d for d in _parse_json_array(res.text) if isinstance(d, dict)}
    changed = 0
    with lock:
        chars = store.get_characters(sid)
        for c in chars:
            d = updates.get(c.id)
            if not d or c.locked:
                continue
            for field, n in (('gender', 20), ('description', 300), ('faction', 120)):
                value = _clip(d.get(field), n)
                if value and value != getattr(c, field):
                    setattr(c, field, value); changed += 1
                    if field=='description':
                        latest=max((float(ch) for ch in seen.get(c.id,[])),default=float(c.first_ch or 0))
                        c.notes.append({'ch':_num(latest),'text':value})
        store.save_characters(sid, chars)
    return {'updated': changed, 'characters': len(picked), 'input_tokens': res.input_tokens, 'output_tokens': res.output_tokens}


# ---------------- arc truyện ----------------
ARCS_SYSTEM = """\
You split a {src_name} light novel into story arcs for a Vietnamese translator's character list.
You get the chapter list (number | title | short summary when available) and, optionally, reference notes about the
series' arcs (for example from a fan wiki). Return ONLY a JSON array of arcs in reading order:
[{{"name": "<tên arc tiếng Việt, ngắn; giữ tên riêng như bản dịch dùng>", "start": <first chapter number>, "end": <last chapter number>,
   "summary": "<1–2 câu tiếng Việt>"}}]
Rules:
- Use only chapter numbers from the list; arcs must not overlap and should cover the listed chapters in order.
- Prefer the reference notes for arc names and boundaries when they match the chapter titles; map volume/arc names to
  the chapter numbers of THIS list (numbering may differ from the reference).
- Without reference notes, infer arcs from changes of location, main conflict or volume titles. Typical arcs are 10–60 chapters.
"""
ARC_LIST_CHARS = 60000
ARC_REFERENCE_CHARS = 30000


def arc_listing(store: Store, sid: str) -> str:
    metas = [m for m in store.list_chapters(sid) if m.total]
    rows = []
    for m in metas:
        ch = store.get_chapter(sid, m.id)
        rows.append((m.number, (ch.title_vi or ch.title_src or '').strip(), re.sub(r'\s+', ' ', ch.summary or '').strip()))
    # thu ngắn tóm tắt dần cho vừa giới hạn; tiêu đề luôn giữ
    for cap in (240, 160, 100, 60, 0):
        text = '\n'.join(f"{n} | {t}" + (f" | {s[:cap]}" if cap and s else '') for n, t, s in rows)
        if len(text) <= ARC_LIST_CHARS:
            return text
    return text[:ARC_LIST_CHARS]


async def guess_arcs(store: Store, sid: str, reference: str = '') -> dict:
    from .providers import complete_for
    from .translator import LANGUAGES, _parse_json_array

    cfg = store.get_series(sid)
    numbers = [m.number for m in store.list_chapters(sid) if m.total]
    if not numbers:
        raise BadRequest('Bộ truyện chưa có chương nào')
    user = f"<chapters>\n{arc_listing(store, sid)}\n</chapters>"
    if reference.strip():
        user += f"\n\n<reference_notes>\n{reference.strip()[:ARC_REFERENCE_CHARS]}\n</reference_notes>"
    res = await complete_for(cfg, system=ARCS_SYSTEM.format(src_name=LANGUAGES.get(cfg.source_lang, cfg.source_lang)),
                             user=user, temperature=0.2, max_tokens=6000, task='arcs')
    arcs = clean_arcs(_parse_json_array(res.text), numbers)
    if not arcs:
        raise BadRequest('AI không trả về danh sách arc hợp lệ. Thử lại hoặc nhập tay.')
    return {'arcs': [a.model_dump() for a in arcs], 'used_reference': bool(reference.strip()),
            'input_tokens': res.input_tokens, 'output_tokens': res.output_tokens}


def clean_arcs(items, numbers: list) -> list[Arc]:
    lo, hi = min(numbers), max(numbers)
    out: list[Arc] = []
    for d in items:
        if not isinstance(d, dict):
            continue
        try:
            start, end = float(d.get('start')), float(d.get('end'))
        except (TypeError, ValueError):
            continue
        name = str(d.get('name', '')).strip()[:200]
        if not name:
            continue
        start, end = max(lo, min(start, end)), min(hi, max(start, end))
        if start > end:
            continue
        out.append(Arc(name=name, start=_num(start), end=_num(end), summary=str(d.get('summary', '')).strip()[:2000]))
    out.sort(key=lambda a: a.start)
    # bỏ phần chồng lấn: arc sau bắt đầu sau khi arc trước kết thúc
    fixed: list[Arc] = []
    for a in out:
        if fixed and a.start <= fixed[-1].end:
            nxt = [n for n in numbers if n > fixed[-1].end]
            if not nxt or nxt[0] > a.end:
                continue
            a.start = nxt[0]
        fixed.append(a)
    return fixed


def _num(v: float):
    return int(v) if float(v).is_integer() else round(v, 2)


# ---------------- lấy thông tin arc từ một trang web ----------------
class _Text(HTMLParser):
    SKIP = {'script', 'style', 'noscript', 'nav', 'footer', 'header', 'aside', 'form', 'svg', 'iframe', 'template'}
    BLOCK = {'p', 'div', 'li', 'tr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'section', 'article', 'br', 'dt', 'dd', 'table'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []; self.skip = 0; self.title = ''; self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP: self.skip += 1
        if tag == 'title': self._in_title = True
        if tag in self.BLOCK or tag.startswith('h'): self.parts.append('\n')
        if tag in ('h1', 'h2', 'h3', 'h4'): self.parts.append('## ')

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip: self.skip -= 1
        if tag == 'title': self._in_title = False
        if tag in self.BLOCK: self.parts.append('\n')

    def handle_data(self, data):
        if self._in_title: self.title += data
        if not self.skip: self.parts.append(data)


def page_text(html: str) -> tuple[str, str]:
    p = _Text(); p.feed(html); p.close()
    text = re.sub(r'[ \t\r\f\v]+', ' ', ''.join(p.parts))
    text = re.sub(r'\n\s*\n+', '\n\n', text).strip()
    return re.sub(r'\s+', ' ', p.title).strip(), text


async def fetch_reference(url: str, *, transport=None) -> dict:
    """Tải trang (wiki, trang giới thiệu…) do người dùng đưa link, trả chữ để người dùng xem lại rồi mới gửi AI."""
    import httpx
    from urllib.parse import urlsplit
    from .web_import import public_url, _check_public_destination

    from urllib.parse import urljoin

    limit = 3 * 1024 * 1024
    current = public_url(url)
    status, body, kind, charset = 0, b'', '', None
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=20, follow_redirects=False, transport=transport,
                                     headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) NovelTranslator/ArcNotes',
                                              'Accept': 'text/html,text/plain;q=0.9,*/*;q=0.5'}) as client:
            for _ in range(5):
                if transport is None:
                    try:
                        await _check_public_destination(current)
                    except BadRequest:
                        raise BadRequest('Link trỏ tới địa chỉ nội bộ hoặc không tìm thấy máy chủ.') from None
                async with client.stream('GET', current) as r:
                    if r.is_redirect and r.headers.get('location'):
                        current = public_url(urljoin(current, r.headers['location']))
                        continue
                    status, kind, charset = r.status_code, r.headers.get('content-type', ''), r.charset_encoding
                    chunks, size = [], 0
                    async for part in r.aiter_bytes():
                        size += len(part)
                        if size > limit:
                            raise BadRequest('Trang quá lớn (hơn 3 MB). Copy phần nói về các arc rồi dán vào ô.')
                        chunks.append(part)
                    body = b''.join(chunks)
                break
    except httpx.HTTPError as e:
        raise BadRequest(f'Không tải được trang {urlsplit(current).hostname}: {type(e).__name__}. Mở trang trên trình duyệt rồi dán nội dung vào ô.') from e
    if status != 200:
        raise BadRequest(f'Trang trả HTTP {status or "?"} (có thể chặn tải tự động). Mở trang trên trình duyệt, copy phần nói về các arc rồi dán vào ô.')
    raw = body.decode(charset or 'utf-8', errors='replace')
    title, text = page_text(raw) if 'html' in kind or '<html' in raw[:500].lower() else ('', raw)
    if len(text) < 200:
        raise BadRequest('Trang gần như không có chữ (có thể cần đăng nhập hoặc chạy JavaScript). Copy nội dung rồi dán vào ô.')
    return {'title': title, 'text': text[:ARC_REFERENCE_CHARS], 'truncated': len(text) > ARC_REFERENCE_CHARS, 'url': current}
