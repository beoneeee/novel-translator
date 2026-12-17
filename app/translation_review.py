"""Read-only local inspection and explicitly approved, revision-checked corrections."""
import json
from .storage import BadRequest, Conflict
from .translation_checks import note_for, score
from .translation_draft import revision, replace
from .translation_quality import issues, review_terms, echo, review_rules
from .translation_memory import preferences
from .translator import load_context, translate_items, pending_items, refresh_term_warnings


def scan(store,sid):
    cfg=store.get_series(sid)
    terms=review_terms(store,sid)
    chars=store.get_characters(sid)
    rules=review_rules(terms,preferences(store,sid)["rules"],chars)
    rows=[]
    inspected=0
    evaluated=0
    details=[]
    for meta in store.list_chapters(sid):
        if meta.vi_only:
            continue
        chapter=store.get_chapter(sid,meta.id)
        inspected+=1
        found=issues(chapter,cfg,terms,chars,rules)
        available=sum(1 for p in chapter.paragraphs if p.src and not p.img)
        total=sum(1 for p in chapter.paragraphs if p.src and p.vi and not p.img)
        if not available:
            inspected-=1
            continue
        evaluated+=total
        row={'id':meta.id,'label':meta.label,'count':len(found),'total':total,'score':score(total,len(found)),
             'available':available,'missing':available-total,'coverage':round(100*total/available,1)}
        details.append(row)
        if found or available>total:rows.append(row)
    return {'chapters':sorted(rows,key=lambda r:-r['count']),'inspected':inspected,'items':evaluated,'all':details}


def inspect(store,sid,cid):
    chapter=store.get_chapter(sid,cid)
    terms=review_terms(store,sid)
    chars=store.get_characters(sid)
    rules=review_rules(terms,preferences(store,sid)['rules'],chars)
    found=issues(chapter,store.get_series(sid),terms,chars,rules)
    bubbles={b.id:b for page in chapter.pages for b in page.bubbles}
    items=[]
    for i,p in enumerate(chapter.paragraphs,1):
        if not p.src or p.img:continue
        b=bubbles.get(p.bubble)
        where=f'Trang {p.page+1} · Khung {b.order+1}' if b and p.page is not None else f'Đoạn {i}'
        items.append({'index':i, 'label':where, 'source':p.src, 'vi':p.vi or '', 'edited':p.edited,
                      'speaker':b.speaker if b else '', 'listener':b.listener if b else '',
                      'suggestion':note_for(chapter,i,p).get('suggestion',''),
                      'page':p.page,'box':b.box if b else None,
                      'image':chapter.pages[p.page].image if b and p.page is not None else '',
                      'reasons':found.get(i,[]) if p.vi else ['Chưa có bản dịch.']})
    return {'id':cid,'label':chapter.label,'revision':revision(chapter),'items':items}


def checked(store,sid,cid,body,*,manual=False):
    chapter=store.get_chapter(sid,cid)
    if chapter.vi_only() or chapter.vi_source:
        raise BadRequest('Bản Việt có sẵn không dùng luồng dịch lại.')
    if revision(chapter)!=body.get('revision'):
        raise Conflict('Chương đã thay đổi. Mở lại bảng đối chiếu để xem bản mới nhất.')
    ids=body.get('indices')
    if not isinstance(ids,list) or not 1<=len(ids)<=8 or any(type(i)!=int or not 1<=i<=len(chapter.paragraphs) for i in ids):
        raise BadRequest('Chọn từ 1 đến 8 đoạn trong chương.')
    if ids!=sorted(set(ids)):raise BadRequest('Các đoạn phải đúng thứ tự và không trùng.')
    ps=[chapter.paragraphs[i-1] for i in ids]
    if any((p.edited and not manual) or not p.src or p.img for p in ps):
        raise BadRequest('Giữ nguyên đoạn đã sửa tay, ảnh và bản Việt có sẵn.')
    if not manual and chapter.kind=='manga' and len({p.page for p in ps})!=1:
        raise BadRequest('Mỗi lần chỉ chọn khung trên cùng một trang.')
    return chapter,ids


