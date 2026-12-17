"""Nhập chương tải sẵn: bản xem trước có thời hạn, file tạm chỉ do app sở hữu."""
from contextlib import ExitStack
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
import asyncio
import secrets
import time
import zipfile

from pydantic import BaseModel, Field, field_validator
from .manga import read_entries, import_pages, MAX_TOTAL, IMAGE_EXT, natural
from .manga_names import parse_chapter_name, comic_info, chapter_number
from .models import fmt_num
from .storage import BadRequest, Conflict
from .vision import storage_image,MAX_IMAGE_BYTES
from .translator import Cancelled


class FileItem(BaseModel):
    name:str=Field(max_length=1000)
    number:float|int|None=None
    title:str=Field(default='',max_length=1000)
    skip:bool=False

    @field_validator('number')
    @classmethod
    def valid_number(cls,value):
        if value is None:return None
        try:return chapter_number(value)
        except BadRequest as error:raise ValueError(str(error)) from error


class FilesImport(BaseModel):
    token:str=Field(min_length=20,max_length=100)
    items:list[FileItem]=Field(min_length=1,max_length=300)
    ocr:bool=False
    translate:bool=False
    vi_source:bool=False   # ảnh đã có chữ Việt: OCR tiếng Việt làm bản dịch, bỏ qua bước dịch


class FolderScan(BaseModel):
    folder:str=Field(default='',max_length=2000)


