"""Chạy dịch nền: một job dịch lần lượt nhiều chương (tuần tự để tóm tắt chương trước nối vào chương sau)."""
from __future__ import annotations

import asyncio
import time
import logging
import uuid
import secrets
from dataclasses import asdict, dataclass, field

from .models import fmt_num, WebImportRequest, WebImportPage
from .providers import ProviderError, notes_since
from .storage import Store, BadRequest, Conflict
from .translator import Cancelled, Usage, translate_chapter

log = logging.getLogger("jobs")


@dataclass
class Job:
    id: str
    series_id: str
    chapter_ids: list[str]
    force: bool = False
    keep_edited: bool = True
    polish: bool = False
    repair_only: bool = False
    propose_only: bool = False
    kind: str = "translate"  # translate | graph
    status: str = "queued"   # queued | running | done | error | cancelled
    current: str = ""        # chương đang dịch
    chapters_done: int = 0
    chunk_done: int = 0
    chunk_total: int = 0
    errors: list[str] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    calls: int = 0
    new_terms: int = 0       # số từ mới phát hiện trong lượt dịch này
    characters: int = 0      # số nhân vật mới tự thêm vào danh sách
    term_issues_before: int = 0
    term_issues_fixed: int = 0
    term_issues_remaining: int = 0
    context_reviewed: int = 0
    context_kept: int = 0
    context_uncertain: int = 0
    context_failed: int = 0
    cancel_requested: bool = False
    started_at: float = field(default_factory=time.time)
    requested_count: int = 0
    current_url: str = ""
    next_url: str = ""
    phase: str = ""
    message: str = ""
    created_ids: list[str] = field(default_factory=list)
    skipped_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    wait_until: float = 0
    wait_provider: str = ''

    def public(self) -> dict:
        d = asdict(self)
        d["chapters_total"] = self.requested_count if self.kind in ("web_import","mangadex_import","manga_files_import") else len(self.chapter_ids)
        d["notes"] = notes_since(self.started_at)   # đổi key / chuyển model dự phòng trong lượt này
        import math
        d['wait_seconds']=math.ceil(max(0,self.wait_until-time.time()))
        d['wait_message']=f'Đang chờ giới hạn tốc độ {self.wait_provider} (còn ~{d["wait_seconds"]}s)…' if d['wait_seconds'] else ''
        return d


