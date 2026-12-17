"""Lưu trữ trên đĩa. Mỗi bộ truyện một thư mục riêng:

data/series/<id>/
    series.json       hồ sơ + prompt của bộ
    glossary.json     thuật ngữ
    characters.json   nhân vật
    chapters/0001.json
"""
from __future__ import annotations

import json
import hashlib
import os
import re
import shutil
import time
import unicodedata
import uuid
import threading
from pathlib import Path
from typing import Callable, TypeVar

from pydantic import BaseModel

from .models import (
    Chapter,
    Arc,
    ChapterMeta,
    Character,
    GlossaryEntry,
    NewTerm,
    ReadingState,
    ReaderVolume,
    SeriesConfig,
    StoryGraph,
    TermCorrection,
    fmt_num,
    norm_num,
    now_iso,
)

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
CHAPTER_ID_RE = re.compile(r"^\d{1,6}(\.\d{1,2})?$")

T = TypeVar("T", bound=BaseModel)


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


class BadRequest(Exception):
    pass


def slugify(text: str) -> str:
    """Tên bộ truyện → slug an toàn cho tên thư mục (bỏ dấu tiếng Việt)."""
    text = text.replace("đ", "d").replace("Đ", "D")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return text[:48].strip("-")


def _atomic_write(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(data, encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2)


class Store:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.reading_lock = threading.RLock()
        self.chapter_lock = threading.RLock()
        self._meta_cache: dict[str, tuple] = {}   # đường dẫn file chương → ((mtime_ns, size), ChapterMeta)
        (self.root / "series").mkdir(parents=True, exist_ok=True)

    # ---------- series ----------
    def series_dir(self, sid: str) -> Path:
        if not SLUG_RE.match(sid):
            raise BadRequest(f"ID bộ truyện không hợp lệ: {sid!r}")
        return self.root / "series" / sid

    def _require_series(self, sid: str) -> Path:
        d = self.series_dir(sid)
        if not (d / "series.json").is_file():
            raise NotFound(f"Không có bộ truyện '{sid}'")
        return d

    def list_series(self) -> list[SeriesConfig]:
        out = []
        base = self.root / "series"
        for d in sorted(base.iterdir()) if base.exists() else []:
            f = d / "series.json"
            if f.is_file():
                out.append(self.get_series(d.name))
        out.sort(key=lambda s: s.created_at, reverse=True)
        return out

    def create_series(self, cfg: SeriesConfig) -> SeriesConfig:
        sid = cfg.id or slugify(cfg.title) or f"series-{uuid.uuid4().hex[:6]}"
        base_sid, n = sid, 2
        while (self.series_dir(sid) / "series.json").exists():
            sid = f"{base_sid}-{n}"[:64]
            n += 1
        cfg.id = sid
        cfg.created_at = now_iso()
        self.save_series(cfg)
        return self.get_series(sid)

    def save_series(self, cfg: SeriesConfig) -> None:
        d = self.series_dir(cfg.id)
        _atomic_write(d / "series.json", _dump(cfg.model_dump(exclude={'volumes','volumes_revision'})))

    def get_series(self, sid: str) -> SeriesConfig:
        d = self._require_series(sid)
        data=_read_json(d / 'series.json')
        path=d/'volumes.json'
        if path.exists():data['volumes']=_read_json(path)
        cfg=SeriesConfig(**data)
        cfg.volumes_revision=hashlib.sha256(_dump([v.model_dump() for v in cfg.volumes]).encode('utf8')).hexdigest()[:16]
        return cfg

    def save_volumes(self,sid: str,items: list[ReaderVolume]) -> None:
        self._require_series(sid)
        self._save_list(sid,'volumes.json',items)

    # ---------- thùng rác: xóa bộ truyện = chuyển nguyên thư mục vào data/trash/, khôi phục được ----------
    TRASH_DAYS = 30
    TRASH_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}__\d{8}T\d{6}(-\d{1,3})?$")

    def trash_dir(self, tid: str | None = None) -> Path:
        base = self.root / "trash"
        if tid is None:
            return base
        if not self.TRASH_ID_RE.match(tid):
            raise BadRequest(f"Mục thùng rác không hợp lệ: {tid!r}")
        return base / tid

    def delete_series(self, sid: str) -> str:
        """Chuyển bộ truyện vào thùng rác (không xóa hẳn). Trả về id mục thùng rác."""
        d = self._require_series(sid)
        cfg = _read_json(d / "series.json")
        stamp = time.strftime("%Y%m%dT%H%M%S")
        tid, n = f"{sid}__{stamp}", 2
        while self.trash_dir().joinpath(tid).exists():
            tid, n = f"{sid}__{stamp}-{n}", n + 1
        target = self.trash_dir(tid)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(d, target)
        except OSError as e:
            raise Conflict(f"Không chuyển được bộ truyện vào thùng rác (tệp đang được mở?): {e}") from e
        chapters = len(list((target / "chapters").glob("*.json"))) if (target / "chapters").is_dir() else 0
        _atomic_write(target / "deleted.json", _dump({"sid": sid, "title": cfg.get("title", sid),
                                                       "deleted_at": now_iso(), "deleted_ts": time.time(),
                                                       "chapters": chapters}))
        return tid

    def list_trash(self) -> list[dict]:
        """Các bộ đã xóa, mới nhất trước. Mục quá TRASH_DAYS ngày bị xóa hẳn."""
        base, out = self.trash_dir(), []
        if not base.is_dir():
            return out
        limit = time.time() - self.TRASH_DAYS * 86400
        for d in base.iterdir():
            meta_f = d / "deleted.json"
            if not (d.is_dir() and self.TRASH_ID_RE.match(d.name) and meta_f.is_file()):
                continue
            meta = _read_json(meta_f)
            if meta.get("deleted_ts", time.time()) < limit:
                shutil.rmtree(d, ignore_errors=True)
                continue
            left = max(0, int((meta.get("deleted_ts", time.time()) - limit) // 86400))
            out.append({"id": d.name, "sid": meta.get("sid"), "title": meta.get("title"), "chapters": meta.get("chapters", 0),
                        "deleted_at": meta.get("deleted_at"), "days_left": left})
        out.sort(key=lambda x: x["deleted_at"] or "", reverse=True)
        return out

    def restore_series(self, tid: str) -> SeriesConfig:
        """Đưa bộ truyện về chỗ cũ; trùng ID với bộ đang có thì đổi sang ID mới."""
        src = self.trash_dir(tid)
        if not (src / "series.json").is_file():
            raise NotFound("Không còn mục này trong thùng rác")
        cfg = SeriesConfig(**_read_json(src / "series.json"))
        sid, n = cfg.id, 2
        while (self.series_dir(sid) / "series.json").exists() or self.series_dir(sid).exists():
            sid = f"{cfg.id}-{n}"[:64]
            n += 1
        try:
            os.replace(src, self.series_dir(sid))
        except OSError as e:
            raise Conflict(f"Không khôi phục được (tệp đang được mở?): {e}") from e
        (self.series_dir(sid) / "deleted.json").unlink(missing_ok=True)
        if sid != cfg.id:
            cfg.id = sid
            self.save_series(cfg)
        return cfg

    def purge_trash(self, tid: str) -> None:
        d = self.trash_dir(tid)
        if not d.is_dir():
            raise NotFound("Không còn mục này trong thùng rác")
        shutil.rmtree(d)

    # ---------- generic list files (glossary, characters) ----------
    def _load_list(self, sid: str, name: str, model: type[T]) -> list[T]:
        d = self._require_series(sid)
        f = d / name
        if not f.is_file():
            return []
        return [model(**x) for x in _read_json(f)]

    def _save_list(self, sid: str, name: str, items: list[T]) -> None:
        d = self._require_series(sid)
        _atomic_write(d / name, _dump([i.model_dump() for i in items]))

    def _update_item(self, sid, name, model, item_id: str, patch: dict) -> T:
        items = self._load_list(sid, name, model)
        for i, it in enumerate(items):
            if it.id == item_id:
                data = it.model_dump()
                data.update({k: v for k, v in patch.items() if k != "id"})
                items[i] = model(**data)
                self._save_list(sid, name, items)
                return items[i]
        raise NotFound(f"Không tìm thấy mục {item_id}")

    def _delete_item(self, sid, name, model, item_id: str) -> None:
        items = self._load_list(sid, name, model)
        new = [it for it in items if it.id != item_id]
        if len(new) == len(items):
            raise NotFound(f"Không tìm thấy mục {item_id}")
        self._save_list(sid, name, new)

    # glossary
    def get_glossary(self, sid: str) -> list[GlossaryEntry]:
        return self._load_list(sid, "glossary.json", GlossaryEntry)

    def get_corrections(self, sid: str) -> list[TermCorrection]:
        return self._load_list(sid, "term-corrections.json", TermCorrection)

    def save_corrections(self, sid: str, items: list[TermCorrection]) -> None:
        self._save_list(sid, "term-corrections.json", items)

    def add_glossary(self, sid: str, entries: list[GlossaryEntry]) -> list[GlossaryEntry]:
        """Thêm mục mới; nếu `source` đã tồn tại thì cập nhật mục cũ thay vì tạo trùng."""
        items = self.get_glossary(sid)
        by_src = {e.source: i for i, e in enumerate(items)}
        for e in entries:
            if e.source in by_src:
                previous = items[by_src[e.source]]
                e.id = previous.id
                if e.target == previous.target:
                    e.variants = list(dict.fromkeys(previous.variants + e.variants))
                items[by_src[e.source]] = e
            else:
                by_src[e.source] = len(items)
                items.append(e)
        self._save_list(sid, "glossary.json", items)
        return items

    def update_glossary(self, sid, eid, patch):
        return self._update_item(sid, "glossary.json", GlossaryEntry, eid, patch)

    def delete_glossary(self, sid, eid):
        self._delete_item(sid, "glossary.json", GlossaryEntry, eid)

    # ảnh minh họa (images/<sha1>.<đuôi>): đặt tên theo nội dung nên nhập lại cùng một sách không nhân đôi ảnh
    IMAGE_NAME_RE = re.compile(r"^[0-9a-f]{20}\.(jpg|jpeg|png|gif|webp|avif|bmp)$")

    def save_image(self, sid: str, data: bytes, ext: str) -> str:
        import hashlib

        ext = ext.lower().lstrip(".")
        name = f"{hashlib.sha1(data).hexdigest()[:20]}.{ext}"
        if not self.IMAGE_NAME_RE.match(name):
            raise BadRequest("Định dạng ảnh không hỗ trợ")
        d = self._require_series(sid) / "images"
        d.mkdir(exist_ok=True)
        f = d / name
        if not f.exists():
            f.write_bytes(data)
        return name

    def image_path(self, sid: str, name: str) -> Path:
        if not self.IMAGE_NAME_RE.match(name):
            raise NotFound("Không có ảnh này")
        f = self._require_series(sid) / "images" / name
        if not f.is_file():
            raise NotFound("Không có ảnh này")
        return f

    # tiến độ đọc (reading.json): đánh dấu, lần đọc gần nhất, chỗ đọc dở từng chương
    def get_reading(self, sid: str) -> ReadingState:
        f = self._require_series(sid) / "reading.json"
        return ReadingState(**_read_json(f)) if f.is_file() else ReadingState()

    def save_reading(self, sid: str, r: ReadingState) -> None:
        r.updated_at = now_iso()
        _atomic_write(self._require_series(sid) / "reading.json", _dump(r.model_dump()))

    # từ mới chờ duyệt (new_terms.json)
    def get_new_terms(self, sid: str) -> list[NewTerm]:
        return self._load_list(sid, "new_terms.json", NewTerm)

    def save_new_terms(self, sid: str, items: list[NewTerm]) -> None:
        self._save_list(sid, "new_terms.json", items)

    # đồ thị tri thức (graph.json)
    def get_graph(self, sid: str) -> StoryGraph:
        f = self._require_series(sid) / "graph.json"
        return StoryGraph(**_read_json(f)) if f.is_file() else StoryGraph()

    def save_graph(self, sid: str, g: StoryGraph) -> None:
        g.updated_at = now_iso()
        _atomic_write(self._require_series(sid) / "graph.json", _dump(g.model_dump()))

    # characters
    def get_characters(self, sid: str) -> list[Character]:
        return self._load_list(sid, "characters.json", Character)

    def save_characters(self, sid: str, items: list[Character]) -> None:
        self._save_list(sid, "characters.json", items)

    def get_character_dismissed(self, sid: str) -> list[list[str]]:
        path=self._require_series(sid)/"character_dismissed.json"
        return _read_json(path) if path.is_file() else []

    def dismiss_character_pair(self, sid: str, a: str, b: str) -> None:
        pairs={tuple(sorted(pair)) for pair in self.get_character_dismissed(sid)}
        pairs.add(tuple(sorted((a,b))))
        _atomic_write(self._require_series(sid)/"character_dismissed.json",_dump([list(x) for x in sorted(pairs)]))

    # arc truyện (arcs.json)
    def get_arcs(self, sid: str) -> list[Arc]:
        return sorted(self._load_list(sid, "arcs.json", Arc), key=lambda a: a.start)

    def save_arcs(self, sid: str, items: list[Arc]) -> None:
        self._save_list(sid, "arcs.json", sorted(items, key=lambda a: a.start))

    def add_character(self, sid: str, c: Character) -> Character:
        items = self.get_characters(sid)
        items.append(c)
        self._save_list(sid, "characters.json", items)
        return c

    def update_character(self, sid, cid, patch):
        return self._update_item(sid, "characters.json", Character, cid, patch)

    def delete_character(self, sid, cid):
        self._delete_item(sid, "characters.json", Character, cid)

    # ---------- chapters ----------
    def _chapters_dir(self, sid: str) -> Path:
        return self._require_series(sid) / "chapters"

    def _chapter_path(self, sid: str, cid: str) -> Path:
        if not CHAPTER_ID_RE.match(cid):
            raise BadRequest(f"ID chương không hợp lệ: {cid!r}")
        return self._chapters_dir(sid) / f"{self.chapter_id(float(cid))}.json"

    @staticmethod
    def chapter_id(number) -> str:
        """12 → "0012"; 25.1 → "0025.1" (sắp xếp theo `number`, không theo tên tệp)."""
        n = norm_num(number)
        if isinstance(n, int):
            return f"{n:04d}"
        whole, frac = fmt_num(n).split(".")
        return f"{int(whole):04d}.{frac}"

    def list_chapters(self, sid: str) -> list[ChapterMeta]:
        # Cache theo (mtime_ns, size) của từng file: bộ vài trăm chương không phải đọc + phân tích lại
        # toàn bộ JSON mỗi lần mở bộ truyện; file nào vừa ghi (mtime / size đổi) thì đọc lại file đó.
        d = self._chapters_dir(sid)
        out: list[ChapterMeta] = []
        if d.exists():
            for f in d.glob("*.json"):
                try:
                    st = f.stat()
                except FileNotFoundError:
                    continue
                sig, key = (st.st_mtime_ns, st.st_size), str(f)
                hit = self._meta_cache.get(key)
                if hit and hit[0] == sig:
                    out.append(hit[1].model_copy())
                    continue
                raw = f.read_bytes()
                ch = Chapter(**json.loads(raw))
                meta = ChapterMeta(
                        id=ch.id,
                        number=ch.number,
                        kind=ch.kind,
                        pages=len(ch.pages),
                        label=ch.label,
                        title_src=ch.title_src,
                        title_vi=ch.title_vi,
                        status=ch.status,
                        total=ch.text_count(),
                        translated=ch.translated_count(),
                        warnings=len(ch.warnings),
                        vi_only=ch.vi_only(),
                        ocr_pending=sum(1 for p in ch.pages if not p.ocr_done),
                        updated_at=ch.updated_at,
                        revision=hashlib.sha256(raw).hexdigest(),
                        source_url=ch.source_url,
                        source_file=ch.source_file,
                        source_file_size=ch.source_file_size,
                        source_file_mtime=ch.source_file_mtime,
                    )
                self._meta_cache[key] = (sig, meta)
                out.append(meta.model_copy())
        out.sort(key=lambda m: m.number)
        return out

    def get_chapter(self, sid: str, cid: str) -> Chapter:
        f = self._chapter_path(sid, cid)
        if not f.is_file():
            raise NotFound(f"Không có chương {cid}")
        return Chapter(**_read_json(f))

    def save_chapter(self, sid: str, ch: Chapter) -> None:
        with self.chapter_lock:
            if ch.kind=='manga':
                from .manga import sync_bubbles
                sync_bubbles(ch)
            ch.updated_at = now_iso()
            _atomic_write(self._chapter_path(sid, ch.id), _dump(ch.model_dump()))

    def next_chapter_number(self, sid: str) -> int:
        metas = self.list_chapters(sid)
        return (int(metas[-1].number) + 1) if metas else 1

    def create_chapter(
        self, sid: str, number: int | None, title: str, paragraphs: list, translated: bool = False
    ) -> Chapter:
        """`paragraphs`: chuỗi = đoạn chữ; {"img": tên tệp} = ảnh minh họa giữ nguyên vị trí."""
        number = norm_num(number) if number is not None else self.next_chapter_number(sid)
        if number < 0 or number > 999999:
            raise BadRequest("Số chương không hợp lệ")
        cid = self.chapter_id(number)
        if self._chapter_path(sid, cid).exists():
            raise Conflict(f"Chương {number} đã tồn tại")
        from .models import Paragraph

        if translated:
            # bản Việt có sẵn: giữ nguyên từng đoạn, đánh dấu sửa tay để không lệnh dịch lại nào đụng tới
            ch = Chapter(
                id=cid,
                number=number,
                title_vi=title.strip(),
                title_edited=bool(title.strip()),
                paragraphs=[Paragraph(src="", img=p["img"]) if isinstance(p, dict) else Paragraph(src="", vi=p, edited=True)
                            for p in paragraphs],
                status="done",
            )
        else:
            ch = Chapter(
                id=cid,
                number=number,
                title_src=title.strip(),
                paragraphs=[Paragraph(src="", img=p["img"]) if isinstance(p, dict) else Paragraph(src=p) for p in paragraphs],
            )
        self.save_chapter(sid, ch)
        return ch

    def delete_chapter(self, sid: str, cid: str) -> None:
        with self.chapter_lock:
            f = self._chapter_path(sid, cid)
            if not f.is_file():
                raise NotFound(f"Không có chương {cid}")
            f.unlink()
            (self.series_dir(sid) / 'translation-backups' / f.name).unlink(missing_ok=True)

    def update_chapter(self, sid: str, cid: str, fn: Callable[[Chapter], None]) -> Chapter:
        """Đọc → sửa → ghi trong một bước đồng bộ (tránh ghi đè chỉnh sửa tay)."""
        with self.chapter_lock:
            ch = self.get_chapter(sid, cid)
            fn(ch)
            self.save_chapter(sid, ch)
            return ch
