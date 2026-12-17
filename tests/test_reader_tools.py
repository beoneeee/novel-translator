import asyncio
import json
from pathlib import Path
import pytest
from app import library_vault as vault, usage_metrics as metrics
from app.storage import Store,BadRequest
from app.models import ReadingState,SeriesConfig,LibraryState,Chapter
from app.providers import LLMResult,QuotaExhausted


def make_book(path):
    s=Store(path)
    cfg=s.create_series(SeriesConfig(title='Reader demo',provider='mock',manga_auto_scan=True,manga_folder='test'))
    c=s.create_chapter(cfg.id,1,'Chương đầu',['Hôm nay trời đẹp.'],translated=True)
    s.save_reading(cfg.id,ReadingState(library=LibraryState(collections=[' Truyện  hay ', 'truyện hay']),last={'sid':cfg.id,'cid':c.id,'at':10}))
    return s,cfg,c


def test_vault_keeps_original_and_shared_blobs(tmp_path):
    s,cfg,c=make_book(tmp_path)
    (tmp_path/'private.env').write_text('test')
    image=s.series_dir(cfg.id)/'images'/'cover.png'
    image.parent.mkdir(exist_ok=True)
    image.write_bytes(b'fake image')
    assert vault.snapshot(s,auto=True) is None
    a=vault.snapshot(s)
    b=vault.snapshot(s)
    assert len(vault.index(s))==2
    blobdir=vault.base(s)/'objects'
    assert len(list(blobdir.glob('*/*')))==a['count']==b['count']
    c.title_vi='Bản đã sửa'
    s.save_chapter(cfg.id,c)
    newer=vault.restore_copy(s,a['id'],cfg.id)
    assert newer['id']!=cfg.id
    assert s.get_chapter(newer['id'],c.id).title_vi=='Chương đầu'
    assert s.get_chapter(cfg.id,c.id).title_vi=='Bản đã sửa'
    assert not s.get_series(newer['id']).manga_auto_scan
    assert s.get_reading(newer['id']).last['sid']==newer['id']
    assert s.get_reading(newer['id']).library.collections==['Truyện hay']
    assert (s.series_dir(newer['id'])/'images'/'cover.png').read_bytes()==b'fake image'


def test_damaged_snapshot_cannot_overwrite(tmp_path):
    s,cfg,c=make_book(tmp_path)
    snap=vault.snapshot(s)
    with pytest.raises(BadRequest):vault.restore_copy(s,snap['id'],'../../bad')
    next((vault.base(s)/'objects').glob('*/*')).write_text('invalid')
    with pytest.raises(BadRequest):vault.restore_copy(s,snap['id'],cfg.id)
    assert s.get_chapter(cfg.id,c.id)==c
    assert len(s.list_series())==1


def test_daily_is_opt_in_and_at_most_once(tmp_path):
    s,cfg,c=make_book(tmp_path)
    assert not vault.automatic(s)
    vault._atomic_write(vault.base(s)/'preferences.json','{"daily":true}')
    assert vault.snapshot(s,auto=True)['auto']
    assert vault.snapshot(s,auto=True) is None


def test_meter_never_writes_prompt(tmp_path,monkeypatch):
    monkeypatch.setattr(metrics,'DATA_DIR',tmp_path)
    class Provider:
        id='test'
        async def complete(self,**kw):
            if kw.get('boom'):raise QuotaExhausted('private cause')
            return LLMResult(text='private answer',input_tokens=32,output_tokens=4,cached_tokens=2)
    asyncio.run(metrics.measured(Provider(),'demo',{'user':'private prompt'}))
    with pytest.raises(QuotaExhausted):asyncio.run(metrics.measured(Provider(),'demo',{'boom':True}))
    row=metrics.report(tmp_path,7)['rows'][0]
    assert row['requests']==2 and row['failures']==row['quota']==1
    assert row['tokens_in']==32 and row['tokens_out']==4 and row['cached']==2
    assert b'private' not in (tmp_path/'model-usage.sqlite').read_bytes()
