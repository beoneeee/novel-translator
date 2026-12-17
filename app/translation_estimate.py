"""Local planning only. No key checks, images, provider calls or library changes."""
import hashlib
from collections import defaultdict
from .storage import BadRequest
from .config import CJK
from .translator import chunk_items,chunk_size,build_system_prompt
from .translation_editor import batches


def estimate(store,sid,request):
    cfg=store.get_series(sid)
    metas=store.list_chapters(sid)
    if not request.chapter_ids and request.force:raise BadRequest('Chọn chương cần dịch lại.')
    if request.chapter_ids:
        for cid in request.chapter_ids:store._chapter_path(sid,cid)
        selected={store.chapter_id(float(cid)) for cid in request.chapter_ids}
        if selected - {m.id for m in metas}:raise BadRequest('Danh sách chương đã thay đổi.')
    else:
        selected={m.id for m in metas if m.status!='done'}
    ids=[]
    skipped=[]
    input_tokens=output_tokens=editor_in=editor_out=calls=extra=images=lines=0
    # Approximate a first translation pass, including an allowance for context per group.
    system=len(build_system_prompt(cfg))
    cjk=cfg.source_lang in CJK
    auxiliary=defaultdict(int)
    aux_in=aux_out=0
    summaries=set()
    def add(task,source,target):
        nonlocal aux_in,aux_out
        auxiliary[task]+=1
        aux_in+=int(source)
        aux_out+=int(target)
    for index,m in enumerate(metas):
        if m.id not in selected:continue
        ch=store.get_chapter(sid,m.id)
        if ch.vi_only() or any(not page.ocr_done for page in ch.pages):
            skipped.append(m.id)
            continue
        def need(vi,edited):
            return not vi or (request.force and not (request.keep_edited and edited))
        items=[(i,p.src) for i,p in enumerate(ch.paragraphs,1) if p.src and not p.img and need(p.vi,p.edited)]
        title=[(0,ch.title_src)] if ch.title_src and need(ch.title_vi,ch.title_edited) else []
        if not (title or items):
            skipped.append(m.id)
            continue
        ids.append(m.id)
        lines+=len(items)
        pages=defaultdict(list)
        if ch.kind=='manga':
            for i,s in items:pages[ch.paragraphs[i-1].page].append((i,s))
            count=max(1,len(pages))
            if cfg.manga_translate_images:images+=len(pages)
        else:count=len(chunk_items(title+items,chunk_size(cfg)))
        calls+=count
        chars=sum(len(s) for _,s in title+items)
        src_tokens=int(chars*(1.1 if cjk else .28))+4*(len(items)+len(title))
        out=int(chars*(1.75 if cjk else .55))+6*(len(items)+len(title))
        input_tokens+=src_tokens+count*(int(system*.38)+500+(760 if cfg.context_mode=='story' else 0))
        output_tokens+=out
        full='\n'.join([ch.title_src,*[p.src for p in ch.paragraphs if p.src and not p.img]])
        length=int(len(full)*(1.1 if cjk else .28))
        result=out+int(sum(len(p.vi or '') for p in ch.paragraphs if p.src and not need(p.vi,p.edited))*.5)
        if ch.kind=='manga' or (cfg.detect_new_terms and index==0 and not store.get_glossary(sid)):
            if ch.translation_preparation.get('fingerprint')!=hashlib.sha256(full.encode()).hexdigest():
                add('Chuẩn bị thuật ngữ',length+900,1100)
        if cfg.use_summary:
            for prior in metas[max(0,index-cfg.summary_window):index]:
                if prior.id in summaries:continue
                old=store.get_chapter(sid,prior.id)
                if old.summary or not old.text_count() or any(not p.vi for p in old.paragraphs if not p.img):continue
                add('Bổ sung tóm tắt',min(6000,sum(len(p.vi or '') for p in old.paragraphs)//2)+250,420)
                summaries.add(prior.id)
            add('Tóm tắt',min(result,6000)+250,420)
            summaries.add(m.id)
        if ch.paragraphs and (cfg.detect_new_terms or cfg.track_characters):
            add('Từ mới và nhân vật',min(length+result,15000)+1100,1000)
        if cfg.auto_graph:add('Đồ thị truyện',min(result,15000)+800,1200)
        # Only rows with a translation are eligible for the optional second pass.
        if not items:continue
        for i,s in items:
            ch.paragraphs[i-1].vi='x'*min(6000,int(len(s)*(2.1 if cjk else 1.15)))
        groups=sum(1 for _ in batches(ch,[i for i,_ in items]))
        extra+=groups
        editor_in+=src_tokens*2+out+groups*1300+len(items)*80
        editor_out+=out+len(items)*35
    return dict(ids=ids,skipped=skipped,lines=lines,calls=calls,images=images,
                input=input_tokens+images*1300,output=output_tokens,
                editor_calls=extra,editor_input=editor_in,editor_output=editor_out,
                auxiliary=auxiliary,aux_calls=sum(auxiliary.values()),aux_input=aux_in,aux_output=aux_out,
                model=cfg.model,provider=cfg.provider)
