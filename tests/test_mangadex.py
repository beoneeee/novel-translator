"""MangaDex giả hoàn toàn bằng MockTransport; không có truy cập mạng thật."""
import asyncio
from contextlib import asynccontextmanager
import io
import json
from pathlib import Path
import time

import httpx
from PIL import Image
import pytest

from app.mangadex import MangaDexClient,PreviewRequest,ImportRequest,RateLimiter,source_link,choose_releases,preview
from app.storage import Store,BadRequest
from app.models import SeriesConfig
from app.jobs import JobManager


def uid(n):return f'{n:08x}-0000-4000-8000-{n:012x}'
MANGA=uid(100)
GROUP=uid(200)


class NoLimit:
    async def acquire(self,*a,**kw):pass


def image_bytes(n=1):
    out=io.BytesIO();Image.new('RGB',(400,600),(n%255,100,180)).save(out,format='JPEG');return out.getvalue()


def release(n,chapter=None,*,group=GROUP,date='2025-01-01T00:00:00Z',pages=2,external=None):
    return {'id':uid(n),'type':'chapter','attributes':{'chapter':str(chapter if chapter is not None else n),'title':f'Fixture {n}',
        'volume':'1','pages':pages,'externalUrl':external,'publishAt':date},
        'relationships':[{'type':'manga','id':MANGA},{'type':'scanlation_group','id':group,'attributes':{'name':'Alpha' if group==GROUP else 'Beta'}}]}


def fixture_handler(request):
    path=request.url.path
    if path==f'/manga/{MANGA}':return httpx.Response(200,json={'result':'ok','data':{'attributes':{'title':{'en':'Synthetic MangaDex'},'originalLanguage':'ja','availableTranslatedLanguages':['en','ja','vi']}}})
    if path.startswith('/chapter/'):
        return httpx.Response(200,json={'result':'ok','data':release(int(path.rsplit('-',1)[-1],16))})
    if path==f'/manga/{MANGA}/feed':
        lang=request.url.params.get('translatedLanguage[]');rows=[release(1),release(2),release(3,external='https://publisher.example.org/3')]
        if lang=='vi':rows=[release(22,2)]
        return httpx.Response(200,json={'result':'ok','data':rows,'total':len(rows)})
    if path.startswith('/at-home/server/'):
        n=int(path.rsplit('-',1)[-1],16)
        return httpx.Response(200,json={'result':'ok','baseUrl':'https://uploads.mangadex.org',
            'chapter':{'hash':f'{n:032x}','data':['1.jpg','2.jpg'],'dataSaver':['small1.jpg','small2.jpg']}})
    if path.startswith(('/data/','/data-saver/')):
        n=int(path.split('/')[2],16);return httpx.Response(200,content=image_bytes(n),headers={'content-type':'image/jpeg'})
    if path=='/report':return httpx.Response(200,json={})
    return httpx.Response(404,json={'result':'error'})


def fake_client(handler=fixture_handler,**kwargs):
    return MangaDexClient(transport=httpx.MockTransport(handler),limiter=NoLimit(),**kwargs)


def book(tmp_path):
    store=Store(tmp_path)
    cfg=store.create_series(SeriesConfig(title='MangaDex fixture',content_type='manga',provider='mock',
        use_summary=False,detect_new_terms=False,auto_repair_terms=False,track_characters=False))
    return store,cfg


@pytest.mark.parametrize('kind',['title','chapter'])
def test_links(kind):
    assert source_link(f'https://mangadex.org/{kind}/{MANGA}/slug')==(kind,MANGA)


@pytest.mark.parametrize('url',[f'https://evil.example.org/title/{MANGA}',f'https://mangadex.org.evil.org/title/{MANGA}',
    'https://mangadex.org/title/not-uuid',f'http://mangadex.org/title/{MANGA}',f'https://user:pass@mangadex.org/title/{MANGA}'])
def test_bad_links(url):
    with pytest.raises(BadRequest):source_link(url)


def test_preview_labels_start_chapter_and_duplicate_groups(tmp_path):
    store,cfg=book(tmp_path);store.create_chapter(cfg.id,1,'Existing',[])
    async def run():
        async with fake_client() as client:return await preview(store,cfg.id,PreviewRequest(url=f'https://mangadex.org/chapter/{uid(2)}'),client)
    result=asyncio.run(run());rows=result['chapters']
    assert result['manga']['title']=='Synthetic MangaDex' and rows[0]['existing'] and rows[0]['before_start']
    assert rows[1]['vietnamese'] and not rows[1]['disabled']
    assert rows[2]['external'] and rows[2]['disabled']
    a={**rows[0],'id':uid(8),'existing':False,'group_ids':[GROUP],'publish_at':'2025'}
    b={**a,'id':uid(9),'group_ids':[uid(201)],'group':'Beta','publish_at':'2026'}
    assert choose_releases([a,b])[0]['id']==uid(9)
    assert choose_releases([b,a],GROUP)[0]['id']==uid(8)


