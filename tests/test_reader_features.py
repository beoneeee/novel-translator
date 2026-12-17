import json
import pytest
from fastapi.testclient import TestClient
from app.main import app,store
from app.models import SeriesConfig
from app.prompts import build_system_prompt
from app.providers.base import LLMResult


def test_public_description_legacy_and_prompt_separation():
    with TestClient(app) as c:
        book=c.post('/api/series',json={'title':'Public fixture','description':'<script>public</script>','context_notes':'PRIVATE_CONTEXT','style_prompt':'PRIVATE_STYLE'}).json()
        assert c.get('/api/series/'+book['id']).json()['description']=='<script>public</script>'
        legacy={**book};legacy.pop('description')
        assert c.put('/api/series/'+book['id'],json=legacy).json()['description']=='<script>public</script>'
        path=store.series_dir(book['id'])/'series.json';raw=json.loads(path.read_text(encoding='utf8'));raw.pop('description');path.write_text(json.dumps(raw),encoding='utf8')
        assert c.get('/api/series/'+book['id']).json()['description']==''
        cfg=SeriesConfig(title='Fixture',description='PUBLIC_NEVER_TRANSLATION',context_notes='PRIVATE_CONTEXT')
        assert 'PUBLIC_NEVER_TRANSLATION' not in build_system_prompt(cfg)


def test_description_preview_is_confirmed_single_call_not_saved(monkeypatch):
    calls=[]
    async def fake(cfg,**kwargs):
        calls.append(kwargs);return LLMResult(text='Public synopsis',input_tokens=8,output_tokens=3)
    monkeypatch.setattr('app.reader_api.complete_for',fake)
    with TestClient(app) as c:
        b=c.post('/api/series',json={'title':'Preview fixture','description':'Saved','context_notes':'DO_NOT_SEND_CONTEXT','style_prompt':'DO_NOT_SEND_STYLE'}).json();url='/api/series/'+b['id']
        c.post(url+'/chapters',json={'number':1,'text':'Public translated story only','translated':True})
        assert c.post(url+'/description-preview',json={}).status_code==400
        r=c.post(url+'/description-preview',json={'confirmed':True});assert r.status_code==200,r.text
        assert r.json()['description']=='Public synopsis' and len(calls)==1
        assert 'Public translated story only' in calls[0]['user'] and 'DO_NOT_SEND' not in str(calls)
        assert c.get(url).json()['description']=='Saved'


def test_library_state_legacy_partial_patch_and_stale_device():
    with TestClient(app) as c:
        b=c.post('/api/series',json={'title':'Library state fixture'}).json();url='/api/series/'+b['id']+'/reading'
        assert c.get(url).json()['library']=={'favorite':False,'status':'none'}
        c.patch(url,json={'bookmark':{'cid':'0001','para':2},'library':{'favorite':True},'library_at':100})
        result=c.patch(url,json={'library':{'status':'want'},'library_at':200}).json()
        assert result['library']=={'favorite':True,'status':'want'} and result['bookmark']['para']==2
        assert c.patch(url,json={'library':{'favorite':False},'library_at':150}).json()['library']['favorite']
        assert c.patch(url,json={'library':{'status':'unknown'}}).status_code==400


def test_annotations_merge_delete_tombstone_validation_and_legacy():
    with TestClient(app) as c:
        b=c.post('/api/series',json={'title':'Notebook fixture'}).json();base='/api/series/'+b['id'];url=base+'/reading'
        c.post(base+'/chapters',json={'number':1,'text':'Alpha and Beta','translated':True})
        assert c.get(url).json()['annotations']=={}
        item={'cid':'0001','para':1,'start':0,'end':5,'quote':'Alpha','note':'<script>note</script>','updated_at':100}
        assert c.patch(url,json={'annotations':{'a':item}}).status_code==200
        result=c.patch(url,json={'annotations':{'b':{**item,'updated_at':110}}}).json()
        assert set(result['annotations'])=={'a','b'}
        c.patch(url,json={'annotations':{'a':{'deleted':True,'updated_at':200}}})
        result=c.patch(url,json={'annotations':{'a':{**item,'updated_at':150},'c':{**item,'updated_at':300}}}).json()
        assert result['annotations']['a']['deleted'] and set(result['annotations'])=={'a','b','c'}
        assert c.patch(url,json={'annotations':{'bad':{**item,'start':-1}}}).status_code==400
        assert c.patch(url,json={'annotations':{'bad':{**item,'updated_at':'nan'}}}).status_code==400
        assert 'bad' not in c.get(url).json()['annotations']


