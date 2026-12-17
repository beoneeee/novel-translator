"""Series specific, editable preferences and examples derived only from earlier chapters."""
from functools import lru_cache
import hashlib
import json
import re
from .storage import BadRequest, Conflict, _atomic_write, _dump, _read_json
from .matching import _contains
from .translation_checks import meaning
from .translation_quality import speaker, alignment, echo


def _path(store,sid):
    return store._require_series(sid) / 'translation-memory.json'


def preferences(store,sid):
    path=_path(store,sid)
    rows=_read_json(path) if path.exists() else []
    return {'rules':rows,'revision':hashlib.sha256(_dump(rows).encode()).hexdigest()}


def change(store,sid,body):
    with store.chapter_lock:
        current=preferences(store,sid)
        if body.get('revision')!=current['revision']:
            raise Conflict('Bộ nhớ đã thay đổi. Mở lại để xem bản mới.')
        rules=current['rules']
        if 'delete' in body:
            i=body['delete']
            if type(i)!=int or not 0<=i<len(rules):
                raise BadRequest('Không tìm thấy quy tắc.')
            rules.pop(i)
        else:
            def get(k,n):
                v=body.get(k,'')
                if not isinstance(v,str) or len(v)>n:raise BadRequest('Nội dung không hợp lệ hoặc quá dài.')
                return ' '.join(v.split())
            kind,source,target,listener=get('kind',8),get('source',100),get('target',240),get('listener',100)
            if kind not in ('pair','term') or not source or not target:
                raise BadRequest('Nhập đủ các trường của quy tắc.')
            if kind=='pair' and (not listener or listener.casefold()==source.casefold()):
                raise BadRequest('Cần hai nhân vật khác nhau.')
            if kind=='term':listener=''
            def identity(row):return row['kind'],row['source'].casefold(),row['listener'].casefold()
            rule=dict(kind=kind,source=source,target=target,listener=listener)
            rules=[r for r in rules if identity(r)!=identity(rule)]+[rule]
            if len(rules)>400:raise BadRequest('Đã có 400 quy tắc, hãy gộp các mục trùng.')
        _atomic_write(_path(store,sid),_dump(rules))
        return preferences(store,sid)


def normalized(s):
    return ' '.join(s.split()).casefold()


@lru_cache(maxsize=512)
def _approved(path,mtime,size,lang):
    # Cache extracted samples only. Editing, restoring or deleting a chapter refreshes its contribution.
    raw=json.loads(path.read_bytes())
    bubbles={b['id']:b for page in raw.get('pages',[]) for b in page.get('bubbles',[])}
    result=[]
    for p in raw.get('paragraphs',[]):
        b=bubbles.get(p.get('bubble'),{})
        s,v=p.get('src',''),p.get('vi') or ''
        if not v or len(v)>300 or p.get('img') or b.get('hidden'):continue
        if not (p.get('edited') or b.get('roles_edited')):continue
        if s and (alignment(s,v) or echo(s,v,lang) or meaning(s,v,lang)):continue
        if raw.get('vi_source') and not b.get('roles_edited'):continue
        who=b.get('speaker') or speaker(s) or speaker(v)
        listener=b.get('listener','')
        if b and not b.get('roles_edited') and not b.get('edited'):continue
        if who or (s and 6<=len(s)<=280 and p.get('edited')):
            result.append((s[:280],v,who,listener))
    return result


def load(store,sid,metas,cfg):
    pairs,exact={},{}
    if cfg.context_mode=='story':
        for m in metas:
            if not m.translated:continue
            path=store._chapter_path(sid,m.id)
            try:
                stat=path.stat()
                rows=_approved(path,stat.st_mtime_ns,stat.st_size,cfg.source_lang)
            except FileNotFoundError:
                continue
            for s,v,who,listener in rows:
                if who:
                    pairs[(who.casefold(),listener.casefold())]=(m.number,who,listener,v[:180],True)
                if s and len(s)>=6:
                    k=normalized(s)
                    if k not in exact:exact[k]=(s,v,who,listener)
                    elif exact[k] and normalized(exact[k][1])!=normalized(v):
                        exact[k]=None
    return {'rules':preferences(store,sid)['rules'],'pairs':list(pairs.values()),'exact':exact}


def guidance(memory,items,roles,lang,locked):
    if not memory:return ''
    source='\n'.join(s for _,s in items)
    text=source+' '+roles
    matched=[]
    for r in reversed(memory['rules']):
        if r['kind']=='term':
            if r['source'].casefold() in locked or not _contains(source,r['source'],lang):continue
            matched.append({'phrase':r['source'],'translation':r['target']})
        elif _contains(text,r['source'],lang) and _contains(text,r['listener'],lang):
            matched.append({'speaker':r['source'],'listener':r['listener'],'address':r['target']})
        if len(matched)>=10:break
    samples=[]
    for _,s in items:
        row=memory['exact'].get(normalized(s))
        if not row:continue
        src,vi,who,to=row
        if any(name and not _contains(text,name,lang) for name in (who,to)):continue
        samples.append({'original':src,'approved':vi,'speaker':who,'listener':to})
        if len(samples)>=4:break
    if not (matched or samples):return ''
    return ('\n<approved_memory>'+json.dumps({'rules':matched,'examples':samples},ensure_ascii=False)+
            '</approved_memory>\nRespect editor choices for the same meaning only. Speaker → listener rules are directional. '
            'Never reverse a pair or infer a speaker merely from a name in dialogue. Locked terms and explicit series rules take precedence.')
