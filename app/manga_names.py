"""Tên chương FMD/ComicInfo; không đoán số quyển thành số chương."""
from pathlib import Path
import re
import unicodedata
import xml.etree.ElementTree as ET

from .models import norm_num
from .storage import BadRequest


def chapter_number(value):
    import math
    value=str(value).strip().replace(',','.')
    try:
        n=float(value)
        if not math.isfinite(n) or not 0<=n<=999999 or norm_num(n)!=n:raise ValueError()
        return norm_num(n)
    except (ValueError,OverflowError):raise BadRequest('Số chương phải từ 0 đến 999999, tối đa hai chữ số thập phân.')


def parse_chapter_name(name):
    text=unicodedata.normalize('NFKC',Path(name).name)
    text=re.sub(r'\.(?:cbz|zip)$','',text,flags=re.I)
    text=re.sub(r'\[[^]]*\]','',text).strip()
    volume=re.search(r'(?i)\b(?:vol(?:ume)?\.?|v)\s*0*(\d+)\b',text)
    volume=volume.group(1) if volume else None
    # Giữ nội dung (v01) để nhận quyển; các ngoặc nhóm/ngôn ngữ không tham gia đoán số.
    cleaned=re.sub(r'\([^)]*\)','',text)
    cleaned=re.sub(r'(?i)\b(?:vol(?:ume)?\.?|v)\s*\d+\b','',cleaned)
    match=re.search(r'(?i)(?:\b(?:chapter|chap\.?|ch\.?|c|chương)\s*|第\s*)(\d+(?:[.,]\d+|-(?=\d{1,2}(?:\D|$))\d{1,2})?)(?:\s*[話话章])?',cleaned)
    number=None
    if match:
        try:number=chapter_number(match.group(1).replace('-','.'))
        except BadRequest:pass
    else:
        numbers=re.findall(r'(?<![\w.])\d+(?:[.,]\d+)?(?![\w.])',cleaned)
        if len(numbers)==1:
            try:number=chapter_number(numbers[0])
            except BadRequest:pass
    parts=re.split(r'\s+-\s+|:\s+',cleaned,maxsplit=1)
    title=parts[-1].strip() if len(parts)>1 else cleaned.strip()
    return {'number':number,'volume':volume,'title':title}


def comic_info(raw):
    if len(raw)>1024*1024:raise BadRequest('ComicInfo.xml vượt 1 MB.')
    # Kiểm tra sau giải mã cả UTF-16/32 (byte null không được che khai báo DTD).
    if re.search(br'<!\s*(?:DOCTYPE|ENTITY)\b',raw.replace(b'\x00',b''),re.I):raise BadRequest('ComicInfo.xml không được chứa DTD/entity.')
    try:root=ET.fromstring(raw)
    except ET.ParseError as error:raise BadRequest('ComicInfo.xml hỏng.') from error
    fields={node.tag.rsplit('}',1)[-1]:(node.text or '').strip() for node in root}
    result={}
    if fields.get('Number'):result['number']=chapter_number(fields['Number'])
    for field in ['Title','Volume','Series']:
        if fields.get(field):result[field.lower()]=fields[field]
    return result
