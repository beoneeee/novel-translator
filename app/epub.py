"""Đọc file EPUB (2 và 3) thành các phần theo thứ tự đọc, giữ ảnh minh họa đúng vị trí.

Chỉ dùng thư viện chuẩn: EPUB là file zip chứa XHTML. Thứ tự lấy từ "spine" trong file OPF, tiêu đề lấy
từ mục lục (nav.xhtml của EPUB 3 hoặc toc.ncx của EPUB 2), rơi về thẻ h1–h3 đầu tiên nếu mục lục không có.

Mỗi phần là một dãy khối theo đúng thứ tự trong sách: đoạn chữ hoặc ảnh. Nhiều EPUB light novel tách một
chương thành nhiều tệp, hoặc chèn trang tranh minh họa thành tệp riêng giữa các tệp chương; vì vậy tệp không
có mục riêng trong mục lục được nối vào chương đang đọc, còn trang tranh màu đầu tập được đặt vào đầu chương kế
tiếp. Nhờ vậy ảnh luôn nằm đúng chỗ của nó khi đọc.
"""
from __future__ import annotations

import posixpath
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from io import BytesIO
from urllib.parse import unquote
from xml.etree import ElementTree as ET

from .chunker import split_paragraphs

MAX_MEMBER_BYTES = 20 * 1024 * 1024     # chặn file nén bất thường (zip bomb)
MAX_TOTAL_BYTES = 300 * 1024 * 1024
MIN_IMAGE_BYTES = 2048                  # ảnh nhỏ hơn thường là ký tự đặc biệt (gaiji) hay hoa văn, bỏ qua
IMAGE_EXT = {"jpg", "jpeg", "png", "gif", "webp", "avif", "bmp"}

COVER_RE = re.compile(r"^\s*(cover|front\s*cover|bìa|表紙|封面|표지)\b", re.IGNORECASE)
INSERT_RE = re.compile(
    r"^\s*(insert|illustrations?|color\s*illustrations?|colou?r\s*(pages?|inserts?)|frontispiece|"
    r"tranh minh họa|minh họa|ảnh màu|口絵|挿絵|插图|彩页|삽화|컬러)\b",
    re.IGNORECASE,
)
# Phần phụ thường gặp: không chọn sẵn khi nhập
FRONT_MATTER_RE = re.compile(
    r"^\s*(cover|title\s*page|copyright|contents|table of contents|toc|credits|"
    r"about the author|newsletter|bìa|mục lục|bản quyền|"
    r"表紙|目次|奥付|扉|著作権|版权|目录|封面|표지|목차|판권)\b",
    re.IGNORECASE,
)
# Dòng thống kê do trang đọc truyện chèn vào đầu chương khi xuất EPUB (ví dụ ln.hako):
# "Độ dài: 717 từ - Lần cuối: 21/03 - Bình luận: 202" — không phải nội dung truyện
META_RE = re.compile(r"^\s*(độ dài|length|words?)\s*:\s*[\d.,]+\s*(từ|words?)\b.*(bình luận|comments?)\s*:?\s*\d+\s*$", re.IGNORECASE)
INSERT_TEXT_MAX = 300   # trang "Minh họa" có ít chữ hơn ngưỡng này (dòng ghi công dịch...) được coi là trang tranh
NUMBER_RE = re.compile(
    r"(?:chapter|chap\.?|ch\.?|episode|ep\.?|chương|hồi|tập)\s*(\d+(?:[.,]\d{1,2})?)(?!\d)"
    r"|第\s*([0-9０-９]+)\s*[章话話回]"
    r"|제\s*(\d+)\s*[화장]",
    re.IGNORECASE,
)


class EpubError(ValueError):
    pass


@dataclass
class Section:
    href: str
    title: str = ""
    # khối theo thứ tự đọc: ("text", "đoạn văn") hoặc ("image", "đường/dẫn/trong/zip.jpg")
    blocks: list[tuple[str, str]] = field(default_factory=list)
    insert: bool = False   # trang tranh minh họa đứng riêng (sẽ được đặt vào chương kế bên)

    @property
    def paragraphs(self) -> list[str]:
        return [v for k, v in self.blocks if k == "text"]

    @property
    def images(self) -> list[str]:
        return [v for k, v in self.blocks if k == "image"]


