"""Local alignment checks for both incoming results and older translations."""
import re
from collections import Counter, defaultdict
from .chunker import parse_numbered
from .translation_checks import copied_dialogue, meaning, dialogue_switch, note_for
from .matching import _contains

_ID = re.compile(r'^\s*\[(\d{1,12})\]', re.M)
_TAG = re.compile(r"""[”’"」』)]\s*\(([^()\n]{1,45})\)\s*$""")
_NOISE = re.compile(r'\)\s*(?:[-=]>|→|—\s*ý lộn)|\[[^\]]*sửa lại|\([^()]{1,40}(?:/|->|→|sửa thành|chuyển thành)[^()]{1,40}\)', re.I)
_WORD = re.compile(r"[a-z]+(?:['’][a-z]+)?", re.I)
_SHORT = re.compile(r"^(?:(?:i|you|we|they|he|she|it|that|this|there|what|who|where|how|why|when|are|is|can|do|don't|let|tell|help|stop|come|go|get|look|wait|give|take|keep|leave|run|watch|shut|thank|follow|save|stay|hold)\b|(?:i|you|we|he|she|they|it)['’](?:m|re|ve|ll|d|s)\b)", re.I)
_REPLIES = {'yes','no','run','help','stop','wait','sorry','thanks','hello','why','what','how','where','who','please'}
_PRONOUN = re.compile(r'\b(?:tôi|ta|tớ|mình|tao|tui|anh|chị|cậu|em|ngươi|ngài|mày|con|cháu|bạn|bà|ông|thầy|cô|nàng|hắn|bạn|trẫm|thiếp)\b',re.I)


def numbered(result, items):
    if result.truncated:
        return {}
    ids = [int(v) for v in _ID.findall(result.text)]
    wanted = [i for i,_ in items]
    counts = Counter(ids)
    # Missing IDs are retried individually. Order/foreign IDs can mean a shifted run.
    if list(dict.fromkeys(ids)) != [i for i in wanted if i in counts]:
        return {}
    if re.search(r'^\s*\[\d{13,}\]',result.text,re.M):
        return {}
    return {i:v for i,v in parse_numbered(result.text).items() if counts[i] == 1}


def echo(src, vi, lang):
    from .translator import untranslated
    if untranslated(src, vi, lang):
        return True
    if lang != 'en':
        return False
    def clean(s):
        return re.sub(r'[\W_]+',' ', _TAG.sub('',s).casefold()).strip()
    if clean(src) != clean(vi) or re.search(r'https?://|【|\[',src):
        return False
    words = _WORD.findall(_TAG.sub('',src))
    if copied_dialogue(words,src):return True
    if len(words) == 1:
        return words[0].lower() in _REPLIES
    return bool(words and _SHORT.match(' '.join(words)))


def speaker(text):
    tag = _TAG.search(text or '')
    return tag[1].strip() if tag else ''


def alignment(src, vi, names=None):
    if _NOISE.search(vi) and not _NOISE.search(src):
        return 'Còn ghi chú tự sửa hoặc nhãn người nói lẫn nhau.'
    a,b = speaker(src),speaker(vi)
    if a and b and b.casefold() not in (a.casefold(), (names or {}).get(a.casefold(),a).casefold()):
        return 'Khác nhãn người nói ('+a+' / '+b+').'
    if bool(a) != bool(b):
        return 'Thiếu hoặc thừa nhãn thoại, cần xem các đoạn liền kề.'
    if len(src)>100 and len(vi)<len(src)*.34:
        return 'Bản dịch ngắn bất thường so với nguyên tác.'
    return ''


def example_ok(p, lang):
    if p.img or not p.vi:
        return False
    if not p.src:
        return True
    return not alignment(p.src,p.vi) and not echo(p.src,p.vi,lang) and not meaning(p.src,p.vi,lang)


def misaligned(items, translations, names):
    """Only block explicit errors or a cluster. A single name may be localized."""
    bad, mismatches = set(), []
    prior = None
    speakers = {speaker(s).casefold() for _,s in items} - {''}
    for i,s in items:
        v = translations.get(i)
        if not v:
            prior = None
            continue
        if _NOISE.search(v) and not _NOISE.search(s):
            bad.add(i)
        reason = alignment(s,v,names)
        a,b = speaker(s).casefold(),speaker(v).casefold()
        if reason and (a or b):
            # A different known participant is stronger evidence than an unfamiliar localized title.
            if a and b and b in speakers and a != b:
                bad.add(i)
            if not a or not b or (a != b and b in speakers):
                mismatches.append(i)
        if prior:
            j,ps,pv=prior
            if i==j+1 and j>0 and len(v)>30 and v==pv and s.casefold()!=ps.casefold():
                bad.update((j,i))
        prior=(i,s,v)
    for a,b in zip(mismatches,mismatches[1:]):
        if b-a<=4:
            bad.update(range(a,b+1))
    return bad


