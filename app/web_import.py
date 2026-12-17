"""Import public novel chapters read by the user's Chrome extension.

No server-side scraping/cookie extraction: Chrome displays the public page normally;
any site verification remains a manual action in that browser.
"""
from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
from html.parser import HTMLParser
import re
import httpx
import asyncio
import ipaddress
import socket
import struct
import zlib
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

from .storage import BadRequest, Store

SITE = "reigokaitranslations.com"
CHAPTER_WORDS = r"chapter|chaptr|chap\.?|ch\.?|chương|chuong|hồi|capítulo|capitulo|chapitre|kapitel|bab"
TITLE_NUMBER = re.compile(rf"\b(?:{CHAPTER_WORDS})\s*[:.#-]?\s*(\d+(?:\.\d{{1,2}})?)(?!\.\d)\b", re.I)
EPISODE_NUMBER = re.compile(r"\b(?:episode|ep\.?)\s*[:.#-]?\s*(\d+(?:\.\d{1,2})?)(?!\.\d)\b", re.I)
SIDE_TITLE_NUMBER = re.compile(r"^(?:(?P<prefix>.+?)[\s–—:-]+)?(?P<number>\d+(?:\.\d{1,2})?)(?!\.\d)\s*(?:[:：–—-]|\.$|$)")
CN_DIGITS = '〇零一二两兩三四五六七八九十百千万萬'
CJK_NUMBER = re.compile(rf'(?:第\s*)?(\d+(?:\.\d{{1,2}})?|[\d{CN_DIGITS}]+)\s*(?:章|話|话|回|節|节|幕)')
# "Chapter 12 Part 2", "Chapter 12 (2)", "第12章（下）": các phần của cùng một chương thành 12.1, 12.2…
PART_NUMBER = re.compile(r'^\s*[-–—:,]?\s*[(\[（【]?\s*(?:part|pt\.?|phần|parte|section)\s*(\d{1,2})\b|^\s*[(（\[]\s*(\d{1,2})\s*(?:/\s*\d{1,2})?\s*[)）\]]', re.I)
CJK_PART = re.compile(r'^\s*(?:[(（【\[]\s*([上中下])\s*[)）】\]]|([上中下])\s*$)')
FULLWIDTH = str.maketrans('０１２３４５６７８９．', '0123456789.')
VOLUME_LABEL = re.compile(r'(?:\b(?:volume|vol\.?|book|part|arc|season|quyển|tập|tome|band)\s*[\dIVXivx]+|第[\d' + CN_DIGITS + r']+[卷部])', re.I)
IMAGE_MIMES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif", "image/avif": "avif", "image/bmp": "bmp"}


def public_url(value: str) -> str:
    try:
        u = urlsplit(value.strip())
        host = (u.hostname or '').lower()
        if u.scheme not in ('http','https') or not host or u.port not in (None,443 if u.scheme=='https' else 80) or u.username or u.password:
            raise ValueError()
        if '.' not in host or host.endswith(('.local','.localhost','.internal','.lan')) or host == 'localhost':
            raise ValueError()
        try:
            if not ipaddress.ip_address(host).is_global: raise ValueError()
        except ValueError:
            if re.fullmatch(r'[0-9.]+',host) or ':' in host: raise ValueError()
        if re.search(r'%(?![0-9a-f]{2})', u.path, re.I):
            raise ValueError()
        if re.search(r'%(?:2f|5c)',u.path,re.I): raise ValueError()
        host=host.encode('idna').decode('ascii')
        path = unquote(u.path, encoding='utf-8', errors='strict')
        if any(ord(c)<32 or ord(c)==127 for c in path) or '\\' in path:
            raise ValueError()
    except ValueError:
        raise BadRequest('Cần link HTTP/HTTPS của trang truyện công khai, không dùng địa chỉ nội bộ hoặc thông tin đăng nhập trong link.')
    return urlunsplit((u.scheme,host,quote(path or '/',safe='/-._~'),u.query,''))


def chapter_url(value: str) -> str:
    result=public_url(value)
    u=urlsplit(result)
    if u.hostname in (SITE,'www.'+SITE):
        return urlunsplit((u.scheme,SITE,u.path.rstrip('/')+'/','',''))
    return result


SECOND_LEVEL = {'co','com','net','org','edu','gov','ac','or','ne','go'}


def site_key(url: str) -> str:
    """Tên miền chính: m.site.com, www.site.com, read.site.com cùng là một website."""
    labels = (urlsplit(url).hostname or '').lower().split('.')
    keep = 3 if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in SECOND_LEVEL else 2
    return '.'.join(labels[-keep:])