async def suggest(store,sid,cid,body):
    chapter,ids=checked(store,sid,cid,body)
    ctx=load_context(store,sid,chapter)
    ctx.glossary=review_terms(store,sid)
    if chapter.kind=='manga' and ctx.cfg.manga_translate_images:
        from .vision import prepare_image
        ctx.image_loader=lambda page:prepare_image(store.image_path(sid,chapter.pages[page].image).read_bytes())
    rules=review_rules(ctx.glossary,preferences(store,sid)['rules'],ctx.characters)
    flags=issues(chapter,ctx.cfg,ctx.glossary,ctx.characters,rules)
    evidence=[]
    for i in ids:
        p=chapter.paragraphs[i-1]
        evidence.append({'id':i,'current':p.vi,'suspicions':flags.get(i,[]),
                         'before':[q.src for q in chapter.paragraphs[max(0,i-3):i-1]],
                         'after':[q.src for q in chapter.paragraphs[i:i+2]]})
    items=[(i,chapter.paragraphs[i-1].src) for i in ids]
    # Do not feed the suspect lines back as trusted examples.
    for i in ids:chapter.paragraphs[i-1].vi=None
    got=await translate_items(ctx,chapter,items,attempts=1,spelling_retry=False,
                              review_note=json.dumps(evidence,ensure_ascii=False))
    if not got:raise BadRequest('AI chưa trả đề xuất hợp lệ. Bản cũ vẫn nguyên vẹn.')
    return {'suggestions':got,'calls':ctx.usage.calls,'input_tokens':ctx.usage.input_tokens,'output_tokens':ctx.usage.output_tokens}


def approve(store,sid,cid,body):
    from .manga import sync_bubbles
    from .manga_quality import refresh_spelling, known_words
    previous=body.get('previous')
    chapter,ids=checked(store,sid,cid,body,manual=bool(previous) or body.get('manual') is True)
    after=chapter.model_copy(deep=True)
    changes=body.get('changes')
    if previous:
        from .translation_draft import compare_history
        preview=compare_history(store,sid,cid,previous)
        if preview['revision']!=body.get('revision'):
            raise Conflict('Chương đã thay đổi. Mở lại bảng đối chiếu.')
        changes={str(i):preview['changes'].get(i) for i in ids}
    if not isinstance(changes,dict) or set(changes)!={str(i) for i in ids}:
        raise BadRequest('Các mục đã chọn không khớp bản sửa.')
    cfg=store.get_series(sid)
    for i in ids:
        v=changes[str(i)]
        p=after.paragraphs[i-1]
        if not isinstance(v,str) or not v.strip() or (not previous and echo(p.src,v,cfg.source_lang)):
            raise BadRequest(f'Đoạn {i} chưa có bản dịch hợp lệ.')
        if v.strip()!=p.vi:
            from .translation_checks import key
            after.editor_notes.pop(key(i,p),None)
            p.vi=v.strip()
            p.edited=True
    if after.paragraphs==chapter.paragraphs:raise BadRequest('Chưa có thay đổi để lưu.')
    after.summary=''
    after.context_reviews={}
    missing=[i for i,_ in pending_items(after)]
    after.status='partial' if missing or any(not p.ocr_done for p in after.pages) else 'done'
    after.warnings=[w for w in after.warnings if 'đoạn chưa dịch được (mô hình không trả về)' not in w]
    if missing:
        after.warnings.insert(0,f"{len(missing)} đoạn chưa dịch được (mô hình không trả về): {missing[:20]}")
    elif after.status=='done':
        after.error=''
    glossary=store.get_glossary(sid)
    refresh_term_warnings(after,glossary,cfg.source_lang)
    if after.kind=='manga':
        sync_bubbles(after)
        refresh_spelling(after,known_words(glossary,store.get_characters(sid)))
    replace(store,sid,chapter,after)
    return {'saved':len(ids)}
