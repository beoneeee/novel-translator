"""Đồ thị tri thức của bộ truyện: thực thể (nhân vật, địa danh...), quan hệ + xưng hô theo từng cặp, hồ sơ văn phong.

Dựng từ chính các chương đã dịch (kể cả bản Việt nhập sẵn) để chế độ dịch "Theo mạch truyện" giữ đúng
tên gọi, cách xưng hô, các mối quan hệ và giọng văn của các chương trước.
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Callable

from .config import CJK, LANGUAGES
from .models import Chapter, GraphEntity, GraphRelation, SeriesConfig, StoryGraph
from .providers import ProviderError, complete_for
from .storage import Store

GRAPH_CHUNK_CHARS = 14000     # mỗi lượt gọi trích xuất nhận tối đa chừng này ký tự (gộp nhiều chương ngắn)
STYLE_SAMPLE_CHARS = 9000     # lượng văn bản Việt dùng để rút hồ sơ văn phong
PROMPT_MAX_ENTITIES = 24      # số thực thể tối đa đưa vào mỗi lượt dịch
PROMPT_MAX_RELATIONS = 40
CORE_PEOPLE = 8               # luôn kèm các nhân vật xuất hiện nhiều nhất, kể cả khi chưa khớp được tên gốc

KINDS = {"person", "place", "org", "item", "skill", "other"}
KIND_VI = {"person": "nhân vật", "place": "địa danh", "org": "tổ chức", "item": "vật phẩm", "skill": "kỹ năng", "other": "khác"}

EXTRACT_SYSTEM = """\
You maintain a knowledge graph for a {src_name} novel that is being translated into Vietnamese.
You read Vietnamese chapter text (sometimes paired with the original as [src]/[vi] lines) and update the graph
so a translator can keep names, forms of address (xưng hô), relationships and terminology consistent.

Return ONLY a JSON object (no prose, no code fences):
{{
  "entities": [
    {{"name_vi": "<name exactly as the Vietnamese text writes it>",
      "names_src": ["<original-language form(s), only if visible in [src] lines>"],
      "aliases_vi": ["<other Vietnamese ways this entity is called, e.g. nicknames or titles>"],
      "kind": "<person|place|org|item|skill|other>",
      "description": "<one short Vietnamese sentence: who/what it is NOW (role, gender, key traits)>"}}
  ],
  "relations": [
    {{"a": "<name_vi of person A>", "b": "<name_vi of person B>",
      "kind": "<short Vietnamese label, e.g. bạn đồng hành, thầy – trò, chủ – tớ, kẻ thù, anh em>",
      "a_self": "<how A refers to himself/herself when talking to B, e.g. tôi, tớ, ta, em>",
      "a_calls_b": "<how A addresses B, e.g. cậu, ngài, chị, Sa-san>",
      "b_self": "<how B refers to himself/herself when talking to A>",
      "b_calls_a": "<how B addresses A>",
      "note": "<optional short Vietnamese note, e.g. vừa đổi cách xưng hô sau chương này>"}}
  ]
}}

