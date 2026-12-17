"""Mô hình dữ liệu (pydantic)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
import re
from typing import Literal, Optional, Union

from pydantic import BaseModel, Field, field_validator, model_serializer, model_validator

# Số chương: số nguyên (chương thường) hoặc thập phân tối đa 2 chữ số (phần ngoài lề xen giữa: 25.1, 25.2…).
# int | float: giữ nguyên kiểu số nguyên khi có thể để hiển thị "Chương 12" chứ không phải "12.0".
ChapterNum = Union[int, float]

LABEL_PREFIX_RE = re.compile(
    r"^\s*(chương|chuong|chapter|chap\.?|ch\.|hồi|tập|quyển|phần|mở đầu|lời|ngoại|truyện|phụ lục|vĩ thanh|"
    r"prologue|epilogue|interlude|side ?story|afterword|extra|第|제|序章|終章|プロローグ|エピローグ)",
    re.IGNORECASE,
)


def fmt_num(n) -> str:
    """12 → "12", 25.1 → "25.1", 25.10 → "25.1"."""
    f = float(n)
    return str(int(f)) if f.is_integer() else f"{f:.2f}".rstrip("0").rstrip(".")


def norm_num(n) -> int | float:
    """Làm tròn 2 chữ số, trả int nếu là số nguyên."""
    f = round(float(n), 2)
    return int(f) if f.is_integer() else f


def chapter_label(number, title: str) -> str:
    """Tên hiển thị: tiêu đề thật nếu nó đã tự gọi tên (Chương 01: …, Mở đầu: …) hoặc là phần ngoài lề;
    còn lại ghép "Chương N: tiêu đề"."""
    t = (title or "").strip()
    if t and (LABEL_PREFIX_RE.match(t) or not float(number).is_integer()):
        return t
    return f"Chương {fmt_num(number)}: {t}" if t else f"Chương {fmt_num(number)}"


Lang = Literal["en", "ja", "zh", "ko"]
TermKind = Literal["name", "place", "title", "skill", "item", "org", "race", "other"]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id() -> str:
    return uuid.uuid4().hex[:10]


class ReaderVolume(BaseModel):
    id: str = Field(default_factory=new_id,pattern=r'^[A-Za-z0-9_-]{1,64}$')
    name: str = Field(min_length=1,max_length=200)
    chapter_ids: list[str] = Field(default_factory=list,max_length=100000)
    order: int = Field(default=0,ge=0,le=100000)
    cover: str = Field(default='',pattern=r'^(?:[0-9a-f]{20}\.(?:jpg|png|webp|gif))?$')

    @field_validator('name')
    @classmethod
    def trim_name(cls,value):
        if not value.strip():raise ValueError('Tên tập không được trống')
        return value.strip()


class SeriesConfig(BaseModel):
    """Hồ sơ riêng của từng bộ truyện."""

    id: str = ""
    title: str
    source_lang: Lang = "en"
    genre: str = ""
    description: str = Field(default='',max_length=20000)  # Public synopsis; never translation instructions.
    volumes: list[ReaderVolume] = Field(default_factory=list,max_length=200)
    volumes_revision: str = ''  # Read-only canonical sidecar revision.
    content_type: Literal['novel','manga'] = 'novel'
    reading_direction: Literal['rtl','ltr','vertical'] = 'rtl'
    manga_font: str = 'Manga Việt'
    ocr_model: str = ''
    manga_translate_images: bool = False
    manga_keep_caps: bool = True
    manga_folder: str = ''
    manga_auto_scan: bool = False
    cover: str = Field(default="", pattern=r"^(?:[0-9a-f]{20}\.(?:jpg|png|webp|gif))?$")

    # Các prompt tùy chỉnh theo bộ
    style_prompt: str = ""      # văn phong
    context_notes: str = ""     # bối cảnh thế giới / cốt truyện
    address_rules: str = ""     # quy tắc xưng hô
    extra_rules: str = ""       # quy tắc khác (ví dụ: giữ nguyên tên kỹ năng, không dịch honorific...)

    # Mô hình dịch
    provider: str = "mock"
    model: str = ""
    temperature: float = 0.4
    # Model dự phòng: dùng khi mọi key của model chính hết hạn mức / gọi mãi không được ("" = không dùng)
    fallback_provider: str = ""
    fallback_model: str = ""
    chunk_chars: Optional[int] = None   # None = theo mặc định của ngôn ngữ
    use_summary: bool = True            # tự tóm tắt chương để làm ngữ cảnh cho chương sau
    summary_window: int = 3             # số chương trước đưa vào ngữ cảnh

    # "prompt" = dịch theo prompt/thuật ngữ đã nhập; "story" = theo sát các chương trước (đồ thị tri thức,
    # hồ sơ văn phong, đoạn trích mẫu), chỉ thuật ngữ BẮT BUỘC mới thắng các chương trước
    context_mode: Literal["prompt", "story"] = "story"
    # Knowledge graph đã gỡ khỏi giao diện (thay bằng danh sách Nhân vật); giữ trường để đọc dữ liệu cũ, mặc định tắt
    auto_graph: bool = False
    use_graph: bool = False
    # tự thêm nhân vật mới + mô tả ngắn khi dịch (đi cùng bước báo từ mới, không thêm lượt gọi).
    # None = bộ tạo trước khi có tính năng này → coi như tắt; bộ mới được bật khi tạo
    track_characters: Optional[bool] = None
    detect_new_terms: bool = True       # sau mỗi chương: báo từ/tên riêng xuất hiện lần đầu + 2–3 phương án dịch
    auto_repair_terms: bool = True      # đọc ngữ cảnh, chỉ sửa lỗi có bằng chứng; giữ câu dùng đại từ đúng

    created_at: str = Field(default_factory=now_iso)

    @model_validator(mode='before')
    @classmethod
    def manga_defaults(cls,data):
        if isinstance(data,dict) and data.get('content_type')=='manga' and 'manga_translate_images' not in data:
            return {**data,'manga_translate_images':True}
        return data

    @field_validator('content_type',mode='before')
    @classmethod
    def legacy_content_type(cls,value):
        return 'manga' if value=='manga' else 'novel'


class GlossaryEntry(BaseModel):
    id: str = Field(default_factory=new_id)
    source: str
    target: str
    kind: TermKind = "other"
    note: str = ""
    locked: bool = False   # True = cách gọi chuẩn khi nêu tên; không ép lặp chuỗi trong từng đoạn
    variants: list[str] = Field(default_factory=list)  # cách viết sai đã được người dùng duyệt sửa


class TermCorrection(BaseModel):
    id: str = Field(default_factory=new_id)
    source: str
    target: str
    variant: str
    status: Literal['pending', 'approved', 'rejected'] = 'pending'
    examples: list[dict] = Field(default_factory=list)


class CorrectionReview(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=500)
    apply: bool = True


class Character(BaseModel):
    id: str = Field(default_factory=new_id)
    name_src: str
    name_vi: str = ""
    aliases: list[str] = Field(default_factory=list)   # biệt danh/cách gọi khác ở ngôn ngữ gốc
    gender: str = ""
    description: str = ""     # vai trò, tuổi, địa vị
    speech_style: str = ""    # giọng nói: lạnh lùng, cộc lốc, cổ trang...
    address: str = ""         # xưng hô: "tự xưng 'ta', gọi A là 'ngươi', gọi B là 'sư huynh'"
    faction: str = ""         # vùng đất / quốc gia / phe
    auto: bool = False        # do AI tự thêm khi dịch (chưa ai duyệt)
    locked: bool = False      # đã sửa tay: AI không ghi đè mô tả
    first_ch: Optional[ChapterNum] = None   # chương AI phát hiện lần đầu
    # lịch sử mô tả theo mốc chương [{ch, text}] — trình đọc chống spoiler chỉ hiện note có ch ≤ chương đang đọc
    notes: list[dict] = Field(default_factory=list)

    @field_validator('notes', mode='before')
    @classmethod
    def _clean_notes(cls, value):
        out = []
        for n in value or []:
            if not isinstance(n, dict):
                continue
            try:
                ch = float(n.get('ch'))
            except (TypeError, ValueError):
                continue
            text = str(n.get('text') or '').strip()[:2000]
            if text and ch == ch and abs(ch) != float('inf'):
                out.append({'ch': int(ch) if ch.is_integer() else ch, 'text': text})
        return out[-50:]


class Arc(BaseModel):
    """Một arc truyện: tên + khoảng chương. Nhân vật được xếp vào arc theo các chương họ có mặt."""
    id: str = Field(default_factory=new_id)
    name: str = Field(min_length=1, max_length=200)
    start: ChapterNum
    end: ChapterNum
    summary: str = Field(default="", max_length=2000)


class ArcsSave(BaseModel):
    arcs: list[Arc] = Field(default_factory=list, max_length=200)


class ArcGuessRequest(BaseModel):
    reference: str = Field(default="", max_length=200_000)   # thông tin arc lấy từ web / người dùng dán


class ArcFetchRequest(BaseModel):
    url: str = Field(min_length=4, max_length=2000)


class CharacterMerge(BaseModel):
    keep: str
    other: str

class CharacterDismiss(BaseModel):
    a: str
    b: str


class CharacterDescribe(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=50)   # rỗng = các nhân vật chính


class Paragraph(BaseModel):
    src: str
    vi: Optional[str] = None
    edited: bool = False   # True = người dùng đã sửa tay, "Dịch lại" có thể giữ nguyên
    img: Optional[str] = None   # đoạn ảnh minh họa (tên tệp trong images/): không có chữ, không bao giờ dịch
    bubble: Optional[str] = None
    page: Optional[int] = None

    @model_serializer(mode='wrap')
    def serialize(self,handler):
        data=handler(self)
        for key in ('bubble','page'):
            if data.get(key) is None:data.pop(key,None)
        return data


Lettering = Literal['normal', 'shout', 'thought', 'emphasis', 'whisper']


class Bubble(BaseModel):
    id: str = Field(default_factory=new_id,pattern=r'^[0-9a-f]{10}$')
    box: list[int] = Field(min_length=4,max_length=4)
    kind: Literal['speech','thought','narration','sign','sfx','credit'] = 'speech'
    src: str = ''
    vi: Optional[str] = None
    order: int = Field(default=0,ge=0)
    vertical: bool = False
    bg: str = Field(default='#ffffff',pattern=r'^#[0-9a-fA-F]{6}$')
    font_size: Optional[float] = Field(default=None,ge=4,le=200)
    align: Literal['center','left'] = 'center'
    edited: bool = False
    box_edited: bool = False   # người dùng tự vẽ/kéo/đổi cỡ khung hoặc chọn màu nền: căn khung tự động không đụng tới
    hidden: bool = False
    caps: bool = False
    # OCR và lựa chọn cá nhân tách riêng để có thể quay lại chế độ tự động.
    speaker: str = Field(default='',max_length=80)
    listener: str = Field(default='',max_length=80)
    roles_edited: bool = False
    lettering: Optional[Lettering] = None
    lettering_override: Optional[Lettering] = None
    spelling_error: str = ''
    # Khi `box` đã căn theo lòng bóng thoại: `text_box` là khung OCR gốc (mốc căn lại, cảnh báo lệch),
    # `shape` là đa giác hình bóng thật, tọa độ 0–1000 theo `box`; lớp phủ và dòng chữ đi theo hình này.
    text_box: Optional[list[int]] = Field(default=None,min_length=4,max_length=4)
    shape: Optional[list[list[int]]] = Field(default=None,max_length=64)

    @field_validator('shape')
    @classmethod
    def valid_shape(cls,shape):
        if shape is None:return shape
        if len(shape)<3 or any(len(p)!=2 or not all(0<=v<=1000 for v in p) for p in shape):
            raise ValueError('Hình bóng thoại không hợp lệ.')
        return shape

    @field_validator('box','text_box')
    @classmethod
    def valid_box(cls,box):
        if box is None:return box
        x,y,w,h=box
        if min(x,y)<0 or min(w,h)<=0 or x+w>1000 or y+h>1000:
            raise ValueError('Khung chữ phải nằm trong ảnh, theo thang 0–1000.')
        return box


class MangaPage(BaseModel):
    image: str = Field(pattern=r'^[0-9a-f]{20}\.(png|jpg|jpeg|webp|gif|avif|bmp)$')
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    bubbles: list[Bubble] = Field(default_factory=list,max_length=500)
    ocr_done: bool = False
    error: str = ''
    kind: Literal['story','credit'] = 'story'


class ContextReview(BaseModel):
    key: str
    verdict: Literal['ok', 'error', 'uncertain']
    reason: str = ''
    source_quote: str = ''
    translation_quote: str = ''
    review_error: bool = False


class Chapter(BaseModel):
    id: str
    number: ChapterNum
    kind: Literal['text','manga'] = 'text'
    pages: list[MangaPage] = Field(default_factory=list)
    title_src: str = ""
    title_vi: str = ""
    title_edited: bool = False
    paragraphs: list[Paragraph] = Field(default_factory=list)
    status: Literal["new", "translating", "partial", "done", "error"] = "new"
    summary: str = ""
    warnings: list[str] = Field(default_factory=list)
    context_reviews: dict[str, ContextReview] = Field(default_factory=dict)
    pending_images: dict[str, str] = Field(default_factory=dict)  # local placeholder -> original illustration URL
    error: str = ""
    updated_at: str = Field(default_factory=now_iso)
    source_url: str = ""
    source_credit: str = ""
    source_file: str = ''
    source_file_size: int = 0
    source_file_mtime: int = 0
    source_next_url: str = ""
    translation_preparation: dict = Field(default_factory=dict)
    editor_notes: dict[str,dict] = Field(default_factory=dict)
    vi_source: bool = False   # manga: ảnh đã có chữ tiếng Việt; OCR đọc chữ Việt làm bản dịch, không bao giờ dịch

    @property
    def label(self) -> str:
        return chapter_label(self.number, self.title_vi or self.title_src)

    def vi_only(self) -> bool:
        """Chương nhập sẵn bản tiếng Việt, không có bản gốc: không bao giờ gửi đi dịch."""
        if self.vi_source:
            return True
        text = [p for p in self.paragraphs if not p.img]
        return bool(text) and all(not p.src for p in text)

    def text_count(self) -> int:
        return sum(1 for p in self.paragraphs if not p.img)

    def translated_count(self) -> int:
        return sum(1 for p in self.paragraphs if p.vi and not p.img)


class ChapterMeta(BaseModel):
    id: str
    number: ChapterNum
    kind: Literal['text','manga'] = 'text'
    pages: int = 0
    label: str = ""
    title_src: str
    title_vi: str
    status: str
    total: int
    translated: int
    warnings: int
    vi_only: bool = False
    ocr_pending: int = 0   # manga: số trang chưa đọc chữ (OCR)
    updated_at: str
    revision: str = ""  # fingerprint nội dung để PWA nhận ra cả sửa đổi trong cùng một giây
    source_url: str = ''
    source_file: str = ''
    source_file_size: int = 0
    source_file_mtime: int = 0


# ---- request bodies ----

class ChapterCreate(BaseModel):
    number: Optional[ChapterNum] = None
    title: str = ""
    text: str
    split: bool = False           # tự tách nhiều chương từ một văn bản dài
    first_line_is_title: bool = False
    translated: bool = False      # True = đây là bản dịch tiếng Việt có sẵn, giữ nguyên, không dịch


class ParagraphEdit(BaseModel):
    vi: str


class ChapterPatch(BaseModel):
    title_src: Optional[str] = None
    title_vi: Optional[str] = None
    summary: Optional[str] = None
    number: Optional[ChapterNum] = None


class TranslateRequest(BaseModel):
    polish: bool = False
    propose_only: bool = False
    repair_only: bool = False
    chapter_ids: list[str] = Field(default_factory=list)  # rỗng = tất cả chương chưa dịch xong
    force: bool = False                                    # True = xóa bản dịch cũ và dịch lại
    keep_edited: bool = True                               # khi force: giữ các đoạn đã sửa tay


class WebImportRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2000)
    count: int = Field(default=10, ge=1, le=200)
    translate: bool = False
    content_selector: str = Field(default='', max_length=500)
    title_selector: str = Field(default='', max_length=500)
    next_selector: str = Field(default='', max_length=500)
    start_number: Optional[ChapterNum] = Field(default=None, ge=0, le=999999)
    continue_on_image_error: bool = False  # older clients keep strict image handling
    # auto: số chương theo tiêu đề trên trang; sequential: đánh số liên tục từ start_number
    # (truyện đánh số lại theo từng tập, tiêu đề sai/thiếu số)
    numbering: Literal["auto", "sequential"] = "auto"


class WebImportImage(BaseModel):
    url: str = Field(max_length=4000)
    mime: str = Field(max_length=100)
    data: str = Field(max_length=14 * 1024 * 1024)


class WebImportImageRequest(BaseModel):
    url: str = Field(min_length=1, max_length=4000)


class WebImportPage(BaseModel):
    url: str = Field(max_length=2000)
    title: str = Field(max_length=1000)
    html: str = Field(max_length=2 * 1024 * 1024)
    images: list[WebImportImage] = Field(default_factory=list, max_length=150)
    requested_url: str = Field(default='', max_length=2000)
    next_url: str = Field(default='', max_length=2000)
    series_url: str = Field(default='', max_length=2000)
    series_title: str = Field(default='', max_length=1000)
    image_errors: dict[str, str] = Field(default_factory=dict)
    # các tiêu đề khác của trang (thẻ title, og:title) để tìm số chương khi tiêu đề chính chỉ là tên truyện
    titles: list[str] = Field(default_factory=list, max_length=8)


class BulkText(BaseModel):
    text: str
    kind: TermKind = "other"
    locked: bool = False


class LearnRequest(BaseModel):
    """Học văn phong/thuật ngữ/xưng hô từ một bản dịch mẫu (ví dụ của nhóm dịch)."""
    vi_text: str                         # bản dịch tiếng Việt của nhóm dịch
    src_text: str = ""                   # bản gốc tương ứng (nếu dán tay)
    chapter_id: Optional[str] = None     # hoặc lấy bản gốc từ một chương đã nhập
    # hoặc lấy mẫu thẳng từ các chương đã nhập (bản Việt của nhóm dịch): app cắt mỗi chương một đoạn nhiều thoại
    vi_chapter_ids: list[str] = Field(default_factory=list, max_length=12)

# ---------------- đồ thị tri thức ----------------
GraphKind = Literal["person", "place", "org", "item", "skill", "other"]


class GraphEntity(BaseModel):
    id: str = Field(default_factory=new_id)
    name_vi: str                                            # tên Việt đúng như các chương trước đã dùng
    names_src: list[str] = Field(default_factory=list)      # tên ở ngôn ngữ gốc (khi biết)
    aliases_vi: list[str] = Field(default_factory=list)     # biệt danh, chức danh, cách gọi khác
    kind: GraphKind = "person"
    description: str = ""
    first_ch: Optional[ChapterNum] = None
    last_ch: Optional[ChapterNum] = None
    mentions: int = 0
    locked: bool = False      # người dùng đã sửa tay → lần quét sau không ghi đè tên/mô tả


class GraphRelation(BaseModel):
    id: str = Field(default_factory=new_id)
    a: str                    # id thực thể
    b: str
    kind: str = ""            # bạn đồng hành, thầy – trò...
    a_self: str = ""          # A tự xưng khi nói với B
    a_calls_b: str = ""       # A gọi B
    b_self: str = ""
    b_calls_a: str = ""
    note: str = ""
    since_ch: Optional[ChapterNum] = None   # quan hệ/xưng hô hiện tại có từ chương này
    last_ch: Optional[ChapterNum] = None
    locked: bool = False


class StoryGraph(BaseModel):
    entities: list[GraphEntity] = Field(default_factory=list)
    relations: list[GraphRelation] = Field(default_factory=list)
    style: str = ""                   # hồ sơ văn phong rút từ các chương đã dịch
    style_locked: bool = False
    built_through: list[str] = Field(default_factory=list)   # id các chương đã quét
    updated_at: str = ""


class GraphBuildRequest(BaseModel):
    chapter_ids: Optional[list[str]] = None   # None = mọi chương đã dịch xong
    rebuild: bool = False                     # True = xóa đồ thị cũ (trừ mục đã sửa tay) rồi dựng lại


# ---------------- từ mới xuất hiện lần đầu ----------------
class NewTerm(BaseModel):
    """Tên riêng / danh xưng / chiêu thức / địa danh... lần đầu xuất hiện trong truyện, chờ người dùng chốt cách dịch."""
    id: str = Field(default_factory=new_id)
    source: str                                         # đúng như trong bản gốc
    used: str = ""                                      # cách mô hình đã dịch trong chương
    kind: TermKind = "other"
    suggestions: list[str] = Field(default_factory=list)  # 2–3 phương án khác
    note: str = ""
    first_ch: Optional[ChapterNum] = None
    chapters: list[str] = Field(default_factory=list)   # id các chương có từ này (để sửa đồng loạt khi chốt)
    status: Literal["pending", "accepted", "dismissed"] = "pending"
    created_at: str = Field(default_factory=now_iso)


class ReplaceRequest(BaseModel):
    """Tìm & thay thế trong bản dịch của cả bộ (sửa lỗi dịch sai lặp lại nhiều chỗ)."""
    find: str
    replace: str = ""
    match_case: bool = True     # phân biệt hoa / thường
    whole_word: bool = True     # chỉ khớp nguyên từ ("Hộ Vệ" không khớp trong "Hộ Vệnh")
    apply: bool = False         # False = chỉ xem trước


class NewTermAccept(BaseModel):
    target: str                 # cách dịch người dùng chốt
    apply: bool = True          # thay bản đã dùng bằng bản chốt trong các chương đã dịch


# ---------------- tiến độ đọc (đồng bộ giữa các thiết bị) ----------------
class Bookmark(BaseModel):
    cid: str
    para: int = 0


class LibraryState(BaseModel):
    collections: list[str] = Field(default_factory=list,max_length=24)

    @model_serializer(mode='wrap')
    def serialize(self,handler):
        data=handler(self)
        if not self.collections:data.pop('collections',None)
        return data

    @field_validator('collections')
    @classmethod
    def validate_collections(cls,value):
        clean={}
        for tag in value:
            name=' '.join(tag.split())
            if not 1<=len(name)<=48 or ',' in name:
                raise ValueError('Tên bộ sưu tập không hợp lệ')
            clean.setdefault(name.casefold(),name)
        return list(clean.values())

    favorite: bool = False
    status: Literal['none','reading','want','done'] = 'none'


class ReaderAnchor(BaseModel):
    para: int = Field(ge=1,le=1000000)
    start: int = Field(ge=0,le=1000000)
    end: int = Field(ge=1,le=1000000)
    quote: str = Field(min_length=1,max_length=4000)

    @model_validator(mode='after')
    def valid_range(self):
        if self.end<=self.start:raise ValueError('Khoảng ghi chú không hợp lệ')
        return self


class ReaderAnnotation(BaseModel):
    cid: str = Field(default='',max_length=64)
    para: int = Field(default=1,ge=1,le=1000000)
    start: int = Field(default=0,ge=0,le=1000000)
    end: int = Field(default=1,ge=1,le=1000000)
    quote: str = Field(default='',max_length=4000)
    note: str = Field(default='',max_length=10000)
    updated_at: float = 0
    deleted: bool = False
    segments: list[ReaderAnchor] = Field(default_factory=list,max_length=30)

    @model_validator(mode='after')
    def valid_anchor(self):
        if not self.deleted and (not self.cid or not self.quote or self.end<=self.start):raise ValueError('Vị trí ghi chú không hợp lệ')
        return self


class ReadingState(BaseModel):
    """Mỗi bộ truyện một bản, lưu trên server để điện thoại và máy tính dùng chung."""
    bookmark: Optional[Bookmark] = None          # mỗi bộ chỉ một chỗ đánh dấu
    last: Optional[dict] = None                  # "lần trước dừng ở đâu" (chương, đoạn, thời điểm…)
    pos: dict[str, int] = Field(default_factory=dict)   # chỗ đọc dở của từng chương
    updated_at: str = ""
    bookmark_at: float = 0
    offsets: dict[str, int] = Field(default_factory=dict)  # UTF-16 offset within the stored paragraph
    pos_at: dict[str, float] = Field(default_factory=dict)
    library: LibraryState = Field(default_factory=LibraryState)
    library_at: float = 0
    annotations: dict[str,ReaderAnnotation] = Field(default_factory=dict)