class _Extractor(HTMLParser):
    """Lấy khối theo thứ tự: mỗi thẻ khối (p, h1–h6, li, div…) và mỗi <br> là ranh giới đoạn; <img> và
    <image> (ảnh bọc trong SVG, rất phổ biến ở light novel) thành khối ảnh ngay tại chỗ.
    Bỏ furigana (<rt>, <rp>) để tiếng Nhật không bị lặp chữ, bỏ script/style/head."""

    BLOCK = {"p", "div", "li", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "dt", "dd",
             "section", "article", "aside", "header", "footer", "pre", "figcaption", "hr", "table", "figure"}
    SKIP = {"script", "style", "head", "rt", "rp", "title"}
    HEAD = {"h1", "h2", "h3"}
    HALL = {"h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, str]] = []
        self.headings: list[str] = []
        self.heading = ""
        self._buf: list[str] = []
        self._skip = 0
        self._in_head = 0

    def _flush(self) -> None:
        text = re.sub(r"[ \t\r\n ]+", " ", "".join(self._buf)).strip()
        self._buf = []
        if text:
            self.blocks.append(("text", text))

    def _image(self, attrs) -> None:
        a = dict(attrs)
        src = a.get("src") or a.get("xlink:href") or a.get("href")
        if src and not src.startswith("data:"):
            self._flush()
            self.blocks.append(("image", src))

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag in ("img", "image"):
            if not self._skip:
                self._image(attrs)
        elif tag in self.BLOCK:
            self._flush()
            if tag in self.HEAD:
                self._in_head += 1
        elif tag == "br":
            self._flush()

    def handle_startendtag(self, tag, attrs):
        if tag in ("img", "image"):
            if not self._skip:
                self._image(attrs)
        elif tag in ("br", "hr"):
            self._flush()

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in self.BLOCK:
            text = re.sub(r"\s+", " ", "".join(self._buf)).strip()
            if tag in self.HEAD and self._in_head:
                self._in_head -= 1
                if not self.heading:
                    self.heading = text
            if tag in self.HALL and text:
                self.headings.append(text)
            self._flush()

    def handle_data(self, data):
        if not self._skip:
            self._buf.append(data)

    def close(self):
        super().close()
        self._flush()


class _NavLinks(HTMLParser):
    """Các cặp (href, chữ) của thẻ <a> trong mục lục EPUB 3."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[tuple[str, str]] = []
        self._href: str | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._buf = []

    def handle_endtag(self, tag):
        if tag == "a" and self._href:
            self.items.append((self._href, re.sub(r"\s+", " ", "".join(self._buf)).strip()))
            self._href = None

    def handle_data(self, data):
        if self._href is not None:
            self._buf.append(data)


def _read(z: zipfile.ZipFile, name: str, budget: list[int]) -> bytes:
    try:
        info = z.getinfo(name)
    except KeyError:
        raise EpubError(f"Thiếu tệp trong EPUB: {name}")
    if info.file_size > MAX_MEMBER_BYTES:
        raise EpubError(f"Tệp {name} trong EPUB quá lớn")
    budget[0] += info.file_size
    if budget[0] > MAX_TOTAL_BYTES:
        raise EpubError("EPUB quá lớn")
    return z.read(name)


def _xml(data: bytes) -> ET.Element:
    try:
        return ET.fromstring(data)
    except ET.ParseError as e:
        raise EpubError(f"EPUB hỏng: {e}")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _decode(data: bytes) -> str:
    m = re.search(rb"""encoding=["']([A-Za-z0-9_\-]+)["']""", data[:200])
    for enc in ([m.group(1).decode()] if m else []) + ["utf-8", "utf-16", "cp1252"]:
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def _join(base_dir: str, href: str) -> str:
    return posixpath.normpath(posixpath.join(base_dir, unquote(href.split("#", 1)[0])))


def _toc_titles(z, manifest, budget) -> dict[str, str]:
    """Tên trong mục lục cho từng tệp XHTML (lấy mục đầu tiên trỏ vào tệp đó)."""
    out: dict[str, str] = {}
    nav = next((m for m in manifest.values() if "nav" in m["props"].split()), None)
    if nav:
        # đọc bằng HTMLParser cho dễ tính: nhiều EPUB dùng epub:type mà quên khai báo namespace
        links = _NavLinks()
        links.feed(_decode(_read(z, nav["path"], budget)))
        links.close()
        nav_dir = posixpath.dirname(nav["path"])
        for href, label in links.items:
            path = _join(nav_dir, href)
            if label and path not in out:
                out[path] = label
        if out:
            return out
    ncx = next((m for m in manifest.values() if m["type"] == "application/x-dtbncx+xml"), None)
    if ncx:
        root = _xml(_read(z, ncx["path"], budget))
        ncx_dir = posixpath.dirname(ncx["path"])
        for np in root.iter():
            if _local(np.tag) != "navPoint":
                continue
            label, src = "", ""
            for ch in np:
                if _local(ch.tag) == "navLabel":
                    label = re.sub(r"\s+", " ", "".join(ch.itertext())).strip()
                elif _local(ch.tag) == "content":
                    src = ch.get("src", "")
            if label and src:
                out.setdefault(_join(ncx_dir, src), label)
    return out


def _usable_image(z: zipfile.ZipFile, path: str) -> bool:
    ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    if ext not in IMAGE_EXT:
        return False
    try:
        return MIN_IMAGE_BYTES <= z.getinfo(path).file_size <= MAX_MEMBER_BYTES
    except KeyError:
        return False


@dataclass
class _File:
    path: str
    toc: str
    heading: str
    blocks: list[tuple[str, str]]
    headings: list[str] = field(default_factory=list)

    @property
    def has_text(self) -> bool:
        return any(k == "text" for k, _ in self.blocks)


def _parse_file(z, path: str, budget) -> tuple[list[tuple[str, str]], str, list[str]]:
    p = _Extractor()
    p.feed(_decode(_read(z, path, budget)))
    p.close()
    base = posixpath.dirname(path)
    blocks: list[tuple[str, str]] = []
    for kind, val in p.blocks:
        if kind == "text":
            for line in split_paragraphs(unicodedata.normalize("NFC", val)):
                if not META_RE.match(line):
                    blocks.append(("text", line))
        else:
            img = _join(base, val)
            if _usable_image(z, img) and ("image", img) not in blocks[-1:]:
                blocks.append(("image", img))
    return blocks, unicodedata.normalize("NFC", p.heading), [unicodedata.normalize("NFC", h) for h in p.headings]


def _group(files: list[_File]) -> list[Section]:
    """Gộp tệp thành phần theo mục lục, giữ ảnh đúng chỗ:

    - Tệp không có mục riêng trong mục lục = phần tiếp theo của chương đang đọc → nối vào.
    - Trang tranh minh họa (chỉ có ảnh, tên kiểu "Minh họa", "Insert", hoặc không tên): nếu chương còn tiếp ở tệp
      sau thì nằm giữa chương → nối vào chương; nếu đứng trước một mục mới (ví dụ "Minh họa" sau trang phân hồi,
      tranh màu đầu tập) → đặt vào đầu chương có chữ kế tiếp.
    - Phần chỉ có ảnh nhưng có tên riêng không phải "minh họa" (ví dụ chương manga "Chương 01") giữ nguyên thành
      phần riêng, KHÔNG gộp vào truyện chữ; bìa cũng là phần riêng.
    Không có mục lục → mỗi tệp một phần.
    """
    has_toc = any(f.toc for f in files)
    groups: list[Section] = []
    for idx, f in enumerate(files):
        title = f.toc or ("" if has_toc else f.heading)
        cur = groups[-1] if groups else None
        insert_page = not f.has_text and (not f.toc or bool(INSERT_RE.match(f.toc)))
        nxt = files[idx + 1] if idx + 1 < len(files) else None
        if not has_toc or cur is None:
            continue_cur = False
        elif insert_page:
            # tranh nằm giữa chương: chương đang đọc có chữ và còn tiếp ở tệp sau (tệp sau không có mục riêng)
            continue_cur = bool(cur.paragraphs) and nxt is not None and not nxt.toc
        else:
            continue_cur = not f.toc
        if continue_cur:
            cur.blocks.extend(_strip_header(f.blocks, {x.strip().lower() for x in (f.toc, f.heading, *f.headings[:4]) if x}))
            continue
        g = Section(href=f.path, title=title or f.heading, blocks=list(f.blocks), insert=insert_page)
        groups.append(g)
        # bỏ cụm dòng tiêu đề lặp lại ở đầu nội dung (tên chương theo mục lục, tên tập/chương trong thẻ h1–h6)
        g.blocks = _strip_header(g.blocks, {x.strip().lower() for x in (g.title, f.heading, *f.headings[:4]) if x})

    # Trang tranh đứng riêng → đầu chương có chữ kế tiếp; phần chỉ có ảnh có tên riêng (manga...) và bìa giữ nguyên.
    out: list[Section] = []
    pending: list[tuple[str, str]] = []
    for i, g in enumerate(groups):
        image_only = bool(g.images) and not g.paragraphs
        is_cover = image_only and bool(COVER_RE.match(g.title or "") or (i == 0 and not g.title))
        if is_cover and not g.title:
            g.title = "Bìa"
        if image_only and not is_cover and g.insert:
            pending.extend(g.blocks)
            continue
        if g.images and INSERT_RE.match(g.title or "") and not is_cover:
            # trang "Minh họa" đầu tập: ảnh → đầu chương kế tiếp; chữ dài (tóm tắt truyện...) giữ thành phần riêng
            pending.extend(b for b in g.blocks if b[0] == "image")
            text = [b for b in g.blocks if b[0] == "text"]
            if sum(len(v) for _, v in text) >= INSERT_TEXT_MAX:
                g.blocks = text
                out.append(g)
            continue
        if pending and section_kind(g) == "chapter":   # chỉ gắn vào chương truyện chữ, không vào manga/trang phụ
            g.blocks = pending + g.blocks
            pending = []
        out.append(g)
    if pending:
        # tranh ở cuối sách, không còn chương chữ nào phía sau (thường là tranh của các tập chưa có bản chữ):
        # giữ thành phần riêng để người dùng tự quyết, không dồn vào cuối chương trước
        out.append(Section(href="", title="Tranh minh họa cuối sách", blocks=pending))
    return [g for g in out if g.blocks or g.title]


def _strip_header(blocks: list[tuple[str, str]], heads: set[str]) -> list[tuple[str, str]]:
    """Bỏ các dòng chữ đầu phần trùng tên chương/tập (tối đa 4 dòng), giữ nguyên ảnh và nội dung phía sau."""
    out: list[tuple[str, str]] = []
    dropped = 0
    for k, v in blocks:
        if k == "text" and dropped < 4 and len(out) == sum(1 for b in out if b[0] == "image") and v.strip().lower() in heads:
            dropped += 1
            continue
        out.append((k, v))
    return out


def read_epub(data: bytes) -> list[Section]:
    try:
        z = zipfile.ZipFile(BytesIO(data))
    except zipfile.BadZipFile:
        raise EpubError("Không phải file EPUB hợp lệ (không giải nén được)")
    budget = [0]
    with z:
        container = _xml(_read(z, "META-INF/container.xml", budget))
        rootfile = next((e.get("full-path") for e in container.iter() if _local(e.tag) == "rootfile"), None)
        if not rootfile:
            raise EpubError("EPUB thiếu khai báo nội dung (rootfile)")
        opf = _xml(_read(z, rootfile, budget))
        opf_dir = posixpath.dirname(rootfile)
        manifest: dict[str, dict] = {}
        spine: list[str] = []
        for e in opf.iter():
            t = _local(e.tag)
            if t == "item" and e.get("id") and e.get("href"):
                manifest[e.get("id")] = {
                    "path": _join(opf_dir, e.get("href")),
                    "type": e.get("media-type", ""),
                    "props": e.get("properties", ""),
                }
            elif t == "itemref" and e.get("idref"):
                spine.append(e.get("idref"))
        try:
            titles = _toc_titles(z, manifest, budget)
        except EpubError:
            titles = {}

        files: list[_File] = []
        for idref in spine:
            item = manifest.get(idref)
            if not item or "html" not in item["type"]:
                continue
            blocks, heading, headings = _parse_file(z, item["path"], budget)
            toc = unicodedata.normalize("NFC", titles.get(item["path"], ""))
            if blocks or toc:
                files.append(_File(item["path"], toc, heading, blocks, headings))
    sections = _group(files)
    if not sections:
        raise EpubError("Không tìm thấy nội dung trong EPUB")
    return sections


def read_images(data: bytes, paths: set[str]) -> dict[str, bytes]:
    """Đọc các ảnh cần dùng khi nhập (chỉ những ảnh thuộc các phần được chọn)."""
    out: dict[str, bytes] = {}
    budget = [0]
    with zipfile.ZipFile(BytesIO(data)) as z:
        for p in paths:
            if _usable_image(z, p):
                out[p] = _read(z, p, budget)
    return out


def guess_number(title: str) -> int | float | None:
    m = NUMBER_RE.search(title or "")
    if not m:
        return None
    raw = unicodedata.normalize("NFKC", next(g for g in m.groups() if g)).replace(",", ".")
    f = float(raw)   # "Chương 6.5" → 6.5 (chương lẻ), "Chương 01" → 1
    return int(f) if f.is_integer() else f


def section_kind(s: Section) -> str:
    """Phân loại để gợi ý khi nhập:
    chapter = chương truyện chữ; short = ít chữ (trang phân hồi/tập, lời nhắn); images = chỉ có ảnh (manga, tranh);
    front = phần phụ (bìa, mục lục, bản quyền...)."""
    if FRONT_MATTER_RE.match(s.title or "") or (COVER_RE.match(s.title or "") and not s.paragraphs):
        return "front"
    if not s.paragraphs:
        return "images" if s.images else "short"
    chars = sum(len(p) for p in s.paragraphs)
    if len(s.images) >= 5 and chars < INSERT_TEXT_MAX:
        return "images"
    # ngưỡng thấp vì chữ Hán/kana đặc hơn chữ Latin
    if len(s.paragraphs) < 3 or sum(len(p) for p in s.paragraphs) < 150:
        return "short"
    return "chapter"


def looks_like_chapter(s: Section) -> bool:
    """Gợi ý chọn sẵn: chương truyện chữ có đủ nội dung (không phải bìa, mục lục, trang phân hồi, manga)."""
    return section_kind(s) == "chapter"
