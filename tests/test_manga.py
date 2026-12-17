import asyncio
import base64
import io
import json
import zipfile
import pytest
import httpx
from PIL import Image
from app.vision import prepare_image
from app.providers import get_provider
from app.providers.base import ProviderError
from tests.test_providers import install, KW


def png(width=400,height=600):
    out=io.BytesIO(); Image.new('RGB',(width,height),'white').save(out,format='PNG');return out.getvalue()


def test_vision_resize_and_invalid_input():
    data,mime=prepare_image(png(2000,3000))
    assert mime=='image/jpeg' and Image.open(io.BytesIO(data)).size==(1067,1600)
    with pytest.raises(ProviderError): prepare_image(b'not an image')


@pytest.mark.parametrize('pid,key',[('gemini','GEMINI_API_KEY'),('claude','ANTHROPIC_API_KEY'),('openai','OPENAI_API_KEY'),('ollama','OLLAMA_UNUSED')])
def test_provider_image_payload(pid,key,monkeypatch):
    monkeypatch.setenv(key,'fixture')
    response={'candidates':[{'content':{'parts':[{'text':'ok'}]}}], 'content':[{'type':'text','text':'ok'}], 'choices':[{'message':{'content':'ok'}}], 'message':{'content':'ok'}}
    seen=install(monkeypatch,lambda r:httpx.Response(200,json=response))
    raw=png()
    asyncio.run(get_provider(pid).complete(**KW,images=[(raw,'image/png')]))
    body=json.loads(seen[0].content)
    if pid=='gemini': part=body['contents'][0]['parts'][0]['inlineData']; assert base64.b64decode(part['data'])==raw
    elif pid=='claude': assert body['messages'][0]['content'][0]['source']['media_type']=='image/png'
    elif pid=='openai': assert body['messages'][1]['content'][0]['image_url']['url'].startswith('data:image/png;base64,')
    else: assert base64.b64decode(body['messages'][1]['images'][0])==raw


def test_unsupported_image_provider_reports_clear_error(monkeypatch):
    from app.providers import complete_for, get_provider
    from app.models import SeriesConfig
    async def text_only(*,system,user,model,temperature,max_tokens,task): return None
    monkeypatch.setattr(get_provider('mock'),'complete',text_only)
    with pytest.raises(ProviderError,match='không đọc được ảnh'):
        asyncio.run(complete_for(SeriesConfig(title='Fixture',provider='mock'),system='',user='',temperature=0,max_tokens=1,task='manga_ocr',images=[(png(),'image/png')]))


def test_import_manga_natural_sort_zip_validation_and_old_chapter(tmp_path):
    from app.storage import Store, BadRequest
    from app.models import SeriesConfig, Chapter
    from app.manga import import_pages
    store=Store(tmp_path);cfg=store.create_series(SeriesConfig(title='Manga',content_type='manga'))
    result=import_pages(store,cfg.id,[('10.png',png(410,600)),('2.png',png()),('tiny.png',png(20,20))])
    chapter=store.get_chapter(cfg.id,result['created'][0])
    assert [p.width for p in chapter.pages]==[400,410] and result['skipped_small']==1
    assert store.list_chapters(cfg.id)[0].kind=='manga'
    assert Chapter(id='0001',number=1).kind=='text'
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w') as z:z.writestr('../bad.png',png())
    with pytest.raises(BadRequest):import_pages(store,cfg.id,[('bad.cbz',out.getvalue())])
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w') as z:
        z.writestr('chapter2/1.png',png());z.writestr('chapter10/1.png',png())
    assert len(import_pages(store,cfg.id,[('book.zip',out.getvalue())],split_by_folder=True)['created'])==2


def manga_book(tmp_path):
    from app.storage import Store
    from app.models import SeriesConfig
    from app.manga import import_pages
    store=Store(tmp_path);cfg=store.create_series(SeriesConfig(title='Fixture',content_type='manga',provider='mock',use_summary=False,detect_new_terms=False,auto_repair_terms=False))
    cid=import_pages(store,cfg.id,[('1.png',png()),('2.png',png())])['created'][0]
    return store,cfg,cid


