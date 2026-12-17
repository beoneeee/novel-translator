"""Reviewed terminology corrections, scoped to one story and its source terms."""
from __future__ import annotations

from difflib import SequenceMatcher
import json
import re
import uuid
from functools import lru_cache

from .matching import _contains
from .models import TermCorrection
from .storage import BadRequest
from .new_terms import term_key


PRONOUNS = {'tôi', 'ta', 'tớ', 'mình', 'bạn', 'cậu', 'anh', 'chị', 'em', 'cô', 'ông', 'bà',
            'hắn', 'nàng', 'thị', 'nó', 'họ', 'chàng', 'cô ấy', 'anh ấy', 'cậu ấy', 'ông ấy',
            'bà ấy', 'người ấy', 'người đó', 'hắn ta', 'cô ta', 'anh ta', 'chúng tôi', 'chúng ta'}


def unsafe_variant(source, target, variant, glossary):
    key = term_key(variant)
    if key in PRONOUNS:
        return 'Đại từ phụ thuộc ngữ cảnh; cần sửa riêng từng đoạn.'
    for g in glossary:
        if (g.source, g.target) != (source, target) and key in {term_key(g.source), term_key(g.target)}:
            return f'Đây là tên hoặc thuật ngữ khác đã có: {g.source} → {g.target}.'
    return ''


def rule_issue(rule, glossary, lang):
    if not any(g.source == rule.source and g.target == rule.target and g.locked for g in glossary):
        return 'Thuật ngữ đã đổi hoặc không còn bắt buộc.'
    reason = unsafe_variant(rule.source, rule.target, rule.variant, glossary)
    if reason:
        return reason
    if term_key(rule.variant) != term_key(rule.source) and any(
            _contains(e.get('src', ''), rule.variant, lang) for e in rule.examples):
        return 'Cách viết này cũng có trong bản gốc; thay hàng loạt có thể đổi nhầm tên.'
    return ''


def usable_glossary(store, sid):
    glossary = store.get_glossary(sid)
    lang = store.get_series(sid).source_lang
    blocked = [r for r in store.get_corrections(sid) if r.status == 'approved' and rule_issue(r,glossary,lang)]
    for g in glossary:
        g.variants = [v for v in g.variants if not any(r.source == g.source and r.target == g.target and r.variant == v for r in blocked)]
    return glossary


class TermNormalizer:
    """Compile once per glossary; retain correct terms and skip ambiguous substitutions."""
    def __init__(self, glossary, lang):
        self.lang = lang
        self.speakers = {term_key(g.source): g.target for g in glossary if g.kind == 'name' and g.locked and g.source and g.target}
        self.rules = [(g.source, g.target, [v for v in g.variants if v.strip()
            and v.casefold() != g.target.casefold() and not unsafe_variant(g.source, g.target, v, glossary)])
            for g in glossary if g.locked and g.source and g.target and g.variants]
        self.patterns = {}
        targets = sorted({g.target for g in glossary if g.target}, key=len, reverse=True)
        self.canonical = re.compile(r'(?<!\w)(?:' + '|'.join(re.escape(t) for t in targets) + r')(?!\w)', re.IGNORECASE) if targets else None

    def __call__(self, src, vi):
        if not vi:
            return vi
        # A final explicit speaker tag can be corrected without replacing names in dialogue.
        speaker = re.search(r'\(([^()\n]{1,80})\)([.!?…]?)\s*$', src)
        tag = re.search(r'\(([^()\n]{1,80})\)([.!?…]?)\s*$', vi)
        target = self.speakers.get(term_key(speaker[1])) if speaker else None
        if target and tag:
            vi = vi[:tag.start(1)] + target + vi[tag.end(1):]
        targets, ambiguous = {}, set()
        for source, target, variants in self.rules:
            if not variants or not _contains(src, source, self.lang):
                continue
            for variant in variants:
                # A name literally present in the original may denote a different speaker.
                if term_key(variant) != term_key(source) and _contains(src, variant, self.lang):
                    continue
                key = variant.casefold()
                if key in targets and targets[key] != target:
                    ambiguous.add(key)
                targets[key] = target
        for key in ambiguous:
            targets.pop(key, None)
        if not targets:
            return vi
        keys = tuple(sorted(targets, key=lambda k: (-len(k), k)))
        if keys not in self.patterns:
            self.patterns[keys] = re.compile(r'(?<!\w)(?:' + '|'.join(re.escape(k) for k in keys) + r')(?!\w)', re.IGNORECASE)
        pattern = self.patterns[keys]
        if not pattern.search(vi):
            return vi
        spans = [(m.start(), m.end()) for m in self.canonical.finditer(vi)] if self.canonical else []
        def replace(match):
            if any(start < match.end() and match.start() < end for start, end in spans):
                return match[0]
            return targets[match[0].casefold()]
        return pattern.sub(replace, vi)


