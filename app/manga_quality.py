"""Chuẩn hóa chữ manga và gợi ý lỗi chính tả; không thay từ theo danh sách cứng."""
from functools import lru_cache
from pathlib import Path
import re
import unicodedata

WORDS=re.compile(r'[^\W\d_]+',re.UNICODE)
ACRONYMS={'OK','MC','HP','MP','AI','USA','UK','VI','DNA','TV','RPG'}


def clean_source(text):
    # Chỉ ghép từ bị ngắt dòng; lắp bắp "B- BASTARD" và dấu ngắt "WHA-..." được giữ.
    text=re.sub(r'([A-Za-z]{2,})-\s*\n\s*([A-Za-z]{2,})',r'\1\2',text)
    text=re.sub(r'([A-Za-z]{2,})-\s+([A-Za-z]{2,})',r'\1\2',text)
    # Các mảnh thường gặp do OCR đặt ngắt giữa từ dù đã bỏ xuống dòng.
    text=re.sub(r'(?i)\b(AP)-(PRENTICE)\b',r'\1\2',text)
    return re.sub(r'\s+',' ',text).strip()


def all_caps(text):
    letters=[c for c in text if c.isalpha() and c.lower()!=c.upper()]
    return len(letters)>1 and all(c.isupper() for c in letters)


def sentence_source(text,known=()):
    text=clean_source(text)
    if not all_caps(text):return text
    acronyms={t for t in WORDS.findall(text) if t in ACRONYMS}
    text=text.lower()
    text=re.sub(r'(^|[.!?]\s+)([^\W\d_])',lambda m:m[1]+m[2].upper(),text)
    for name in sorted(set(known)|acronyms,key=len,reverse=True):
        if name.strip():text=re.sub(r'(?<!\w)'+re.escape(name)+r'(?!\w)',lambda _:name,text,flags=re.I)
    return text


_TONES='̣̀́̃̉'
_NEW_STYLE=re.compile(r'^(.*?[^\W\d_]?)([ou])(['+_TONES+r'])([aey])$')


def old_style(word):
    """hóa→hoá, hủy→huỷ, thỏa→thoả: danh sách âm tiết dùng kiểu đặt dấu cũ."""
    nfd=unicodedata.normalize('NFD',word)
    return unicodedata.normalize('NFC',_NEW_STYLE.sub(r'\1\2\4\3',nfd))


@lru_cache(maxsize=1)
def syllables():
    words=set((Path(__file__).parent/'data/vi_syllables.txt').read_text(encoding='utf8').splitlines())
    # Nguyên âm đứng một mình (ở, ạ, à, ả, ý, ớ, ú...) là từ hợp lệ nhưng thiếu trong danh sách gốc.
    for vowel in 'aăâeêioôơuưy':
        words.update(unicodedata.normalize('NFC',vowel+tone) for tone in ('',*_TONES))
    return frozenset(words)


def _known(word):
    w=word.casefold()
    return w in syllables() or old_style(w) in syllables()


def known_words(glossary,characters):
    names=[n for g in glossary for n in (g.source,g.target)]
    names += [n for c in characters for n in (c.name_src,c.name_vi,*c.aliases)]
    return names