def test_ocr_job_mock_and_normalization(tmp_path):
    from app.jobs import JobManager
    from app.manga import normalize_ocr
    store,cfg,cid=manga_book(tmp_path)
    async def run():
        jobs=JobManager(store);job=jobs.start_manga_ocr(cfg.id,cid)
        await jobs._tasks[job.id];return job
    job=asyncio.run(run())
    ch=store.get_chapter(cfg.id,cid)
    assert job.status=='done' and job.calls==2 and job.input_tokens==40 and job.chunk_done==2
    assert len(ch.paragraphs)==4 and ch.pages[0].ocr_done
    # Chỉ cùng chữ + cùng vị trí mới là bản trùng; câu khác chữ phải được giữ và báo chồng khung.
    rows=[{'box':[-10,10,300,200],'text':'One'},{'box':[-10,10,300,200],'text':'One'}, {'box':[600,10,300,200],'text':'Two'}]
    bs=normalize_ocr(rows)
    assert len(bs)==2 and bs[0].src=='Two' and bs[1].box==[0,10,290,200]


def test_ocr_cancel_preserves_pages(tmp_path):
    from app.jobs import JobManager
    store,cfg,cid=manga_book(tmp_path)
    async def run():
        jobs=JobManager(store);j=jobs.start_manga_ocr(cfg.id,cid);jobs.cancel(j.id)
        await jobs._tasks[j.id];return j
    assert asyncio.run(run()).status=='cancelled'
    assert not store.get_chapter(cfg.id,cid).pages[0].ocr_done


def test_bubble_translation_uses_existing_pipeline_and_preserves_hidden_and_edits(tmp_path):
    from app.jobs import JobManager
    from app.manga import sync_bubbles
    from app.translator import translate_chapter
    store,cfg,cid=manga_book(tmp_path)
    async def ocr():
        jobs=JobManager(store);j=jobs.start_manga_ocr(cfg.id,cid);await jobs._tasks[j.id]
    asyncio.run(ocr())
    ch=store.get_chapter(cfg.id,cid)
    ch.pages[0].bubbles[0].vi='Manual translation';ch.pages[0].bubbles[0].edited=True
    ch.pages[0].bubbles[1].hidden=True
    sync_bubbles(ch,from_bubbles=True);store.save_chapter(cfg.id,ch)
    usage=asyncio.run(translate_chapter(store,cfg.id,cid))
    after=store.get_chapter(cfg.id,cid)
    assert after.status=='done' and after.pages[0].bubbles[0].vi=='Manual translation'
    assert after.pages[0].bubbles[1].vi is None
    assert all(b.vi for b in after.pages[1].bubbles)
    store.update_chapter(cfg.id,cid,lambda c:setattr(c.paragraphs[0],'vi','Edited via text API'))
    assert store.get_chapter(cfg.id,cid).pages[0].bubbles[0].vi=='Edited via text API'
    assert usage.calls>=1