def same_site(a: str,b: str) -> bool:
    return site_key(a) == site_key(b)


def _cn_number(text: str) -> float | None:
    if re.fullmatch(r'\d+(?:\.\d{1,2})?', text): return float(text)
    values = {c: i for i, c in enumerate('零一二三四五六七八九')} | {'〇': 0, '两': 2, '兩': 2}
    units = {'十': 10, '百': 100, '千': 1000}
    total = section = digit = 0
    for char in text:
        if char in values: digit = values[char]
        elif char in units:
            section += (digit or 1) * units[char]; digit = 0
        elif char in '万萬':
            total += (section + digit) * 10000; section = digit = 0
        else: return None
    return float(total + section + digit)


def _part(text: str, number: float) -> float:
    """Phần của cùng một chương (Part 2, (2), 上/下) thành số thập phân để thứ tự vẫn tăng."""
    if not number.is_integer(): return number
    match = PART_NUMBER.match(text)
    part = int(match[1] or match[2]) if match else None
    if part is None and (match := CJK_PART.match(text)): part = '上中下'.index(match[1] or match[2]) + 1
    if not part: return number
    return round(number + (part / 10 if part < 10 else part / 100), 2)


def _strong_number(title: str):
    """Số chương có từ khóa rõ ràng (Chapter 12, Chương 12, 第十二章, 제12화). Trả (số, nhãn bộ truyện) hoặc None."""
    text = title.translate(FULLWIDTH)
    if match := TITLE_NUMBER.search(text) or EPISODE_NUMBER.search(text):
        return _part(text[match.end():], float(match[1])), text[:match.start()].strip(' -–—:|')
    for pattern in (CJK_NUMBER, re.compile(r'제\s*(\d+)\s*(?:화|장)'), re.compile(r'(\d+(?:\.\d{1,2})?)\s*(?:화|장)')):
        if match := pattern.search(text):
            number = _cn_number(match[1])
            if number is not None:
                return _part(text[match.end():], number), text[:match.start()].strip(' -–—:|')
    if re.search(r'\bprologue\b|序章|序幕|プロローグ|프롤로그|mở đầu', text, re.I): return 0.0, ''
    return None


def _weak_number(title: str):
    # Examples: "WM – 231.5: Gossip", "231.5 – Side story". No URL prefix is needed.
    match = SIDE_TITLE_NUMBER.match(title.translate(FULLWIDTH))
    if match and not re.search(r'\b(?:volume|vol\.?|book|part|season|arc|tập|quyển)\s*$', match['prefix'] or '', re.I):
        return float(match['number']), (match['prefix'] or '').strip(' -–—:|')
    return None


def _heading_number(title: str):
    """Return the chapter number and book label using visible text only."""
    return _strong_number(title) or _weak_number(title) or (None, '')


def title_number(title: str):
    return _heading_number(title)[0]


def book_label(label: str) -> str:
    """Nhãn bộ truyện bỏ phần tập/quyển: "Volume 2" và "Volume 3" của cùng một bộ không bị coi là hai bộ."""
    label = VOLUME_LABEL.sub(' ', label)
    return re.sub(r'\s+', ' ', label).strip(' -–—:|,.').casefold()


def url_number_hint(url: str) -> str:
    """Chỉ dùng để GỢI Ý trong thông báo lỗi, không bao giờ tự lấy làm số chương."""
    numbers = re.findall(r'(\d+(?:[.-]\d{1,2})?)', unquote(urlsplit(url).path))
    return numbers[-1].replace('-', '.') if numbers else ''


def image_url(value: str, base: str) -> str:
    u = urlsplit(public_url(urljoin(base,value)))
    if u.path.startswith(('/wp-admin','/wp-login.php')): raise BadRequest('Địa chỉ này không phải ảnh minh họa.')
    # Older posts embed HTTP media links. Fetch their HTTPS equivalent instead.
    scheme='https' if u.hostname.endswith('.wordpress.com') else u.scheme
    return urlunsplit((scheme, u.hostname, u.path, u.query, ""))


