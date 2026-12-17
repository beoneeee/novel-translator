import asyncio
import io
import time
import zipfile
import pytest
from fastapi.testclient import TestClient
from app.main import app,jobs
from app.manga_names import parse_chapter_name,comic_info
from app.storage import BadRequest
from tests.test_manga import png


@pytest.mark.parametrize('name,number,volume',[
 ('Chapter 012.cbz',12,None),('Ch.12.5.cbz',12.5,None),('Vol.01 Ch.012 - The Beginning.cbz',12,'1'),
 ('[Group] Title - c012 (v01).cbz',12,'1'),('012.cbz',12,None),('第12話.zip',12,None),('第１２话.cbz',12,None),
 ('Chương 12,5.zip',12.5,None),('Ch.12-5.cbz',12.5,None),('Chapter 12.55.cbz',12.55,None),('Title 2 - Chapter 5.cbz',5,None),
 ('Vol.01.cbz',None,'1'),('Title 2 3.cbz',None,None),('Extra.cbz',None,None),('Chapter 12.555.cbz',None,None),
 ('chap 0.cbz',0,None),('c0012.zip',12,None),('Chapter １２.cbz',12,None),('第12章.cbz',12,None)])
def test_names(name,number,volume):
    r=parse_chapter_name(name);assert (r['number'],r['volume'])==(number,volume)


def cbz(xml=None):
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('02.png',png(410,600));z.writestr('01.png',png())
        if xml:z.writestr('ComicInfo.xml',xml)
    return out.getvalue()


def book(c):
    return c.post('/api/series',json={'title':'FMD test','content_type':'manga','provider':'mock','use_summary':False,'detect_new_terms':False,'track_characters':False,'auto_repair_terms':False}).json()['id']


def preview(c,sid,files):
    r=c.post(f'/api/series/{sid}/manga/archives/preview',files=[('files',(name,raw,'application/zip')) for name,raw in files]);assert r.status_code==200,r.text
    return r.json()


def body(p,**options):
    return {'token':p['token'],'items':[{k:r[k] for k in ['name','number','title']}|{'skip':bool(r['error'])} for r in p['items']],**options}


def finish(c,sid,payload):
    r=c.post(f'/api/series/{sid}/manga/archives/import',json=payload);assert r.status_code==200,r.text
    for _ in range(300):
        j=c.get('/api/jobs/'+r.json()['id']).json()
        if j['status'] not in ('queued','running'):return j
        time.sleep(.01)
    raise AssertionError('Job did not finish')


def test_comic_info_priority_corrupt_files_and_rerun():
    with TestClient(app) as c:
        sid=book(c);files=[('Chapter 1.cbz',cbz()),('Ch.2.zip',cbz()),('Chapter 3.cbz',cbz('<ComicInfo><Number>3.5</Number><Title>XML title</Title><Volume>2</Volume><Series>Fixture</Series></ComicInfo>')),('bad.cbz',b'broken')]
        p=preview(c,sid,files);assert [r['number'] for r in p['items'][:3]]==[1,2,3.5]
        assert p['items'][2]['title']=='XML title' and p['items'][3]['error']
        j=finish(c,sid,body(p,translate=True));assert j['status']=='done' and len(j['created_ids'])==3 and j['calls']>=12,j
        rows=c.get(f'/api/series/{sid}/chapters').json();assert [r['number'] for r in rows]==[1,2,3.5]
        chapter=c.get(f'/api/series/{sid}/chapters/'+rows[0]['id']).json();assert chapter['source_file']=='Chapter 1.cbz' and chapter['pages'][0]['width']==400
        p=preview(c,sid,files);assert all(r['existing'] for r in p['items'][:3]);assert not finish(c,sid,body(p))['created_ids']


def test_duplicate_numbers_and_missing_number_require_correction():
    with TestClient(app) as c:
        sid=book(c);p=preview(c,sid,[('Chapter 1.cbz',cbz()),('Ch.1.zip',cbz()),('extra.cbz',cbz())])
        assert p['items'][0]['duplicate'] and p['items'][2]['number'] is None
        r=c.post(f'/api/series/{sid}/manga/archives/import',json=body(p));assert r.status_code==400
        data=body(p);data['items'][1]['number']=2;data['items'][2]['number']=3
        assert len(finish(c,sid,data)['created_ids'])==3