def review_terms(store,sid):
    from .term_corrections import usable_glossary
    from .models import GlossaryEntry
    terms = usable_glossary(store,sid)
    decided = {g.source.casefold() for g in terms}
    for t in store.get_new_terms(sid):
        if t.status=='pending' and t.used and t.source.casefold() not in decided:
            terms.append(GlossaryEntry(source=t.source,target=t.used,kind=t.kind,note='Đề xuất chờ duyệt'))
    return terms


def review_rules(terms, rules, chars=()):
    """Compile once per scan. Only check explicit preferences and known names."""
    named={g.source.casefold():g.target for g in terms if g.kind=='name' and len(g.source)>=3}
    pronouns={}
    for c in chars:
        if c.auto and not c.locked:continue
        if c.name_vi and len(c.name_src)>=3:
            named.setdefault(c.name_src.casefold(),c.name_vi)
        first=re.search(r"""\btự xưng\s+['“"]?(\w+)""",c.address,re.I)
        if first and _PRONOUN.fullmatch(first[1]):
            for who in (c.name_src, c.name_vi,*c.aliases):
                if who:pronouns[who.casefold()]=first[1]
    pairs={}
    for r in rules:
        if r['kind']=='term':
            named[r['source'].casefold()]=r['target']
        else:
            pairs[(r['source'].casefold(),r['listener'].casefold())]=r['target']
    pattern='|'.join(re.escape(s) for s in sorted(named,key=len,reverse=True) if s)
    return (re.compile(pattern,re.I) if pattern else None, named, pairs, pronouns)


def _consistency(source, target, b, rules, lang):
    pattern, named, pairs, pronouns = rules
    if pattern:
        for word in dict.fromkeys(m[0] for m in pattern.finditer(source)):
            expected = named.get(word.casefold())
            if (expected and _contains(source,word,lang) and
                    not _contains(target,expected,'en')):
                yield f'Đối chiếu “{word}” với cách viết đã lưu “{expected}”.'
    who=b.speaker if b else speaker(source)
    if not who:return
    listener=b.listener if b else ''
    rule=pairs.get((who.casefold(),listener.casefold()))
    default=pronouns.get(who.casefold())
    if not rule and default and re.match(r'^[\W_]*I\b',source,re.I):
        actual=_PRONOUN.match(target.lstrip('… "“「-–—'))
        if actual and actual[0].casefold()!=default.casefold():
            yield f'Đối chiếu cách tự xưng của {who} với “{default}” trong hồ sơ.' 
    if rule:
        first=re.search(r'\bxưng\s+(\w+)',rule,re.I)
        actual=_PRONOUN.match(target.lstrip('… "“「-–—'))
        if (first and actual and first[1].casefold()!=actual[0].casefold()
                and re.match(r'^[\W_]*I\b',source,re.I)):
            yield f'Kiểm tra xưng hô {b.speaker} → {b.listener} · {rule}'