async def _check_public_destination(url):
    host=urlsplit(url).hostname
    try:
        addresses=await asyncio.to_thread(socket.getaddrinfo,host,None,type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
            raise BadRequest('Không tải ảnh từ địa chỉ mạng nội bộ.')
    except socket.gaierror:
        raise BadRequest('Không tìm thấy máy chủ ảnh. Hãy thử tải qua tab truyện.')


async def download_image(value: str, page_url: str, *, transport=None) -> dict:
    """Fetch public illustration bytes, checking each redirect's destination."""
    original = image_url(value, page_url)
    limit = 10 * 1024 * 1024
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=25, follow_redirects=False, transport=transport,
                                     headers={'Accept': 'image/*', 'Referer': chapter_url(page_url), 'User-Agent':'Mozilla/5.0 NovelTranslator/Importer'}) as client:
            current = original
            for _ in range(4):
                if transport is None: await _check_public_destination(current)
                async with client.stream('GET', current) as response:
                    if response.is_redirect:
                        location = response.headers.get('location')
                        if not location:
                            raise BadRequest('Máy chủ ảnh chuyển hướng nhưng không có địa chỉ mới.')
                        current = image_url(location, current)
                        continue
                    if response.status_code != 200:
                        raise BadRequest(f'Không tải được ảnh từ {urlsplit(current).hostname} (HTTP {response.status_code}).')
                    mime = response.headers.get('content-type', '').split(';')[0].strip().lower()
                    if mime not in IMAGE_MIMES:
                        raise BadRequest('Địa chỉ ảnh trả về trang web hoặc định dạng ảnh chưa hỗ trợ.')
                    length = response.headers.get('content-length', '')
                    if length.isdigit() and int(length) > limit:
                        raise BadRequest('Ảnh lớn hơn 10 MB.')
                    data = bytearray()
                    async for block in response.aiter_bytes():
                        data.extend(block)
                        if len(data) > limit:
                            raise BadRequest('Ảnh lớn hơn 10 MB.')
                    if not data:
                        raise BadRequest('Ảnh tải về bị trống.')
                    return {'url': original, 'mime': mime, 'data': base64.b64encode(data).decode('ascii')}
            raise BadRequest('Ảnh chuyển hướng quá nhiều lần.')
    except httpx.HTTPError as e:
        raise BadRequest(f'Máy tính không tải được ảnh từ {urlsplit(original).hostname}: {type(e).__name__}. Kiểm tra kết nối mạng rồi thử lại.') from e


class ContentParser(HTMLParser):
    BLOCKS = {"p", "div", "li", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6", "section", "figure", "figcaption",
              "article", "main", "pre", "table", "tr", "td", "th", "dd", "dt", "ul", "ol", "center"}
    VOID = {"img", "br", "hr", "meta", "link", "input", "source", "wbr", "embed", "area", "param", "col"}
    # rt/rp: phiên âm ruby của tiếng Nhật/Trung (漢字<rt>かんじ</rt>) không được dính vào chữ gốc
    SKIP = {"script", "style", "noscript", "iframe", "form", "nav", "svg", "button", "rt", "rp", "template", "select", "textarea"}
    SPONSOR = re.compile(r"patreon|gravatar|emoji|smilies|pixel|tracking|ko-?fi|buymeacoffee|paypal|discord\.(?:gg|com)|wp-includes/images", re.I)
    NOISE = {"sharedaddy", "jetpack-likes-widget-wrapper", "jp-relatedposts", "adsbygoogle", "entry-meta", "patreon-widget", "wp-block-buttons"}

    def __init__(self, url: str):
        super().__init__(convert_charrefs=True)
        self.url = url
        self.blocks: list[str | dict] = []
        self.next_url = ""
        self.buffer: list[str] = []
        self.skip: list[str] = []
        self.anchor: tuple[str, list[str]] | None = None
        self.navigation = False
        self.stopped = False
        self.headings: list[str] = []
        self.heading: tuple[str,list[str]] | None = None
        self.dropped_images = 0

    def flush(self):
        text = re.sub(r"\s+", " ", "".join(self.buffer)).strip()
        self.buffer = []
        if self.navigation:
            # Navigation may appear before or after the prose.
            self.stopped = self.stopped or sum(len(b) for b in self.blocks if isinstance(b, str)) >= 80
            self.navigation = False
            return
        if re.match(r"^(support my translations|share this:|like this:|discover more\b)", text, re.I):
            self.stopped = sum(len(b) for b in self.blocks if isinstance(b, str)) >= 80
            return
        if text and not self.stopped:
            self.blocks.append(text)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self.skip:
            if tag not in self.VOID:
                self.skip.append(tag)
            return
        if tag in self.SKIP or set(a.get("class", "").split()) & self.NOISE:
            if tag not in ("rt", "rp"):   # phiên âm ruby nằm giữa câu: bỏ đi nhưng không cắt đoạn
                self.flush()
            if tag not in self.VOID:
                self.skip.append(tag)
            return
        if not self.stopped and tag in {'h1','h2','h3','h4','h5','h6'}:
            self.heading=(tag,[])
        if tag in self.BLOCKS or tag in {"br", "hr"}:
            self.flush()
        if tag == "a":
            self.anchor = (a.get("href", ""), [])
        if tag == "img" and not self.stopped:
            self.flush()
            # Sponsor/share images are never novel illustrations.
            src = a.get("data-src") or a.get("src", "")
            if not src or src.startswith("data:") or self.SPONSOR.search(src + " " + a.get("alt", "")):
                return
            try:
                self.blocks.append({"url": image_url(src, self.url)})
            except BadRequest:
                # ảnh ở địa chỉ không hợp lệ/nội bộ: bỏ ảnh đó, không làm hỏng cả chương
                self.dropped_images += 1

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.skip:
            if tag in self.skip:
                while self.skip:
                    if self.skip.pop() == tag:
                        break
            return
        if self.heading and self.heading[0]==tag:
            self.headings.append(re.sub(r'\s+',' ',''.join(self.heading[1])).strip())
            self.heading=None
        if tag == "a" and self.anchor:
            href, parts = self.anchor
            label = re.sub(r"[^a-z ]", "", "".join(parts).lower()).strip()
            if label in {"next chapter", "previous chapter", "next", "previous", "prev", "prev chapter"}:
                self.navigation = True
                if label == "next chapter" and href:
                    self.next_url = urljoin(self.url, href)
            self.anchor = None
        if tag in self.BLOCKS:
            self.flush()

    def handle_data(self, data):
        if self.skip:
            return
        if self.heading: self.heading[1].append(data)
        if self.anchor:
            self.anchor[1].append(data)
        self.buffer.append(data)


