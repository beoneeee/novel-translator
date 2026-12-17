"""Recover only paragraphs proven to match a previous unsafe bulk substitution.

Dry-run by default. No model calls. Back up current chapters before --apply.
"""
from __future__ import annotations

import argparse
from functools import lru_cache
import json
from pathlib import Path
import re
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.matching import _contains
from app.storage import Store
from app.term_corrections import TermNormalizer, rule_issue
from app.new_terms import term_key
from app.translator import refresh_term_warnings


class PreviousNormalizer:
    """Reproduce the former engine solely to prove a backup-to-current match."""
    def __init__(self, glossary, lang):
        self.rules = [g for g in glossary if g.locked and g.variants]
        self.lang = lang

    @staticmethod
    @lru_cache(maxsize=512)
    def pattern(keys):
        return re.compile(r'(?<!\w)(?:' + '|'.join(re.escape(k) for k in keys) + r')(?!\w)', re.IGNORECASE)

    def __call__(self, src, vi):
        targets, ambiguous = {}, set()
        for g in self.rules:
            if not _contains(src, g.source, self.lang):
                continue
            for v in g.variants:
                if not v.strip() or v.casefold() == g.target.casefold():
                    continue
                key = v.casefold()
                if key in targets and targets[key] != g.target:
                    ambiguous.add(key)
                targets[key] = g.target
        for key in ambiguous:
            targets.pop(key, None)
        if not targets or not vi:
            return vi
        pattern = self.pattern(tuple(sorted(targets, key=lambda k: (-len(k), k))))
        if not pattern.search(vi):
            return vi
        spans = {t: [(m.start(),m.end()) for m in re.finditer(r'(?<!\w)'+re.escape(t)+r'(?!\w)',vi,re.IGNORECASE)]
                 for t in set(targets.values())}
        def replace(m):
            target = targets[m[0].casefold()]
            return m[0] if any(a <= m.start() and m.end() <= b for a,b in spans[target]) else target
        return pattern.sub(replace, vi)


def plan_recovery(store, sid):
    glossary = store.get_glossary(sid)
    lang = store.get_series(sid).source_lang
    rules = store.get_corrections(sid)
    blocked = [r for r in rules if r.status == 'approved' and rule_issue(r, glossary, lang)]
    contexts = [(r.id, r.variant, term_key(r.variant) != term_key(r.source),
                 [g.source for g in glossary if g.source != r.source
                  and term_key(r.variant) in {term_key(g.source),term_key(g.target)}]) for r in blocked]
    speaker_glossary = [g.model_copy(update={'variants': []}) for g in glossary]
    speaker = TermNormalizer(speaker_glossary, lang)
    contextual = {}
    def desired_text(src, vi):
        # Restore a name only when that distinct name/entity is explicitly in the original.
        # Keep other already-approved edits, including contextual pronoun corrections.
        disabled = tuple(rid for rid,variant,different,owners in contexts if
            (different and _contains(src,variant,lang)) or any(_contains(src,name,lang) for name in owners))
        if disabled not in contextual:
            safe_glossary = [g.model_copy(deep=True) for g in glossary]
            for g in safe_glossary:
                g.variants = [v for v in g.variants if not any(r.id in disabled and r.source == g.source
                    and r.target == g.target and r.variant == v for r in blocked)]
            contextual[disabled] = PreviousNormalizer(safe_glossary,lang)
        return speaker(src,contextual[disabled](src,vi))
    previous = PreviousNormalizer(glossary, lang)
    directory = store.series_dir(sid)/'term-correction-backups'
    plan, current = {}, {}
    for batch in sorted((p for p in directory.iterdir() if p.is_dir()), key=lambda p:p.stat().st_mtime) if directory.is_dir() else []:
        for path in batch.glob('*.json'):
            original = json.loads(path.read_text(encoding='utf-8'))
            cid = original['id']
            if cid not in current:
                try: current[cid] = store.get_chapter(sid, cid)
                except Exception: continue
            chapter = current[cid]
            for index, old in enumerate(original['paragraphs']):
                if index >= len(chapter.paragraphs) or (cid,index) in plan:
                    continue
                now = chapter.paragraphs[index]
                if now.img or not now.vi or now.src != old.get('src') or not old.get('vi'):
                    continue
                desired = desired_text(now.src, old['vi'])
                if desired == now.vi:
                    continue
                expected = old['vi']
                for _ in range(3):
                    expected = previous(now.src, expected)
                    if expected == now.vi:
                        plan[(cid,index)] = {'cid':cid, 'paragraph':index+1, 'before':now.vi,
                            'after':desired, 'source':now.src, 'evidence':str(path)}
                        break
    return list(plan.values())


def apply_recovery(store, sid, plan):
    backup = store.series_dir(sid)/'term-rule-recovery'/uuid.uuid4().hex
    by_chapter = {}
    for item in plan:
        by_chapter.setdefault(item['cid'],[]).append(item)
    # Check every planned paragraph before changing any chapter.
    for cid, items in by_chapter.items():
        chapter = store.get_chapter(sid,cid)
        for item in items:
            p = chapter.paragraphs[item['paragraph']-1]
            if p.src != item['source'] or p.vi != item['before']:
                raise RuntimeError('Chapter changed after audit; recovery stopped.')
    glossary, cfg = store.get_glossary(sid), store.get_series(sid)
    backup.mkdir(parents=True,exist_ok=True)
    (backup/'plan.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding='utf-8')
    for cid, items in by_chapter.items():
        def update(chapter):
            for item in items:
                p = chapter.paragraphs[item['paragraph']-1]
                if p.src != item['source'] or p.vi != item['before']:
                    raise RuntimeError('Paragraph changed; skipped chapter to preserve edits.')
            (backup/(cid+'.json')).write_text(json.dumps(chapter.model_dump(),ensure_ascii=False,indent=2),encoding='utf-8')
            for item in items:
                p = chapter.paragraphs[item['paragraph']-1]
                p.vi, p.edited = item['after'], True
            refresh_term_warnings(chapter,glossary,cfg.source_lang)
        store.update_chapter(sid,cid,update)
    return str(backup)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,default=Path('data'))
    parser.add_argument('--series',required=True)
    parser.add_argument('--apply',action='store_true')
    args = parser.parse_args()
    store = Store(args.data)
    plan = plan_recovery(store,args.series)
    print(json.dumps({'paragraphs':len(plan),'chapters':len({x['cid'] for x in plan})}),flush=True)
    if args.apply and plan:
        print('Recovery backup:',apply_recovery(store,args.series,plan),flush=True)