@lru_cache(maxsize=16)
def _normalizer(snapshot, lang):
    from .models import GlossaryEntry
    return TermNormalizer([GlossaryEntry(source=s, target=t, locked=locked, variants=list(v), kind=kind)
                           for s, t, locked, v, kind in snapshot], lang)


def normalize_terms(src, vi, glossary, lang):
    snapshot = tuple((g.source, g.target, g.locked, tuple(g.variants), g.kind) for g in glossary)
    return _normalizer(snapshot, lang)(src, vi)


def extract_proposals(src, before, after, glossary, lang):
    """Map only an AI edit covering a known canonical term back to the old wording."""
    opcodes = SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
    result = []
    for g in glossary:
        if not g.locked or not _contains(src, g.source, lang) or _contains(before, g.target, 'en'):
            continue
        for match in re.finditer(r'(?<!\w)' + re.escape(g.target) + r'(?!\w)', after, re.IGNORECASE):
            spans = []
            for tag, a, b, x, y in opcodes:
                if tag == 'delete' and match.start() <= x <= match.end():
                    spans.append((a, b))
                    continue
                if y <= match.start() or x >= match.end():
                    continue
                spans.append((a + max(0, match.start()-x), a + min(y, match.end())-x) if tag == 'equal' else (a, b))
            if not spans:
                continue
            variant = before[min(a for a, b in spans):max(b for a, b in spans)].strip()
            if (2 <= len(variant) <= 100 and any(c.isalpha() for c in variant)
                    and variant.casefold() != g.target.casefold() and '\n' not in variant
                    and _contains(before, variant, 'en') and variant not in g.variants):
                if not unsafe_variant(g.source, g.target, variant, glossary) and not (
                        term_key(variant) != term_key(g.source) and _contains(src, variant, lang)):
                    result.append((g.source, g.target, variant))
    return list(dict.fromkeys(result))


def remember_proposals(store, sid, cid, idx, src, before, after, glossary, lang):
    candidates = extract_proposals(src, before, after, glossary, lang)
    if not candidates:
        return
    items = store.get_corrections(sid)
    for source, target, variant in candidates:
        old = next((r for r in items if (r.source, r.target, r.variant.casefold()) == (source, target, variant.casefold())), None)
        example = {'cid': cid, 'paragraph': idx, 'src': src, 'before': before, 'after': after}
        if old is None:
            old = TermCorrection(source=source, target=target, variant=variant)
            items.append(old)
        if old.status == 'pending' and len(old.examples) < 3 and not any(e['cid'] == cid and e['paragraph'] == idx for e in old.examples):
            old.examples.append(example)
    store.save_corrections(sid, items)


def review_proposals(store, sid, ids, approve):
    items = store.get_corrections(sid)
    selected = [r for r in items if r.id in set(ids)]
    if len(selected) != len(set(ids)):
        raise BadRequest('Có đề xuất không còn tồn tại. Hãy tải lại danh sách.')
    glossary = store.get_glossary(sid)
    for r in selected:
        if approve and (reason := rule_issue(r, glossary, store.get_series(sid).source_lang)):
            raise BadRequest(f'Không thể áp dụng “{r.variant} → {r.target}”: {reason}')
    for r in selected:
        if approve:
            g = next(g for g in glossary if g.source == r.source and g.target == r.target and g.locked)
            g.variants = list(dict.fromkeys(g.variants + [r.variant]))
        r.status = 'approved' if approve else 'rejected'
    if approve:
        store.add_glossary(sid, glossary)
    store.save_corrections(sid, items)
    return selected


