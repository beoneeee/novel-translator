"""Missing literal names are review candidates, not proof of a translation error."""
from __future__ import annotations

import hashlib
import json
import re
import uuid

from .matching import _contains

REVIEW_VERSION = 'context-v1'
ERROR_PREFIX = ': lỗi theo ngữ cảnh — '
LEGACY_PREFIX = ': thiếu thuật ngữ bắt buộc “'

REVIEW_SYSTEM = '''You are a careful Vietnamese novel editor. Read the source, current Vietnamese,
nearby paragraphs, speaker tags, story context and relationships before deciding whether anything is wrong.
Glossary entries give canonical spellings WHEN an entity or concept is explicitly named. They do NOT
require repeating a name in every paragraph. Natural pronouns, ellipsis, inflection, paraphrases and
contextually equivalent phrases are valid. A missing glossary string alone is NEVER evidence of an error.
Do not insert names merely to satisfy a checklist. Do not rewrite correct prose or impose a stiffer style.
Confirm an error only for demonstrably wrong meaning/entity/speaker, an omitted meaning or a genuinely
wrong use of a term. If the referent or intent cannot be established, return uncertain and change nothing.
For each requested paragraph return exactly one JSON object inside a JSON array (no markdown).
Copy its exact paragraph ID from items; NEVER renumber the requested items starting at 1.
Even when only one item was requested or everything is correct, return the array with a verdict for it.
Response object:
{"paragraph": 1, "verdict": "ok|error|uncertain", "error_type": "wrong_meaning|wrong_referent|omitted_meaning|wrong_term|speaker",
 "reason": "short specific Vietnamese explanation of the actual semantic mistake",
 "source_quote": "exact source evidence", "translation_quote": "exact current Vietnamese evidence",
 "edits": [{"before": "exact smallest erroneous span", "after": "minimal corrected span"}]}
For error, error_type must be one of those five semantic categories. A missing spelling is not an error_type.
Both evidence quotes must be nonempty exact substrings of that paragraph. Every before must
occur exactly once; use a specific phrase or speaker tag when a name occurs twice. Do not replace all
occurrences of a name, learn a pronoun-to-name rule, or add a glossary list at the end. For ok/uncertain,
edits MUST be empty. Use empty evidence strings and error_type "none" for ok/uncertain.
Only review requested paragraphs; surrounding context is read-only data.'''


class ReviewResponseError(Exception):
    """A completed response cannot be used; distinct from quota/auth/network failures."""


def review_response_schema(user):
    """Gemini's structured output contract is scoped to this review task only."""
    payload=json.loads(user)
    ids=[item['paragraph'] for item in payload['items'] if isinstance(item.get('paragraph'),int)
         and not isinstance(item['paragraph'],bool) and item['paragraph']>0]
    return {'type':'array','minItems':1,'maxItems':len(ids), 'items':{
        'type':'object','properties':{
            'paragraph':{'type':'integer','enum':ids,'description':'Exact requested paragraph ID; never renumber.'},
            'verdict':{'type':'string','enum':['ok','error','uncertain']},
            'error_type':{'type':'string','enum':['wrong_meaning','wrong_referent','omitted_meaning','wrong_term','speaker','none']},
            'reason':{'type':'string'},'source_quote':{'type':'string'},'translation_quote':{'type':'string'},
            'edits':{'type':'array','items':{'type':'object','properties':{
                'before':{'type':'string'},'after':{'type':'string'}},'required':['before','after']}},
        },'required':['paragraph','verdict','error_type','reason','source_quote','translation_quote','edits']}}


def _parse_review_response(text):
    """Accept standard arrays, a single record, or named response envelopes."""
    text=re.sub(r'^```[a-zA-Z]*\s*|\s*```$','',text.strip())
    decoder=json.JSONDecoder()
    # Decode complete top-level JSON first; never use a nested edits array as the result.
    try:
        data=json.loads(text)
    except (json.JSONDecodeError,ValueError):
        match=re.search(r'[\[{]',text)
        if not match: return []
        try: data,_=decoder.raw_decode(text[match.start():])
        except (json.JSONDecodeError,ValueError): return []
    if isinstance(data,dict):
        if 'paragraph' in data and 'verdict' in data: data=[data]
        else:
            data=next((data[k] for k in ('reviews','results','items') if isinstance(data.get(k),list)),[])
    return [item for item in data if isinstance(item,dict)] if isinstance(data,list) else []