def test_feed_pagination_and_rating_filters():
    offsets=[]
    def handler(r):
        assert r.url.params.get_list('contentRating[]')==['safe','suggestive','erotica']
        offsets.append(int(r.url.params['offset']))
        return httpx.Response(200,json={'data':[release(offsets[-1]+1)],'total':3})
    async def run():
        async with fake_client(handler) as c:return await c.chapter_feed(MANGA,'en')
    assert len(asyncio.run(run()))==3 and offsets==[0,1,2]


def test_retry_after_and_global_home_rate_limits(monkeypatch):
    delays=[];calls=[]
    async def wait(delay):delays.append(delay)
    def handler(r):
        calls.append(r)
        assert r.headers['user-agent']=='NovelTranslator/0.1 (personal use)'
        if len(calls)<3:return httpx.Response(429,headers={'X-RateLimit-Retry-After':'1002'} if len(calls)==1 else {'Retry-After':'3'})
        return httpx.Response(200,json={'result':'ok'})
    monkeypatch.setattr('app.mangadex.time.time',lambda:1000)
    async def run():
        async with fake_client(handler,wait=wait) as c:await c.get('/ping')
        clock=[0.];limiter=RateLimiter(clock=lambda:clock[0])
        async def advance(delay):clock[0]+=delay
        await limiter.acquire(True,advance);await limiter.acquire(False,advance);assert clock[0]>=.4
        await limiter.acquire(True,advance);assert clock[0]>=2.1
    asyncio.run(run());assert delays==[2,3] and len(calls)==3


def test_failed_image_refreshes_at_home_and_reports_node():
    homes=[];reports=[]
    def handler(r):
        if r.url.path.startswith('/at-home/'):
            homes.append(r)
            return httpx.Response(200,json={'baseUrl':'https://stale.example.org' if len(homes)==1 else 'https://fresh.example.org',
                'chapter':{'hash':'a'*32,'data':['1.jpg'],'dataSaver':['1-small.jpg']}})
        if r.url.host=='api.mangadex.network':reports.append(json.loads(r.content));return httpx.Response(200)
        if r.url.host=='stale.example.org':return httpx.Response(403)
        return httpx.Response(200,content=image_bytes(),headers={'content-type':'text/plain','x-cache':'HIT'})
    async def wait(seconds):pass
    async def run():
        async with fake_client(handler,wait=wait) as c:
            async with c.chapter_files(uid(1),True) as files:
                assert files[0][0].read_bytes()==image_bytes() and files[0][1]=='jpg'
                assert 'data-saver' in reports[-1]['url']
    asyncio.run(run());assert len(homes)==2 and [r['success'] for r in reports]==[False,True]


def test_import_rerun_ocr_translation_and_skip_external(tmp_path):
    store,cfg=book(tmp_path)
    async def run():
        jobs=JobManager(store);jobs.mangadex_client_factory=lambda **kw:fake_client(**kw)
        request=ImportRequest(url=f'https://mangadex.org/title/{MANGA}',lang='ja',chapter_ids=[uid(1),uid(2),uid(3)],translate=True)
        j=jobs.start_mangadex(cfg.id,request);await jobs._tasks[j.id]
        assert j.status=='done',j.errors
        assert len(j.created_ids)==2 and j.warnings and j.calls>=8
        again=jobs.start_mangadex(cfg.id,request);await jobs._tasks[again.id]
        assert again.status=='done' and not again.created_ids and len(again.skipped_ids)==2
    asyncio.run(run());chapters=store.list_chapters(cfg.id)
    assert len(chapters)==2 and all(c.status=='done' for c in chapters)
    ch=store.get_chapter(cfg.id,chapters[0].id)
    assert ch.source_url.endswith(uid(1)) and ch.source_credit=='MangaDex · Alpha'
    assert store.get_series(cfg.id).source_lang=='ja'