def test_manual_volumes_validate_revision_and_do_not_modify_chapters():
    with TestClient(app) as c:
        b=c.post('/api/series',json={'title':'Manual volume fixture'}).json();base='/api/series/'+b['id']
        assert b['volumes']==[]
        assert not (store.series_dir(b['id'])/'volumes.json').exists()
        for n in (1,2,3):c.post(base+'/chapters',json={'number':n,'text':'Original fixture '+str(n),'translated':True})
        before=[p.read_bytes() for p in sorted((store.series_dir(b['id'])/'chapters').glob('*.json'))]
        stale=store.get_series(b['id'])
        volume={'id':'volume-a','name':'Tập 1','chapter_ids':['0001','0002']}
        saved=c.put(base+'/volumes',json={'revision':b['volumes_revision'],'volumes':[volume]})
        assert saved.status_code==200,saved.text
        cfg=saved.json();assert cfg['volumes'][0]['chapter_ids']==['0001','0002']
        assert (store.series_dir(b['id'])/'volumes.json').is_file()
        # A language/settings save started before the manual edit cannot erase the separate volumes file.
        stale.title='Metadata changed';store.save_series(stale)
        assert store.get_series(b['id']).volumes[0].name=='Tập 1'
        assert c.put(base+'/volumes',json={'revision':b['volumes_revision'],'volumes':[]}).status_code==409
        assert c.put(base+'/volumes',json={'revision':cfg['volumes_revision'],'volumes':[volume,{**volume,'id':'volume-b'}]}).status_code==400
        assert c.put(base+'/volumes',json={'revision':cfg['volumes_revision'],'volumes':[{**volume,'chapter_ids':['0999']}]}).status_code==400
        assert c.get('/api/series').json() and next(s for s in c.get('/api/series').json() if s['id']==b['id'])['volumes']
        assert c.put(base+'/volumes',json={'revision':cfg['volumes_revision'],'volumes':[]}).status_code==200
        assert before==[p.read_bytes() for p in sorted((store.series_dir(b['id'])/'chapters').glob('*.json'))]


def test_volume_cover_preserves_original_image_and_revision():
    import io
    from PIL import Image
    with TestClient(app) as c:
        b=c.post('/api/series',json={'title':'Volume cover fixture'}).json();base='/api/series/'+b['id']
        cfg=c.put(base+'/volumes',json={'revision':b['volumes_revision'],'volumes':[{'id':'vol','name':'Volume'}]}).json()
        data=io.BytesIO();Image.new('RGB',(220,330),'blue').save(data,format='JPEG')
        r=c.post(base+'/volumes/vol/cover',data={'revision':cfg['volumes_revision']},files={'file':('cover.jpg',data.getvalue(),'image/jpeg')})
        assert r.status_code==200,r.text
        cover=r.json()['volumes'][0]['cover'];assert cover.endswith('.jpg')
        assert c.get(base+'/images/'+cover).content==data.getvalue()
        assert c.post(base+'/volumes/vol/cover',data={'revision':cfg['volumes_revision']},files={'file':('cover.jpg',data.getvalue(),'image/jpeg')}).status_code==409


def test_volume_update_waits_for_running_job(monkeypatch):
    from app.main import jobs
    with TestClient(app) as c:
        b=c.post('/api/series',json={'title':'Busy volume fixture'}).json()
        monkeypatch.setattr(jobs,'active_for',lambda sid:object())
        assert c.put('/api/series/'+b['id']+'/volumes',json={'revision':b['volumes_revision'],'volumes':[]}).status_code==409
        assert not (store.series_dir(b['id'])/'volumes.json').exists()
