import json
from fastapi.testclient import TestClient
from app.main import app,store


def test_series_types_and_legacy_fallback():
    with TestClient(app) as c:
        books=[]
        for kind in ['novel','manga']:
            books.append(c.post('/api/series',json={'title':'Section fixture','content_type':kind}).json())
        for value in [None,'unknown']:
            book=c.post('/api/series',json={'title':'Legacy fixture'}).json();books.append(book)
            path=store.series_dir(book['id'])/'series.json';raw=json.loads(path.read_text(encoding='utf8'))
            if value is None:raw.pop('content_type')
            else:raw['content_type']=value
            path.write_text(json.dumps(raw),encoding='utf8')
        listed={s['id']:s for s in c.get('/api/series').json()}
        assert [listed[s['id']]['content_type'] for s in books]==['novel','manga','novel','novel']


def test_type_change_only_for_empty_series():
    with TestClient(app) as c:
        cfg=c.post('/api/series',json={'title':'Empty conversion','content_type':'novel'}).json();sid=cfg['id']
        cfg['content_type']='manga';r=c.put(f'/api/series/{sid}',json=cfg);assert r.status_code==200,r.text
        cfg['content_type']='novel';assert c.put(f'/api/series/{sid}',json=cfg).status_code==200
        c.post(f'/api/series/{sid}/chapters',json={'number':1,'text':'Fixture original text'})
        cfg['content_type']='manga';r=c.put(f'/api/series/{sid}',json=cfg)
        assert r.status_code==409 and 'chưa có chương' in r.json()['detail']
        assert c.get(f'/api/series/{sid}').json()['content_type']=='novel'
        assert c.get(f'/api/series/{sid}/chapters/0001').json()['paragraphs'][0]['src']=='Fixture original text'


def test_cannot_change_type_during_active_import(monkeypatch):
    from app.main import jobs
    with TestClient(app) as c:
        cfg=c.post('/api/series',json={'title':'Active import boundary'}).json();cfg['content_type']='manga'
        monkeypatch.setattr(jobs,'active_for',lambda sid:object())
        r=c.put('/api/series/'+cfg['id'],json=cfg)
        assert r.status_code==409 and c.get('/api/series/'+cfg['id']).json()['content_type']=='novel'