def test_cancellation_keeps_completed_chapter(tmp_path):
    store,cfg=book(tmp_path);job=[None]
    def handler(r):
        if r.url.path.endswith('/'+uid(2)) and '/at-home/' in r.url.path:job[0].cancel_requested=True
        return fixture_handler(r)
    async def run():
        jobs=JobManager(store);jobs.mangadex_client_factory=lambda **kw:fake_client(handler,**kw)
        job[0]=jobs.start_mangadex(cfg.id,ImportRequest(url=f'https://mangadex.org/title/{MANGA}',chapter_ids=[uid(1),uid(2)]))
        await jobs._tasks[job[0].id]
        assert job[0].status=='cancelled'
    asyncio.run(run());assert [c.number for c in store.list_chapters(cfg.id)]==[1]


def test_invalid_image_and_wrong_membership_leave_library_unchanged(tmp_path):
    store,cfg=book(tmp_path)
    def handler(r):
        if '/data/' in r.url.path:return httpx.Response(200,text='<html>Blocked</html>')
        return fixture_handler(r)
    async def wait(seconds):pass
    async def run():
        jobs=JobManager(store);jobs.mangadex_client_factory=lambda **kw:fake_client(handler,wait=wait,**kw)
        for cid in [uid(1),uid(99)]:
            j=jobs.start_mangadex(cfg.id,ImportRequest(url=f'https://mangadex.org/title/{MANGA}',chapter_ids=[cid]));await jobs._tasks[j.id]
            assert j.status=='error'
    asyncio.run(run());assert not store.list_chapters(cfg.id)


def test_private_redirect_is_rejected():
    def handler(r):return httpx.Response(302,headers={'location':'https://127.0.0.1/private'})
    async def run():
        async with fake_client(handler) as c:
            with pytest.raises(BadRequest):await c.image('https://uploads.mangadex.org/page.jpg')
    asyncio.run(run())


def test_oneshot_decimal_and_zero_pages(tmp_path):
    store,cfg=book(tmp_path)
    def handler(r):
        if r.url.path.endswith('/feed'):
            one=release(4);one['attributes']['chapter']=None
            rows=[] if r.url.params.get('translatedLanguage[]')=='vi' else [one,release(5,'10.5'),release(6,pages=0)]
            return httpx.Response(200,json={'data':rows,'total':len(rows)})
        return fixture_handler(r)
    async def run():
        jobs=JobManager(store);jobs.mangadex_client_factory=lambda **kw:fake_client(handler,**kw)
        request=ImportRequest(url=f'https://mangadex.org/title/{MANGA}',chapter_ids=[uid(4),uid(5),uid(6)])
        job=jobs.start_mangadex(cfg.id,request);await jobs._tasks[job.id]
        assert job.status=='done' and len(job.warnings)==2,job.errors
        again=jobs.start_mangadex(cfg.id,request);await jobs._tasks[again.id]
        assert again.status=='done' and not again.created_ids
    asyncio.run(run());assert [c.number for c in store.list_chapters(cfg.id)]==[10.5,11]


def test_rate_limit_retry_is_bounded():
    calls=[]
    def handler(r):calls.append(r);return httpx.Response(429,headers={'Retry-After':'0'})
    async def wait(seconds):pass
    async def run():
        async with fake_client(handler,wait=wait) as client:
            with pytest.raises(BadRequest,match='429'):await client.get('/ping')
    asyncio.run(run());assert len(calls)==4


def test_production_image_path_checks_dns_destination(monkeypatch):
    checked=[];requests=[]
    async def forbidden(url):checked.append(url);raise BadRequest('Private DNS destination')
    monkeypatch.setattr('app.mangadex._check_public_destination',forbidden)
    def handler(r):requests.append(r);return httpx.Response(200,content=image_bytes())
    async def run():
        async with fake_client(handler) as client:
            # Giữ MockTransport để không gọi mạng, nhưng bật nhánh DNS của môi trường thật.
            client.transport=None
            with pytest.raises(BadRequest,match='Private DNS'):await client.image('https://uploads.mangadex.org/page.jpg')
    asyncio.run(run());assert checked==['https://uploads.mangadex.org/page.jpg'] and not requests


