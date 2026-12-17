"""Quy trình dịch một chương: chia chunk → ghép prompt → gọi mô hình → kiểm tra → lưu.

Đặc điểm:
- Lưu sau từng chunk nên lỗi giữa chừng vẫn giữ phần đã dịch, lần sau chỉ dịch tiếp phần còn thiếu.
- Output phải có số thứ tự đoạn; đoạn nào thiếu sẽ được dịch lại (cả nhóm → từng đoạn).
- Chỉ ghi đè đúng các đoạn vừa dịch, không đụng tới chỉnh sửa tay của người dùng.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Callable

from .chunker import Item, chunk_items
from . import translation_quality as quality
from .config import CJK, DEFAULT_CHUNK_CHARS, LANGUAGES
from .matching import _contains, match_characters, match_glossary
from .models import Chapter, Character, GlossaryEntry, NewTerm, SeriesConfig, StoryGraph
from .prompts import (
    LANG_HINTS,
    LEARN_SYSTEM,
    SUMMARY_SYSTEM,
    TERMS_SYSTEM,
    build_system_prompt,
    build_user_prompt,
    NEW_TERMS_SYSTEM,
    NEW_CHARACTERS_ADDON,
)
from .providers import ProviderError, complete_for
from .storage import BadRequest, Store
from .new_terms import TranslatedHistory, known_term_keys, reconcile_pending, term_key
from .term_corrections import usable_glossary
from .graph import format_graph, relevant as graph_relevant, update_after_chapter as graph_update_after_chapter
from .context_review import context_warnings, missing_terms, repair_context, ERROR_PREFIX, LEGACY_PREFIX

log = logging.getLogger("translator")

RECENT_PARAS = 3          # số đoạn đã dịch liền trước đưa vào để giữ mạch
SUMMARY_MAX_CHARS = 12000


class Cancelled(Exception):
    pass


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    calls: int = 0
    new_terms: int = 0      # số từ mới phát hiện (để báo khi dịch xong)
    characters: int = 0     # số nhân vật mới tự thêm vào danh sách
    term_issues_before: int = 0
    term_issues_fixed: int = 0
    term_issues_remaining: int = 0
    context_reviewed: int = 0
    context_kept: int = 0
    context_uncertain: int = 0
    context_failed: int = 0

    def add(self, r) -> None:
        self.input_tokens += r.input_tokens
        self.output_tokens += r.output_tokens
        self.cached_tokens += r.cached_tokens
        self.calls += 1


@dataclass
class Context:
    """Mọi thứ cần để dịch một chương, nạp một lần."""

    cfg: SeriesConfig
    glossary: list[GlossaryEntry]
    characters: list[Character]
    system: str
    summaries: list[tuple[int, str]]
    usage: Usage = field(default_factory=Usage)
    graph: StoryGraph | None = None       # chỉ có ở chế độ "Theo mạch truyện"
    style_reference: str = ""            # đoạn trích bản Việt của chương liền trước
    images: list | None = None
    image_loader: Callable | None = None
    quality_warnings: list[str] = field(default_factory=list)
    dialogue: list = field(default_factory=list)
    memory: dict = field(default_factory=dict)


def chunk_size(cfg: SeriesConfig) -> int:
    return cfg.chunk_chars or DEFAULT_CHUNK_CHARS.get(cfg.source_lang, 2000)


def max_output_tokens(text_chars: int, lang: str) -> int:
    """Ước lượng trần output: tiếng Việt từ CJK tốn nhiều token hơn nhiều so với từ tiếng Anh."""
    factor = 3.5 if lang in CJK else 0.9
    return int(min(16000, max(2048, text_chars * factor + 512)))


STORY_SUMMARY_WINDOW = 6      # chế độ "Theo mạch truyện": đưa nhiều tóm tắt hơn
STYLE_REFERENCE_CHARS = 1800  # độ dài đoạn trích bản Việt chương trước làm mẫu giọng văn


def load_context(store: Store, sid: str, chapter: Chapter) -> Context:
    cfg = store.get_series(sid)
    story = cfg.context_mode == "story"
    window = max(cfg.summary_window, STORY_SUMMARY_WINDOW) if story else cfg.summary_window
    summaries: list[tuple[int, str]] = []
    prev_metas = [m for m in store.list_chapters(sid) if m.number < chapter.number]
    if cfg.use_summary and window > 0:
        for m in prev_metas[-window * 3 :]:  # lấy dư rồi lọc theo chương có tóm tắt
            c = store.get_chapter(sid, m.id)
            if c.summary:
                summaries.append((c.number, c.summary))
        summaries = summaries[-window:]
    graph, reference = None, ""
    if story:
        graph = store.get_graph(sid) if cfg.use_graph else None
        # đoạn trích liền mạch từ chương đã dịch xong gần nhất: mẫu nhịp văn thật của bộ truyện
        for m in reversed(prev_metas):
            if m.total and m.translated == m.total:
                c = store.get_chapter(sid, m.id)
                text = "\n".join(p.vi for p in c.paragraphs if quality.example_ok(p,cfg.source_lang))
                if not text:continue
                reference = text[-STYLE_REFERENCE_CHARS:]
                cut = reference.find("\n")
                if len(text) > STYLE_REFERENCE_CHARS and 0 <= cut < 300:
                    reference = reference[cut + 1 :]   # bắt đầu từ đầu một đoạn
                break
    recent = [m for m in prev_metas if m.total and m.translated==m.total][-5:] if story else []
    people = store.get_characters(sid)
    from .translation_memory import load
    memory=load(store,sid,prev_metas,cfg)
    dialogue=quality.history((store.get_chapter(sid,m.id) for m in recent),cfg.source_lang)
    approved={(a.casefold(),b.casefold()) for _,a,b,_,_ in memory['pairs']}
    dialogue=[r for r in dialogue if (r[1].casefold(),r[2].casefold()) not in approved]
    return Context(
        memory=memory,
        dialogue=dialogue+memory['pairs'],
        cfg=cfg,
        glossary=usable_glossary(store, sid),
        characters=people,
        system=build_system_prompt(cfg),
        summaries=summaries,
        graph=graph,
        style_reference=reference,
    )


def pending_items(ch: Chapter) -> list[Item]:
    items: list[Item] = []
    if ch.title_src and not ch.title_vi:
        items.append((0, ch.title_src))
    for i, p in enumerate(ch.paragraphs, start=1):
        if not p.vi and p.src:   # đoạn không có bản gốc (bản Việt nhập sẵn) thì không có gì để dịch
            items.append((i, p.src))
    return items


def build_chunk_prompt(
    ctx: Context, items: list[Item], recent: list[tuple[str, str]], roles: str = ''
) -> str:
    text = "\n".join(t for _, t in items)
    story_graph = style_profile = ""
    if ctx.graph is not None:
        ents, rels = graph_relevant(ctx.graph, text, ctx.cfg.source_lang)
        story_graph = format_graph(ctx.graph, ents, rels)
        style_profile = ctx.graph.style
    relevant = match_characters(text+' '+roles,ctx.characters,ctx.cfg.source_lang)
    if ctx.cfg.content_type=='manga':
        # Prefer current speakers over creation order, keeping room for unnamed dialogue.
        relevant += [c for c in ctx.characters if c not in relevant][:max(0,12-len(relevant))]
    prompt = build_user_prompt(
        items,
        glossary=match_glossary(text, ctx.glossary, ctx.cfg.source_lang),
        characters=relevant,
        summaries=ctx.summaries,
        recent=recent,
        story_graph=story_graph,
        style_profile=style_profile,
        style_reference=ctx.style_reference,
    )
    from .translation_memory import guidance
    prompt+=guidance(ctx.memory,items,roles,ctx.cfg.source_lang,{g.source.casefold() for g in ctx.glossary if g.locked})
    examples=quality.dialogue_examples(ctx.dialogue,text,ctx.cfg.source_lang)
    if examples:
        prompt+='\nPrior voice samples (read only, match only the same speaker and listener): '+json.dumps(examples,ensure_ascii=False)
    return prompt


def recent_pairs(ch: Chapter, before_id: int, lang: str = 'en') -> list[tuple[str, str]]:
    """Các đoạn đã dịch ngay trước đoạn `before_id` (để giữ xưng hô/giọng văn)."""
    out: list[tuple[str, str]] = []
    for i in range(before_id - 1, 0, -1):
        p = ch.paragraphs[i - 1]
        if quality.example_ok(p,lang):
            out.append((p.src, p.vi))
            if len(out) >= RECENT_PARAS:
                break
    return list(reversed(out))


async def _call(ctx: Context, user: str, items: list[Item]) -> dict[int, str]:
    cfg = ctx.cfg
    n_chars = sum(len(t) for _, t in items)
    res = await complete_for(
        cfg,
        system=ctx.system,
        user=user,
        temperature=cfg.temperature,
        max_tokens=max_output_tokens(n_chars, cfg.source_lang),
        task="translate",
        **({'images':ctx.images} if ctx.images else {}),
    )
    ctx.usage.add(res)
    got = quality.numbered(res, items)
    sources = dict(items)
    names = {g.source.casefold(): g.target for g in ctx.glossary if g.kind == "name"}
    bad = quality.misaligned(items, got, names)
    return {
        i: fix_speaker_tag(sources[i], v.strip(), names) for i, v in got.items()
        if i in sources and i not in bad and v.strip() and not quality.echo(sources[i], v, cfg.source_lang)
    }


_URL_RE = re.compile(r"https?://\S+|\b[\w.-]+\.(?:com|net|org|jp|co)/\S*", re.I)
# Phần được phép giữ nguyên: tên kỹ năng trong [ ] / 【 】, nhãn người nói "(Tên)" cuối câu.
_KEPT_RE = re.compile(r"\[[^\]]*\]|【[^】]*】|\([^()]*\)\s*$")
_EN_WORD_RE = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)?")
_EN_FUNCTION = frozenset(
    "a an the i you he she it we they me him her us them my your his its our their is am are was were be been "
    "will would can could do does did have has had not no of to in on at for with from by as and or but if so "
    "that this what who why how just".split()
)
_SCRIPT_RE = {
    "ja": re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]"),
    "zh": re.compile(r"[\u4e00-\u9fff]"),
    "ko": re.compile(r"[\uac00-\ud7af]"),
}


def untranslated(src: str, vi: str, lang: str) -> bool:
    """Mô hình chép nguyên câu gốc thay vì dịch → coi như chưa dịch để thử lại.
    Không tính: link, tên kỹ năng trong [ ], nhãn người nói, tên gọi/tiếng kêu lặp lại ("Ira-sama, Ira-sama",
    "*Zu…Zu…*") hay chữ nước ngoài chen trong truyện. Câu tiếng Anh phải có ≥4 từ và ≥2 hư từ khác nhau."""
    if lang == "vi":
        return False
    norm = lambda t: " ".join(t.split()).casefold()
    if norm(src) != norm(vi):
        return False
    text = _KEPT_RE.sub(" ", _URL_RE.sub(" ", src))
    if lang == "en":
        words = [w.casefold() for w in _EN_WORD_RE.findall(text)]
        return len(words) >= 4 and len({w for w in words if w in _EN_FUNCTION}) >= 2
    pattern = _SCRIPT_RE.get(lang)
    return bool(pattern) and len(pattern.findall(text)) >= 8


_SRC_TAG_RE = re.compile(r"\(([^()]{1,30})\)\s*$")
_TAG_NOISE_RE = re.compile(r"->|→|/|\[|sửa thành|chuyển thành|ý lộn", re.I)


def fix_speaker_tag(src: str, vi: str, names: dict[str, str] | None = None) -> str:
    """Nhãn người nói cuối đoạn phải đúng nhãn bản gốc. Chỉ sửa khi phần đuôi bị nhiễu: ghi chú tự sửa
    ("(Renato) -> (Sofia)", "(Noel / Renato)"), hai nhãn liền nhau, hoặc chữ thừa dính sau nhãn.
    Nhãn đã dịch có chủ ý ("(Kiến thức trên mạng)") được giữ nguyên."""
    m = _SRC_TAG_RE.search(src or "")
    if not m or not vi:
        return vi
    body = src[:m.start()].rstrip()
    close = body[-1:]
    if close not in "”\"」』)":
        return vi
    name = m.group(1).strip()
    name = (names or {}).get(name.casefold(), name)
    for k in re.finditer(re.escape(close) + r"\s*\(", vi):
        j = k.start()
        tail = vi[j + 1:]
        first = re.match(r"\s*\(([^()]*)\)", tail)
        if not first:
            continue
        rest = tail[first.end():].strip()
        noisy = bool(rest) or bool(_TAG_NOISE_RE.search(first.group(1)))
        if not noisy:
            return vi
        return vi[:j + 1] + " (" + name + ")"
    return vi


async def translate_items(
    ctx: Context, ch: Chapter, items: list[Item], *, spelling_retry=True, attempts=3, repair_note='', review_note=''
) -> dict[int, str]:
    """Dịch một nhóm đoạn. Thiếu đoạn → thử lại cả nhóm còn thiếu → thử từng đoạn."""
    done: dict[int, str] = {}
    remaining = list(items)
    if ch.kind=='manga':
        from .manga_quality import sentence_source,known_words
        remaining=[(i,sentence_source(text,known_words(ctx.glossary,ctx.characters))) for i,text in remaining]

    items = remaining
    for attempt in range(attempts):
        if not remaining:
            break
        if attempt==1 and len(remaining)>1 and not done:
            mid=(len(remaining)+1)//2
            batches=[remaining[:mid],remaining[mid:]]
        elif attempt < 2:
            batches = [remaining]
        else:
            batches = [[it] for it in remaining]
        for batch in batches:
            recent = recent_pairs(ch, batch[0][0],ctx.cfg.source_lang) if batch[0][0] > 0 else []
            if ch.kind=='manga':
                terms=match_glossary('\n'.join(t for _,t in batch),ctx.glossary,ctx.cfg.source_lang)
                related=[(p.src,p.vi) for p in ch.paragraphs if quality.example_ok(p,ctx.cfg.source_lang) and any(_contains(p.src,g.source,ctx.cfg.source_lang) for g in terms)]
                recent=list(dict.fromkeys([*related[-12:],*recent]))
            roles=''
            if ch.kind=='manga':
                bubbles={b.id:b for page in ch.pages for b in page.bubbles}
                roles=' '.join(b.speaker+' '+b.listener for i,_ in batch if i>0
                               and (b:=bubbles.get(ch.paragraphs[i-1].bubble)))
            user = build_chunk_prompt(ctx, batch, recent, roles)
            if review_note:
                user+='\n<editor_review>'+review_note+'</editor_review>\nRe-translate each requested ID independently from its own source. The old translation may be shifted. Use neighbours for meaning only. Return numbered translations, no commentary.'
            if attempt:
                user+='\nRetry: translate only the requested IDs in order. Keep each speaker tag and do not copy the source sentence.'
            if repair_note:user+='\n<spelling_review>'+repair_note+'</spelling_review>\nRead the source and scene again; fix Vietnamese spelling naturally, not by string replacement.'
            last_index = max(i for i,_ in batch)
            following = [p.src for p in ch.paragraphs[last_index:last_index+2] if p.src and not p.img]
            if following:
                user += '\n<following_context read_only="true">\n' + '\n'.join(following) + '\n</following_context>\nRead this for referents; do not translate these context paragraphs again.'
            if ch.kind=='manga':
                types={b.id:b.kind for page in ch.pages for b in page.bubbles}
                user+='\nManga dialogue: use concise, natural spoken Vietnamese fitting the original bubble length. Preserve speaker context and numbering. Types: '+json.dumps({i:types.get(ch.paragraphs[i-1].bubble) for i,_ in batch if i>0})
                positions=[]
                for i,_ in batch:
                    if i<=0:continue
                    para=ch.paragraphs[i-1];b=bubbles.get(para.bubble)
                    if not b:continue
                    x,y,w,h=b.box;horizontal='phải' if x+w/2>666 else 'trái' if x+w/2<333 else 'giữa'
                    vertical='trên' if y+h/2<333 else 'dưới' if y+h/2>666 else 'giữa'
                    positions.append({'paragraph':i,'page':para.page+1,'position':horizontal+'-'+vertical,'box_xywh':b.box,'kind':b.kind,
                                      'delivery':b.lettering_override or b.lettering or b.kind,
                                      'speaker':b.speaker,'listener':b.listener,'editor_confirmed':b.roles_edited})
                roles=' '.join(p['speaker']+' '+p['listener'] for p in positions)
                examples=quality.dialogue_examples(ctx.dialogue,roles,ctx.cfg.source_lang,3)
                if examples:user+='\nRelevant prior exchanges: '+json.dumps(examples,ensure_ascii=False)
                user+='\n<manga_bubbles>'+json.dumps(positions,ensure_ascii=False)+'</manga_bubbles>\nMap each numbered bubble to its speaker on the corresponding image. Use character address and relationship evidence, not the nearest name. Narration/thought follows series address_rules. Use delivery for intensity without adding profanity. Verify automatic speaker/listener hints against the scene. An addressed name is usually the listener. Do not print the hints.'
                if ctx.image_loader:
                    import asyncio
                    ctx.images=[await asyncio.to_thread(ctx.image_loader,page) for page in sorted({ch.paragraphs[i-1].page for i,_ in batch if i>0})]
            try: got = await _call(ctx, user, batch)
            finally:ctx.images=None
            if ch.kind=='manga':
                from .manga_quality import spelling_issues,known_words,sentence_source
                got={i:sentence_source(re.sub(r'\s+',' ',v).strip(),known_words(ctx.glossary,ctx.characters)) for i,v in got.items()}
                if spelling_retry:
                    sources=dict(batch);known=known_words(ctx.glossary,ctx.characters)
                    bad={i:spelling_issues(v,sources[i],known) for i,v in got.items()}
                    redo=[(i,sources[i]) for i,issues in bad.items() if issues]
                    if redo:
                        try:
                            revised=await translate_items(ctx,ch,redo,spelling_retry=False,attempts=1,repair_note=json.dumps({i:{'translation':got[i],'suspect':bad[i]} for i,_ in redo},ensure_ascii=False))
                            from .manga_quality import plausible_fix
                            for index, value in revised.items():
                                if plausible_fix(got[index],value,known):got[index]=value
                        except ProviderError as error:ctx.quality_warnings.append(f'Chưa đọc lại được chính tả các khung {[i for i,_ in redo]}: {error}')
            done.update(got)
        # Recheck the joined result. Split retries can each appear correct in isolation.
        names={g.source.casefold():g.target for g in ctx.glossary if g.kind=='name'}
        for i in quality.misaligned(items,done,names):
            done.pop(i,None)
        remaining = [it for it in items if it[0] not in done]
    return done


def missing_locked_terms(src: str, vi: str, glossary: list[GlossaryEntry], lang: str) -> list[GlossaryEntry]:
    return missing_terms(src,vi,glossary,lang)


def check_locked_terms(ch: Chapter, glossary: list[GlossaryEntry], lang: str) -> list[str]:
    """Only context-confirmed errors are warnings; lexical misses are review candidates."""
    return context_warnings(ch,glossary,lang)


REVIEW_FAILED = 'Chưa kiểm tra được ngữ cảnh'


def refresh_term_warnings(ch: Chapter, glossary: list[GlossaryEntry], lang: str) -> None:
    ch.warnings = [w for w in ch.warnings if LEGACY_PREFIX not in w and ERROR_PREFIX not in w]
    # "Chưa kiểm tra được ngữ cảnh" chỉ đúng tại lúc dịch; khi các đoạn đã được kiểm tra lại (hoặc bản dịch
    # đã sửa nên không còn đoạn nào chờ đọc ngữ cảnh) thì cảnh báo đó đã cũ, không giữ mãi.
    if any(w.startswith(REVIEW_FAILED) for w in ch.warnings):
        from .context_review import pending_context
        if not pending_context(ch, glossary, lang):
            ch.warnings = [w for w in ch.warnings if not w.startswith(REVIEW_FAILED)]
    ch.warnings.extend(check_locked_terms(ch, glossary, lang))


repair_terms = repair_context


async def backfill_summaries(store: Store, sid: str, ch: Chapter, ctx: Context) -> None:
    """Chương trước đã có bản dịch đầy đủ nhưng chưa có tóm tắt (ví dụ bản Việt nhập sẵn):
    tóm tắt một lần để làm ngữ cảnh nối mạch cho chương đang dịch."""
    cfg = ctx.cfg
    if not cfg.use_summary or cfg.summary_window <= 0:
        return
    prev = [m for m in store.list_chapters(sid) if m.number < ch.number][-cfg.summary_window :]
    changed = False
    for m in prev:
        c = store.get_chapter(sid, m.id)
        if c.summary or not c.text_count() or any(not p.vi for p in c.paragraphs if not p.img):
            continue
        try:
            s = await summarize_chapter(ctx, c)
        except ProviderError:
            continue  # thiếu tóm tắt chỉ làm ngữ cảnh mỏng hơn, không chặn việc dịch
        if s:
            store.update_chapter(sid, m.id, lambda x, s=s: setattr(x, "summary", s))
            changed = True
    if changed:
        ctx.summaries = load_context(store, sid, ch).summaries


async def summarize_chapter(ctx: Context, ch: Chapter) -> str:
    text = "\n".join(p.vi or p.src for p in ch.paragraphs if p.vi or p.src)
    if len(text) > SUMMARY_MAX_CHARS:
        half = SUMMARY_MAX_CHARS // 2
        text = text[:half] + "\n…\n" + text[-half:]
    res = await complete_for(
        ctx.cfg,
        system=SUMMARY_SYSTEM,
        user=f"Chương {ch.number}"
        + (f" — {ch.title_vi or ch.title_src}" if (ch.title_vi or ch.title_src) else "")
        + f"\n\n{text}",
        temperature=0.2,
        max_tokens=800,
        task="summary",
    )
    ctx.usage.add(res)
    if res.truncated:raise ProviderError('Tóm tắt bị cắt, chưa lưu vào bộ nhớ.')
    return res.text.strip()


async def translate_chapter(
    store: Store,
    sid: str,
    cid: str,
    *,
    force: bool = False,
    polish: bool = False,
    keep_edited: bool = True,
    on_chunk: Callable[[int, int], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    repair_only: bool = False,
    propose_only: bool = False,
) -> Usage:
    """Dịch (hoặc dịch tiếp) một chương. `on_chunk(done, total)` báo tiến độ."""
    if repair_only or propose_only:
        return await repair_terms(store, sid, cid, should_stop=should_stop, on_chunk=on_chunk, propose_only=propose_only)
    ch = store.get_chapter(sid, cid)
    if ch.vi_only():   # manga ảnh đã có chữ Việt: là bản dịch mẫu, không bao giờ gửi đi dịch
        return Usage()
    if ch.kind=='manga' and any(not page.ocr_done for page in ch.pages):
        raise BadRequest('Cần đọc chữ (OCR) xong các trang trước khi dịch manga.')
    draft = None
    if force:
        from .translation_draft import ChapterDraft
        draft = ChapterDraft(store,sid,ch)
        store = draft
        def reset(c: Chapter) -> None:
            for p in c.paragraphs:
                if not p.src or (keep_edited and p.edited and p.vi):
                    continue
                p.vi = None
                p.edited = False
            if c.title_src and not (keep_edited and c.title_edited and c.title_vi):
                c.title_vi = ""
                c.title_edited = False
            c.summary = ""
            c.editor_notes = {}
            c.warnings = []
            c.context_reviews = {}
        ch = store.update_chapter(sid, cid, reset)

    # No billable preparation, repair, summaries or term discovery on an empty job.
    if not pending_items(ch):
        if not draft and (ch.status != 'done' or ch.error):
            def complete_if_ready(current):
                if not pending_items(current) and all(p.ocr_done for p in current.pages):
                    current.status, current.error = 'done', ''
            store.update_chapter(sid, cid, complete_if_ready)
        return Usage()
    ctx = load_context(store, sid, ch)
    if (ch.kind=='manga' or ctx.cfg.detect_new_terms and not ctx.glossary and not any(m.number<ch.number for m in store.list_chapters(sid))):
        from .chapter_preparation import prepare_chapter
        try:await prepare_chapter(store,sid,ch,ctx,should_stop)
        except ProviderError as error:ctx.quality_warnings.append(f'Không chuẩn bị được thuật ngữ: {error}')
    if ch.kind=='manga' and ctx.cfg.manga_translate_images:
        from .vision import prepare_image
        ctx.image_loader=lambda index:prepare_image(store.image_path(sid,ch.pages[index].image).read_bytes())
    await backfill_summaries(store, sid, ch, ctx)
    items = pending_items(ch)
    chunks = chunk_items(items, chunk_size(ctx.cfg))
    if ch.kind=='manga':
        from collections import defaultdict
        by_page=defaultdict(list)
        title_items=[it for it in items if it[0]==0]
        for item in items:
            if item[0]>0:by_page[ch.paragraphs[item[0]-1].page].append(item)
        chunks=list(by_page.values())
        if title_items:
            if chunks:chunks[0]=title_items+chunks[0]
            else:chunks=[title_items]
    total = len(chunks)
    translated={}

    store.update_chapter(sid, cid, lambda c: (setattr(c, "status", "translating"), setattr(c, "error", "")))
    if on_chunk:
        on_chunk(0, total)

    try:
        for n, chunk in enumerate(chunks, start=1):
            if should_stop and should_stop():
                raise Cancelled()
            # đọc lại từ đĩa để có đoạn mới nhất (kể cả chỉnh sửa tay) làm ngữ cảnh
            fresh = store.get_chapter(sid, cid)
            got = await translate_items(ctx, fresh, chunk)
            if should_stop and should_stop():raise Cancelled()

            def apply(c: Chapter, got=got) -> None:
                for i, v in got.items():
                    if i == 0:
                        if not c.title_vi and c.title_src==fresh.title_src:c.title_vi = v
                    elif (1 <= i <= len(c.paragraphs) and not c.paragraphs[i - 1].vi
                          and c.paragraphs[i-1].src==fresh.paragraphs[i-1].src
                          and c.paragraphs[i-1].bubble==fresh.paragraphs[i-1].bubble):
                        c.paragraphs[i - 1].vi = v
                        if polish:
                            from .translation_checks import key
                            p=c.paragraphs[i-1]
                            translated[key(i,p)]=(p.src,v)
                if c.kind=='manga':
                    from .manga import sync_bubbles
                    from .manga_quality import refresh_spelling,known_words,all_caps
                    sync_bubbles(c)
                    for page in c.pages:
                        for b in page.bubbles:b.caps=b.caps or all_caps(b.src)
                    refresh_spelling(c,known_words(ctx.glossary,ctx.characters))

            store.update_chapter(sid, cid, apply)
            if on_chunk:
                on_chunk(n, total)

        if draft:
            missing_ids=[i for i,_ in pending_items(draft.current)]
            if missing_ids:
                raise BadRequest(f'Bản mới chưa đủ đoạn hợp lệ {missing_ids[:20]}. Đã giữ bản cũ.')
        if ch.kind=='manga':
            def remove_redundant_overlays(current):
                from .manga import sync_bubbles,text_key
                sync_bubbles(current)
                for page in current.pages:
                    for b in page.bubbles:
                        if b.kind in ('credit','sfx') and b.vi and not b.edited and text_key(b.vi)==text_key(b.src):
                            b.hidden=True
                sync_bubbles(current,from_bubbles=True)
            store.update_chapter(sid,cid,remove_redundant_overlays)
        review_error = ''
        if ctx.cfg.auto_repair_terms:
            try:
                fixed = await repair_terms(store, sid, cid, should_stop=should_stop, automatic=True)
                ctx.usage.input_tokens += fixed.input_tokens
                ctx.usage.output_tokens += fixed.output_tokens
                ctx.usage.cached_tokens += fixed.cached_tokens
                ctx.usage.calls += fixed.calls
                for field in ("term_issues_before", "term_issues_fixed", "term_issues_remaining", "context_reviewed", "context_kept", "context_uncertain", "context_failed"):
                    setattr(ctx.usage, field, getattr(ctx.usage, field) + getattr(fixed, field))
            except ProviderError as e:
                review_error = f'{REVIEW_FAILED}: {e}'
        final = store.get_chapter(sid, cid)
        missing = [i for i, _ in pending_items(final)]
        notes={}
        if polish and translated:
            from .translation_editor import second_pass
            notes=await second_pass(ctx,final,translated,should_stop)
        warnings = check_locked_terms(final, ctx.glossary, ctx.cfg.source_lang)
        warnings.extend(ctx.quality_warnings)
        if final.kind=='manga':warnings.extend(w for w in final.warnings if w.startswith('Chính tả manga:'))
        if review_error:
            warnings.append(review_error)
        if missing:
            warnings.insert(0, f"{len(missing)} đoạn chưa dịch được (mô hình không trả về): {missing[:20]}")

        summary = final.summary
        if not missing and ctx.cfg.use_summary:
            try:
                summary = await summarize_chapter(ctx, final)
            except ProviderError as e:  # tóm tắt lỗi không làm hỏng bản dịch
                warnings.append(f"Không tạo được tóm tắt chương: {e}")

        if not missing and (ctx.cfg.detect_new_terms or ctx.cfg.track_characters):
            try:
                await detect_new_terms(store, sid, final, ctx)
            except ProviderError as e:  # không chặn bản dịch
                warnings.append(f"Không dò được từ mới: {e}")

        if not missing and ctx.cfg.auto_graph:
            try:
                await graph_update_after_chapter(store, sid, final, usage=ctx.usage)
            except ProviderError as e:  # đồ thị lỗi không làm hỏng bản dịch
                warnings.append(f"Không cập nhật được đồ thị truyện: {e}")

        def finish(c: Chapter) -> None:
            from .translation_checks import key,note_for
            c.editor_notes.update(notes)
            c.editor_notes={key(i,p):note_for(c,i,p) for i,p in enumerate(c.paragraphs,1) if note_for(c,i,p)}
            c.warnings = warnings
            c.summary = summary
            c.status = "partial" if missing else "done"
            c.error = ""

        store.update_chapter(sid, cid, finish)
        if draft:
            if should_stop and should_stop():raise Cancelled()
            draft.publish()
    except Cancelled:
        store.update_chapter(
            sid, cid, lambda c: setattr(c, "status", "partial" if c.translated_count() else "new")
        )
        raise
    except Exception as e:
        msg = str(e) or type(e).__name__

        def fail(c: Chapter) -> None:
            c.status = "error" if not c.translated_count() else "partial"
            c.error = msg

        store.update_chapter(sid, cid, fail)
        raise
    return ctx.usage


# ---------------- gợi ý thuật ngữ ----------------

def _parse_json_array(text: str) -> list[dict]:
    text = text.strip()
    text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text)
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end == -1 or end < start:
        return []
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return []
    return [d for d in data if isinstance(d, dict)]


async def suggest_terms(store: Store, sid: str, cid: str) -> list[dict]:
    """Quét chương, đề xuất thuật ngữ/tên riêng mới (chưa có trong glossary) để người dùng duyệt."""
    ch = store.get_chapter(sid, cid)
    cfg = store.get_series(sid)
    glossary = store.get_glossary(sid)
    known = known_term_keys(store, sid) | {term_key(n.source) for n in store.get_new_terms(sid)}

    text = "\n".join(([ch.title_src] if ch.title_src else []) + [p.src for p in ch.paragraphs if p.src])
    if len(text) > 30000:
        text = text[:30000]

    system = TERMS_SYSTEM.format(
        src_name=LANGUAGES.get(cfg.source_lang, cfg.source_lang),
        lang_hints=LANG_HINTS.get(cfg.source_lang, ""),
    )
    if cfg.style_prompt.strip() or cfg.context_notes.strip():
        system += f"\nSeries style:\n{cfg.style_prompt}\n\nSeries context:\n{cfg.context_notes}\n"
    user = ""
    if glossary:
        user += "<existing_glossary>\n" + "\n".join(f"{g.source} → {g.target}" for g in glossary) + "\n</existing_glossary>\n\n"
    user += f"<chapter>\n{text}\n</chapter>"

    res = await complete_for(cfg,
        system=system, user=user, temperature=0.2, max_tokens=6000, task="terms"
    )
    kinds = {"name", "place", "title", "skill", "item", "org", "race", "other"}
    out: list[dict] = []
    seen: set[str] = set()
    for d in _parse_json_array(res.text):
        src = str(d.get("source", "")).strip()
        tgt = str(d.get("target", "")).strip()
        key = term_key(src)
        if not src or not tgt or key in known or key in seen:
            continue
        seen.add(key)
        kind = d.get("kind") if d.get("kind") in kinds else "other"
        out.append({"source": src, "target": tgt, "kind": kind, "note": str(d.get("note", "")).strip()})
    return out


# ---------------- từ mới xuất hiện lần đầu ----------------

def _known_terms(store: Store, sid: str) -> set[str]:
    """Mọi tên/thuật ngữ đã biết: thuật ngữ, nhân vật, đồ thị truyện, từ mới đã ghi nhận (mọi trạng thái)."""
    return known_term_keys(store, sid) | {term_key(n.source) for n in store.get_new_terms(sid)}


async def detect_new_terms(store: Store, sid: str, ch: Chapter, ctx: "Context") -> int:
    """Hỏi mô hình các thuật ngữ xuất hiện lần đầu trong chương vừa dịch, kèm 2–3 phương án; lưu vào hàng chờ duyệt."""
    pairs = [(p.src, p.vi) for p in ch.paragraphs if p.src and p.vi]
    if not pairs:
        return 0
    text = "\n".join(f"[src] {s}\n[vi] {v}" for s, v in pairs)
    if len(text) > 30000:
        text = text[:30000]
    known = _known_terms(store, sid)
    source_text = term_key('\n'.join([ch.title_src, *[p.src for p in ch.paragraphs if p.src]]))
    # Include relevant known names first; an alphabetical cap used to omit later names.
    sample = sorted(known, key=lambda key: (not _contains(source_text, key, ctx.cfg.source_lang), key))[:400]
    user = f"<known_terms>\n{', '.join(sample)}\n</known_terms>\n\n<chapter>\n{text}\n</chapter>"
    system = NEW_TERMS_SYSTEM.format(src_name=LANGUAGES.get(ctx.cfg.source_lang, ctx.cfg.source_lang))
    tracking = bool(ctx.cfg.track_characters)
    if tracking:
        chars = store.get_characters(sid)
        here = lambda c: any(_contains(source_text, term_key(n), ctx.cfg.source_lang) for n in [c.name_src, *c.aliases] if n.strip())
        listed = sorted(chars, key=lambda c: not here(c))[:300]
        names = [" / ".join([c.name_src, *c.aliases]) for c in listed]
        user = f"<known_characters>\n{'; '.join(names) or '(none yet)'}\n</known_characters>\n\n" + user
        system += NEW_CHARACTERS_ADDON
    res = await complete_for(ctx.cfg, system=system, user=user, temperature=0.2,
                             max_tokens=6000 if tracking else 4000, task="newterms")
    ctx.usage.add(res)
    kinds = {"name", "place", "title", "skill", "item", "org", "race", "other"}
    history = TranslatedHistory(store, sid, before=ch.number)
    items = reconcile_pending(store, sid, store.get_new_terms(sid), history)
    known = _known_terms(store, sid)  # Decisions may have changed while awaiting the model.
    by_src = {term_key(n.source): n for n in sorted(items, key=lambda n: n.status != 'pending')}
    added = 0
    found = _parse_json_array(res.text)
    if tracking:
        from .characters import add_detected
        people = [d for d in found if d.get("kind") == "name"
                  and _contains(source_text, term_key(str(d.get("source", ""))), ctx.cfg.source_lang)]
        ctx.usage.characters += add_detected(store, sid, people, ch.number)
    if not ctx.cfg.detect_new_terms:
        return 0
    for d in found:
        if d.get("character_only"):
            continue
        src = str(d.get("source", "")).strip()
        used = str(d.get("used", "")).strip()
        key = term_key(src)
        if not key or not _contains(source_text, key, ctx.cfg.source_lang):
            continue
        if key in by_src:                               # đã ghi nhận: chỉ thêm chương có mặt
            n = by_src[key]
            if ch.id not in n.chapters:
                n.chapters.append(ch.id)
            continue
        if key in known or history.appeared_before(src, ch.number):
            continue
        sugg = [str(x).strip() for x in (d.get("suggestions") or []) if str(x).strip() and str(x).strip().lower() != used.lower()]
        n = NewTerm(source=src, used=used, kind=d.get("kind") if d.get("kind") in kinds else "other",
                    suggestions=list(dict.fromkeys(sugg))[:3], note=str(d.get("note", "")).strip(),
                    first_ch=ch.number, chapters=[ch.id])
        items.append(n)
        by_src[key] = n
        added += 1
    store.save_new_terms(sid, items)
    ctx.usage.new_terms += added
    return added


# ---------------- học từ bản dịch mẫu ----------------

def _parse_json_object(text: str) -> dict:
    text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text.strip())
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end < start:
        return {}
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _s(v) -> str:
    if isinstance(v, list):
        return "\n".join(str(x).strip() for x in v if str(x).strip())
    return str(v or "").strip()


LEARN_MAX_CHARS = 40000
_DIALOGUE = re.compile(r'^\s*(?:[“"「『‘«—–-])|[“”「」『』]')


def learn_sample(store: Store, sid: str, chapter_ids: list[str], limit: int = LEARN_MAX_CHARS) -> tuple[str, str]:
    """Mẫu học văn phong từ các chương đã nhập: chia đều giới hạn ký tự cho từng chương, mỗi chương lấy
    một đoạn LIỀN MẠCH có nhiều lời thoại nhất (xưng hô chỉ lộ ra trong thoại). Chương có cả bản gốc thì
    trả kèm đúng các đoạn gốc tương ứng để thuật ngữ được ghép với từ gốc thay vì đoán."""
    chapters = [store.get_chapter(sid, cid) for cid in dict.fromkeys(chapter_ids)]
    chapters = sorted((c for c in chapters if any(p.vi for p in c.paragraphs)), key=lambda c: c.number)
    if not chapters:
        raise BadRequest("Các chương đã chọn chưa có bản tiếng Việt")
    per = limit // len(chapters)
    vi_parts, src_parts = [], []
    for ch in chapters:
        paras = [p for p in ch.paragraphs if p.vi and not p.img]
        sizes = [len(p.vi) + 1 for p in paras]
        score = [1 if _DIALOGUE.search(p.vi) else 0 for p in paras]
        # cửa sổ trượt: đoạn liền mạch dài nhất không quá `per` ký tự, ưu tiên nhiều câu thoại nhất
        best, start, size, talk = (0, 0, 0), 0, 0, 0
        for end, (n, t) in enumerate(zip(sizes, score)):
            size += n; talk += t
            while size > per and start < end:
                size -= sizes[start]; talk -= score[start]; start += 1
            if (talk, size) > best[:2] or not best[2]:
                best = (talk, size, (start, end + 1))
        lo, hi = best[2] if best[2] else (0, 1)
        window = paras[lo:hi]
        head = f"### {ch.label}"
        vi_parts.append(head + "\n" + "\n".join(p.vi for p in window)[:per])
        if any(p.src for p in window):
            src_parts.append(head + "\n" + "\n".join(p.src for p in window if p.src))
    return "\n\n".join(vi_parts), "\n\n".join(src_parts)


async def learn_from_reference(store: Store, sid: str, vi_text: str, src_text: str = "") -> dict:
    """Phân tích bản dịch mẫu (của nhóm dịch) để rút ra văn phong, xưng hô, thuật ngữ, nhân vật.
    Không lưu gì: trả về đề xuất để người dùng duyệt rồi mới lưu."""
    cfg = store.get_series(sid)
    glossary = store.get_glossary(sid)
    chars = store.get_characters(sid)

    system = LEARN_SYSTEM.format(src_name=LANGUAGES.get(cfg.source_lang, cfg.source_lang))
    user = ""
    if glossary or chars:
        known = [f"{g.source} → {g.target}" for g in glossary] + [f"{c.name_src} → {c.name_vi}" for c in chars]
        user += "<known>\n" + "\n".join(known) + "\n</known>\n\n"
    if src_text.strip():
        user += f"<original>\n{src_text.strip()[:LEARN_MAX_CHARS]}\n</original>\n\n"
    else:
        user += "(No original text provided.)\n\n"
    user += f"<reference_translation>\n{vi_text.strip()[:LEARN_MAX_CHARS]}\n</reference_translation>"

    res = await complete_for(cfg,
        system=system, user=user, temperature=0.2, max_tokens=16000, task="learn"
    )
    data = _parse_json_object(res.text)
    if not data:
        raise ProviderError("Mô hình không trả về kết quả phân tích hợp lệ, hãy thử lại")

    kinds = {"name", "place", "title", "skill", "item", "org", "race", "other"}
    by_src = {g.source: g for g in glossary}
    terms, seen = [], set()
    for d in data.get("terms") or []:
        if not isinstance(d, dict):
            continue
        src, tgt = _s(d.get("source")), _s(d.get("target"))
        if not tgt or (src and src in seen):
            continue
        if src in by_src and by_src[src].target == tgt:
            continue  # đã có trong glossary, giống hệt
        seen.add(src)
        terms.append({
            "source": src, "target": tgt,
            "kind": d.get("kind") if d.get("kind") in kinds else "other",
            "note": _s(d.get("note")),
            "existing": src in by_src,
        })

    by_name = {c.name_src.casefold(): c for c in chars if c.name_src.strip()}
    characters = []
    for d in data.get("characters") or []:
        if not isinstance(d, dict):
            continue
        name_src, name_vi = _s(d.get("name_src")), _s(d.get("name_vi"))
        if not name_src and not name_vi:
            continue
        aliases = d.get("aliases") or []
        if isinstance(aliases, str):
            aliases = re.split(r"[,，、]", aliases)
        old = by_name.get(name_src.casefold()) if name_src else None
        characters.append({
            "name_src": name_src, "name_vi": name_vi,
            "aliases": [str(a).strip() for a in aliases if str(a).strip()],
            "gender": _s(d.get("gender")), "description": _s(d.get("description")),
            "speech_style": _s(d.get("speech_style")), "address": _s(d.get("address")),
            "existing_id": old.id if old else None,
        })

    return {
        "style": _s(data.get("style")),
        "address_rules": _s(data.get("address_rules")),
        "context_notes": _s(data.get("context_notes")),
        "extra_rules": _s(data.get("extra_rules")),
        "terms": terms,
        "characters": characters,
        "had_source": bool(src_text.strip()),
    }