Rules:
- Use the EXACT Vietnamese spellings from the text (honorifics like -san, -sama, -kun kept as written).
- Only include forms of address that actually appear in dialogue; leave a field "" when unknown.
- Include recurring people, places, organisations, skills and special items. Skip one-off extras and common nouns.
- Relations only between people (or person-like beings). One object per pair.
- Reuse the names from <known_entities> when an entity is already known; add new ones as needed.
- At most 40 entities and 40 relations per answer, most important first.
"""

STYLE_SYSTEM = """\
Bạn là biên tập viên. Đọc các đoạn trích bản dịch tiếng Việt của một bộ truyện ({src_name}) và viết HỒ SƠ VĂN PHONG
để người dịch các chương tiếp theo viết giống hệt. Trả về danh sách gạch đầu dòng tiếng Việt, ngắn gọn, cụ thể, có ví dụ trích từ văn bản:
- ngôi kể và cách người kể tự xưng
- giọng văn, nhịp câu, độ dài câu, mức trang trọng
- cách dịch thán từ, tiếng lóng, từ tượng thanh, câu cảm thán
- cách giữ hay dịch hậu tố/kính ngữ (-san, -sama, -kun...), chức danh, tên kỹ năng (ngoặc, viết hoa...)
- cách trình bày hội thoại, độc thoại nội tâm, ký hiệu đặc biệt
- từ ngữ hay dùng / tránh dùng
Chỉ trả về danh sách, tối đa 15 dòng.
"""


# ---------------- trích xuất từ chương ----------------

def chapter_text(ch: Chapter) -> str:
    """Văn bản đưa cho bước trích xuất: bản Việt; có bản gốc thì ghép cặp để học luôn tên gốc."""
    lines: list[str] = []
    lines.append(f"### {ch.label}")
    for p in ch.paragraphs:
        if not p.vi:
            continue
        if p.src:
            lines.append(f"[src] {p.src}\n[vi] {p.vi}")
        else:
            lines.append(p.vi)
    return "\n".join(lines)


def batches(chapters: list[Chapter], limit: int = GRAPH_CHUNK_CHARS) -> list[tuple[list[Chapter], str]]:
    """Gộp các chương liền nhau thành từng lượt gọi không quá `limit` ký tự; chương quá dài thì cắt bớt giữa."""
    out: list[tuple[list[Chapter], str]] = []
    cur: list[Chapter] = []
    buf = ""
    for ch in chapters:
        t = chapter_text(ch)
        if len(t) > limit:
            half = limit // 2
            t = t[:half] + "\n…\n" + t[-half:]
        if cur and len(buf) + len(t) > limit:
            out.append((cur, buf))
            cur, buf = [], ""
        cur.append(ch)
        buf = (buf + "\n\n" + t) if buf else t
    if cur:
        out.append((cur, buf))
    return out


def _parse_obj(text: str) -> dict:
    text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text.strip())
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end < start:
        return {}
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _known_block(g: StoryGraph) -> str:
    if not g.entities:
        return "(none yet)"
    rows = sorted(g.entities, key=lambda e: -e.mentions)[:120]
    return "\n".join(
        f"- {e.name_vi}" + (f" (src: {', '.join(e.names_src)})" if e.names_src else "") + f" [{e.kind}]" for e in rows
    )


async def extract(cfg: SeriesConfig, g: StoryGraph, text: str) -> tuple[dict, object]:
    system = EXTRACT_SYSTEM.format(src_name=LANGUAGES.get(cfg.source_lang, cfg.source_lang))
    user = f"<known_entities>\n{_known_block(g)}\n</known_entities>\n\n<chapters>\n{text}\n</chapters>"
    res = await complete_for(cfg,
        system=system, user=user, temperature=0.1, max_tokens=8000, task="graph"
    )
    return _parse_obj(res.text), res


# ---------------- gộp vào đồ thị ----------------

def _norm(s: str) -> str:
    s = unicodedata.normalize("NFC", s or "").strip().lower()
    return re.sub(r"\s+", " ", s)


def _list(v) -> list[str]:
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        return []
    return [str(x).strip() for x in v if str(x).strip()]


def find_entity(g: StoryGraph, *names: str) -> GraphEntity | None:
    keys = {_norm(n) for n in names if n and _norm(n)}
    if not keys:
        return None
    for e in g.entities:
        mine = {_norm(e.name_vi)} | {_norm(a) for a in e.aliases_vi} | {_norm(s) for s in e.names_src}
        if keys & mine:
            return e
    return None


def merge(g: StoryGraph, data: dict, chapter_numbers: list[int]) -> None:
    """Gộp kết quả trích xuất vào đồ thị. Mục người dùng đã sửa tay (`locked`) giữ nguyên tên/mô tả/xưng hô."""
    lo, hi = (min(chapter_numbers), max(chapter_numbers)) if chapter_numbers else (None, None)
    for d in data.get("entities") or []:
        if not isinstance(d, dict):
            continue
        name = str(d.get("name_vi", "")).strip()
        if not name:
            continue
        src, aliases = _list(d.get("names_src")), _list(d.get("aliases_vi"))
        kind = d.get("kind") if d.get("kind") in KINDS else "other"
        desc = str(d.get("description", "")).strip()
        e = find_entity(g, name, *src)
        if e is None:
            e = GraphEntity(name_vi=name, kind=kind, description=desc, first_ch=lo, last_ch=hi)
            g.entities.append(e)
        else:
            if not e.locked:
                if desc:
                    e.description = desc          # mô tả theo tình trạng mới nhất
                if e.kind == "other" and kind != "other":
                    e.kind = kind
            if _norm(name) != _norm(e.name_vi) and _norm(name) not in {_norm(a) for a in e.aliases_vi}:
                e.aliases_vi.append(name)
        for s in src:
            if _norm(s) not in {_norm(x) for x in e.names_src}:
                e.names_src.append(s)
        for a in aliases:
            if _norm(a) != _norm(e.name_vi) and _norm(a) not in {_norm(x) for x in e.aliases_vi}:
                e.aliases_vi.append(a)
        e.mentions += 1
        if lo is not None:
            e.first_ch = lo if e.first_ch is None else min(e.first_ch, lo)
            e.last_ch = hi if e.last_ch is None else max(e.last_ch, hi)

    for d in data.get("relations") or []:
        if not isinstance(d, dict):
            continue
        a = find_entity(g, str(d.get("a", "")))
        b = find_entity(g, str(d.get("b", "")))
        if not a or not b or a.id == b.id:
            continue
        r = next((x for x in g.relations if {x.a, x.b} == {a.id, b.id}), None)
        fields = {k: str(d.get(k, "")).strip() for k in ("kind", "a_self", "a_calls_b", "b_self", "b_calls_a", "note")}
        if r is not None and r.a != a.id:  # mô hình trả cặp theo chiều ngược lại → đảo cho khớp
            fields["a_self"], fields["b_self"] = fields["b_self"], fields["a_self"]
            fields["a_calls_b"], fields["b_calls_a"] = fields["b_calls_a"], fields["a_calls_b"]
        if r is None:
            r = GraphRelation(a=a.id, b=b.id, since_ch=lo, last_ch=hi, **fields)
            g.relations.append(r)
            continue
        if not r.locked:
            changed = False
            for k in ("kind", "a_self", "a_calls_b", "b_self", "b_calls_a"):
                if fields[k] and fields[k] != getattr(r, k):
                    changed = changed or bool(getattr(r, k))
                    setattr(r, k, fields[k])
            if fields["note"]:
                r.note = fields["note"]
            if changed and lo is not None:
                r.since_ch = lo                   # xưng hô/quan hệ đổi từ đoạn truyện này
        if hi is not None:
            r.last_ch = hi if r.last_ch is None else max(r.last_ch, hi)


def prune_relations(g: StoryGraph) -> None:
    ids = {e.id for e in g.entities}
    g.relations = [r for r in g.relations if r.a in ids and r.b in ids]


# ---------------- dựng / cập nhật ----------------

def translated_chapters(store: Store, sid: str, ids: list[str] | None = None) -> list[Chapter]:
    """Các chương đã có bản Việt đầy đủ (bỏ qua chương còn dở), theo thứ tự số chương."""
    out = []
    for m in store.list_chapters(sid):
        if ids is not None and m.id not in ids:
            continue
        if m.total and m.translated == m.total:
            out.append(store.get_chapter(sid, m.id))
    return out


async def build_style(cfg: SeriesConfig, chapters: list[Chapter]) -> tuple[str, object]:
    """Rút hồ sơ văn phong từ đoạn trích đầu chương của vài chương gần nhất."""
    picks = chapters[-3:]
    per = STYLE_SAMPLE_CHARS // max(1, len(picks))
    sample = "\n\n".join(
        f"### {c.label}\n" + "\n".join(p.vi for p in c.paragraphs if p.vi)[:per] for c in picks
    )
    res = await complete_for(cfg,
        system=STYLE_SYSTEM.format(src_name=LANGUAGES.get(cfg.source_lang, cfg.source_lang)),
        user=sample, temperature=0.2, max_tokens=1500, task="style",
    )
    return res.text.strip(), res


async def build_graph(
    store: Store,
    sid: str,
    chapter_ids: list[str] | None = None,
    *,
    on_progress: Callable[[int, int, str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    usage=None,
) -> StoryGraph:
    """Quét các chương đã dịch, cập nhật đồ thị (lưu sau từng lượt để dừng giữa chừng không mất công)."""
    from .translator import Cancelled  # tránh vòng import

    cfg = store.get_series(sid)
    chapters = translated_chapters(store, sid, chapter_ids)
    parts = batches(chapters)
    total = len(parts) + (1 if chapters else 0)
    g = store.get_graph(sid)
    for n, (group, text) in enumerate(parts, start=1):
        if should_stop and should_stop():
            raise Cancelled()
        if on_progress:
            on_progress(n - 1, total, group[0].id)
        data, res = await extract(cfg, g, text)
        if usage is not None:
            usage.add(res)
        g = store.get_graph(sid)            # đọc lại: người dùng có thể vừa sửa tay trong lúc chạy
        merge(g, data, [c.number for c in group])
        for c in group:
            if c.id not in g.built_through:
                g.built_through.append(c.id)
        store.save_graph(sid, g)
    if chapters and not g.style_locked:
        if should_stop and should_stop():
            raise Cancelled()
        if on_progress:
            on_progress(total - 1, total, chapters[-1].id)
        try:
            style, res = await build_style(cfg, chapters)
            if usage is not None:
                usage.add(res)
            g = store.get_graph(sid)
            if style:
                g.style = style
            store.save_graph(sid, g)
        except ProviderError:
            pass
    if on_progress:
        on_progress(total, total, "")
    return store.get_graph(sid)


async def update_after_chapter(store: Store, sid: str, ch: Chapter, usage=None) -> None:
    """Sau khi dịch xong một chương: học thêm (tên gốc ↔ tên Việt, quan hệ mới, xưng hô đổi)."""
    g = store.get_graph(sid)
    if not g.built_through:
        return  # chưa dựng đồ thị lần nào → không tự tạo
    cfg = store.get_series(sid)
    for group, text in batches([ch]):
        data, res = await extract(cfg, g, text)
        if usage is not None:
            usage.add(res)
        g = store.get_graph(sid)
        merge(g, data, [c.number for c in group])
        if ch.id not in g.built_through:
            g.built_through.append(ch.id)
        store.save_graph(sid, g)


# ---------------- đưa vào prompt dịch ----------------

def _mentioned(text: str, needle: str, lang: str) -> bool:
    if not needle:
        return False
    if lang in CJK:
        return needle in text
    return re.search(r"(?<!\w)" + re.escape(needle.lower()) + r"(?!\w)", text.lower()) is not None


def relevant(g: StoryGraph, source_text: str, lang: str) -> tuple[list[GraphEntity], list[GraphRelation]]:
    """Thực thể có tên gốc xuất hiện trong đoạn đang dịch + các nhân vật chính; quan hệ giữa chúng."""
    hit = [e for e in g.entities if any(_mentioned(source_text, s, lang) for s in e.names_src)
           or _mentioned(source_text, e.name_vi, lang)]
    core = sorted((e for e in g.entities if e.kind == "person"), key=lambda e: -e.mentions)[:CORE_PEOPLE]
    chosen: list[GraphEntity] = []
    for e in hit + core:
        if e not in chosen:
            chosen.append(e)
    chosen = chosen[:PROMPT_MAX_ENTITIES]
    ids = {e.id for e in chosen}
    rels = [r for r in g.relations if r.a in ids and r.b in ids]
    rels.sort(key=lambda r: -(r.last_ch or 0))
    return chosen, rels[:PROMPT_MAX_RELATIONS]


def format_graph(g: StoryGraph, entities: list[GraphEntity], relations: list[GraphRelation]) -> str:
    by_id = {e.id: e for e in g.entities}
    lines: list[str] = []
    if entities:
        lines.append("Entities (Vietnamese name used in previous chapters ← original):")
        for e in entities:
            s = f"- {e.name_vi}"
            if e.names_src:
                s += f" ← {', '.join(e.names_src)}"
            s += f" [{KIND_VI.get(e.kind, e.kind)}]"
            if e.aliases_vi:
                s += f"; còn gọi: {', '.join(e.aliases_vi)}"
            if e.description:
                s += f" — {e.description}"
            lines.append(s)
    if relations:
        lines.append("Relationships and forms of address (xưng hô), latest state:")
        for r in relations:
            a, b = by_id.get(r.a), by_id.get(r.b)
            if not a or not b:
                continue
            s = f"- {a.name_vi} ↔ {b.name_vi}" + (f" ({r.kind})" if r.kind else "")
            talk = []
            if r.a_self or r.a_calls_b:
                talk.append(f"{a.name_vi} xưng “{r.a_self or '?'}”, gọi {b.name_vi} là “{r.a_calls_b or '?'}”")
            if r.b_self or r.b_calls_a:
                talk.append(f"{b.name_vi} xưng “{r.b_self or '?'}”, gọi {a.name_vi} là “{r.b_calls_a or '?'}”")
            if talk:
                s += ": " + "; ".join(talk)
            if r.since_ch:
                s += f" (từ chương {r.since_ch})"
            if r.note:
                s += f" — {r.note}"
            lines.append(s)
    return "\n".join(lines)