@dataclass
class WebChapter:
    url: str
    title: str
    number: int | float
    blocks: list[str | dict]
    next_url: str
    series_key: str = ''
    numbered: bool = True      # False: trang không ghi số, số chương lấy từ fallback_number


def _find_number(title: str, headings: list[str], blocks: list, titles: list[str]):
    """Số chương từ chữ hiển thị. Ưu tiên từ khóa rõ ràng ("Chapter 12", "第12章") ở MỌI nguồn trước,
    rồi mới tới dạng ngắn "WM – 231.5": tên bộ truyện có số (vd "86") không lấn át số chương thật."""
    leading = [b for b in blocks[:2] if isinstance(b, str) and len(b) <= 250
               and re.match(rf'^(?:{CHAPTER_WORDS}|episode|第|제)\s*[\d:.#一二三四五六七八九十百千-]', b, re.I)]
    visible = [title, *headings, *leading]
    for finder, sources in ((_strong_number, [*visible, *titles]), (_weak_number, [title, *headings, *titles])):
        for candidate in sources:
            if candidate and (found := finder(candidate)):
                # chỉ đổi tên chương sang dòng trong bài; tiêu đề tab trình duyệt thường kèm tên website
                return found[0], found[1], candidate if candidate in visible else title
    return None, '', title


def parse_chapter(url: str, title: str, html: str, *, fallback_number=None, next_url='', series_url='', series_title='',
                  titles: list[str] | None = None, numbering: str = 'auto') -> WebChapter:
    url = chapter_url(url)
    title = re.sub(r"\s+", " ", title).strip()
    titles = [re.sub(r"\s+", " ", t).strip() for t in (titles or []) if t and t.strip()]
    parser = ContentParser(url)
    parser.feed(html)
    parser.close()
    parser.flush()
    if numbering == 'sequential' and fallback_number is not None:
        number, label, numbered = fallback_number, _heading_number(title)[1], False
    else:
        number, label, found_title = _find_number(title, parser.headings, parser.blocks, titles)
        numbered = number is not None
        if numbered and found_title != title and _strong_number(title) is None:
            # tiêu đề trang không có số (thường là tên bộ truyện): dùng dòng có số chương làm tên chương
            title = found_title
    if number is None: number=fallback_number
    if number is None:
        hint = url_number_hint(url)
        raise BadRequest('Không tìm thấy số chương trong tiêu đề hoặc đầu chương. Điền số chương bắt đầu trong phần tùy chỉnh; app không đoán số từ URL.'
                         + (f' (Link có vẻ là chương {hint}: nếu đúng, điền {hint}.)' if hint else ''))
    number=float(number)
    if number<0 or number>999999 or round(number,2)!=number:
        raise BadRequest('Số chương không hợp lệ.')
    images = sum(1 for b in parser.blocks if isinstance(b, dict))
    if sum(len(b) for b in parser.blocks if isinstance(b, str)) < 80 and not images:
        raise BadRequest("Trang chưa có đủ nội dung chương. Kiểm tra Chrome có đang yêu cầu xác minh không.")
    following=chapter_url(urljoin(url,next_url or parser.next_url)) if next_url or parser.next_url else ''
    toc = chapter_url(series_url) if series_url and same_site(url, series_url) else ''
    # "chương tiếp" trỏ về mục lục hoặc chính trang này nghĩa là đã tới chương cuối
    if following and (following == url or (toc and following.rstrip('/') == toc.rstrip('/'))):
        following = ''
    key=''
    if toc: key='toc:'+toc.rstrip('/')
    elif series_title.strip(): key='title:'+series_title.strip().casefold()
    elif book_label(label): key='title:'+book_label(label)
    return WebChapter(url,title,int(number) if number.is_integer() else number,parser.blocks,following,key,numbered)