@pytest.mark.parametrize('raw',[b'<!DOCTYPE foo [<!ENTITY x "bad">]><ComicInfo/>','<!DOCTYPE foo><ComicInfo/>'.encode('utf-16'),b'<bad',b' '*(1024*1024+1)])
def test_comic_info_rejects_entities_and_invalid_xml(raw):
    with pytest.raises(BadRequest):comic_info(raw)


def test_cancel_keeps_completed_file(monkeypatch):
    from app import manga_files
    original=manga_files.import_one
    with TestClient(app) as c:
        sid=book(c);p=preview(c,sid,[('Chapter 1.cbz',cbz()),('Chapter 2.cbz',cbz())])
        def cancel_after(*args,**kw):
            result=original(*args,**kw);jobs.active_for(sid).cancel_requested=True;return result
        monkeypatch.setattr(manga_files,'import_one',cancel_after)
        j=finish(c,sid,body(p));assert j['status']=='cancelled' and len(j['created_ids'])==1


def scan(c,sid,path):
    r=c.post(f'/api/series/{sid}/manga/folder/scan',json={'folder':str(path)})
    assert r.status_code==200,r.text
    return r.json()


def test_scan_mixed_folder_read_only_rerun_and_new_version(tmp_path):
    root=tmp_path/'downloads';root.mkdir();archive=root/'Ch.12.5.cbz';archive.write_bytes(cbz())
    directory=root/'Chapter 13';directory.mkdir();(directory/'2.png').write_bytes(png(410,600));(directory/'1.png').write_bytes(png())
    before={p:(p.read_bytes(),p.stat().st_mtime_ns) for p in root.rglob('*') if p.is_file()}
    with TestClient(app) as c:
        sid=book(c);p=scan(c,sid,root);assert [r['number'] for r in p['items']]==[12.5,13]
        assert len(finish(c,sid,body(p))['created_ids'])==2
        assert all(r['existing'] and not r['updated'] for r in scan(c,sid,root)['items'])
        for path,(raw,mtime) in before.items():assert path.read_bytes()==raw and path.stat().st_mtime_ns==mtime
        archive.write_bytes(cbz('<ComicInfo><Number>12.5</Number><Title>Changed</Title></ComicInfo>'))
        p=scan(c,sid,root);assert p['items'][0]['updated'] and p['items'][0]['existing']
        assert not finish(c,sid,body(p))['created_ids']
        assert len(c.get(f'/api/series/{sid}/chapters').json())==2


def test_folder_scan_denies_relative_app_data_and_lan(tmp_path):
    from app.main import store
    from pathlib import Path
    with TestClient(app) as c:
        sid=book(c)
        for path in ['relative/path',str(Path(__file__).resolve().parents[1]),str(store.root),str(tmp_path/'missing')]:
            assert c.post(f'/api/series/{sid}/manga/folder/scan',json={'folder':path}).status_code==400
    with TestClient(app,client=('192.168.1.2',1234)) as c:
        r=c.post(f'/api/series/{sid}/manga/folder/scan',json={'folder':str(tmp_path)})
        assert r.status_code==403 and 'máy tính' in r.json()['detail']


def test_changed_file_after_scan_isolated_and_next_file_imports(tmp_path):
    (tmp_path/'Ch.1.cbz').write_bytes(cbz());(tmp_path/'Ch.2.cbz').write_bytes(cbz())
    with TestClient(app) as c:
        sid=book(c);p=scan(c,sid,tmp_path);(tmp_path/'Ch.1.cbz').write_bytes(b'broken')
        j=finish(c,sid,body(p));assert j['status']=='done' and len(j['warnings'])==1 and len(j['created_ids'])==1
        assert c.get(f'/api/series/{sid}/chapters').json()[0]['number']==2