def spelling_issues(text,source='',known=()):
    text=unicodedata.normalize('NFC',text or '')
    allowed={w.casefold() for s in [source,*known,*ACRONYMS] for w in WORDS.findall(s)}
    allowed.update({'ah','oh','ha','hmm','hừ','hả','ơ','ừ','á','a','ô','ê','ôi','ư'})
    stutter={m.casefold() for m in re.findall(r'(?<!\w)([^\W\d_])-',text)}   # "C-CÁI GÌ", "Đ- ĐỒ KHỐN"
    def loan(w):   # SLIME ← SLIMES: từ tiếng Anh giữ nguyên từ nguồn, chỉ khác số nhiều
        w=w.casefold()
        return w.isascii() and len(w)>=3 and any(a.startswith(w) and len(a)-len(w)<=2 for a in allowed)
    def sound(w):   # "OOOO", "AAAAA", chữ cái rời "Ú S S A M M M": tiếng kêu/lắp bắp, không phải từ gõ sai
        return len(w)==1 or len(set(w.casefold()))==1
    bad=list(dict.fromkeys(w for w in WORDS.findall(text)
        if not _known(w) and w.casefold() not in allowed and w.casefold() not in stutter and not loan(w) and not sound(w)))
    # Có lỗi gồm các âm tiết riêng đều hợp lệ; đây chỉ là tín hiệu đọc lại ngữ cảnh, không tự thay chữ.
    if re.search(r'(?i)\btốn tại\b',text) and re.search(r'(?i)exist|being|shadow',source):bad.append('tốn tại (cần đọc ngữ cảnh)')
    return bad


def refresh_spelling(ch,known=()):
    prefix='Chính tả manga:'
    ch.warnings=[w for w in ch.warnings if not w.startswith(prefix)]
    for page_index,page in enumerate(ch.pages):
        for bubble in page.bubbles:
            bubble.caps=bubble.caps or all_caps(bubble.src)
            issues=spelling_issues(bubble.vi,bubble.src,known) if bubble.vi and not bubble.hidden else []
            bubble.spelling_error=', '.join(issues)
            if issues:ch.warnings.append(f'{prefix} Trang {page_index+1}, khung {bubble.order+1}: {bubble.spelling_error}. Cần kiểm tra lại.')


PROOFREAD_BATCH=60
PROOFREAD_SYSTEM='''You proofread Vietnamese manga lettering (often ALL CAPS) for TYPOS ONLY.
A typo is a wrong/missing diacritic or letter that makes a word wrong in context, e.g. "BÓN TỐI"→"BÓNG TỐI", "TỐN TẠI"→"TỒN TẠI", "CÔ GẢI"→"CÔ GÁI", "ÂN OƠN"→"ÂN ƠN".
Each syllable may be a valid Vietnamese syllable and still be a typo: judge by the phrase and the English source.
Never rephrase, never change word choice, pronouns, names, tone, punctuation or casing; keep line breaks.
Return ONLY a JSON object {"<id>": "<corrected full line>"} containing just the lines that had typos; {} if none.'''


def _base(text):
    return ''.join(c for c in unicodedata.normalize('NFD',text.casefold()) if not unicodedata.combining(c)).replace('đ','d')


def safe_revision(old, new, known=()):
    # The spelling pass must not change polarity, quantities, names or who is speaking.
    protected=set('không chưa đừng chẳng chả đâu có đã sẽ phải được bị muốn cần chỉ còn hết vì nhưng đúng sai anh chị em tôi tớ cậu mày tao ta ngươi hắn nó ông bà nàng cô con chúng họ mình bạn ngài nàng cha mẹ'.split())
    protected.update(w.casefold() for name in known for w in WORDS.findall(name))
    def facts(text):
        return (re.findall(r'\d+(?:[.,]\d+)*',text),
                [w for w in WORDS.findall(text.casefold()) if w in protected],
                re.findall(r'(?<!\w)[A-ZĐ][a-z]+(?=\s|$|[.,?!])',text))
    return facts(old)==facts(new)