def linked(path):
    import stat
    info=path.lstat()
    return path.is_symlink() or bool(getattr(info,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',1024))


def safe_folder(store,value):
    path=Path(value)
    if not value or not path.is_absolute():raise BadRequest('Cần đường dẫn thư mục tuyệt đối trên máy tính.')
    for part in [path,*path.parents]:
        if linked(part):raise BadRequest('Không đọc thư mục qua symlink hoặc junction.')
    path=path.resolve(strict=True)
    for protected in [Path(__file__).resolve().parents[1],store.root.resolve()]:
        if path==protected or protected in path.parents:raise BadRequest('Không chọn thư mục cài app hoặc thư mục dữ liệu của app.')
    if not path.is_dir():raise BadRequest('Đường dẫn không phải thư mục.')
    return path


def folder_files(store,root,path):
    safe_folder(store,str(root))
    if root not in path.parents or linked(path):raise BadRequest('Không đọc file/thư mục symlink, junction hoặc ngoài thư mục đã chọn.')
    for protected in [Path(__file__).resolve().parents[1],store.root.resolve()]:
        if path==protected or protected in path.parents:raise BadRequest('Không đọc thư mục cài app/dữ liệu.')
    paths=sorted(path.iterdir(),key=lambda p:natural(p.name)) if path.is_dir() else [path]
    images=[]
    for file in paths:
        if linked(file):raise BadRequest('Phát hiện symlink/junction trong chương; chưa đọc chương này.')
        if file.is_file() and (not path.is_dir() or file.suffix.lower() in IMAGE_EXT):images.append(file)
    if not images:raise BadRequest('Thư mục không có ảnh.')
    if len(images)>500:raise BadRequest('Một chương tối đa 500 ảnh.')
    signature=[(str(p.relative_to(root)),p.stat().st_size,p.stat().st_mtime_ns) for p in images]
    if path.is_dir() and any(s[1]>MAX_IMAGE_BYTES for s in signature):raise BadRequest('Ảnh vượt 30 MB.')
    if sum(s[1] for s in signature)>MAX_TOTAL:raise BadRequest('Một chương vượt 1 GB.')
    return images,signature


def scan_folder(store,sid,value,batches):
    import os
    require_manga(store,sid)
    try:root=safe_folder(store,value)
    except OSError as error:raise BadRequest('Thư mục không tồn tại hoặc không có quyền đọc.') from error
    token,session=batches.create(sid);session['folder']=str(root);rows=[]
    try:
        with os.scandir(root) as entries:
            candidates=[]
            for entry in entries:
                if len(candidates)>=2000:raise BadRequest('Thư mục vượt 2.000 mục; chọn thư mục bộ truyện nhỏ hơn.')
                candidates.append(Path(entry.path))
        for path in sorted(candidates,key=lambda p:natural(p.name)):
            if path.suffix.lower() not in ('.zip','.cbz') and not path.is_dir():continue
            name=path.name+('/' if path.is_dir() else '')
            row={'name':name,**parse_chapter_name(path.name),'pages':0,'size':0,'mtime':0,'error':''}
            try:
                files,signature=folder_files(store,root,path)
                row['size']=sum(s[1] for s in signature);row['mtime']=max(s[2] for s in signature)
                if path.is_dir():
                    for image in files:
                        _,_,w,h=storage_image(image.read_bytes())
                        if min(w,h)>=200:row['pages']+=1
                    if not row['pages']:raise BadRequest('Không có ảnh hợp lệ từ 200 px trở lên.')
                else:row.update(inspect_archive(path,name))
                session['entries'][name]={'path':path,'row':row,'signature':signature,'root':root}
            except Exception as error:row['error']=str(error)
            rows.append(row)
        return {'token':token,'items':annotate(store,sid,rows)}
    except BaseException:
        session['temp'].cleanup();batches.sessions.pop(token,None);raise


def require_manga(store,sid):
    if store.get_series(sid).content_type!='manga':raise BadRequest('Chọn bộ Manga để nhập chương từ file.')


def inspect_archive(path,name):
    try:return _inspect_archive(path,name)
    except (zipfile.BadZipFile,RuntimeError,NotImplementedError) as error:
        raise BadRequest('ZIP/CBZ hỏng, có mật khẩu hoặc kiểu nén chưa hỗ trợ.') from error


def _inspect_archive(path,name):
    result=parse_chapter_name(name)
    with zipfile.ZipFile(path) as archive:
        infos=[info for info in archive.infolist() if PurePosixPath(info.filename.replace('\\','/')).name.casefold()=='comicinfo.xml']
        if len(infos)>1:raise BadRequest('Có nhiều ComicInfo.xml; cần sửa file trước khi nhập.')
        if infos:
            if infos[0].file_size>1024*1024:raise BadRequest('ComicInfo.xml vượt 1 MB.')
            with archive.open(infos[0]) as stream:result.update(comic_info(stream.read(1024*1024+1)))
    pages=0
    with path.open('rb') as stream:
        for _,_,raw in read_entries([(name,stream)],group_by_archive=True):
            _,_,w,h=storage_image(raw)
            if min(w,h)>=200:pages+=1
    if not pages:raise BadRequest('Không có ảnh hợp lệ từ 200 px trở lên.')
    return {**result,'pages':pages}


def annotate(store,sid,rows):
    metas=store.list_chapters(sid);numbers={fmt_num(m.number) for m in metas}
    sources={m.source_file:m for m in metas if m.source_file}
    counts={}
    for row in rows:
        if row.get('number') is not None:
            key=fmt_num(row['number']);counts[key]=counts.get(key,0)+1
    for row in rows:
        old=sources.get(row['name']);n=row.get('number')
        same=bool(old and old.source_file_size==row['size'] and (not row.get('mtime') or old.source_file_mtime==row['mtime']))
        row['existing']=bool(same or n is not None and fmt_num(n) in numbers)
        row['updated']=bool(old and not same)
        row['duplicate']=bool(n is not None and counts[fmt_num(n)]>1)
        row['warning']='Có bản mới; bản cũ được giữ nguyên.' if row['updated'] else ('Chưa rõ số chương; nhập tay hoặc tự đánh số.' if n is None else '')
    return rows


class Batches:
    def __init__(self):self.sessions={}

    def expire(self):
        for token,session in list(self.sessions.items()):
            if not session.get('busy') and time.monotonic()-session['at']>3600:
                session['temp'].cleanup();self.sessions.pop(token,None)

    def create(self,sid):
        self.expire()
        if sum(not s.get('busy') for s in self.sessions.values())>=8:
            token=next(k for k,s in self.sessions.items() if not s.get('busy'))
            self.sessions.pop(token)['temp'].cleanup()
        token=secrets.token_urlsafe(24)
        session={'sid':sid,'at':time.monotonic(),'temp':TemporaryDirectory(prefix='nt-manga-files-'),'entries':{},'busy':False,'folder':''}
        self.sessions[token]=session
        return token,session

    def get(self,token,sid):
        session=self.sessions.get(token)
        if not session or session['sid']!=sid or time.monotonic()-session['at']>3600:raise BadRequest('Bản xem trước hết hạn; chọn file hoặc quét lại.')
        if session['busy']:raise Conflict('Lô file này đang được nhập.')
        return session


async def upload_preview(store,sid,uploads,batches):
    await asyncio.to_thread(require_manga,store,sid)
    if not 1<=len(uploads)<=300:raise BadRequest('Chọn từ 1 đến 300 file CBZ/ZIP.')
    token,session=await asyncio.to_thread(batches.create,sid)
    def inspect():
        rows=[];names=set();total=0
        for index,upload in enumerate(uploads):
            name=PurePosixPath((upload.filename or '').replace('\\','/')).name
            row={'name':name,'number':None,'title':'','volume':None,'pages':0,'size':0,'mtime':0,'error':''}
            try:
                if not name or name in names:raise BadRequest('Tên file trùng trong lô; đổi tên trước khi nhập.')
                names.add(name)
                if Path(name).suffix.lower() not in ('.zip','.cbz'):raise BadRequest('Chế độ nhiều chương chỉ nhận CBZ/ZIP.')
                path=Path(session['temp'].name)/str(index)
                upload.file.seek(0)
                with path.open('wb') as dest:
                    while block:=upload.file.read(1024*1024):
                        total+=len(block);row['size']+=len(block)
                        if row['size']>MAX_TOTAL or total>MAX_TOTAL:raise BadRequest('Tổng file tải lên vượt 1 GB; chia thành lô nhỏ hơn.')
                        dest.write(block)
                row.update(inspect_archive(path,name));session['entries'][name]={'path':path,'row':row}
            except Exception as error:row['error']=str(error)
            rows.append(row)
        return {'token':token,'items':annotate(store,sid,rows)}
    task=asyncio.create_task(asyncio.to_thread(inspect))
    try:return await asyncio.shield(task)
    except asyncio.CancelledError:
        # Đợi luồng đọc dừng trước khi đóng upload/xóa thư mục tạm.
        try:await task
        except Exception:pass
        await asyncio.to_thread(session['temp'].cleanup);batches.sessions.pop(token,None);raise
    except BaseException:
        # Chỉ xóa vùng tạm do app tạo, không phải thư mục nguồn của người dùng.
        await asyncio.to_thread(session['temp'].cleanup);batches.sessions.pop(token,None);raise
    finally:
        for upload in uploads:await upload.close()


def validate_items(session,request):
    selected=[item for item in request.items if not item.skip];numbers=set();names=set()
    if not selected:raise BadRequest('Chọn ít nhất một chương để nhập.')
    for item in selected:
        if item.name not in session['entries']:raise BadRequest('File không thuộc bản xem trước này; quét/chọn lại.')
        if item.number is None:raise BadRequest('Cần nhập số cho mọi chương được chọn.')
        key=fmt_num(item.number)
        if key in numbers or item.name in names:raise BadRequest('Trùng số chương hoặc tên file trong lô; sửa bảng xem trước.')
        numbers.add(key);names.add(item.name)
    return selected


def import_one(store,sid,entry,item,should_stop,vi_source=False):
    row=entry['row'];path=entry['path']
    if entry.get('root'):
        files,signature=folder_files(store,entry['root'],path)
        if signature!=entry['signature']:raise BadRequest('File thay đổi sau khi quét; quét lại trước khi nhập.')
    else:
        if path.stat().st_size!=row['size']:raise BadRequest('File thay đổi sau khi xem trước; chọn lại file.')
        files=[path]
    with ExitStack() as stack:
        streams=[(p.name if path.is_dir() else item.name,stack.enter_context(p.open('rb'))) for p in files]
        result=import_pages(store,sid,streams,item.number,item.title,should_stop=should_stop,vi_source=vi_source)
    cid=result['created'][0]
    try:
        ch=store.get_chapter(sid,cid);ch.source_file=item.name;ch.source_file_size=row['size'];ch.source_file_mtime=row['mtime']
        ch.source_credit='FMD2 / file tải sẵn';store.save_chapter(sid,ch)
        return ch
    except Exception:store.delete_chapter(sid,cid);raise


async def run_files(store,job,request,session):
    from .manga import ocr_pages
    from .translator import translate_chapter
    await asyncio.to_thread(require_manga,store,job.series_id)
    selected=validate_items(session,request)
    metas=await asyncio.to_thread(store.list_chapters,job.series_id)
    numbers={fmt_num(m.number) for m in metas};sources={(m.source_file,m.source_file_size,m.source_file_mtime) for m in metas if m.source_file}
    for item in selected:
        if job.cancel_requested:raise Cancelled()
        entry=session['entries'][item.name];row=entry['row'];key=(item.name,row['size'],row['mtime'])
        if fmt_num(item.number) in numbers or key in sources:
            job.skipped_ids.append(item.name);job.chapters_done+=1;continue
        job.current='';job.phase='importing';job.message=f'Đang nhập {item.name}.'
        try:
            ch=await asyncio.to_thread(import_one,store,job.series_id,entry,item,lambda:job.cancel_requested,request.vi_source)
            numbers.add(fmt_num(ch.number));sources.add(key)
            job.created_ids.append(ch.id);job.chapter_ids.append(ch.id);job.current=ch.id
            if request.ocr or request.translate:
                job.phase='manga_ocr';job.chunk_done=0;job.chunk_total=len(ch.pages);old_errors=len(job.errors)
                await ocr_pages(store,job.series_id,ch.id,list(range(len(ch.pages))),False,job)
                if len(job.errors)>old_errors:raise BadRequest('Có trang OCR lỗi; ảnh đã lưu để thử lại.')
            if request.translate and not ch.vi_source:
                job.phase='translating'
                def progress(done,total):job.chunk_done,job.chunk_total=done,total
                usage=await translate_chapter(store,job.series_id,ch.id,on_chunk=progress,should_stop=lambda:job.cancel_requested)
                for key in ('input_tokens','output_tokens','cached_tokens','calls','new_terms','characters'):setattr(job,key,getattr(job,key)+getattr(usage,key))
        except Cancelled:raise
        except Exception as error:job.warnings.append(f'{item.name}: {error}')
        job.chapters_done+=1
    job.phase='finished';job.message=f'Đã nhập {len(job.created_ids)} chương, bỏ qua {len(job.skipped_ids)} chương đã có; {len(job.warnings)} cảnh báo.'