def apply_saved_rules(store, sid, ids=None):
    from .translator import refresh_term_warnings
    cfg, glossary = store.get_series(sid), store.get_glossary(sid)
    rules = [r for r in store.get_corrections(sid) if r.status == 'approved' and (ids is None or r.id in set(ids))]
    blocked = [{'id': r.id, 'variant': r.variant, 'target': r.target, 'reason': reason}
               for r in rules if (reason := rule_issue(r, glossary, cfg.source_lang))]
    excluded = {r['id'] for r in blocked}
    selected = [r for r in rules if r.id not in excluded]
    for g in glossary:
        g.variants = [v for v in g.variants if any(r.variant == v and r.source == g.source and r.target == g.target for r in selected)]
    normalize = TermNormalizer(glossary, cfg.source_lang)
    backup = store.series_dir(sid) / 'term-correction-backups' / uuid.uuid4().hex
    chapters = paragraphs = before = remaining = 0
    warning_rows = []
    for meta in store.list_chapters(sid):
        ch = store.get_chapter(sid, meta.id)
        original = ch.model_dump()
        old_warnings = list(ch.warnings)
        refresh_term_warnings(ch, glossary, cfg.source_lang)
        before += len(ch.warnings)
        changed = 0
        for p in ch.paragraphs:
            fixed = normalize(p.src, p.vi)
            if fixed != p.vi:
                p.vi = fixed
                p.edited = True
                changed += 1
        if changed:
            backup.mkdir(parents=True, exist_ok=True)
            (backup / (ch.id + '.json')).write_text(json.dumps(original, ensure_ascii=False, indent=2), encoding='utf-8')
            refresh_term_warnings(ch, glossary, cfg.source_lang)
            chapters += 1
            paragraphs += changed
        if changed or ch.warnings != old_warnings:
            store.save_chapter(sid, ch)
        remaining += len(ch.warnings)
        if ch.warnings:
            warning_rows.append({'id': ch.id, 'number': ch.number, 'title': ch.title_vi or ch.title_src, 'warnings': ch.warnings})
    return {'chapters': chapters, 'paragraphs': paragraphs, 'backup': backup.name if chapters else None,
            'warnings_before': before, 'warnings_fixed': max(0, before - remaining), 'warnings_remaining': remaining,
            'blocked_rules': blocked, 'warning_rows': warning_rows}


def preview_proposals(store, sid, ids):
    glossary = [g.model_copy(deep=True) for g in store.get_glossary(sid)]
    items = store.get_corrections(sid)
    selected = [r for r in items if r.id in set(ids)]
    if len(selected) != len(set(ids)):
        raise BadRequest('Đề xuất không còn tồn tại.')
    # Preview only the selected rules, using the same replacement engine as apply.
    for g in glossary:
        g.variants = []
    for r in selected:
        if reason := rule_issue(r, glossary, store.get_series(sid).source_lang):
            raise BadRequest(f'Không thể áp dụng “{r.variant} → {r.target}”: {reason}')
        g = next((g for g in glossary if g.source == r.source and g.target == r.target and g.locked), None)
        if not g:
            raise BadRequest('Thuật ngữ đã đổi. Hãy đề xuất lại.')
        g.variants.append(r.variant)
    cfg = store.get_series(sid)
    normalize = TermNormalizer(glossary, cfg.source_lang)
    chapters = paragraphs = 0
    examples = []
    for meta in store.list_chapters(sid):
        ch = store.get_chapter(sid, meta.id)
        changed = False
        for i, p in enumerate(ch.paragraphs, 1):
            after = normalize(p.src, p.vi)
            if after != p.vi:
                changed = True
                paragraphs += 1
                if len(examples) < 8:
                    examples.append({'cid': ch.id, 'paragraph': i, 'before': p.vi, 'after': after})
        chapters += changed
    return {'chapters': chapters, 'paragraphs': paragraphs, 'examples': examples}