def test_bubble_api_and_crop_ocr(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.jobs import JobManager
    from app.manga_api import router_for
    store,cfg,cid=manga_book(tmp_path)
    app=FastAPI();app.include_router(router_for(store,JobManager(store)))
    path=f'/api/series/{cfg.id}/chapters/{cid}/pages/0/bubbles'
    with TestClient(app) as client:
        ch=client.post(path,json={'box':[100,100,400,300],'src':'Hello'}).json()
        bid=ch['pages'][0]['bubbles'][0]['id']
        ch=client.patch(path+'/'+bid,json={'vi':'Xin chào','box':[120,100,400,300]}).json()
        assert ch['paragraphs'][0]['vi']=='Xin chào' and ch['pages'][0]['bubbles'][0]['edited']
        crop=client.post(path+'/'+bid+'/ocr').json()
        assert crop['calls']==1 and crop['chapter']['pages'][0]['bubbles'][0]['src']=='Hello!\nWelcome.'
        assert client.delete(path+'/'+bid).json()['paragraphs']==[]


def test_manga_prompt_includes_glossary_characters_and_image(tmp_path,monkeypatch):
    from app.models import Bubble,GlossaryEntry,Character
    from app.manga import sync_bubbles
    from app.translator import load_context,translate_items
    from app.providers.base import LLMResult
    store,cfg,cid=manga_book(tmp_path)
    ch=store.get_chapter(cfg.id,cid);ch.pages[0].bubbles=[Bubble(box=[1,1,500,500],src='Akira draws Star Sword.')]
    sync_bubbles(ch,from_bubbles=True)
    ctx=load_context(store,cfg.id,ch)
    ctx.glossary=[GlossaryEntry(source='Star Sword',target='Tinh Kiếm')]
    ctx.characters=[Character(name_src='Akira',name_vi='Akira',description='Young knight')]
    ctx.image_loader=lambda index:(png(),'image/png')
    seen=[]
    async def call(config,**kw):seen.append(kw);return LLMResult(text='[1] Akira rút Tinh Kiếm.')
    monkeypatch.setattr('app.translator.complete_for',call)
    assert asyncio.run(translate_items(ctx,ch,[(1,ch.paragraphs[0].src)]))[1]=='Akira rút Tinh Kiếm.'
    assert 'Tinh Kiếm' in seen[0]['user'] and 'Young knight' in seen[0]['user'] and seen[0]['images']


def test_force_ocr_preserves_moved_manual_bubble(tmp_path):
    from app.jobs import JobManager
    from app.models import Bubble
    from app.manga import sync_bubbles
    store,cfg,cid=manga_book(tmp_path)
    ch=store.get_chapter(cfg.id,cid);ch.pages[0].bubbles=[Bubble(box=[610,110,250,200],src='Manual',vi='Giữ nguyên',edited=True)]
    sync_bubbles(ch,from_bubbles=True);store.save_chapter(cfg.id,ch)
    async def run():
        jobs=JobManager(store);j=jobs.start_manga_ocr(cfg.id,cid,[0],True);await jobs._tasks[j.id]
    asyncio.run(run());bs=store.get_chapter(cfg.id,cid).pages[0].bubbles
    assert len(bs)==2 and bs[0].vi=='Giữ nguyên' and bs[0].src=='Manual'


def test_file_order_is_preserved_when_user_reorders(tmp_path):
    from app.manga import import_pages
    store,cfg,cid=manga_book(tmp_path)
    result=import_pages(store,cfg.id,[('10.png',png(500,700)),('1.png',png())],preserve_order=True)
    assert [p.width for p in store.get_chapter(cfg.id,result['created'][0]).pages]==[500,400]


def test_browser_bridge_imports_image_only_manga_and_translates(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import app.main as main
    from app.jobs import JobManager
    from app.storage import Store
    from tests.test_web_import import pending,send,finished

    # Isolate both the HTTP handlers and background imports even if main was imported before conftest.
    store = Store(tmp_path)
    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(main, "jobs", JobManager(store))
    with TestClient(main.app) as client:
        sid=client.post('/api/series',json={'title':'Manga sample','provider':'mock','content_type':'manga','use_summary':False,'detect_new_terms':False,'auto_repair_terms':False}).json()['id']
        source='https://manga.example.org/chapter/one'
        job=client.post(f'/api/series/{sid}/web-import',json={'url':source,'count':1,'translate':True,'start_number':1}).json()
        session=pending(client);assert session['options']['content_type']=='manga'
        urls=['https://cdn.example.org/3.png','https://cdn.example.org/2.png','https://cdn.example.org/1.png']
        send(client,session,{'url':source,'title':'Chapter 1','html':''.join(f'<img src="{u}">' for u in urls),
            'images':[{'url':u,'mime':'image/png','data':base64.b64encode(png(400+i*100,600)).decode()} for i,u in enumerate(urls)]})
        result=finished(client,job['id'])
        assert result['status']=='done',result
        chapter=client.get(f'/api/series/{sid}/chapters/0001').json()
        assert chapter['kind']=='manga' and [p['width'] for p in chapter['pages']]==[400,500,600]
        assert store.series_dir(sid).parent == tmp_path / "series"
        assert len(list(store.image_path(sid,chapter['pages'][0]['image']).parent.iterdir()))==3
        assert all(p['ocr_done'] for p in chapter['pages']) and all(p['vi'] for p in chapter['paragraphs'])
        assert result['calls']>=4 and chapter['source_url']==source


@pytest.mark.parametrize('fmt,ext',[('JPEG','jpg'),('PNG','png'),('WEBP','webp')])
def test_import_preserves_original_bytes_and_exif(tmp_path,fmt,ext):
    from app.manga import import_pages
    store,cfg,_=manga_book(tmp_path)
    out=io.BytesIO();image=Image.new('RGB',(400,600),'#abcdff')
    exif=Image.Exif();exif[274]=6
    image.save(out,format=fmt,exif=exif)
    raw=out.getvalue()
    cid=import_pages(store,cfg.id,[('fixture.'+ext,raw)])['created'][0]
    page=store.get_chapter(cfg.id,cid).pages[0]
    assert page.image.endswith('.'+ext) and store.image_path(cfg.id,page.image).read_bytes()==raw
    assert (page.width,page.height)==(600,400)


@pytest.mark.parametrize('operation',['import','cancel_import','ocr','crop'])
def test_image_work_does_not_block_server(tmp_path,monkeypatch,operation):
    import threading
    from fastapi import FastAPI
    from app.jobs import JobManager
    from app.manga_api import router_for
    import app.vision as vision
    import app.manga as manga
    store,cfg,cid=manga_book(tmp_path);jobs=JobManager(store)
    app=FastAPI();app.include_router(router_for(store,jobs))
    @app.get('/api/series')
    async def series():return [cfg.model_dump()]
    started,release=threading.Event(),threading.Event()
    importing=operation in ('import','cancel_import')
    # OCR cả trang chuẩn bị ảnh qua prepare_pil (cắt dải trang dài); OCR một khung vẫn qua prepare_image.
    name='storage_image' if importing else 'prepare_pil' if operation=='ocr' else 'prepare_image'
    original=getattr(manga if importing else vision,name)
    def slow(data):
        started.set();assert release.wait(3),'Test worker was not released'
        return original(data)
    monkeypatch.setattr(manga if importing else vision,name,slow)
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            if importing:
                task=asyncio.create_task(client.post(f'/api/series/{cfg.id}/manga/import',files={'files':('new.png',png(),'image/png')}))
            elif operation=='ocr':
                j=jobs.start_manga_ocr(cfg.id,cid,[0]);task=jobs._tasks[j.id]
            else:
                from app.models import Bubble
                ch=store.get_chapter(cfg.id,cid);bubble=Bubble(box=[100,100,300,300]);ch.pages[0].bubbles=[bubble];store.save_chapter(cfg.id,ch)
                task=asyncio.create_task(client.post(f'/api/series/{cfg.id}/chapters/{cid}/pages/0/bubbles/{bubble.id}/ocr'))
            try:
                assert await asyncio.to_thread(started.wait,2)
                assert not task.done(),'Image processing ran on the event loop'
                response=await asyncio.wait_for(client.get('/api/series'),.5)
                assert response.status_code==200
                if importing:
                    from app.storage import Conflict
                    with pytest.raises(Conflict):jobs.start_manga_ocr(cfg.id,cid,[0])
                    if operation=='cancel_import':assert jobs.cancel(jobs.active_for(cfg.id).id).cancel_requested
                if operation=='ocr':assert jobs.cancel(j.id).cancel_requested
            finally:release.set()
            if operation=='cancel_import':
                with pytest.raises(Conflict):await task
                assert [m.id for m in store.list_chapters(cfg.id)]==[cid]
                assert jobs.active_for(cfg.id) is None
                return
            result=await task
            if operation=='ocr':assert j.status=='cancelled'
            else:assert result.status_code==200,result.text
    asyncio.run(run())


@pytest.mark.parametrize('wrap',['{}','Here is the result:\n{}\nDone.','```json\n{}\n```','Text before {{"regions": {}}} after'])
def test_ocr_parser_accepts_model_wrappers(wrap):
    from app.manga import parse_ocr
    rows=[{'text':'Hello','box':[10,20,200,100]}]
    assert parse_ocr(wrap.format(json.dumps(rows)))==rows
    assert parse_ocr('No text: []')==[]


@pytest.mark.parametrize('text',['not json','[{"box": [], "text":"Hello"}', '{"regions":[{"text":"x"}', '[1,2,3]'])
def test_ocr_parser_rejects_incomplete_or_wrong_structure(text):
    from app.manga import parse_ocr
    with pytest.raises(ProviderError):parse_ocr(text)


def test_background_sample_avoids_outline_and_does_not_convert_per_bubble(monkeypatch):
    from app.manga import background_color
    from PIL import ImageDraw
    image=Image.new('RGB',(400,400),'white');ImageDraw.Draw(image).rectangle((0,0,399,399),outline='black',width=8)
    def forbidden(*a,**kw):raise AssertionError('Repeated image conversion')
    monkeypatch.setattr(Image.Image,'convert',forbidden)
    assert background_color(image,[0,0,1000,1000])=='#ffffff'


def test_ocr_prompt_and_adaptive_reading_order():
    from app.manga import ocr_prompt,normalize_ocr
    from app.models import SeriesConfig
    prompt=ocr_prompt(SeriesConfig(title='Fixture',source_lang='ja',reading_direction='vertical'))
    assert 'Japanese' in prompt and 'strictly top to bottom' in prompt and 'Merge all vertical text columns' in prompt
    rows=[{'text':'Lower left','box':[10,120,100,40]}, {'text':'Upper right','box':[700,90,100,40]}, {'text':'♪','box':[100,100,20,20]}]
    assert [b.src for b in normalize_ocr(rows,'vertical')]==['Upper right','Lower left']
    # Hai khung thấp không bị gom chung vào hàng cố định cao 150 đơn vị.
    rows=[{'text':'Top left','box':[10,10,100,20]}, {'text':'Bottom right','box':[700,60,100,20]}]
    assert [b.src for b in normalize_ocr(rows,'rtl')]==['Top left','Bottom right']


def test_mapping_change_invalidates_reviews_but_geometry_does_not(tmp_path):
    from app.manga import sync_bubbles
    from app.models import Bubble,ContextReview
    store,cfg,cid=manga_book(tmp_path);ch=store.get_chapter(cfg.id,cid)
    ch.pages[0].bubbles=[Bubble(box=[10,10,200,100],src='One',order=0),Bubble(box=[10,200,200,100],src='Two',order=1)]
    sync_bubbles(ch,from_bubbles=True)
    ch.context_reviews={'old':ContextReview(key='old',verdict='error')};ch.warnings=['Đoạn 1: lỗi cũ']
    ch.pages[0].bubbles[0].box[0]=20;sync_bubbles(ch,from_bubbles=True)
    assert ch.context_reviews
    ch.pages[0].bubbles[0].order=2;sync_bubbles(ch,from_bubbles=True)
    assert not ch.context_reviews and not ch.warnings and ch.paragraphs[0].src=='Two'
    ch.context_reviews={'old':ContextReview(key='old',verdict='ok')};ch.pages[0].bubbles[1].hidden=True
    sync_bubbles(ch,from_bubbles=True)
    assert not ch.context_reviews and len(ch.paragraphs)==1


def test_zip_stream_never_read_whole_archive_and_rejects_late_bad_page(tmp_path):
    from app.manga import import_pages
    from app.storage import BadRequest
    store,cfg,_=manga_book(tmp_path)
    class BoundedStream(io.BytesIO):
        def read(self,size=-1):
            remaining=len(self.getbuffer())-self.tell()
            assert size>=0 or remaining<=65558,'Read whole ZIP into RAM'
            return super().read(size)
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w') as archive:
        archive.writestr('ignored.txt',b'x'*(2*1024*1024))
        archive.writestr('2.png',png(500,600));archive.writestr('1.png',png())
    cid=import_pages(store,cfg.id,[('fixture.cbz',BoundedStream(out.getvalue()))])['created'][0]
    assert [p.width for p in store.get_chapter(cfg.id,cid).pages]==[400,500]
    before={m.id for m in store.list_chapters(cfg.id)}
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w') as archive:
        archive.writestr('1.png',png());archive.writestr('2.png',b'broken')
    with pytest.raises(BadRequest):import_pages(store,cfg.id,[('bad.zip',BoundedStream(out.getvalue()))])
    assert {m.id for m in store.list_chapters(cfg.id)}==before


def test_upload_reuses_spooled_stream(tmp_path,monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.jobs import JobManager
    from app.manga_api import router_for
    from starlette.datastructures import UploadFile
    from tempfile import SpooledTemporaryFile
    store,cfg,_=manga_book(tmp_path);app=FastAPI();app.include_router(router_for(store,JobManager(store)))
    import app.manga_api as module
    original=module.import_pages;seen=[]
    def checked(store,sid,files,*args,**kw):
        assert all(isinstance(stream,SpooledTemporaryFile) for _,stream in files)
        seen.extend(stream for _,stream in files)
        return original(store,sid,files,*args,**kw)
    monkeypatch.setattr(module,'import_pages',checked)
    with TestClient(app) as client:
        response=client.post(f'/api/series/{cfg.id}/manga/import',files={'files':('page.png',png(),'image/png')})
        assert response.status_code==200,response.text
    assert seen and all(stream.closed for stream in seen)