def _review_records(response,before,*,automatic=False):
    records,seen={},set()
    for item in response:
        if not isinstance(item,dict): continue
        index=item.get('paragraph')
        if isinstance(index,str) and re.fullmatch(r'[0-9]+',index.strip()): index=int(index)
        if isinstance(index,bool) or not isinstance(index,int) or index not in before: continue
        if index in seen:
            records.pop(index,None)
            continue
        seen.add(index)
        verdict=item.get('verdict')
        if not isinstance(verdict,str): continue
        verdict=verdict.strip().lower()
        if verdict not in ('ok','error','uncertain'): continue
        reason=str(item.get('reason') or '').strip()[:1000]
        source_quote=str(item.get('source_quote') or '')
        translation_quote=str(item.get('translation_quote') or '')
        if verdict=='error' and not (item.get('error_type') in {'wrong_meaning','wrong_referent','omitted_meaning','wrong_term','speaker'}
                and reason and source_quote.strip() and translation_quote.strip()
                and source_quote in before[index]['src'] and translation_quote in before[index]['vi']):
            verdict,reason='uncertain','Chưa có dẫn chứng cụ thể để kết luận bản dịch sai.'
        edits=item.get('edits')
        within_evidence=isinstance(edits,list) and all(isinstance(e,dict) and isinstance(e.get('before'),str)
            and e['before'] in translation_quote for e in edits)
        fixed=minimal_edit(before[index]['vi'],edits) if verdict=='error' and within_evidence else None
        if fixed and automatic and before[index]['edited']: fixed=None
        records[index]=(verdict,reason,source_quote,translation_quote,fixed)
    return records


def missing_terms(src, vi, glossary, lang):
    return [g for g in glossary if g.locked and g.source and g.target
            and _contains(src, g.source, lang) and not _contains(vi, g.target, 'en')]


def review_key(chapter, index, glossary, lang):
    # Neighbour edits and glossary changes invalidate earlier conclusions.
    context = [(p.src, p.vi, p.img) for p in chapter.paragraphs[max(0,index-3):index+2]]
    terms = [(g.source,g.target,g.kind,g.locked,g.note) for g in glossary]
    data = [REVIEW_VERSION,lang,index,chapter.title_src,chapter.title_vi,context,terms]
    return hashlib.sha256(json.dumps(data,ensure_ascii=False).encode()).hexdigest()


def current_review(chapter, index, glossary, lang):
    review = chapter.context_reviews.get(str(index))
    return review if review and review.key == review_key(chapter,index,glossary,lang) else None


def candidate_indices(chapter, glossary, lang, *, include_reviewed=False):
    out = []
    source_text = '\n'.join(p.src for p in chapter.paragraphs)
    active = [g for g in glossary if g.locked and _contains(source_text,g.source,lang)]
    names = {g.source.casefold():g for g in glossary if g.locked and g.kind == 'name'}
    for index,p in enumerate(chapter.paragraphs,1):
        if p.img or not p.src or not p.vi:
            continue
        review = current_review(chapter,index,glossary,lang)
        if review and not include_reviewed and review.verdict == 'ok':
            continue
        src_tag = re.search(r'\(([^()\n]{1,80})\)\s*$',p.src)
        vi_tag = re.search(r'\(([^()\n]{1,80})\)\s*$',p.vi)
        named = names.get(src_tag[1].strip().casefold()) if src_tag else None
        speaker_mismatch = named and vi_tag and vi_tag[1].strip().casefold() != named.target.casefold()
        if missing_terms(p.src,p.vi,active,lang) or speaker_mismatch or (review and review.verdict == 'error'):
            out.append(index)
    return out


def context_warnings(chapter, glossary, lang):
    warnings = []
    for index in range(1,len(chapter.paragraphs)+1):
        review = current_review(chapter,index,glossary,lang)
        if review and review.verdict == 'error':
            warnings.append(f'Đoạn {index}{ERROR_PREFIX}{review.reason}')
    return warnings[:200]


def pending_context(chapter, glossary, lang):
    return [index for index in candidate_indices(chapter,glossary,lang)
            if not (r := current_review(chapter,index,glossary,lang)) or r.verdict == 'uncertain']


