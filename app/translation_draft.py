"""An in-memory chapter for retranslation, and five recent on-disk revisions."""
import hashlib
import json

from .models import Chapter
from .storage import Conflict, _atomic_write, _dump, _read_json


def revision(ch):
    payload = ch.model_dump(exclude={'updated_at'})
    # Keep hashes from older installations valid until an editorial note is present.
    if not payload.get('editor_notes'):payload.pop('editor_notes',None)
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _path(store, sid, cid):
    name = store._chapter_path(sid, cid).name
    return store.series_dir(sid) / 'translation-backups' / name


def has_backup(store, sid, cid):
    return _path(store, sid, cid).is_file()


def _versions(raw):
    return [Chapter(**row) for row in [raw['chapter'],*raw.get('older',[])][:5]]


def versions(store,sid,cid):
    path=_path(store,sid,cid)
    if not path.is_file():return []
    return [dict(revision=revision(ch),updated=ch.updated_at,count=ch.translated_count(),
                 preview=next((p.vi[:90] for p in ch.paragraphs if p.vi),''))
            for ch in _versions(_read_json(path))]


def compare_history(store,sid,cid,version):
    """Allow a manual merge even if a newer edit prevents wholesale restore."""
    with store.chapter_lock:
        current=store.get_chapter(sid,cid)
        path=_path(store,sid,cid)
        if not path.is_file():raise Conflict('Chưa có bản dự phòng.')
        saved=_read_json(path)
        prior=next((c for c in _versions(saved) if revision(c)==version),None)
        if not prior or not _same_sources(current,prior):
            raise Conflict('Nguyên tác hoặc các khung đã thay đổi. Không thể ghép bản cũ.')
        rows={}
        for i,(p,q) in enumerate(zip(current.paragraphs,prior.paragraphs),1):
            if p.src and not p.img and p.src==q.src and p.bubble==q.bubble and q.vi and q.vi!=p.vi:
                rows[i]=q.vi
        return dict(revision=revision(current),changes=rows,can_restore=revision(current)==saved['expected'])


def _same_sources(a,b):
    return (a.id==b.id and a.kind==b.kind and a.vi_source==b.vi_source and a.title_src==b.title_src
            and [p.image for p in a.pages]==[p.image for p in b.pages]
            and [(p.src,p.img,p.bubble) for p in a.paragraphs if p.src or p.img]==
                [(p.src,p.img,p.bubble) for p in b.paragraphs if p.src or p.img])


def replace(store, sid, before, after):
    """Check again inside the same lock as paragraph edits. Back up before publishing."""
    with store.chapter_lock:
        current = store.get_chapter(sid, before.id)
        if current != before or current.id != after.id:
            raise Conflict('Chương đã thay đổi trong lúc dịch. Giữ nguyên bản mới nhất trên máy.')
        if after.kind == 'manga':
            from .manga import sync_bubbles
            sync_bubbles(after)
        if revision(before) == revision(after):
            return current
        path=_path(store,sid,current.id)
        old=_read_json(path) if path.is_file() else None
        seen={revision(after),revision(before)}
        earlier=[]
        if old:
            for item in _versions(old):
                digest=revision(item)
                if digest not in seen and _same_sources(before,item):
                    earlier.append(item.model_dump())
                    seen.add(digest)
        backup={'expected':revision(after),'chapter':before.model_dump(),'older':earlier[:4]}
        _atomic_write(path,_dump(backup))
        try:
            store.save_chapter(sid, after)
        except Exception:
            if old:_atomic_write(path,_dump(old))
            else:path.unlink(missing_ok=True)
            raise
        return after


def restore(store, sid, cid, expected=None, version=None):
    with store.chapter_lock:
        current = store.get_chapter(sid, cid)
        if expected is not None and expected != revision(current):
            raise Conflict('Chương đã thay đổi. Mở lại bảng đối chiếu trước khi khôi phục.')
        path = _path(store, sid, cid)
        if not path.is_file():
            raise Conflict('Chương này chưa có bản dịch dự phòng.')
        saved = _read_json(path)
        if revision(current) != saved['expected']:
            raise Conflict('Chương đã sửa sau lần lưu. Không ghi đè các thay đổi mới.')
        options=_versions(saved)
        before=options[0] if version is None else next((ch for ch in options if revision(ch)==version),None)
        if before is None:raise Conflict('Phiên bản đã thay đổi. Mở lại bảng đối chiếu.')
        if before.id != current.id or before.kind != current.kind:
            raise Conflict('Bản dự phòng không khớp chương này.')
        # Swap rather than discard the current version.
        return replace(store, sid, current, before)


class ChapterDraft:
    """Only the target chapter is staged. Lookup tables stay shared with the series."""
    def __init__(self, store, sid, chapter):
        self.store = store
        self.sid = sid
        self.original = chapter
        self.current = chapter.model_copy(deep=True)

    def __getattr__(self, name):
        return getattr(self.store, name)

    def _target(self, sid, cid):
        return self.sid == sid and self.store.chapter_id(float(cid)) == self.current.id

    def get_chapter(self, sid, cid):
        if self._target(sid, cid):
            return self.current.model_copy(deep=True)
        return self.store.get_chapter(sid, cid)

    def save_chapter(self, sid, chapter):
        if not self._target(sid, chapter.id):
            return self.store.save_chapter(sid, chapter)
        if chapter.kind == 'manga':
            from .manga import sync_bubbles
            sync_bubbles(chapter)
        self.current = chapter.model_copy(deep=True)

    def update_chapter(self, sid, cid, fn):
        if not self._target(sid, cid):
            return self.store.update_chapter(sid, cid, fn)
        ch = self.get_chapter(sid, cid)
        fn(ch)
        self.save_chapter(sid, ch)
        return ch

    def publish(self):
        replace(self.store, self.sid, self.original, self.current)