def test_scan_rejects_symlink_or_junction(tmp_path,monkeypatch):
    from app import manga_files
    (tmp_path/'Ch.1.cbz').write_bytes(cbz())
    original=manga_files.linked
    monkeypatch.setattr(manga_files,'linked',lambda p:p.name=='Ch.1.cbz' or original(p))
    with TestClient(app) as c:
        sid=book(c);p=scan(c,sid,tmp_path);assert 'symlink' in p['items'][0]['error'] and p['items'][0]['pages']==0
    monkeypatch.setattr(manga_files,'linked',lambda p:p==tmp_path or original(p))
    with TestClient(app) as c:assert c.post(f'/api/series/{sid}/manga/folder/scan',json={'folder':str(tmp_path)}).status_code==400


def test_preview_tokens_bound_to_series_and_expire():
    with TestClient(app) as c:
        sid=book(c);other=book(c);p=preview(c,sid,[('Ch.1.cbz',cbz())])
        assert c.post(f'/api/series/{other}/manga/archives/import',json=body(p)).status_code==400
        jobs.manga_batches.sessions[p['token']]['at']-=3601
        assert c.post(f'/api/series/{sid}/manga/archives/import',json=body(p)).status_code==400


def test_archive_xml_limit_and_traversal_report_per_file():
    bad=io.BytesIO()
    with zipfile.ZipFile(bad,'w') as z:z.writestr('../escape.png',png())
    with TestClient(app) as c:
        sid=book(c);p=preview(c,sid,[('Ch.1.cbz',cbz(' '*(1024*1024+1))),('Ch.2.zip',bad.getvalue()),('Ch.3.cbz',cbz())])
        assert '1 MB' in p['items'][0]['error'] and 'an toàn' in p['items'][1]['error']
        assert len(finish(c,sid,body(p))['created_ids'])==1


def test_upload_300_limit_and_folder_2000_limit(tmp_path):
    with TestClient(app) as c:
        sid=book(c)
        r=c.post(f'/api/series/{sid}/manga/archives/preview',files=[('files',(f'{i}.cbz',b'x')) for i in range(301)])
        assert r.status_code==400 and '300' in r.json()['detail']
        for i in range(2001):(tmp_path/f'{i}.txt').touch()
        r=c.post(f'/api/series/{sid}/manga/folder/scan',json={'folder':str(tmp_path)})
        assert r.status_code==400 and '2.000' in r.json()['detail']


def test_folder_revalidates_junction_before_import(tmp_path,monkeypatch):
    from app import manga_files
    path=tmp_path/'Ch.1.cbz';path.write_bytes(cbz())
    with TestClient(app) as c:
        sid=book(c);p=scan(c,sid,tmp_path);original=manga_files.linked
        monkeypatch.setattr(manga_files,'linked',lambda value:value==path or original(value))
        j=finish(c,sid,body(p));assert not j['created_ids'] and 'symlink' in j['warnings'][0]


def test_import_does_not_block_requests_or_cancel(monkeypatch):
    from app import manga_files
    import threading
    entered=threading.Event();release=threading.Event();original=manga_files.import_one
    def slow(*args,**kw):
        entered.set();release.wait(3);return original(*args,**kw)
    with TestClient(app) as c:
        sid=book(c);p=preview(c,sid,[('Ch.1.cbz',cbz())]);monkeypatch.setattr(manga_files,'import_one',slow)
        r=c.post(f'/api/series/{sid}/manga/archives/import',json=body(p));assert r.status_code==200
        try:
            assert entered.wait(2)
            start=time.monotonic();assert c.get('/api/meta').status_code==200
            assert c.post('/api/jobs/'+r.json()['id']+'/cancel').status_code==200
            assert time.monotonic()-start<1.5
        finally:release.set()
        for _ in range(100):
            j=c.get('/api/jobs/'+r.json()['id']).json()
            if j['status']=='cancelled':break
            time.sleep(.01)
        assert j['status']=='cancelled' and not c.get(f'/api/series/{sid}/chapters').json()