def issues(ch, cfg, terms, chars, rules=None):
    """Hints only. Do not classify an ordinary pronoun as a mistranslation."""
    if ch.vi_source or ch.vi_only():
        return {}
    from .manga_quality import spelling_issues, known_words, clean_source
    manga = ch.kind=='manga'
    known = known_words(terms,chars) if manga else []
    names={g.source.casefold():g.target for g in terms if g.kind=='name'}
    out=defaultdict(list)
    if rules is None:rules=review_rules(terms,[],chars)
    bubbles={b.id:b for page in ch.pages for b in page.bubbles}
    ps=pv=''
    switch=0
    for i,p in enumerate(ch.paragraphs,1):
        if p.img or not p.src or not p.vi:
            ps=pv=''
            switch=0
            continue
        s,v=p.src,p.vi
        for hint in _consistency(s,v,bubbles.get(p.bubble),rules,cfg.source_lang):
            out[i].append(hint)
        if ps and s!=ps:
            a,b,c,d=map(lambda t:speaker(t).casefold(),(ps,s,pv,v))
            if a and b and a!=b and a==d and b==c:
                for n in (i-1,i):out[n].append('Hai nhãn người nói bị đảo thứ tự, kiểm tra vị trí bản dịch.')
            if any(t.isdigit() for t in s) and any(t.isdigit() for t in ps):
                from .translation_checks import numbers
                a,b=numbers(ps),numbers(s)
                if a!=b and a==numbers(v) and b==numbers(pv):
                    for n in (i-1,i):out[n].append('Số liệu khớp đoạn bên cạnh, kiểm tra vị trí bản dịch.')
        reason=alignment(s,v,names)
        if reason:out[i].append(reason)
        if manga and s.casefold().strip()==v.casefold().strip() and len(s.split())>1:
            frame=bubbles.get(p.bubble)
            if frame and frame.kind in ('speech','thought','narration') and not p.edited:
                out[i].append('Lời thoại trùng nguyên tác, kiểm tra tên riêng hoặc câu chưa dịch.')
        if echo(s,v,cfg.source_lang):out[i].append('Câu còn nguyên ngôn ngữ nguồn.')
        if v==pv and s.casefold()!=ps.casefold() and len(v)>30:
            out[i-1].append('Hai đoạn khác nhau có cùng bản dịch.')
            out[i].append('Hai đoạn khác nhau có cùng bản dịch.')
        shifted=dialogue_switch(s,v) if not manga else 0
        if shifted and shifted==-switch:
            for n in (i-1,i):out[n].append('Lời kể và lời thoại có thể bị đổi chỗ ở hai đoạn liền nhau.')
        switch=shifted
        ps,pv=s,v
        note=note_for(ch,i,p)
        if note:out[i].append('AI · '+note['reason'])
        hints=meaning(s,v,cfg.source_lang)
        if hints:out[i].extend(hints)
        if manga:
            s=clean_source(s)
            errors=spelling_issues(v,s,known)
            if errors:out[i].append('Kiểm tra chính tả · '+', '.join(errors[:5]))
            if re.search(r"\byou(?:['’]re| are)\b",s,re.I) and re.match(r'^[\s“"…]*em\b',v,re.I):
                if re.search(r'\b(?:o?nee[- ]?(?:chan|san|sama)|(?:big|older) (?:sis|sister))\b',s,re.I):
                    out[i].append('Kiểm tra vai chị và em trong lời thoại.')
                if re.search(r'\b(?:o?nii[- ]?(?:chan|san|sama)|(?:big|older) (?:bro|brother))\b',s,re.I):
                    out[i].append('Kiểm tra vai anh và em trong lời thoại.')
            for term in terms:
                if term.kind=='name' or len(term.source)<4:continue
                if _contains(s,term.source,cfg.source_lang) and not _contains(v,term.target,'en'):
                    label='đã khóa' if term.locked else 'tham khảo'
                    out[i].append(f'Đối chiếu {term.source} với “{term.target}” ({label}).')
    return dict(out)


def history(previous,lang='en'):
    """Build a bounded, chronological memory from actual dialogue, not guessed relationships."""
    samples={}
    for c in previous:
        by_id={b.id:b for page in c.pages for b in page.bubbles}
        for p in c.paragraphs:
            if not example_ok(p,lang):continue
            b=by_id.get(p.bubble)
            if b and (b.kind not in ('speech','thought') or (c.vi_source and not b.roles_edited)):
                continue
            who=(b.speaker if b else '') or speaker(p.src) or speaker(p.vi)
            to=b.listener if b else ''
            if not who or not _PRONOUN.search(p.vi):continue
            key=(who.casefold(),to.casefold())
            confirmed = p.edited or bool(b and b.roles_edited)
            if key not in samples or confirmed or not samples[key][-1]:
                samples.pop(key,None)
                samples[key]=(c.number,who,to,p.vi[:170],confirmed)
    return list(samples.values())[-80:]


def dialogue_examples(memory, text, lang, limit=5):
    ranked=[]
    for n,a,b,quote,confirmed in reversed(memory):
        if not _contains(text,a,lang):
            continue
        if b and not _contains(text,b,lang):
            continue
        ranked.append(((bool(b),confirmed),{'chapter':n,'speaker':a,'listener':b,'example':quote}))
    ranked.sort(key=lambda row:row[0],reverse=True)
    return [sample for _,sample in ranked[:limit]]
