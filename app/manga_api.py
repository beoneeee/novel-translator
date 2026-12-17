"""API manga, tách khỏi các endpoint truyện chữ hiện có."""
from fastapi import APIRouter, File, Form, UploadFile, Request
import asyncio
from .storage import BadRequest, Conflict
from .manga import import_pages, MAX_TOTAL
from .models import Bubble
from .mangadex import PreviewRequest,ImportRequest,MangaDexClient
from .manga_files import FilesImport,FolderScan,upload_preview,scan_folder


def router_for(store,jobs):
    router=APIRouter()

    @router.post('/api/series/{sid}/manga/archives/preview')
    async def archives_preview(sid:str,files:list[UploadFile]=File(...)):
        return await upload_preview(store,sid,files,jobs.manga_batches)

    @router.post('/api/series/{sid}/manga/archives/import')
    async def archives_import(sid:str,body:FilesImport,request:Request):
        from .main import is_local
        from .manga_files import require_manga
        if not is_local(request):raise BadRequest('Nhập thư mục chỉ dùng trên chính máy tính chạy app.')
        await asyncio.to_thread(require_manga,store,sid)
        return jobs.start_manga_files(sid,body).public()

    @router.post('/api/series/{sid}/manga/folder/scan')
    async def folder_scan(sid:str,body:FolderScan,request:Request):
        from .main import is_local
        if not is_local(request):raise BadRequest('Quét thư mục chỉ dùng trên chính máy tính chạy app.')
        folder=body.folder or (await asyncio.to_thread(store.get_series,sid)).manga_folder
        return await asyncio.to_thread(scan_folder,store,sid,folder,jobs.manga_batches)

    @router.post('/api/series/{sid}/mangadex/preview')
    async def mangadex_preview(sid:str,body:PreviewRequest):
        from .mangadex import preview,require_manga
        require_manga(store,sid)
        factory=jobs.mangadex_client_factory or MangaDexClient
        async with factory() as client:return await preview(store,sid,body,client)

    @router.post('/api/series/{sid}/mangadex/import')
    async def mangadex_import(sid:str,body:ImportRequest):
        return jobs.start_mangadex(sid,body).public()
    def chapter_page(sid,cid,page):
        chapter=store.get_chapter(sid,cid)
        if chapter.kind!='manga' or page<0 or page>=len(chapter.pages):raise BadRequest('Trang manga không hợp lệ.')
        return chapter

    def editable(sid):
        if jobs.active_for(sid):raise Conflict('Đợi OCR/dịch hoàn tất trước khi sửa khung.')

    @router.patch('/api/series/{sid}/chapters/{cid}/pages/{page}/bubbles/{bid}')
    def edit_bubble(sid:str,cid:str,page:int,bid:str,body:dict):
        from .manga import sync_bubbles
        editable(sid);chapter_page(sid,cid,page)
        def apply(ch):
            target=next((b for b in ch.pages[page].bubbles if b.id==bid),None)
            if not target:raise BadRequest('Khung chữ không tồn tại.')
            allowed={'vi','src','box','font_size','align','bg','hidden','order','lettering_override','speaker','listener'}
            changes={k:v for k,v in body.items() if k in allowed}
            metadata={'lettering_override','speaker','listener'}
            try:
                new=Bubble(**{**target.model_dump(),**changes,
                    'edited':target.edited or bool(changes.keys()-metadata),
                    'roles_edited':target.roles_edited or bool(changes.keys() & {'speaker','listener'}),
                    'box_edited':target.box_edited or any(k in changes and changes[k]!=getattr(target,k) for k in ('box','bg'))})
            except ValueError as error:raise BadRequest('Giá trị khung chữ không hợp lệ.') from error
            ch.pages[page].bubbles=[new if b.id==bid else b for b in ch.pages[page].bubbles]
            # A style change must not mark an untranslated line as human-translated.
            if changes.keys()<=metadata:return
            if 'hidden' in body and not new.hidden:ch.pages[page].kind='story'
            sync_bubbles(ch,from_bubbles=True)
            if 'vi' in body:
                from .manga_quality import refresh_spelling,known_words
                refresh_spelling(ch,known_words(store.get_glossary(sid),store.get_characters(sid)))
            ch.status='done' if all(p.ocr_done for p in ch.pages) and all(p.vi for p in ch.paragraphs if p.src) else 'partial'
        return store.update_chapter(sid,cid,apply)

    @router.post('/api/series/{sid}/chapters/{cid}/pages/{page}/bubbles')
    def add_bubble(sid:str,cid:str,page:int,body:Bubble):
        from .manga import sync_bubbles
        editable(sid);ch=chapter_page(sid,cid,page)
        if any(b.id==body.id for p in ch.pages for b in p.bubbles):raise BadRequest('ID khung đã tồn tại.')
        if len(ch.pages[page].bubbles)>=500:raise BadRequest('Một trang tối đa 500 khung.')
        body.edited=True;body.box_edited=True;ch.pages[page].bubbles.append(body);sync_bubbles(ch,from_bubbles=True)
        store.save_chapter(sid,ch);return ch

    @router.delete('/api/series/{sid}/chapters/{cid}/pages/{page}/bubbles/{bid}')
    def delete_bubble(sid:str,cid:str,page:int,bid:str):
        from .manga import sync_bubbles
        editable(sid);ch=chapter_page(sid,cid,page)
        ch.pages[page].bubbles=[b for b in ch.pages[page].bubbles if b.id!=bid]
        sync_bubbles(ch,from_bubbles=True);store.save_chapter(sid,ch);return ch

    async def perform_crop_ocr(sid:str,cid:str,page:int,bid:str):
        from io import BytesIO
        from .providers import complete_for
        from .manga import sync_bubbles
        from .vision import open_image,prepare_image
        ch=chapter_page(sid,cid,page)
        target=next((b for b in ch.pages[page].bubbles if b.id==bid),None)
        if not target:raise BadRequest('Khung chữ không tồn tại.')
        def prepare_crop():
            image=open_image(store.image_path(sid,ch.pages[page].image).read_bytes())
            x,y,w,h=target.box
            left,top=min(image.width-1,x*image.width//1000),min(image.height-1,y*image.height//1000)
            right,bottom=max(left+1,(x+w)*image.width//1000),max(top+1,(y+h)*image.height//1000)
            crop=image.crop((left,top,min(image.width,right),min(image.height,bottom)))
            out=BytesIO();crop.save(out,format='PNG')
            return prepare_image(out.getvalue())
        prepared=await asyncio.to_thread(prepare_crop)
        from .manga import ocr_model
        cfg=store.get_series(sid);cfg=cfg.model_copy(update={'model':ocr_model(cfg)})
        from .manga import ocr_prompt,parse_ocr,ocr_lettering
        result=await complete_for(cfg,system=ocr_prompt(cfg,crop=True,vietnamese=ch.vi_source),user='Read original text.',images=[prepared],temperature=.1,max_tokens=4000,task='manga_ocr')
        rows=parse_ocr(result.text)
        text='\n'.join(r['text'].strip() for r in rows if isinstance(r.get('text'),str) and r['text'].strip()).strip()
        if result.truncated or not text:raise BadRequest('Chưa đọc được chữ trong khung; dữ liệu cũ được giữ.')
        # Không ghi đè nếu người dùng đã sửa trong lúc chờ model.
        def apply(current):
            bubble=next((b for b in current.pages[page].bubbles if b.id==bid),None)
            if not bubble or bubble.model_dump()!=target.model_dump():raise Conflict('Khung đã thay đổi; chưa ghi kết quả OCR cũ.')
            bubble.src=text;bubble.edited=True
            if len(rows)==1:bubble.lettering=ocr_lettering(rows[0]) or bubble.lettering
            if current.vi_source:bubble.vi=text
            sync_bubbles(current,from_bubbles=True)
        return {'chapter':store.update_chapter(sid,cid,apply),'calls':1,'input_tokens':result.input_tokens,'output_tokens':result.output_tokens}

    @router.post('/api/series/{sid}/chapters/{cid}/pages/{page}/bubbles/{bid}/ocr')
    async def ocr_bubble(sid:str,cid:str,page:int,bid:str):
        import uuid
        from .jobs import Job
        editable(sid)
        job=Job(id=uuid.uuid4().hex[:10],series_id=sid,chapter_ids=[cid],kind='manga_ocr',status='running',chunk_total=1)
        jobs.jobs[job.id]=job
        try:
            result=await perform_crop_ocr(sid,cid,page,bid)
            job.calls=result['calls'];job.input_tokens=result['input_tokens'];job.output_tokens=result['output_tokens']
            job.chunk_done=1;job.chapters_done=1;job.status='done'
            return result
        except Exception as error:
            job.status='error';job.errors.append(str(error));raise
    @router.post('/api/series/{sid}/chapters/{cid}/manga/ocr')
    async def manga_ocr(sid:str,cid:str,body:dict):
        positions=bool(body.get('positions_only',False));missing=bool(body.get('missing_only',False)) and not positions
        if missing and not body.get('pages'):raise BadRequest('Tìm chữ bị sót cần chọn trang.')
        return jobs.start_manga_ocr(sid,cid,body.get('pages'),bool(body.get('force',False)) or positions or missing,positions,missing).public()
    @router.post('/api/series/{sid}/chapters/{cid}/manga/vi-source')
    def set_vi_source(sid:str,cid:str,body:dict):
        """Đổi chương giữa "ảnh gốc cần dịch" và "ảnh đã có chữ Việt". Chữ đã đọc thuộc ngôn ngữ cũ nên phải OCR lại."""
        from .manga import sync_bubbles
        editable(sid);value=bool(body.get('value'))
        def apply(ch):
            if ch.kind!='manga':raise BadRequest('Chỉ áp dụng cho chương manga.')
            if ch.vi_source==value:return
            if any(b.vi for page in ch.pages for b in page.bubbles) and not body.get('confirm'):
                raise Conflict('Chương đã có chữ/bản dịch; xác nhận để xóa và đọc chữ lại.')
            ch.vi_source=value
            for page in ch.pages:page.bubbles=[];page.ocr_done=False;page.error='';page.kind='story'
            ch.paragraphs=[];ch.summary='';ch.warnings=[];ch.context_reviews={};ch.status='new'
            sync_bubbles(ch,from_bubbles=True)
        return store.update_chapter(sid,cid,apply)

    @router.post('/api/series/{sid}/chapters/{cid}/manga/fit-boxes')
    async def fit_boxes(sid:str,cid:str,body:dict|None=None):
        """Căn lại khung theo lòng bóng thoại và tính lại màu nền, chỉ xử lý ảnh, không gọi AI.
        Khung đã sửa tay giữ nguyên; trang bị sửa trong lúc chạy thì bỏ qua lần này."""
        from .manga import refit_page,sync_bubbles,box_warning,BOX_WARNING
        from .vision import open_image
        editable(sid);ch=store.get_chapter(sid,cid)
        if ch.kind!='manga':raise BadRequest('Chỉ áp dụng cho chương manga.')
        if ch.vi_source:raise BadRequest('Chương bản Việt có sẵn không phủ chữ lên ảnh.')
        wanted=(body or {}).get('pages')
        indices=[i for i in (wanted if isinstance(wanted,list) else range(len(ch.pages))) if isinstance(i,int) and 0<=i<len(ch.pages) and ch.pages[i].bubbles]
        def work():
            results={}
            for i in indices:
                page=ch.pages[i].model_copy(deep=True)
                image=open_image(store.image_path(sid,page.image).read_bytes()).convert('RGB')
                fitted=refit_page(image,page)
                results[i]=(ch.pages[i].model_dump(),page.bubbles,fitted)
            return results
        results=await asyncio.to_thread(work)
        counts={'fitted':0,'skipped':0}
        def apply(current):
            for i,(before,bubbles,fitted) in results.items():
                if i>=len(current.pages) or current.pages[i].model_dump()!=before:counts['skipped']+=1;continue
                rest=current.pages[i].error.replace(BOX_WARNING,'').strip()
                current.pages[i].bubbles=bubbles;current.pages[i].error=' '.join(x for x in (box_warning(bubbles),rest) if x)
                counts['fitted']+=fitted
            sync_bubbles(current,from_bubbles=True)
        chapter=store.update_chapter(sid,cid,apply)
        return {'chapter':chapter,'pages':len(results),**counts}

    @router.post('/api/series/{sid}/chapters/{cid}/manga/spelling')
    async def spelling(sid:str,cid:str):
        return jobs.start_manga_spelling(sid,cid).public()
    @router.post('/api/series/{sid}/manga/import')
    async def import_manga(sid:str,files:list[UploadFile]=File(...),number:float|None=Form(None),title:str=Form(''),split_by_folder:bool=Form(False),vi_source:bool=Form(False)):
        import uuid
        from .jobs import Job
        from .translator import Cancelled
        if jobs.active_for(sid):raise Conflict('Đợi tác vụ hiện tại hoàn tất trước khi nhập.')
        store.get_series(sid)
        job=Job(id=uuid.uuid4().hex[:10],series_id=sid,chapter_ids=[],kind='manga_import',status='running')
        jobs.jobs[job.id]=job
        uploads=[];total=0
        try:
            for upload in files:
                # UploadFile đã dùng SpooledTemporaryFile, tái dùng stream thay vì chép 1 GB vào bytes.
                def size():
                    upload.file.seek(0,2);count=upload.file.tell();upload.file.seek(0)
                    return count
                total+=await asyncio.to_thread(size)
                if total>MAX_TOTAL:raise BadRequest('Tổng file tải lên vượt 1 GB.')
                uploads.append((upload.filename or 'page.png',upload.file))
            task=asyncio.create_task(asyncio.to_thread(import_pages,store,sid,uploads,number,title,split_by_folder,preserve_order=True,should_stop=lambda:job.cancel_requested,vi_source=vi_source))
            try:result=await asyncio.shield(task)
            except asyncio.CancelledError:
                job.cancel_requested=True
                try:await task
                except Cancelled:pass
                job.status='cancelled';raise
            job.chapter_ids=result['created'];job.chapters_done=len(result['created']);job.status='done'
            return result
        except Cancelled:
            job.status='cancelled';raise Conflict('Đã hủy nhập ảnh; các chương cũ được giữ nguyên.')
        except Exception as error:
            job.status='error';job.errors.append(str(error));raise
        finally:
            for upload in files:await upload.close()
    return router