def _placeholder_png(url):
    width,height=640,240
    pixels=bytearray([241,244,246])*(width*height)
    font={'I':['11111','00100','00100','00100','00100','00100','11111'],
          'M':['10001','11011','10101','10101','10001','10001','10001'],
          'A':['01110','10001','10001','11111','10001','10001','10001'],
          'G':['01110','10001','10000','10111','10001','10001','01110'],
          'E':['11111','10000','10000','11110','10000','10000','11111'],
          'P':['11110','10001','10001','11110','10000','10000','10000'],
          'N':['10001','11001','10101','10011','10001','10001','10001'],
          'D':['11110','10001','10001','10001','10001','10001','11110']}
    for offset,char in enumerate('IMAGE PENDING'):
        for y,row in enumerate(font.get(char,[])):
            for x,value in enumerate(row):
                if value=='1':
                    for dy in range(6):
                        for dx in range(6):
                            p=((95+y*6+dy)*width+86+offset*36+x*6+dx)*3
                            pixels[p:p+3]=bytes((84,103,115))
    def chunk(kind,data): return struct.pack('!I',len(data))+kind+data+struct.pack('!I',zlib.crc32(kind+data)&0xffffffff)
    rows=b''.join(b'\0'+pixels[y*width*3:(y+1)*width*3] for y in range(height))
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('!2I5B',width,height,8,2,0,0,0))+chunk(b'tEXt',b'Source\0'+url.encode())+chunk(b'IDAT',zlib.compress(rows))+chunk(b'IEND',b'')


def save_images(store: Store, sid: str, chapter: WebChapter, images: list[dict], *, allow_missing=False, pending=None) -> list:
    needed = {b["url"] for b in chapter.blocks if isinstance(b, dict)}
    supplied = {}
    # Validate all images before writing anything, including a failed/missing image.
    for image in images:
        url = image_url(image["url"], chapter.url)
        if url not in needed:
            continue
        mime = image["mime"].split(";", 1)[0].lower()
        if mime not in IMAGE_MIMES:
            raise BadRequest("Định dạng ảnh minh họa chưa được hỗ trợ.")
        try:
            data = base64.b64decode(image["data"], validate=True)
        except (binascii.Error, ValueError):
            raise BadRequest("Dữ liệu ảnh minh họa bị lỗi.")
        if not data or len(data) > 10 * 1024 * 1024:
            raise BadRequest("Ảnh minh họa trống hoặc lớn hơn 10 MB.")
        supplied[url] = (data, IMAGE_MIMES[mime])
    missing=needed-supplied.keys()
    if missing and not allow_missing:
        raise BadRequest("Chưa tải đủ ảnh minh họa; chương này chưa được lưu. Kiểm tra trang trong Chrome rồi thử lại.")
    for address in missing: supplied[address]=(_placeholder_png(address),'png')
    names = {url: store.save_image(sid, data, ext) for url, (data, ext) in supplied.items()}
    if pending is not None: pending.update({names[address]:address for address in missing})
    return [b if isinstance(b, str) else {"img": names[b["url"]]} for b in chapter.blocks]


def repair_pending_images(store,sid,cid,images):
    chapter=store.get_chapter(sid,cid)
    if not chapter.pending_images: return 0
    pending={}
    pseudo=WebChapter(chapter.source_url,'',chapter.number,[{'url':u} for u in chapter.pending_images.values()],'')
    blocks=save_images(store,sid,pseudo,images,allow_missing=True,pending=pending)
    replacements={old:block['img'] for old,block in zip(chapter.pending_images,blocks) if block['img'] not in pending}
    count=0
    def apply(current):
        nonlocal count
        for p in current.paragraphs:
            if p.img in replacements and p.img in current.pending_images:
                p.img=replacements[p.img]
                count+=1
        for old in replacements: current.pending_images.pop(old,None)
    if replacements: store.update_chapter(sid,cid,apply)
    return count