class JobManager:
    def __init__(self, store: Store):
        self.store = store
        self.jobs: dict[str, Job] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._web_sessions: dict[str, dict] = {}
        self._bridge_seen = 0.0   # lần cuối tiện ích Chrome liên lạc (để báo khi chưa kết nối)
        self.mangadex_client_factory = None  # Chỉ tiêm transport giả trong test, không cấu hình qua web/.env.
        from .manga_files import Batches
        self.manga_batches=Batches()

    def active_for(self, sid: str) -> Job | None:
        for j in self.jobs.values():
            if j.series_id == sid and j.status in ("queued", "running"):
                return j
        return None

    def _schedule(self,job,coroutine):
        async def run():
            from .providers.base import provider_progress
            waits={}
            def waiting(identifier,seconds,label):
                if seconds:waits[identifier]=(time.time()+seconds,label)
                else:waits.pop(identifier,None)
                job.wait_until,job.wait_provider=max(waits.values(),default=(0,''))
            with provider_progress(waiting,lambda:job.cancel_requested):
                try:await coroutine
                finally:job.wait_until=0;job.wait_provider=''
        return asyncio.create_task(run())

    def start(self, sid: str, chapter_ids: list[str], force: bool, keep_edited: bool = True, repair_only: bool = False, propose_only: bool = False, polish: bool = False) -> Job:
        if self.active_for(sid):
            raise RuntimeError("Bộ truyện này đang có một tác vụ dịch chạy. Hãy đợi hoặc hủy nó trước.")
        job = Job(id=uuid.uuid4().hex[:10], series_id=sid, chapter_ids=chapter_ids, force=force, keep_edited=keep_edited, repair_only=repair_only, propose_only=propose_only, polish=polish)
        self.jobs[job.id] = job
        self._tasks[job.id] = self._schedule(job,self._run(job))
        # giữ danh sách gọn: chỉ nhớ 30 job gần nhất
        if len(self.jobs) > 30:
            for old in list(self.jobs)[:-30]:
                if self.jobs[old].status not in ("queued", "running"):
                    self.jobs.pop(old, None)
                    self._tasks.pop(old, None)
        return job

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def start_manga_files(self,sid,request):
        from .manga_files import validate_items
        if self.active_for(sid):raise Conflict('Bộ truyện đang có tác vụ chạy.')
        session=self.manga_batches.get(request.token,sid)
        selected=validate_items(session,request);session['busy']=True
        job=Job(id=uuid.uuid4().hex[:10],series_id=sid,chapter_ids=[],kind='manga_files_import',requested_count=len(selected))
        self.jobs[job.id]=job;self._tasks[job.id]=self._schedule(job,self._run_manga_files(job,request,session))
        return job

    async def _run_manga_files(self,job,request,session):
        from .manga_files import run_files
        job.status='running'
        try:
            await run_files(self.store,job,request,session);job.status='done'
        except Cancelled:job.status='cancelled';job.message='Đã hủy; chương đã nhập vẫn được giữ.'
        except Exception as error:job.status='error';job.errors.append(str(error))
        finally:session['busy']=False;job.current=''

    def start_mangadex(self,sid,request):
        from .mangadex import require_manga,source_link
        require_manga(self.store,sid);source_link(request.url)
        if self.active_for(sid):raise Conflict('Bộ truyện đang có tác vụ chạy. Hãy đợi hoặc hủy trước.')
        job=Job(id=uuid.uuid4().hex[:10],series_id=sid,chapter_ids=[],kind='mangadex_import',requested_count=len(request.chapter_ids))
        self.jobs[job.id]=job
        self._tasks[job.id]=self._schedule(job,self._run_mangadex(job,request))
        return job

    async def _run_mangadex(self,job,request):
        from .mangadex import MangaDexClient,run_import
        job.status='running';job.message='Đang kiểm tra các chương đã chọn trên MangaDex.'
        try:
            factory=self.mangadex_client_factory or MangaDexClient
            async with factory(should_stop=lambda:job.cancel_requested) as client:
                await run_import(self.store,job,request,client)
            job.status='done'
        except Cancelled:
            job.status='cancelled';job.message='Đã hủy nhập MangaDex; các chương đã xong vẫn được giữ.'
        except Exception as error:
            job.status='error';job.errors.append(str(error));job.message='Đã dừng; các chương đã lưu vẫn được giữ.'
        finally:job.current=''

    def start_manga_ocr(self,sid,cid,pages=None,force=False,positions_only=False,missing_only=False):
        from .storage import BadRequest
        if self.active_for(sid):raise Conflict('Bộ truyện đang có tác vụ chạy.')
        chapter=self.store.get_chapter(sid,cid)
        if chapter.kind!='manga':raise BadRequest('Đây không phải chương manga.')
        indices=list(range(len(chapter.pages))) if pages is None else pages
        if not isinstance(indices,list) or len(indices)>500:raise BadRequest('Danh sách trang OCR không hợp lệ.')
        if any(isinstance(i,bool) or not isinstance(i,int) or i<0 or i>=len(chapter.pages) for i in indices):raise BadRequest('Số trang OCR không hợp lệ.')
        indices=[i for i in dict.fromkeys(indices) if force or not chapter.pages[i].ocr_done]
        job=Job(id=uuid.uuid4().hex[:10],series_id=sid,chapter_ids=[cid],kind='manga_ocr',chunk_total=len(indices))
        self.jobs[job.id]=job
        self._tasks[job.id]=self._schedule(job,self._run_manga_ocr(job,cid,indices,force,positions_only,missing_only))
        return job

    async def _run_manga_ocr(self,job,cid,indices,force,positions_only=False,missing_only=False):
        from .manga import ocr_pages
        job.status='running';job.current=cid
        try:
            usage=await ocr_pages(self.store,job.series_id,cid,indices,force,job,positions_only=positions_only,missing_only=missing_only)
            for key in ('input_tokens','output_tokens','cached_tokens','calls'):setattr(job,key,getattr(usage,key))
            job.chapters_done=1;job.status='error' if job.errors else 'done'
        except Cancelled:job.status='cancelled'
        except Exception as error:job.errors.append(str(error));job.status='error'
        finally:job.current=''

    def start_manga_spelling(self,sid,cid):
        if self.active_for(sid):raise Conflict('Bộ truyện đang có tác vụ chạy.')
        if self.store.get_chapter(sid,cid).kind!='manga':raise BadRequest('Chỉ kiểm chính tả khung manga.')
        job=Job(id=uuid.uuid4().hex[:10],series_id=sid,chapter_ids=[cid],kind='manga_spelling')
        self.jobs[job.id]=job;self._tasks[job.id]=self._schedule(job,self._run_manga_spelling(job,cid));return job

    async def _run_manga_spelling(self,job,cid):
        from .manga_quality import repair_spelling
        job.status='running';job.current=cid
        try:
            usage=await repair_spelling(self.store,job.series_id,cid,job)
            for key in ('input_tokens','output_tokens','cached_tokens','calls'):setattr(job,key,getattr(usage,key))
            job.status='done';job.chapters_done=1
        except Cancelled:job.status='cancelled'
        except Exception as error:job.status='error';job.errors.append(str(error))
        finally:job.current=''

    def cancel(self, job_id: str) -> Job | None:
        j = self.jobs.get(job_id)
        if j and j.status in ("queued", "running"):
            j.cancel_requested = True
        return j

    def start_web(self, sid: str, request: WebImportRequest) -> Job:
        from .web_import import chapter_url

        if self.active_for(sid):
            raise RuntimeError("Bộ truyện đang có tác vụ chạy. Đợi xong hoặc hủy trước khi nhập từ link.")
        url = chapter_url(request.url)
        job = Job(id=uuid.uuid4().hex[:10], series_id=sid, chapter_ids=[], kind="web_import",
                  requested_count=request.count, current_url=url, next_url=url,
                  phase="waiting_browser", message="Mở tiện ích Novel Translator Importer trong Chrome để kết nối.")
        self.jobs[job.id] = job
        self._tasks[job.id] = self._schedule(job,self._run_web(job, request))
        return job

    def web_pending(self) -> dict | None:
        self._bridge_seen = time.monotonic()
        for job_id, session in self._web_sessions.items():
            job = self.jobs.get(job_id)
            if job and job.status == "running" and not job.cancel_requested and session["waiting"]:
                return {"id": job_id, "token": session["token"], "url": job.current_url, 'options':session.get('options',{})}
        return None

    def _web_session(self, job_id: str, token: str) -> tuple[Job, dict]:
        self._bridge_seen = time.monotonic()
        job, session = self.jobs.get(job_id), self._web_sessions.get(job_id)
        if not job or not session or not secrets.compare_digest(session["token"], token):
            raise BadRequest("Phiên nhập từ Chrome không còn hợp lệ.")
        if job.status != "running" or job.cancel_requested or not session["waiting"]:
            raise Conflict("Tác vụ đã dừng hoặc đã nhận chương này.")
        return job, session

    def web_message(self, job_id: str, token: str, message: str) -> None:
        job, _ = self._web_session(job_id, token)
        job.message = message[:400]

    def web_receive(self, job_id: str, token: str, page: WebImportPage) -> None:
        from .web_import import chapter_url, same_site

        job, session = self._web_session(job_id, token)
        redirected = page.requested_url and chapter_url(page.requested_url)==job.current_url and same_site(page.url,job.current_url)
        if chapter_url(page.url) != job.current_url and not redirected:
            raise BadRequest("Chrome đang đọc khác chương mà tác vụ yêu cầu.")
        if sum(len(image.data) for image in page.images) > 64 * 1024 * 1024:
            raise BadRequest("Tổng ảnh của một chương lớn hơn 48 MB.")
        session["queue"].put_nowait(page)
        session["waiting"] = False

    def web_fail(self, job_id: str, token: str, message: str) -> None:
        _, session = self._web_session(job_id, token)
        session["queue"].put_nowait(BadRequest(message[:400]))
        session["waiting"] = False

    async def _run_web(self, job: Job, request: WebImportRequest) -> None:
        from .web_import import chapter_url, parse_chapter, save_images, same_site, repair_pending_images

        job.status = "running"
        if request.numbering == 'sequential' and request.start_number is None:
            job.status = "error"
            job.errors.append("Chế độ đánh số liên tục cần số chương bắt đầu.")
            return
        session = {"token": secrets.token_urlsafe(32), "queue": asyncio.Queue(maxsize=1), "waiting": False,
            'options':{key:getattr(request,key) for key in ('content_selector','title_selector','next_selector','continue_on_image_error')}}
        manga=self.store.get_series(job.series_id).content_type=='manga'
        session['options']['content_type']='manga' if manga else 'novel'
        session['options']['translate']=request.translate
        self._web_sessions[job.id] = session
        visited: set[str] = set()
        previous_number = None
        next_number = request.start_number
        known = set()
        known_urls = {}
        def load_known():
            ids = {m.id for m in self.store.list_chapters(job.series_id)}
            urls = {}
            for cid in ids:
                existing = self.store.get_chapter(job.series_id, cid)
                if existing.source_url:
                    try: urls[chapter_url(existing.source_url)] = cid
                    except BadRequest: pass
            return ids, urls
        series_keys: dict[str, str] = {}   # theo loại (toc:/title:), chỉ so cùng loại với nhau
        try:
            # đọc vài trăm chương có sẵn ở luồng phụ, không làm treo server
            known, known_urls = await asyncio.to_thread(load_known)
            for _ in range(request.count):
                if job.cancel_requested:
                    raise Cancelled()
                url = chapter_url(job.next_url)
                if url in visited:
                    raise BadRequest("Link chương bị lặp; đã dừng và giữ các chương nhập trước đó.")
                if not same_site(url,request.url):
                    raise BadRequest("Link chương tiếp sang website khác; đã dừng để bạn kiểm tra.")
                visited.add(url)
                job.current_url = url
                job.phase = "waiting_browser"
                job.message = "Đang chờ Chrome đọc chương. Nếu trang yêu cầu xác minh, hãy xử lý trực tiếp trong tab truyện."
                session["waiting"] = True
                deadline = time.monotonic() + 600
                while True:
                    if job.cancel_requested:
                        raise Cancelled()
                    try:
                        page = await asyncio.wait_for(session["queue"].get(), timeout=0.5)
                        break
                    except asyncio.TimeoutError:
                        if time.monotonic() - self._bridge_seen > 20:
                            job.message = ("Chưa thấy tiện ích Chrome kết nối. Bấm biểu tượng Novel Translator Importer trên Chrome "
                                           "→ Kết nối, rồi giữ tab kết nối mở.")
                        if time.monotonic() >= deadline:
                            raise BadRequest("Chờ Chrome quá 10 phút. Mở tiện ích, kiểm tra trang truyện rồi nhập lại từ link đang dừng.")
                if isinstance(page, Exception):
                    raise page
                old_cid=known_urls.get(chapter_url(page.url)) or known_urls.get(url)
                if old_cid: fallback=self.store.get_chapter(job.series_id,old_cid).number
                elif next_number is not None: fallback=next_number
                # trang giữa chừng không ghi số: nối tiếp chương trước trong cùng lượt nhập
                elif previous_number is not None: fallback=int(previous_number)+1
                else: fallback=None
                chapter = parse_chapter(page.url,page.title,page.html,fallback_number=fallback,
                    next_url=page.next_url,series_url=page.series_url,series_title=page.series_title,
                    titles=[t[:1000] for t in page.titles],numbering='auto' if old_cid else request.numbering)
                if not chapter.numbered and request.numbering == 'auto' and not old_cid:
                    job.warnings.append(f'Trang {url} không ghi số chương; đã đánh số {fmt_num(chapter.number)} theo thứ tự.')
                if chapter.series_key:
                    kind = chapter.series_key.split(':', 1)[0]
                    if series_keys.get(kind, chapter.series_key) != chapter.series_key:
                        raise BadRequest(f'Trang {url} có vẻ thuộc bộ truyện khác (liên kết "chương tiếp" có thể trỏ sang bài khác của website); '
                                         'đã dừng và giữ các chương đã nhập. Nếu đúng là cùng bộ, nhập tiếp từ link này.')
                    series_keys[kind] = chapter.series_key
                if previous_number is not None and chapter.number <= previous_number:
                    raise BadRequest(f'Trang {url} ghi chương {fmt_num(chapter.number)}, không lớn hơn chương trước ({fmt_num(previous_number)}); '
                                     'đã dừng để tránh nhập nhầm. Nếu truyện đánh số lại theo từng tập hoặc tiêu đề ghi sai số, '
                                     'chọn "Đánh số liên tục" trong phần đánh số rồi nhập tiếp từ link này.')
                previous_number = chapter.number
                if request.start_number is not None: next_number = int(chapter.number)+1
                cid = self.store.chapter_id(chapter.number)
                job.current = cid
                if cid in known or old_cid:
                    existing_cid=old_cid or cid
                    job.skipped_ids.append(existing_cid)
                    job.message = f"Chương {fmt_num(chapter.number)} đã có, giữ nguyên và bỏ qua."
                    repaired=repair_pending_images(self.store,job.series_id,existing_cid,[image.model_dump() for image in page.images])
                    if repaired: job.warnings.append(f'Đã tải bổ sung {repaired} ảnh cho chương {fmt_num(chapter.number)}; bản dịch được giữ nguyên.')
                    remaining=self.store.get_chapter(job.series_id,existing_cid).pending_images
                    if remaining: job.warnings.append(f'Chương {fmt_num(chapter.number)} còn {len(remaining)} ảnh chờ tải; có thể nhập lại cùng link để bổ sung.')
                else:
                    job.phase = "saving"
                    pending_images={}
                    image_args=[image.model_dump() for image in page.images]
                    if manga:
                        blocks=await asyncio.to_thread(save_images,self.store,job.series_id,chapter,image_args,allow_missing=False,pending=pending_images)
                    else:
                        blocks=save_images(self.store,job.series_id,chapter,image_args,allow_missing=request.continue_on_image_error,pending=pending_images)
                    if manga:
                        from .manga import pages_from_saved_images
                        names=[b['img'] for b in blocks if isinstance(b,dict)]
                        pages=await asyncio.to_thread(pages_from_saved_images,self.store,job.series_id,names)
                        saved=self.store.create_chapter(job.series_id,chapter.number,chapter.title,[])
                        saved.kind='manga';saved.pages=pages
                    else:
                        saved = self.store.create_chapter(job.series_id, chapter.number, chapter.title, blocks)
                    saved.source_url = url
                    saved.source_next_url = chapter.next_url
                    saved.pending_images = pending_images
                    if pending_images: job.warnings.append(f'Chương {fmt_num(chapter.number)}: đã lưu chữ và giữ vị trí {len(pending_images)} ảnh chưa tải được. Nhập lại cùng link để tải bổ sung, không ghi đè bản dịch.')
                    self.store.save_chapter(job.series_id, saved)
                    known.add(cid)
                    known_urls[url] = cid
                    job.chapter_ids.append(cid)
                    job.created_ids.append(cid)
                    if request.translate and not manga and not any(isinstance(b, str) for b in blocks):
                        job.warnings.append(f'Chương {fmt_num(chapter.number)} chỉ có ảnh minh họa, không có chữ để dịch.')
                    elif request.translate:
                        if manga:
                            from .manga import ocr_pages
                            job.phase='manga_ocr';job.message=f'Đang đọc chữ trong {len(saved.pages)} trang manga.'
                            job.chunk_done=0;job.chunk_total=len(saved.pages)
                            await ocr_pages(self.store,job.series_id,cid,list(range(len(saved.pages))),False,job)
                            if job.errors:raise BadRequest('Có trang chưa OCR được. Ảnh đã lưu; thử OCR lại trang lỗi trước khi dịch.')
                        job.phase = "translating"
                        job.message = f"Đang dịch chương {fmt_num(chapter.number)} vừa nhập."
                        job.chunk_done = job.chunk_total = 0
                        def progress(done, total):
                            job.chunk_done, job.chunk_total = done, total
                        usage = await translate_chapter(self.store, job.series_id, cid, on_chunk=progress,
                                                        should_stop=lambda: job.cancel_requested)
                        job.input_tokens += usage.input_tokens
                        job.output_tokens += usage.output_tokens
                        job.cached_tokens += usage.cached_tokens
                        job.calls += usage.calls
                        job.new_terms += usage.new_terms
                        job.characters += usage.characters
                        if self.store.get_chapter(job.series_id, cid).status != "done":
                            raise BadRequest("Chương vừa nhập còn đoạn chưa dịch được. Đã dừng để bạn kiểm tra và dịch tiếp.")
                job.chapters_done += 1
                job.next_url = chapter.next_url
                if job.chapters_done >= request.count:
                    break
                if not chapter.next_url:
                    job.warnings.append("Không tìm thấy liên kết chương tiếp. Đã lấy đến chương cuối tìm được; nếu còn chương, kiểm tra nút chương tiếp trong phần tùy chỉnh.")
                    break
            job.phase = "finished"
            job.message = f"Đã nhập {len(job.created_ids)} chương mới, bỏ qua {len(job.skipped_ids)} chương đã có."
            job.status = "done"
        except Cancelled:
            job.status = "cancelled"
            job.message = "Đã dừng. Các chương nhập và dịch trước đó vẫn được giữ."
        except Exception as e:
            job.errors.append(str(e) or type(e).__name__)
            job.status = "error"
        finally:
            self._web_sessions.pop(job.id, None)

    def start_graph(self, sid: str, chapter_ids: list[str]) -> Job:
        """Quét các chương đã dịch để dựng/cập nhật đồ thị tri thức (chạy nền như một tác vụ dịch)."""
        if self.active_for(sid):
            raise RuntimeError("Bộ truyện này đang có một tác vụ chạy. Hãy đợi hoặc hủy nó trước.")
        job = Job(id=uuid.uuid4().hex[:10], series_id=sid, chapter_ids=chapter_ids, kind="graph")
        self.jobs[job.id] = job
        self._tasks[job.id] = self._schedule(job,self._run_graph(job))
        return job

    async def _run_graph(self, job: Job) -> None:
        from .graph import build_graph

        job.status = "running"
        usage = Usage()

        def on_progress(done: int, total: int, current: str, job=job) -> None:
            job.chunk_done, job.chunk_total, job.current = done, total, current
            job.chapters_done = sum(1 for c in job.chapter_ids if current and float(c) < float(current))

        try:
            await build_graph(self.store, job.series_id, job.chapter_ids, on_progress=on_progress,
                              should_stop=lambda: job.cancel_requested, usage=usage)
            job.chapters_done = len(job.chapter_ids)
            job.status = "done"
        except Cancelled:
            job.status = "cancelled"
        except Exception as e:
            log.exception("Lỗi dựng đồ thị")
            job.errors.append(str(e) or type(e).__name__)
            job.status = "error"
        finally:
            job.current = ""
            job.input_tokens, job.output_tokens = usage.input_tokens, usage.output_tokens
            job.cached_tokens, job.calls = usage.cached_tokens, usage.calls

    async def _run(self, job: Job) -> None:
        job.status = "running"
        try:
            for cid in job.chapter_ids:
                if job.cancel_requested:
                    raise Cancelled()
                job.current = cid
                job.chunk_done = job.chunk_total = 0

                def on_chunk(done: int, total: int, job=job) -> None:
                    job.chunk_done, job.chunk_total = done, total

                try:
                    usage = await translate_chapter(
                        self.store,
                        job.series_id,
                        cid,
                        force=job.force,
                        keep_edited=job.keep_edited,
                        polish=job.polish,
                        repair_only=job.repair_only,
                        propose_only=job.propose_only,
                        on_chunk=on_chunk,
                        should_stop=lambda: job.cancel_requested,
                    )
                    job.input_tokens += usage.input_tokens
                    job.output_tokens += usage.output_tokens
                    job.cached_tokens += usage.cached_tokens
                    job.calls += usage.calls
                    job.new_terms += usage.new_terms
                    job.characters += usage.characters
                    if not job.repair_only and not job.propose_only:
                        saved = self.store.get_chapter(job.series_id,cid)
                        if saved.status=='partial':
                            job.errors.append(f'Chương {saved.number} còn đoạn chưa dịch. Bản đã dịch được giữ lại.')
                    job.term_issues_before += usage.term_issues_before
                    job.term_issues_fixed += usage.term_issues_fixed
                    job.term_issues_remaining += usage.term_issues_remaining
                    job.context_reviewed += usage.context_reviewed
                    job.context_kept += usage.context_kept
                    job.context_uncertain += usage.context_uncertain
                    job.context_failed += usage.context_failed
                except Cancelled:
                    raise
                except ProviderError as e:
                    # lỗi provider (key sai, hết hạn mức...) sẽ lặp lại ở mọi chương → dừng cả job
                    job.errors.append(f"Chương {fmt_num(float(cid))}: {e}")
                    raise
                except Exception as e:  # lỗi riêng một chương → ghi nhận, tiếp tục chương sau
                    log.exception("Lỗi dịch chương %s", cid)
                    job.errors.append(f"Chương {fmt_num(float(cid))}: {e}")
                job.chapters_done += 1
            job.status = "error" if job.errors else "done"
        except Cancelled:
            job.status = "cancelled"
        except Exception:
            job.status = "error"
        finally:
            job.current = ""
