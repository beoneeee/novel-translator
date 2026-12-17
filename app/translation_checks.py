"""Cheap review signals. Ambiguous differences never change the translation automatically."""
from collections import Counter
import re
import unicodedata

_NUM = re.compile(r'(?<!\d)\d+(?:[.,]\d+)*')
# Prefer verifiable polarity changes. Rhetorical questions, idioms and "no + noun"
# often become positive Vietnamese expressions, e.g. "can't be helped" → "đành chịu".
_NEG = re.compile(r"\b(?:not|never|cannot|[a-z]+n['’]t|nobody|no one)\b", re.I)
_NEG_VI = re.compile(r'\b(?:không|chưa|chẳng|chả|đừng|đâu|chớ|khỏi|cấm|đéo|vô|thiếu|ngừng|nào có|đời nào|làm gì có|làm sao|đố ai|bất|hết cách|đành|khó mà|tuyệt đối tránh|đừng hòng)\b',re.I)
_IDIOM = re.compile(
    r"\b(?:not (?:only|just|bad|fair|good|quite|feeling well|really|enough|to mention)|"
    r"(?:can|could)n['’]t (?:help|be helped|wait|believe|stand|tell)|cannot (?:help|be helped|wait)|"
    r"(?:do|does|did)n['’]t (?:mind|worry|care|matter|forget)|you never know|why not)\b",re.I)
_SHORT_EN = re.compile(
    r"^(?:good (?:morning|day|afternoon|evening|night|luck|bye|job)|thank you|see you|of course|"
    r"(?:our|my|your|his|her|their|its|yourself|please|open|close|listen|leave|hurry|turn|move|follow|"
    r"bring|don['’]t|remember|welcome|enough|go|stand|sit|watch|be|come|nice|let|put|happy|take|forgive|"
    r"come|stay|try|let['’]s|show|trust|believe|please|make|would|should|could|will|did|does|have|has) .+)$",re.I)
_SENTENCE = re.compile(r'^[\s“"‘「]*(?:[a-zá-ỹ]+|[A-ZÁ-Ỹ][a-zá-ỹ]+)\b',re.I)


def copied_dialogue(words,src):
    if not words or len(words)>10:
        return False
    if re.fullmatch(r"(?:over (?:here|there)|behind (?:you|me|us)|all right|right (?:now|here|there)|not (?:yet|now|again)|too (?:late|soon)|no way|of course|come on|well done|this way|out of (?:here|the way)|one more time|me too|so what|anyone there|calm down|my bad|hurry up|watch out|go ahead|on my way)", ' '.join(words), re.I):
        return True
    if len(words)==1:
        return words[0].casefold() in ('goodbye','hello','hurry','listen','enough','come','silence','welcome')
    return bool(_SHORT_EN.fullmatch(' '.join(words)) and
                (re.search(r"[!?.…]",src) or words[0].lower() in ('please','would','should','could','did','does','have','good')))


def numbers(text):
    def canon(m):
        value = m[0]
        if re.fullmatch(r'[1-9]\d{0,2}(?:[.,]\d{3})+',value):
            return re.sub(r'[.,]','',value)
        return (value.lstrip('0') or '0') if value.isdigit() else value.replace(',','.')
    return Counter(canon(m) for m in _NUM.finditer(unicodedata.normalize('NFKC',text)))


def meaning(src,vi,lang):
    if not src or not vi or lang=='vi' or '://' in src:
        return []
    result=[]
    digits=any(c.isdigit() for c in src)
    if lang=='en' and digits:
        # Month names often become a new numeric field. Ignore the month on both sides.
        month=re.search(r'\b(january|february|march|april|may|june|july|august|september|october|november|december)\s+\d',src,re.I)
        if month:vi=re.sub(r'\btháng\s+\d{1,2}\b','tháng',vi,flags=re.I)
    a,b=(numbers(src),numbers(vi)) if digits else (None,None)
    if a and b and a!=b and not (b<=a and re.search(r'\b\d+(?:st|nd|rd|th)\b',src,re.I)):
        def show(c):return ', '.join(list(c.elements())[:6])
        result.append(f'Đối chiếu số liệu · gốc {show(a)} · dịch {show(b)}.')
    elif a and not b and any(len(n)>1 for n in a):
        result.append('Số trong bản gốc đã mất hoặc chuyển thành chữ.')
    if (lang=='en' and '?' not in src and _NEG.search(src) and not _NEG_VI.search(vi)
            and not _IDIOM.search(src) and len(re.findall(r'[a-z]+',src,re.I))>=2):
        result.append('Có thể mất ý phủ định. Kiểm tra nghĩa cả câu.')
    if lang == 'en':
        words = re.findall(r"[a-z]+(?:['’][a-z]+)?",src,re.I)
        translated = vi.split()
        if len(words)>=8 and len(translated)>3*len(words)+8:
            result.append('Bản Việt dài bất thường, cần kiểm tra ý thêm hoặc lẫn đoạn.')
        if len(words)>=10 and len(translated)*3<len(words) and len(vi)>=len(src)*.34:
            result.append('Có thể thiếu một phần nội dung, đối chiếu các vế câu.')
    clauses=lambda t:len(re.findall(r'[.!?。！？]+[”"」]*\s+(?=\S)',t))
    before, after = clauses(src), clauses(vi)
    if abs(before-after)>=2 and len(src)>40:
        result.append('Số câu chênh lệch, kiểm tra ý bị bỏ hoặc thêm vào.')
    return result


def dialogue_switch(src, vi):
    def quote(s):return bool(re.match(r'^\s*[“"「『]',s))
    if len(src)<8 or len(vi)<7 or quote(src)==quote(vi):
        return 0
    if quote(src) and _SENTENCE.match(vi):return 1
    if quote(vi) and _SENTENCE.match(src):return -1
    return 0


def key(index,p):
    return p.bubble or str(index)


def note_for(ch,index,p):
    note=ch.editor_notes.get(key(index,p))
    if (note and not p.edited and p.vi and note.get('source')==p.src and note.get('current')==p.vi):
        return note
    return {}


def score(items, flagged):
    # This measures how much of the aligned text passed the local scan, not semantic accuracy.
    return round(100 * (items-flagged) / items,1) if items else None