_EDIT_NOTE = re.compile(r'->|→|\[\s*sửa|sửa thành|chuyển thành|ý lộn', re.I)


def minimal_edit(text, edits):
    if not isinstance(edits,list) or not edits or len(edits)>8:
        return None
    spans = []
    for edit in edits:
        if not isinstance(edit,dict): return None
        before,after = edit.get('before'),edit.get('after')
        if not isinstance(before,str) or not isinstance(after,str) or not before or text.count(before)!=1:
            return None
        if before == after or len(before)>240 or len(after)>max(80,len(before)*3) or '\n' in after:
            return None
        # Bản sửa phải là chữ thay thế, không phải lời ghi chú kiểu "(Renato) -> (Sofia)" hay "[sửa lại cho đúng]".
        if _EDIT_NOTE.search(after) and not _EDIT_NOTE.search(before):
            return None
        start = text.index(before)
        spans.append((start,start+len(before),after))
    spans.sort()
    if any(a[1]>b[0] for a,b in zip(spans,spans[1:])): return None
    result = text
    for start,end,after in reversed(spans): result=result[:start]+after+result[end:]
    return result if result.strip() else None


def review_payload(ctx, chapter, indices):
    from .graph import format_graph, relevant
    from .matching import match_characters, match_glossary
    source = '\n'.join(p.src for p in chapter.paragraphs)
    entities,relations = relevant(ctx.graph,source,ctx.cfg.source_lang) if ctx.graph else ([],[])
    return {'title':ctx.cfg.title,'source_language':ctx.cfg.source_lang,'style':ctx.cfg.style_prompt,'address_rules':ctx.cfg.address_rules,
        'extra_rules':ctx.cfg.extra_rules,'style_profile':ctx.graph.style if ctx.graph else '',
        'world_context':ctx.cfg.context_notes,'summaries':ctx.summaries,'previous_translation':ctx.style_reference,
        'knowledge_graph':format_graph(ctx.graph,entities,relations) if ctx.graph else '',
        'characters':[c.model_dump() for c in match_characters(source,ctx.characters,ctx.cfg.source_lang)],
        'requested_paragraphs':list(indices),
        'items':[{'paragraph':i,'source':chapter.paragraphs[i-1].src,'translation':chapter.paragraphs[i-1].vi,
            'terms':[{'source':g.source,'target':g.target,'kind':g.kind,'note':g.note} for g in match_glossary(chapter.paragraphs[i-1].src,ctx.glossary,ctx.cfg.source_lang)],
            'previous':[{'source':p.src,'translation':p.vi} for p in chapter.paragraphs[max(0,i-3):i-1] if not p.img],
            'following':[{'source':p.src,'translation':p.vi} for p in chapter.paragraphs[i:i+2] if not p.img]}
            for i in indices]}


async def review_call(ctx, payload):
    from .providers import complete_for
    result = await complete_for(ctx.cfg,system=REVIEW_SYSTEM,user=json.dumps(payload,ensure_ascii=False),
        temperature=0.1,max_tokens=6000,task='context_review')
    ctx.usage.add(result)
    if result.truncated:
        raise ReviewResponseError('Kết quả AI bị cắt trước khi hoàn tất.')
    return _parse_review_response(result.text)


