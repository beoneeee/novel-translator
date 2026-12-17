"""Manga "bản Việt có sẵn": ảnh đã có chữ Việt làm mẫu văn phong cho chương dịch sau. Chỉ dữ liệu giả, provider giả."""
import asyncio
import json
import pytest
from app.models import Bubble
from app.providers.base import LLMResult
from tests.test_manga import png


def book(tmp_path, **cfg_kw):
    from app.storage import Store
    from app.models import SeriesConfig
    from app.manga import import_pages
    store = Store(tmp_path)
    cfg = store.create_series(SeriesConfig(title='Fixture', content_type='manga', provider='mock', source_lang='en',
                                           detect_new_terms=False, auto_repair_terms=False, **cfg_kw))
    vi = import_pages(store, cfg.id, [('1.png', png()), ('2.png', png())], number=1, vi_source=True)['created'][0]
    src = import_pages(store, cfg.id, [('1.png', png())], number=2)['created'][0]
    return store, cfg, vi, src


def vietnamese_ocr(monkeypatch, prompts):
    async def call(cfg, **kw):
        if kw.get('task') == 'manga_ocr':
            prompts.append(kw['system'])
            return LLMResult(text=json.dumps([{'box_2d': [100, 100, 300, 400], 'text': 'Ngươi là ai?!', 'kind': 'speech', 'order': 0},
                                              {'box_2d': [500, 100, 700, 400], 'text': 'Ta là Bóng Tối.', 'kind': 'speech', 'order': 1}],
                                             ensure_ascii=False))
        from app.providers import get_provider
        return await get_provider('mock').complete(model='mock', **kw)
    monkeypatch.setattr('app.providers.complete_for', call)


def run_ocr(store, sid, cid):
    from app.jobs import JobManager
    async def go():
        jobs = JobManager(store); job = jobs.start_manga_ocr(sid, cid); await jobs._tasks[job.id]; return job
    return asyncio.run(go())


def test_vi_source_import_ocr_reads_vietnamese_into_translation(tmp_path, monkeypatch):
    store, cfg, vi, src = book(tmp_path)
    metas = {m.id: m for m in store.list_chapters(cfg.id)}
    assert metas[vi].vi_only and not metas[src].vi_only          # chưa OCR vẫn là "không dịch"
    prompts = []; vietnamese_ocr(monkeypatch, prompts)
    job = run_ocr(store, cfg.id, vi)
    assert job.status == 'done', job.errors
    assert 'Vietnamese' in prompts[0] and 'do not translate' in prompts[0]
    ch = store.get_chapter(cfg.id, vi)
    assert [b.vi for b in ch.pages[0].bubbles] == ['Ngươi là ai?!', 'Ta là Bóng Tối.']
    assert all(p.src == '' and p.edited for p in ch.paragraphs) and len(ch.paragraphs) == 4
    assert ch.status == 'done' and ch.vi_only()
    meta = next(m for m in store.list_chapters(cfg.id) if m.id == vi)
    assert meta.total == meta.translated == 4


def test_vi_source_is_never_translated_even_with_force(tmp_path, monkeypatch):
    from app.translator import translate_chapter
    store, cfg, vi, _ = book(tmp_path)
    vietnamese_ocr(monkeypatch, [])
    run_ocr(store, cfg.id, vi)
    async def forbidden(*a, **kw): raise AssertionError('vi_source không được gửi đi dịch')
    monkeypatch.setattr('app.translator.complete_for', forbidden)
    usage = asyncio.run(translate_chapter(store, cfg.id, vi, force=True, keep_edited=False))
    assert usage.calls == 0
    assert store.get_chapter(cfg.id, vi).paragraphs[0].vi == 'Ngươi là ai?!'
    # chưa OCR cũng không báo lỗi "cần OCR trước khi dịch"
    store2, cfg2, vi2, _ = book(tmp_path / 'b')
    assert asyncio.run(translate_chapter(store2, cfg2.id, vi2)).calls == 0


def test_next_chapter_uses_vi_source_style_summary_and_learn(tmp_path, monkeypatch):
    from app.translator import load_context, backfill_summaries, learn_sample
    store, cfg, vi, src = book(tmp_path, context_mode='story', use_summary=True, summary_window=3)
    vietnamese_ocr(monkeypatch, [])
    run_ocr(store, cfg.id, vi)
    nxt = store.get_chapter(cfg.id, src)
    ctx = load_context(store, cfg.id, nxt)
    assert 'Ta là Bóng Tối.' in ctx.style_reference
    asyncio.run(backfill_summaries(store, cfg.id, nxt, ctx))
    assert store.get_chapter(cfg.id, vi).summary and ctx.summaries
    vi_text, src_text = learn_sample(store, cfg.id, [vi])
    assert 'Ngươi là ai?!' in vi_text and src_text == ''


def test_toggle_vi_source_requires_confirm_and_resets_ocr(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.jobs import JobManager
    from app.manga_api import router_for
    from app.manga import sync_bubbles
    store, cfg, vi, src = book(tmp_path)
    ch = store.get_chapter(cfg.id, src)
    ch.pages[0].bubbles = [Bubble(box=[100, 100, 100, 100], src='Who are you?', vi='Ngươi là ai?')]
    ch.pages[0].ocr_done = True; sync_bubbles(ch, from_bubbles=True); store.save_chapter(cfg.id, ch)
    app = FastAPI(); app.include_router(router_for(store, JobManager(store)))
    url = f'/api/series/{cfg.id}/chapters/{src}/manga/vi-source'
    with TestClient(app) as client:
        from app.storage import Conflict
        with pytest.raises(Conflict):client.post(url, json={'value': True})
        got = client.post(url, json={'value': True, 'confirm': True}).json()
        assert got['vi_source'] and got['paragraphs'] == [] and not got['pages'][0]['ocr_done'] and got['status'] == 'new'
        assert client.post(f'/api/series/{cfg.id}/chapters/{vi}/manga/vi-source', json={'value': False}).json()['vi_source'] is False


def test_crop_ocr_on_vi_source_sets_translation(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.jobs import JobManager
    from app.manga_api import router_for
    store, cfg, vi, _ = book(tmp_path)
    prompts = []; vietnamese_ocr(monkeypatch, prompts)
    app = FastAPI(); app.include_router(router_for(store, JobManager(store)))
    path = f'/api/series/{cfg.id}/chapters/{vi}/pages/0/bubbles'
    with TestClient(app) as client:
        bid = client.post(path, json={'box': [100, 100, 400, 300]}).json()['pages'][0]['bubbles'][0]['id']
        ch = client.post(path + '/' + bid + '/ocr').json()['chapter']
    assert 'Vietnamese' in prompts[-1]
    assert ch['paragraphs'][0]['src'] == '' and ch['paragraphs'][0]['vi'] == 'Ngươi là ai?!\nTa là Bóng Tối.'


def test_files_import_request_accepts_vi_source():
    from app.manga_files import FilesImport
    body = FilesImport(token='x' * 20, items=[{'name': 'a.cbz', 'number': 1}], vi_source=True)
    assert body.vi_source
