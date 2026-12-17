"""Lettering is presentation metadata. Never rewrite a translation when styling it."""
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import ImageFont
import pytest

from app.config import STATIC_DIR
from app.jobs import JobManager
from app.manga import OCR_SCHEMA, merge_ocr, normalize_ocr, ocr_prompt, sync_bubbles
from app.manga_api import router_for
from app.models import Bubble, SeriesConfig
from app.providers.base import LLMResult
from app.storage import BadRequest
from tests.test_manga import manga_book


def test_ocr_style_and_prior_pages():
    props = OCR_SCHEMA['items']['properties']
    prompt = ocr_prompt(SeriesConfig(title='Fixture'))
    assert 'lettering' in OCR_SCHEMA['items']['required']
    for tone in props['lettering']['enum']:
        assert tone in prompt
        [b] = normalize_ocr([dict(text='Hey!', box=[100, 200, 120, 90], lettering=tone)])
        assert b.lettering == tone and b.src == 'Hey!'
    for invalid in (None, 'NOISE', {}):
        [b] = normalize_ocr([dict(text='Hey!', box=[100, 200, 120, 90], lettering=invalid)])
        assert b.lettering is None
    old = Bubble(box=[100, 200, 120, 90], src='Hey!', vi='Này!')
    assert old.lettering is old.lettering_override is None


def test_reread_updates_automatic_style_only():
    old = Bubble(box=[100, 200, 120, 90], src='Hey!', vi='Này!', lettering='normal', lettering_override='thought')
    new = Bubble(box=[101, 202, 120, 90], src='Hey!', lettering='shout')
    for positions, expected in [(True, 'normal'), (False, 'shout')]:
        [b], _ = merge_ocr([old], [new], positions_only=positions)
        assert (b.id, b.vi, b.lettering_override, b.lettering) == (old.id, old.vi, 'thought', expected)


def test_override_reset_and_crop(tmp_path, monkeypatch):
    store, cfg, cid = manga_book(tmp_path)
    ch = store.get_chapter(cfg.id, cid)
    bubble = Bubble(box=[100, 100, 200, 200], src='Go!', vi='Đi!', lettering='shout')
    ch.pages[0].bubbles = [bubble]
    sync_bubbles(ch, from_bubbles=True)
    store.save_chapter(cfg.id, ch)
    path = f'/api/series/{cfg.id}/chapters/{cid}/pages/0/bubbles/{bubble.id}'
    app = FastAPI()
    app.include_router(router_for(store, JobManager(store)))

    async def call(*args, **kw):
        assert 'lettering' in kw['system']
        return LLMResult(text=json.dumps([dict(text='Go!', lettering='emphasis')]))

    monkeypatch.setattr('app.providers.complete_for', call)
    with TestClient(app) as client:
        with pytest.raises(BadRequest):
            client.patch(path, json={'lettering_override': 'invalid'})
        client.patch(path, json={'lettering_override': 'whisper'}).raise_for_status()
        saved = store.get_chapter(cfg.id, cid)
        assert saved.pages[0].bubbles[0].lettering_override == 'whisper'
        assert not saved.pages[0].bubbles[0].edited
        assert saved.status == ch.status and saved.paragraphs == ch.paragraphs
        data = client.post(path + '/ocr').json()['chapter']['pages'][0]['bubbles'][0]
        assert (data['lettering_override'], data['lettering']) == ('whisper', 'emphasis')
        reset = client.patch(path, json={'lettering_override': None}).json()['pages'][0]['bubbles'][0]
        assert reset['lettering_override'] is None and reset['lettering'] == 'emphasis'
        assert reset['vi'] == 'Đi!'


@pytest.mark.parametrize('family', ['Bangers', 'PatrickHand'])
def test_lettering_font_has_vietnamese_and_is_cached(family):
    filename = f'{family}-Regular.ttf'
    assert filename in (STATIC_DIR/'sw.js').read_text('utf-8')
    assert (STATIC_DIR/'fonts'/f'{family}-OFL.txt').exists()
    font = ImageFont.truetype(str(STATIC_DIR/'fonts'/filename), size=40)
    missing = bytes(font.getmask(chr(0xffff)))
    for c in 'ĐđƠơƯưĂăÂâÊêÔô' + ''.join(map(chr, range(0x1ea0, 0x1efa))):
        assert bytes(font.getmask(c)) != missing, c
