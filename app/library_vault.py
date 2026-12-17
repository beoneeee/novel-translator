"""Immutable local library snapshots. Blobs are shared, originals are never linked or overwritten."""
from pathlib import Path, PurePosixPath
from datetime import date, datetime, timezone
from tempfile import TemporaryDirectory
import json
import re
import hashlib
import threading
import uuid

from .models import Chapter,SeriesConfig,ReadingState
from .storage import Store, BadRequest, Conflict, _read_json, _atomic_write, _dump, SLUG_RE

LOCK=threading.Lock()
ID=re.compile('[0-9a-f]{16}')
DIGEST=re.compile('[0-9a-f]{64}')


def base(store):
    return store.root/'library-vault'


def automatic(store):
    file=base(store)/'preferences.json'
    return file.is_file() and _read_json(file).get('daily') is True


def index(store):
    result=[]
    for f in (base(store)/'snapshots').glob('*.json'):
        if ID.fullmatch(f.stem):
            raw=_read_json(f)
            result.append({k:raw[k] for k in ('id','at','auto','books','size','count')})
    return sorted(result,key=lambda r:r['at'],reverse=True)


def _safe(name):
    parts=PurePosixPath(name).parts
    if not parts or '..' in parts or '\\' in name or ':' in name or name.startswith('/') or any(
            p.endswith((' ','.')) or p.startswith('.') for p in parts):
        raise BadRequest('Đường dẫn trong bản sao không hợp lệ.')
    return parts


def _files(folder):
    for p in sorted(folder.rglob('*')):
        if not p.is_file() or p.suffix.lower() in ('.tmp','.part','.log','.env'):continue
        if any(i.startswith('.') for i in p.relative_to(folder).parts):continue
        if p.is_symlink() or not p.resolve().is_relative_to(folder.resolve()):
            raise BadRequest('Có tệp nằm ngoài thư mục bộ truyện.')
        yield p


def _fingerprint(folder):
    return {f.relative_to(folder).as_posix():(s.st_size,s.st_mtime_ns)
            for f in _files(folder) for s in (f.stat(),)}


def _read_blob(root,digest):
    if not DIGEST.fullmatch(digest):raise BadRequest('Mã kiểm tra không hợp lệ.')
    p=root/'objects'/digest[:2]/digest
    if not p.is_file() or not p.resolve().is_relative_to(root.resolve()):
        raise BadRequest('Bản sao bị thiếu dữ liệu.')
    data=p.read_bytes()
    if hashlib.sha256(data).hexdigest()!=digest:
        raise BadRequest('Dữ liệu lưu trữ không khớp mã kiểm tra. Không khôi phục.')
    return data


def snapshot(store,auto=False):
    if not LOCK.acquire(False):raise Conflict('Đang xử lý bản sao khác.')
    try:
        if auto and (not automatic(store) or any(r['at'][:10]==date.today().isoformat() for r in index(store))):
            return None
        folder=store.root/'series'
        vault=base(store)
        vault.mkdir(parents=True,exist_ok=True)
        books=[]
        manifest={}
        before=_fingerprint(folder)
        size=0
        # Snapshot only actual story directories, never credentials or other folders.
        for name,(length,modified) in before.items():
            parts=_safe(name)
            if len(parts)<2 or not SLUG_RE.fullmatch(parts[0]) or parts[0]+'/series.json' not in before:continue
            data=(folder/name).read_bytes()
            if parts[1:]==('series.json',):
                cfg=SeriesConfig.model_validate_json(data)
                if cfg.id!=parts[0]:raise BadRequest('Mã bộ truyện không khớp thư mục.')
                books.append({'id':cfg.id,'title':cfg.title})
            digest=hashlib.sha256(data).hexdigest()
            path=vault/'objects'/digest[:2]/digest
            if not path.is_file() or path.stat().st_size!=length or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
                path.parent.mkdir(parents=True,exist_ok=True)
                temp=path.with_suffix('.part')
                temp.write_bytes(data)
                temp.replace(path)
            manifest[name]=digest
            size+=length
        if not books:raise BadRequest('Thư viện chưa có truyện để sao lưu.')
        if before!=_fingerprint(folder):
            raise Conflict('Thư viện đang thay đổi. Thử lại khi đã lưu xong.')
        sid=uuid.uuid4().hex[:16]
        data=dict(id=sid,at=datetime.now().astimezone().isoformat(timespec='seconds'),auto=auto,
                  books=books,size=size,count=len(manifest))
        _atomic_write(vault/'snapshots'/(sid+'.json'),_dump({**data,'files':manifest}))
        return data
    finally:LOCK.release()


def restore_copy(store,snapshot_id,series_id):
    """Verify all files before publishing a separate, import-disabled copy."""
    if not ID.fullmatch(snapshot_id) or not SLUG_RE.fullmatch(series_id):
        raise BadRequest('Mã bản sao hoặc mã truyện không hợp lệ.')
    root=base(store)
    file=root/'snapshots'/(snapshot_id+'.json')
    if not file.is_file():raise BadRequest('Không tìm thấy bản sao.')
    if not LOCK.acquire(False):raise Conflict('Đang xử lý bản sao khác.')
    try:
        info=_read_json(file)
        if info.get('id')!=snapshot_id or not any(s['id']==series_id for s in info['books']):
            raise BadRequest('Bộ truyện không nằm trong bản sao này.')
        if info['count']!=len(info['files']):raise BadRequest('Danh sách tệp không đầy đủ.')
        new_id=series_id[:46].rstrip('-')+'-copy-'+uuid.uuid4().hex[:9]
        with TemporaryDirectory(dir=root) as work:
            folder=Path(work)/'book'
            for name,digest in info['files'].items():
                parts=_safe(name)
                if parts[0]!=series_id:continue
                if len(parts)<2:raise BadRequest('Tên tệp không hợp lệ.')
                target=folder.joinpath(*parts[1:])
                if not target.resolve().is_relative_to(folder.resolve()):raise BadRequest('Sai thư mục.')
                data=_read_blob(root,digest)
                if parts[1:]==('series.json',):
                    cfg=SeriesConfig.model_validate_json(data)
                    if cfg.id!=series_id:raise BadRequest('Mã truyện không khớp.')
                    cfg.id=new_id
                    cfg.title=(cfg.title[:135]+' (khôi phục)')
                    cfg.manga_folder=''
                    cfg.manga_auto_scan=False
                    data=_dump(cfg.model_dump()).encode()
                if parts[1:]==('reading.json',):
                    state=ReadingState.model_validate_json(data)
                    if state.last:state.last.update(sid=new_id)
                    data=_dump(state.model_dump()).encode()
                if parts[1]=='chapters' and target.suffix=='.json':
                    c=Chapter.model_validate_json(data)
                    if c.id!=target.stem:raise BadRequest('Mã chương không khớp.')
                target.parent.mkdir(exist_ok=True,parents=True)
                with target.open('xb') as output:output.write(data)
            if not (folder/'series.json').is_file():raise BadRequest('Thiếu thông tin truyện.')
            with store.chapter_lock:
                dest=store.series_dir(new_id)
                if dest.exists():raise Conflict('Tên bản khôi phục đã tồn tại.')
                folder.rename(dest)
        return {'id':new_id,'title':cfg.title}
    finally:LOCK.release()