async def repair_context(store, sid, cid, *, should_stop=None, on_chunk=None, propose_only=False, automatic=False):
    from .chunker import chunk_items
    from .models import ContextReview
    from .providers import note
    from .term_corrections import remember_proposals, usable_glossary
    from .translator import Cancelled, chunk_size, load_context, refresh_term_warnings
    chapter = store.get_chapter(sid,cid)
    ctx = load_context(store,sid,chapter)
    indices = candidate_indices(chapter,ctx.glossary,ctx.cfg.source_lang)
    if automatic:
        indices = [i for i in indices if not current_review(chapter,i,ctx.glossary,ctx.cfg.source_lang)]
    chunks = chunk_items([(i,chapter.paragraphs[i-1].src) for i in indices],chunk_size(ctx.cfg))
    batches = [batch[start:start+8] for batch in chunks for start in range(0,len(batch),8)]
    backup = store.series_dir(sid)/'context-review-backups'/uuid.uuid4().hex
    for step,batch in enumerate(batches,1):
        if should_stop and should_stop(): raise Cancelled()
        fresh = store.get_chapter(sid,cid)
        ctx.glossary = usable_glossary(store,sid)
        wanted = [i for i,_ in batch if i in candidate_indices(fresh,ctx.glossary,ctx.cfg.source_lang)]
        if not wanted: continue
        before = {i:fresh.paragraphs[i-1].model_dump() for i in wanted}
        keys = {i:review_key(fresh,i,ctx.glossary,ctx.cfg.source_lang) for i in wanted}
        records={}
        failure='AI chưa trả đủ kết quả hợp lệ theo đúng số đoạn.'
        for attempt in range(2):
            remaining=[i for i in wanted if i not in records]
            if not remaining: break
            if should_stop and should_stop(): raise Cancelled()
            payload=review_payload(ctx,fresh,remaining)
            if attempt:
                payload['format_retry']='The previous response was incomplete or invalid. Return one record per requested_paragraphs ID. Do not renumber. Even correct items require an ok verdict.'
            try:
                response=await review_call(ctx,payload)
            except ReviewResponseError as error:
                response=[]
                failure=str(error)
            records.update(_review_records(response,{i:before[i] for i in remaining},automatic=automatic))
            if attempt==0 and any(i not in records for i in wanted):
                note(f'Chương {chapter.number}: AI trả thiếu hoặc sai dạng kết quả kiểm tra; đang thử lại một lần cho các đoạn chưa có kết luận.')
        failed=set(wanted)-records.keys()
        for i in failed:
            records[i]=('uncertain',f'Chưa kiểm tra được sau 2 lần: {failure} Bản dịch được giữ nguyên; có thể bấm AI kiểm tra lại.','','',None)
        if should_stop and should_stop(): raise Cancelled()
        if propose_only:
            ctx.usage.context_failed += len(failed)
            for index,(verdict,reason,sq,tq,fixed) in records.items():
                if verdict == 'error' and fixed:
                    remember_proposals(store,sid,cid,index,before[index]['src'],before[index]['vi'],fixed,ctx.glossary,ctx.cfg.source_lang)
            if on_chunk: on_chunk(step,len(batches))
            continue
        def apply(current):
            eligible = [i for i in records if current.paragraphs[i-1].model_dump() == before[i]
                and review_key(current,i,ctx.glossary,ctx.cfg.source_lang) == keys[i]]
            if any(records[i][0] == 'error' and records[i][4] for i in eligible):
                backup.mkdir(parents=True,exist_ok=True)
                (backup/f'{cid}-{step}.json').write_text(json.dumps(current.model_dump(),ensure_ascii=False,indent=2),encoding='utf-8')
            for i in eligible:
                verdict,reason,sq,tq,fixed = records[i]
                if i in failed: ctx.usage.context_failed += 1
                else:
                    ctx.usage.context_reviewed += 1
                    ctx.usage.context_kept += verdict == 'ok'
                    ctx.usage.context_uncertain += verdict == 'uncertain'
                    ctx.usage.term_issues_before += verdict == 'error'
                if verdict == 'error' and fixed:
                    current.paragraphs[i-1].vi = fixed
                    ctx.usage.term_issues_fixed += 1
            # Record against the final neighbourhood, after every accepted minimal edit.
            for i in eligible:
                verdict,reason,sq,tq,fixed = records[i]
                current.context_reviews[str(i)] = ContextReview(key=review_key(current,i,ctx.glossary,ctx.cfg.source_lang),
                    verdict='ok' if fixed else verdict,reason=reason,source_quote=sq,translation_quote=tq,review_error=i in failed)
            refresh_term_warnings(current,ctx.glossary,ctx.cfg.source_lang)
        store.update_chapter(sid,cid,apply)
        if on_chunk: on_chunk(step,len(batches))
    if not propose_only:
        final = store.update_chapter(sid,cid,lambda c:refresh_term_warnings(c,ctx.glossary,ctx.cfg.source_lang))
        ctx.usage.term_issues_remaining = len(context_warnings(final,ctx.glossary,ctx.cfg.source_lang))
    if not batches and on_chunk: on_chunk(0,0)
    return ctx.usage