@pytest.mark.parametrize('host',['mangafire.to','atsu.moe'])
def test_profile_sources_never_use_server_image_relay(host,monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from tests.test_web_import import pending,finished,BRIDGE
    async def forbidden(*a,**kw):raise AssertionError('Server must not fetch this source')
    monkeypatch.setattr('app.web_import.download_image',forbidden)
    with TestClient(app) as client:
        sid=client.post('/api/series',json={'title':'Browser-only source','content_type':'manga'}).json()['id']
        job=client.post(f'/api/series/{sid}/web-import',json={'url':f'https://{host}/read/chapter','count':1}).json()
        session=pending(client)
        result=client.post(f'/api/web-import/bridge/{job["id"]}/image',json={'url':'https://cdn.example.org/page.jpg'},
            headers={**BRIDGE,'X-Import-Token':session['token']})
        assert result.status_code==400 and 'Chrome' in result.json()['detail']
        client.post(f'/api/jobs/{job["id"]}/cancel');finished(client,job['id'])


def test_extension_copies_and_zip_match_source():
    import zipfile
    root=Path(__file__).resolve().parents[1]
    with zipfile.ZipFile(root/'static/novel-importer-extension.zip') as archive:
        for path in (root/'browser-extension').rglob('*'):
            if not path.is_file():continue
            relative=path.relative_to(root/'browser-extension')
            for copy in [root/'static/novel-translator-importer',root/'static/novel-importer-extension/novel-translator-importer']:
                assert (copy/relative).read_bytes()==path.read_bytes(),str(copy/relative)
            assert archive.read('novel-translator-importer/'+relative.as_posix())==path.read_bytes()


def test_only_api_requests_consume_limiter_for_ten_pages():
    counts=[];nodes=[];reports=[];waits=[]
    class Counter:
        async def acquire(self,*args):counts.append(args)
    async def wait(seconds):waits.append(seconds)
    def handler(r):
        if r.url.path.startswith('/at-home/'):
            return httpx.Response(200,json={'baseUrl':'https://node.example.org','chapter':{'hash':'a'*32,'data':[f'{n}.jpg' for n in range(10)]}})
        if r.url.host=='api.mangadex.network':reports.append(r);return httpx.Response(200)
        nodes.append(r);return httpx.Response(200,content=image_bytes())
    async def run():
        async with MangaDexClient(transport=httpx.MockTransport(handler),limiter=Counter(),wait=wait) as client:
            async with client.chapter_files(uid(1)) as files:assert len(files)==10
    asyncio.run(run());assert len(counts)==1 and len(nodes)==len(reports)==10 and waits==[.1]*9


def test_local_chapters_uses_metadata_and_is_computed_once(tmp_path,monkeypatch):
    from app import mangadex
    store,cfg=book(tmp_path);old=store.create_chapter(cfg.id,99,'Existing',[]);old.source_url='https://mangadex.org/chapter/'+uid(99);store.save_chapter(cfg.id,old)
    original_get=store.get_chapter
    def forbidden_get(sid,cid):raise AssertionError('Metadata must contain source_url')
    monkeypatch.setattr(store,'get_chapter',forbidden_get)
    assert mangadex.local_chapters(store,cfg.id)==({'99'},{uid(99)})
    monkeypatch.setattr(store,'get_chapter',original_get)
    calls=[];original=mangadex.local_chapters
    def count(*args):calls.append(args);return original(*args)
    monkeypatch.setattr(mangadex,'local_chapters',count)
    async def run():
        manager=JobManager(store);manager.mangadex_client_factory=lambda **kw:fake_client(**kw)
        job=manager.start_mangadex(cfg.id,ImportRequest(url=f'https://mangadex.org/title/{MANGA}',chapter_ids=[uid(1),uid(2)]))
        await manager._tasks[job.id];assert job.status=='done',job.errors
    asyncio.run(run());assert len(calls)==1


def test_language_requires_consent_and_keeps_latest_settings(tmp_path):
    store,cfg=book(tmp_path);store.create_chapter(cfg.id,99,'Existing',[])
    def handler(r):
        if r.url.path.endswith('/feed'):
            latest=store.get_series(cfg.id);latest.context_notes='Edited during feed';latest.manga_font='Literata';store.save_series(latest)
        return fixture_handler(r)
    async def run():
        manager=JobManager(store);manager.mangadex_client_factory=lambda **kw:fake_client(handler,**kw)
        request=ImportRequest(url=f'https://mangadex.org/title/{MANGA}',chapter_ids=[uid(1)],lang='ja')
        denied=manager.start_mangadex(cfg.id,request);await manager._tasks[denied.id]
        assert denied.status=='error' and 'xác nhận' in denied.errors[0] and store.get_series(cfg.id).source_lang=='en'
        allowed=manager.start_mangadex(cfg.id,request.model_copy(update={'change_language':True}));await manager._tasks[allowed.id]
        assert allowed.status=='done',allowed.errors
    asyncio.run(run());current=store.get_series(cfg.id)
    assert current.source_lang=='ja' and current.context_notes=='Edited during feed' and current.manga_font=='Literata'
