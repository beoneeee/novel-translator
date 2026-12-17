from fastapi.testclient import TestClient
import pytest

from app.main import app, STATIC_DIR


def test_upload_replace_cover_and_keep_stale_settings_from_erasing_it():
    with TestClient(app) as c:
        cfg = c.post('/api/series', json={'title':'Cover fixture','provider':'mock'}).json()
        root = '/api/series/' + cfg['id']
        c.post(root+'/chapters',json={'text':'Keep this translation.','translated':True})
        original = c.get(root+'/chapters/0001').json()
        png = (STATIC_DIR/'icons/icon-192.png').read_bytes()
        result = c.post(root+'/cover',files={'file':('cover.png',png,'image/png')})
        assert result.status_code == 200
        name = result.json()['cover']
        assert name.endswith('.png') and len(name.split('.')[0]) == 20
        assert c.get(root+'/images/'+name).content == png
        assert next(s for s in c.get('/api/series').json() if s['id']==cfg['id'])['cover'] == name
        changed = c.post(root+'/cover',files={'file':('other.png',(STATIC_DIR/'icons/icon-512.png').read_bytes(),'image/png')}).json()
        assert changed['cover'] != name
        assert c.put(root,json=cfg).json()['cover'] == changed['cover']
        assert c.get(root+'/chapters/0001').json() == original
        assert c.delete(root+'/cover').json()['cover'] == ''
        assert c.get(root+'/images/'+name).status_code == 200
        assert c.get(root+'/chapters/0001').json() == original


@pytest.mark.parametrize('data', [b'', b'<svg onload="alert(1)"></svg>', b'not an image', b'x'*(5*1024*1024+1)])
def test_invalid_cover_does_not_replace_existing_cover(data):
    with TestClient(app) as c:
        cfg=c.post('/api/series',json={'title':'Invalid cover'}).json()
        root='/api/series/'+cfg['id']
        current=c.post(root+'/cover',files={'file':('good.png',(STATIC_DIR/'icons/icon-192.png').read_bytes(),'image/png')}).json()['cover']
        assert c.post(root+'/cover',files={'file':('fake.png',data,'image/png')}).status_code == 400
        assert c.get(root).json()['cover'] == current


def test_phone_can_view_cover_but_cannot_replace_or_remove_it():
    with TestClient(app) as c:
        cfg=c.post('/api/series',json={'title':'Phone cover'}).json()
        root='/api/series/'+cfg['id']
        image=(STATIC_DIR/'icons/icon-192.png').read_bytes()
        name=c.post(root+'/cover',files={'file':('good.png',image,'image/png')}).json()['cover']
    with TestClient(app,client=('192.168.1.20',1234)) as phone:
        assert phone.get(root+'/images/'+name).content == image
        assert phone.post(root+'/cover',files={'file':('new.png',image,'image/png')}).status_code == 403
        assert phone.delete(root+'/cover').status_code == 403