def plausible_fix(old,new,known=()):
    """Chỉ nhận sửa lỗi gõ: cùng số chữ gần như y nguyên, khác biệt nhỏ — không cho model viết lại câu."""
    import difflib
    if not new or new==old or not safe_revision(old,new,known):return False
    if WORDS.sub('',old)!=WORDS.sub('',new):return False
    if abs(len(new)-len(old))>max(3,len(old)//10):return False
    if len(WORDS.findall(new))!=len(WORDS.findall(old)):return False
    return difflib.SequenceMatcher(None,_base(old),_base(new)).ratio()>=.85


async def proofread_lines(cfg,lines,usage,known=()):
    """lines: [(id, src, vi)]. Trả {id: vi đã sửa} chỉ cho dòng model báo lỗi gõ và qua chốt plausible_fix."""
    import json
    from .providers import complete_for
    from .translator import _parse_json_object
    fixes={}
    for start in range(0,len(lines),PROOFREAD_BATCH):
        batch=lines[start:start+PROOFREAD_BATCH]
        user=json.dumps([{'id':str(i),'source':src,'vi':vi} for i,src,vi in batch],ensure_ascii=False)
        result=await complete_for(cfg,system=PROOFREAD_SYSTEM,user=user,temperature=.1,max_tokens=8000,task='manga_proofread')
        usage.add(result)
        if result.truncated:continue
        got=_parse_json_object(result.text)
        for i,_,vi in batch:
            new=got.get(str(i))
            if isinstance(new,str):
                new=unicodedata.normalize('NFC',new.strip())
                if plausible_fix(vi,new,known):fixes[i]=new
    return fixes


async def repair_spelling(store,sid,cid,job):
    from .translator import load_context,translate_items,Cancelled
    from .vision import prepare_image
    from .manga import sync_bubbles
    from .translation_draft import ChapterDraft
    ch=store.get_chapter(sid,cid)
    if ch.vi_only():
        from .translator import Usage
        return Usage()
    store=ChapterDraft(store,sid,ch)
    ctx=load_context(store,sid,ch);known=known_words(ctx.glossary,ctx.characters)
    if ctx.cfg.manga_translate_images:ctx.image_loader=lambda index:prepare_image(store.image_path(sid,ch.pages[index].image).read_bytes())
    groups={}
    for i,p in enumerate(ch.paragraphs,1):
        if p.vi and not p.edited and spelling_issues(p.vi,p.src,known):groups.setdefault(p.page,[]).append((i,p.src))
    job.chunk_total=len(groups)
    for items in groups.values():
        if job.cancel_requested:raise Cancelled()
        got=await translate_items(ctx,ch,items,spelling_retry=False,attempts=1,repair_note='Check Vietnamese spelling and meaning against the source. Preserve known names.')
        def apply(current):
            for i,value in got.items():
                old=ch.paragraphs[i-1];p=current.paragraphs[i-1]
                if p.src==old.src and p.vi==old.vi and not p.edited and plausible_fix(old.vi,value,known):p.vi=value
            sync_bubbles(current);refresh_spelling(current,known)
        store.update_chapter(sid,cid,apply);job.chunk_done+=1
    # Lượt 2: AI soát lỗi gõ dấu mà máy không thấy (mỗi âm tiết đều hợp lệ: "BÓN TỐI", "TỐN TẠI").
    if job.cancel_requested:raise Cancelled()
    ch=store.get_chapter(sid,cid)
    lines=[(i,p.src,p.vi) for i,p in enumerate(ch.paragraphs,1) if p.vi and p.src and not p.edited]
    job.chunk_total+=-(-len(lines)//PROOFREAD_BATCH)
    fixes=await proofread_lines(ctx.cfg,lines,ctx.usage,known) if lines else {}
    job.chunk_done=job.chunk_total
    def apply_fixes(current):
        for i,value in fixes.items():
            old=ch.paragraphs[i-1];p=current.paragraphs[i-1]
            if p.src==old.src and p.vi==old.vi and not p.edited:p.vi=value
        sync_bubbles(current);refresh_spelling(current,known)
    if job.cancel_requested:raise Cancelled()
    store.update_chapter(sid,cid,apply_fixes)
    changed=sum(a.vi!=b.vi for a,b in zip(store.original.paragraphs,store.current.paragraphs))
    if changed:
        store.current.summary=''
        store.current.context_reviews={}
    store.publish()
    job.message=(f'Đã kiểm tra {len(lines)} khung, sửa lỗi gõ ở {changed} khung. '
                 'Khung còn nghi lỗi hiện ở tab Cảnh báo.')
    return ctx.usage

