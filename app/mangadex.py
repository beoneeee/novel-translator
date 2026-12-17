"""MangaDex: API chính thức, tải tuần tự và kiểm tra mọi node ảnh công khai."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time
from typing import Literal
from urllib.parse import quote, urlsplit

import httpx
from pydantic import BaseModel, Field, field_validator

from .models import MangaPage, fmt_num
from .storage import BadRequest
from .translator import Cancelled
from .vision import MAX_IMAGE_BYTES, storage_image
from .web_import import public_url, _check_public_destination

UUID_RE=re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$',re.I)
API='https://api.mangadex.org'


def uuid(value):
    if not isinstance(value,str) or not UUID_RE.fullmatch(value):raise BadRequest('ID MangaDex không hợp lệ.')
    return value.lower()


def source_link(value):
    try:
        u=urlsplit(value.strip())
        if u.scheme!='https' or u.hostname!='mangadex.org' or u.port not in (None,443) or u.username or u.password:raise ValueError()
        parts=u.path.strip('/').split('/')
        if len(parts)<2 or parts[0] not in ('title','chapter'):raise ValueError()
        return parts[0],uuid(parts[1])
    except (ValueError,AttributeError):raise BadRequest('Dán link HTTPS bộ truyện hoặc chương trên mangadex.org, có UUID hợp lệ.')


def number(value):
    if value is None or value=='':return None
    try:
        n=Decimal(str(value))
        if not n.is_finite() or not 0<=n<=999999 or n.quantize(Decimal('.01'))!=n:raise ValueError()
        return int(n) if n==int(n) else float(n)
    except (InvalidOperation,ValueError,TypeError):raise BadRequest('Số chương MangaDex không hợp lệ hoặc có hơn hai chữ số thập phân.')


class PreviewRequest(BaseModel):
    url:str=Field(max_length=2000)
    lang:Literal['en','ja','zh','zh-hk','ko']='en'
    group:str=Field(default='',max_length=200)
    allow_pornographic:bool=False


class ImportRequest(PreviewRequest):
    chapter_ids:list[str]=Field(min_length=1,max_length=200)
    data_saver:bool=False
    ocr:bool=False
    translate:bool=False
    change_language:bool=False

    @field_validator('chapter_ids')
    @classmethod
    def ids(cls,values):
        try:return list(dict.fromkeys(uuid(value) for value in values))
        except BadRequest as error:raise ValueError(str(error)) from error


def stopped(check):
    if check and check():raise Cancelled()


async def pause(seconds,check=None):
    end=time.monotonic()+max(0,seconds)
    while time.monotonic()<end:
        stopped(check)
        await asyncio.sleep(min(.25,end-time.monotonic()))
    stopped(check)


class RateLimiter:
    """Một hạn mức chung cho mọi client trong tiến trình, dưới 3 request/s."""
    def __init__(self,*,clock=time.monotonic):
        self.clock=clock;self.next_request=0.;self.next_home=0.;self.lock=asyncio.Lock()

    async def acquire(self,home=False,wait=pause):
        async with self.lock:
            delay=max(self.next_request,self.next_home if home else 0)-self.clock()
            if delay>0:await wait(delay)
            now=self.clock();self.next_request=now+.4
            if home:self.next_home=now+2.1


LIMITER=RateLimiter()


def retry_delay(headers,attempt):
    value=headers.get('X-RateLimit-Retry-After')
    try:
        if value is not None:delay=max(0,float(value)-time.time())
        else:
            value=headers.get('Retry-After','')
            try:delay=max(0,float(value))
            except ValueError:delay=max(0,parsedate_to_datetime(value).timestamp()-time.time())
        if not 0<=delay<=3600:raise BadRequest('MangaDex yêu cầu chờ hơn một giờ; hãy thử lại sau.')
        return delay
    except (TypeError,ValueError,OverflowError):return min(2**attempt,30)


class MangaDexClient:
    def __init__(self,*,transport=None,limiter=None,wait=None,should_stop=None):
        self.transport=transport;self.limiter=limiter or LIMITER;self.should_stop=should_stop
        self.wait=wait or (lambda seconds:pause(seconds,self.should_stop))
        self.http=httpx.AsyncClient(transport=transport,trust_env=False,timeout=20,follow_redirects=False,
            headers={'User-Agent':'NovelTranslator/0.1 (personal use)','Accept':'application/json'})

    async def __aenter__(self):return self
    async def __aexit__(self,*exc):await self.http.aclose()

    async def get(self,path,params=None):
        for attempt in range(4):
            stopped(self.should_stop)
            await self.limiter.acquire(path.startswith('/at-home/'),self.wait)
            try:response=await self.http.get(API+path,params=params)
            except httpx.HTTPError as error:raise BadRequest(f'Không kết nối được MangaDex: {type(error).__name__}.') from error
            if response.status_code==429 and attempt<3:
                await self.wait(retry_delay(response.headers,attempt));continue
            if response.status_code!=200:raise BadRequest(f'MangaDex trả HTTP {response.status_code}; hãy đợi rồi thử lại.')
            try:body=response.json()
            except ValueError:raise BadRequest('MangaDex chưa trả dữ liệu JSON hợp lệ.')
            if not isinstance(body,dict) or body.get('result')=='error':raise BadRequest('MangaDex báo lỗi dữ liệu.')
            return body

    async def manga_info(self,manga_id):
        raw=(await self.get('/manga/'+uuid(manga_id))).get('data',{})
        attrs=raw.get('attributes',{});titles=attrs.get('title') or {}
        return {'id':manga_id,'title':titles.get('en') or titles.get('ja-ro') or next(iter(titles.values()),'MangaDex'),
            'original_language':attrs.get('originalLanguage',''), 'languages':attrs.get('availableTranslatedLanguages') or []}

    async def chapter_info(self,chapter_id):
        data=(await self.get('/chapter/'+uuid(chapter_id))).get('data',{})
        manga=next((r.get('id') for r in data.get('relationships',[]) if r.get('type')=='manga'),None)
        if not manga:raise BadRequest('Không tìm thấy bộ truyện của chương MangaDex này.')
        return uuid(manga),data

    async def resolve(self,url):
        kind,identifier=source_link(url)
        if kind=='chapter':return (await self.chapter_info(identifier))[0],identifier
        return identifier,None

    async def chapter_feed(self,manga_id,lang,allow_pornographic=False):
        result=[];offset=0
        while True:
            if offset>=10000:raise BadRequest('Feed vượt giới hạn 10.000 bản chương của MangaDex; chưa thể lấy đủ danh sách này.')
            params=[('translatedLanguage[]',lang),('order[chapter]','asc'),('limit','500'),('offset',str(offset)),('includes[]','scanlation_group')]
            params += [('contentRating[]',rating) for rating in ['safe','suggestive','erotica']+(['pornographic'] if allow_pornographic else [])]
            body=await self.get('/manga/'+uuid(manga_id)+'/feed',params)
            rows=body.get('data',[])
            if not isinstance(rows,list):raise BadRequest('Danh sách chương MangaDex không hợp lệ.')
            for row in rows:
                attrs=row.get('attributes',{});groups=[r for r in row.get('relationships',[]) if r.get('type')=='scanlation_group']
                try:n=number(attrs.get('chapter'));invalid=False
                except BadRequest:n=None;invalid=True
                result.append({'id':uuid(row.get('id')),'chapter':attrs.get('chapter'),'number':n,'volume':attrs.get('volume'),
                    'title':attrs.get('title') or '', 'pages':int(attrs.get('pages') or 0),
                    'group':', '.join(g.get('attributes',{}).get('name',g['id']) for g in groups) or 'Không ghi nhóm',
                    'group_ids':[g['id'] for g in groups],'external_url':attrs.get('externalUrl') or '',
                    'publish_at':attrs.get('publishAt') or '', 'unsupported_number':invalid})
            offset+=len(rows)
            if not rows or offset>=int(body.get('total',offset)):break
        return result

    async def vietnamese_chapters(self,manga_id,allow_pornographic=False):
        return {fmt_num(c['number']) for c in await self.chapter_feed(manga_id,'vi',allow_pornographic)
            if c['number'] is not None and not c['external_url'] and c['pages']>0}

    async def chapter_pages(self,chapter_id,data_saver=False):
        body=await self.get('/at-home/server/'+uuid(chapter_id))
        base=public_url(body.get('baseUrl','')).rstrip('/')
        if urlsplit(base).scheme!='https':raise BadRequest('Node ảnh MangaDex phải dùng HTTPS.')
        chapter=body.get('chapter',{});digest=chapter.get('hash','')
        names=chapter.get('dataSaver' if data_saver else 'data',[])
        if not re.fullmatch(r'[a-fA-F0-9]{32}',digest) or not isinstance(names,list) or not 1<=len(names)<=500:
            raise BadRequest('MangaDex chưa trả danh sách ảnh hợp lệ (1–500 trang).')
        if any(not isinstance(n,str) or not re.fullmatch(r'[A-Za-z0-9_.-]+',n) or n in ('.','..') for n in names):
            raise BadRequest('Tên ảnh MangaDex không hợp lệ.')
        quality='data-saver' if data_saver else 'data'
        return {'hash':digest,'urls':[public_url(f'{base}/{quality}/{digest}/{quote(n)}') for n in names],'at':time.monotonic()}

    async def report(self,url,success,cached,size,started):
        host=urlsplit(url).hostname
        if host=='mangadex.org' or host.endswith('.mangadex.org'):return
        try:
            await self.http.post('https://api.mangadex.network/report',json={'url':url,'success':success,'cached':cached,
                'bytes':size,'duration':max(0,round((time.monotonic()-started)*1000))})
        except httpx.HTTPError:pass  # Báo lỗi node không làm mất chương tải thành công.

    async def image(self,url):
        original=public_url(url);current=original;started=time.monotonic();cached=False;size=0;success=False
        try:
            for _ in range(4):
                stopped(self.should_stop)
                if self.transport is None:await _check_public_destination(current)
                async with self.http.stream('GET',current,headers={'Accept':'image/*'}) as response:
                    if response.is_redirect:
                        location=response.headers.get('location')
                        if not location:raise BadRequest('Node ảnh chuyển hướng không hợp lệ.')
                        from urllib.parse import urljoin
                        current=public_url(urljoin(current,location))
                        if urlsplit(current).scheme!='https':raise BadRequest('Ảnh MangaDex chuyển hướng sang HTTP không an toàn.')
                        continue
                    if response.status_code!=200:raise BadRequest(f'Không tải được trang manga (HTTP {response.status_code}).')
                    length=response.headers.get('content-length','')
                    if length.isdigit() and int(length)>MAX_IMAGE_BYTES:raise BadRequest('Ảnh MangaDex vượt 30 MB.')
                    data=bytearray();cached=response.headers.get('x-cache','').startswith('HIT')
                    async for block in response.aiter_bytes():
                        stopped(self.should_stop);data.extend(block);size=len(data)
                        if size>MAX_IMAGE_BYTES:raise BadRequest('Ảnh MangaDex vượt 30 MB.')
                    try:validated=await asyncio.to_thread(storage_image,bytes(data))
                    except Exception as error:raise BadRequest(f'Node MangaDex trả ảnh không hợp lệ: {error}') from error
                    if min(validated[2:])<200:raise BadRequest('Ảnh trang MangaDex nhỏ hơn 200 px; chưa lưu chương.')
                    success=True;return validated
            raise BadRequest('Node ảnh chuyển hướng quá nhiều lần.')
        except httpx.HTTPError as error:raise BadRequest(f'Lỗi kết nối node ảnh MangaDex: {type(error).__name__}.') from error
        finally:
            if not (self.should_stop and self.should_stop()):await self.report(original,success,cached,size,started)

    @asynccontextmanager
    async def chapter_files(self,chapter_id,data_saver=False,on_page=None):
        directory=TemporaryDirectory(prefix='nt-mangadex-')
        try:
            manifest=await self.chapter_pages(chapter_id,data_saver);files=[];total=0
            for index in range(len(manifest['urls'])):
                if index:await self.wait(.1)  # Lịch sự với node, không dùng hạn mức api.mangadex.org.
                for attempt in range(3):
                    stopped(self.should_stop)
                    if attempt or time.monotonic()-manifest['at']>14*60:
                        fresh=await self.chapter_pages(chapter_id,data_saver)
                        if fresh['hash']!=manifest['hash'] or len(fresh['urls'])!=len(manifest['urls']):raise BadRequest('Nội dung chương MangaDex thay đổi trong lúc tải; hãy tải lại chương này.')
                        manifest=fresh
                    try:
                        raw,ext,width,height=await self.image(manifest['urls'][index]);break
                    except BadRequest:
                        if attempt==2:raise
                        await self.wait(attempt+1)
                total+=len(raw)
                if total>1024*1024*1024:raise BadRequest('Tổng ảnh chương MangaDex vượt 1 GB.')
                path=Path(directory.name)/f'{index:04d}.{ext}'
                await asyncio.to_thread(path.write_bytes,raw);files.append((path,ext,width,height))
                if on_page:on_page(index+1,len(manifest['urls']))
            stopped(self.should_stop)
            yield files
        finally:await asyncio.to_thread(directory.cleanup)


def choose_releases(chapters,preferred=''):
    selected={};unnumbered=[]
    def rank(c):return (not c['external_url'] and c['pages']>0,bool(preferred and (preferred in c['group_ids'] or preferred.casefold() in c['group'].casefold())),c['publish_at'],c['id'])
    for chapter in chapters:
        if chapter['number'] is None:
            unnumbered.append(chapter);continue
        key=fmt_num(chapter['number'])
        if key not in selected or rank(chapter)>rank(selected[key]):selected[key]=chapter
    return sorted(selected.values(),key=lambda c:c['number'])+sorted(unnumbered,key=lambda c:(c['publish_at'],c['id']))


def require_manga(store,sid):
    cfg=store.get_series(sid)
    if cfg.content_type!='manga':raise BadRequest('Chọn bộ truyện loại Manga để nhập từ MangaDex.')
    return cfg


def local_chapters(store,sid):
    numbers=set();urls=set()
    for meta in store.list_chapters(sid):
        numbers.add(fmt_num(meta.number));url=meta.source_url
        if url:
            try:
                kind,identifier=source_link(url)
                if kind=='chapter':urls.add(identifier)
            except BadRequest:pass
    return numbers,urls


async def preview(store,sid,request,client):
    require_manga(store,sid)
    manga_id,start=await client.resolve(request.url)
    info=await client.manga_info(manga_id)
    all_chapters=await client.chapter_feed(manga_id,request.lang,request.allow_pornographic)
    vietnamese=await client.vietnamese_chapters(manga_id,request.allow_pornographic)
    numbers,urls=await asyncio.to_thread(local_chapters,store,sid)
    chapters=choose_releases(all_chapters,request.group)
    start_number=next((c['number'] for c in all_chapters if c['id']==start),None)
    for chapter in chapters:
        n=chapter['number'];chapter['existing']=chapter['id'] in urls or n is not None and fmt_num(n) in numbers
        chapter['vietnamese']=n is not None and fmt_num(n) in vietnamese
        chapter['external']=bool(chapter['external_url'] or chapter['pages']<=0)
        chapter['disabled']=chapter['existing'] or chapter['external'] or chapter['unsupported_number'] or chapter['pages']>500
        chapter['before_start']=bool(start_number is not None and n is not None and n<start_number)
    return {'manga':info,'chapters':chapters,'start_chapter':start,'lang':request.lang,
        'groups':sorted({(group,c['group']) for c in all_chapters for group in c['group_ids']})}


def save_download(store,sid,release,files):
    n=release['number'] if release['number'] is not None else store.next_chapter_number(sid)
    # Chỉ ghi sau khi đã tải/kiểm tra đầy đủ mọi trang.
    pages=[MangaPage(image=store.save_image(sid,path.read_bytes(),ext),width=w,height=h) for path,ext,w,h in files]
    chapter=store.create_chapter(sid,n,release['title'] or f'Chapter {fmt_num(n)}',[])
    try:
        chapter.kind='manga';chapter.pages=pages;chapter.source_url='https://mangadex.org/chapter/'+release['id']
        chapter.source_credit='MangaDex · '+release['group']
        store.save_chapter(sid,chapter);return chapter
    except Exception:
        store.delete_chapter(sid,chapter.id);raise


async def run_import(store,job,request,client):
    from .manga import ocr_pages
    from .translator import translate_chapter
    cfg=await asyncio.to_thread(require_manga,store,job.series_id)
    numbers,urls=await asyncio.to_thread(local_chapters,store,job.series_id)
    target_lang='zh' if request.lang=='zh-hk' else request.lang
    if numbers and cfg.source_lang!=target_lang and not request.change_language:
        raise BadRequest('Ngôn ngữ nguồn khác cấu hình bộ truyện. Cần xác nhận đổi ngôn ngữ trước khi nhập.')
    manga_id,_=await client.resolve(request.url)
    feed=await client.chapter_feed(manga_id,request.lang,request.allow_pornographic)
    by_id={c['id']:c for c in feed}
    if any(identifier not in by_id for identifier in request.chapter_ids):raise BadRequest('Có chương không thuộc bộ/ngôn ngữ đã chọn; hãy xem lại danh sách.')
    selected=choose_releases([by_id[cid] for cid in request.chapter_ids],request.group)
    job.requested_count=len(selected)
    def update_language():
        # Đọc cấu hình mới nhất ngay khi lưu, chỉ thay trường ngôn ngữ.
        current=require_manga(store,job.series_id)
        if current.source_lang!=target_lang:
            if numbers and not request.change_language:raise BadRequest('Ngôn ngữ nguồn đã đổi; cần xác nhận lại trước khi nhập.')
            current.source_lang=target_lang;store.save_series(current)
    await asyncio.to_thread(update_language)
    for release in selected:
        stopped(client.should_stop)
        if release['unsupported_number']:raise BadRequest('Có số chương không hỗ trợ; hãy bỏ chọn chương đó.')
        n=release['number']
        if release['id'] in urls or n is not None and fmt_num(n) in numbers:
            job.skipped_ids.append(release['id']);job.chapters_done+=1;continue
        if release['external_url'] or not 1<=release['pages']<=500:
            job.warnings.append(f'Bỏ qua chương {release["chapter"] or "oneshot"}: link ngoài hoặc không có 1–500 trang ảnh.')
            job.chapters_done+=1;continue
        job.current_url='https://mangadex.org/chapter/'+release['id'];job.phase='downloading';job.message=f'Đang tải chương {release["chapter"] or "oneshot"}.'
        job.chunk_done=0;job.chunk_total=release['pages']
        def progress(done,total):job.chunk_done,job.chunk_total=done,total
        async with client.chapter_files(release['id'],request.data_saver,progress) as files:
            stopped(client.should_stop)
            chapter=await asyncio.to_thread(save_download,store,job.series_id,release,files)
        numbers.add(fmt_num(chapter.number));urls.add(release['id'])
        if n is None:job.warnings.append(f'Chương không ghi số được đánh số {fmt_num(chapter.number)} theo thư viện.')
        job.chapter_ids.append(chapter.id);job.created_ids.append(chapter.id);job.current=chapter.id
        if request.ocr or request.translate:
            job.phase='manga_ocr';job.message='Đang đọc chữ manga.';job.chunk_done=0;job.chunk_total=len(chapter.pages)
            await ocr_pages(store,job.series_id,chapter.id,list(range(len(chapter.pages))),False,job)
            if job.errors:raise BadRequest('Có trang OCR lỗi; ảnh đã lưu, hãy OCR lại trước khi dịch.')
        if request.translate:
            job.phase='translating';job.message='Đang dịch manga.'
            usage=await translate_chapter(store,job.series_id,chapter.id,on_chunk=progress,should_stop=client.should_stop)
            for key in ('input_tokens','output_tokens','cached_tokens','calls','new_terms','characters'):setattr(job,key,getattr(job,key)+getattr(usage,key))
            if store.get_chapter(job.series_id,chapter.id).status!='done':raise BadRequest('Chương còn bóng thoại chưa dịch xong; đã lưu để tiếp tục.')
        job.chapters_done+=1
    job.phase='finished';job.message=f'Đã nhập {len(job.created_ids)} chương MangaDex, bỏ qua {len(job.skipped_ids)} chương đã có.'
