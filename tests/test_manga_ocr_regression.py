"""Regression tests with synthetic pages and mocked OCR responses."""
import json

import pytest
from PIL import Image

from app.providers.base import LLMResult
from tests.test_manga_regions import run, store_with_page


def line(text, y=300):
    return dict(text=text, box=[300, y, 150, 100])


@pytest.fixture
def page(tmp_path, monkeypatch):
    store, cfg, cid = store_with_page(tmp_path, Image.new("RGB", (800, 800), "white"))

    def read(rows, **kwargs):
        async def reply(config, **kw):
            assert kw["task"] == "manga_ocr"
            return LLMResult(text=json.dumps(rows))
        monkeypatch.setattr("app.providers.complete_for", reply)
        job = run(store, cfg.id, cid, force=True, **kwargs)
        return job, store.get_chapter(cfg.id, cid)
    return read


def test_empty_reread_keeps_untranslated_text(page):
    _, before = page([line("Hey!")])
    job, after = page([])
    assert job.status == "error" and job.errors
    assert after.pages[0].bubbles == before.pages[0].bubbles
    assert after.paragraphs == before.paragraphs and after.status == before.status == "new"


def test_empty_first_read_and_empty_missing_pass_are_valid(page):
    job, blank = page([])
    assert job.status == "done" and blank.pages[0].ocr_done
    _, before = page([line("Hey!")])
    job, after = page([], missing_only=True)
    assert job.status == "done" and after.paragraphs == before.paragraphs


def test_same_words_in_two_places(page):
    page([line("Hey!")])
    for _ in range(2):
        job, ch = page([line("Hey!"), line("Hey!", 700)], missing_only=True)
        assert job.status == "done"
        assert [b.box[1] for b in ch.pages[0].bubbles] == [300, 700]


def test_new_lines_follow_reading_order_without_replacing_ids(page):
    _, before = page([line("Middle"), line("Last", 800)])
    _, after = page([line("First", 50), line("Middle"), line("Next", 600), line("Last", 800)])
    assert [p.src for p in after.paragraphs] == ["First", "Middle", "Next", "Last"]
    assert [p.bubble for p in after.paragraphs[1::2]] == [p.bubble for p in before.paragraphs]


def test_null_is_not_dialogue(page):
    job, ch = page([line(None), line("Valid", 700)])
    assert job.status == "done"
    assert [p.src for p in ch.paragraphs] == ["Valid"]


def test_crop_skips_null(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.jobs import JobManager
    from app.manga_api import router_for

    store, cfg, cid = store_with_page(tmp_path, Image.new("RGB", (800, 800), "white"))
    async def reply(*args, **kwargs):
        return LLMResult(text=json.dumps([line(None), line("Valid")]))
    monkeypatch.setattr("app.providers.complete_for", reply)
    app = FastAPI()
    app.include_router(router_for(store, JobManager(store)))
    path = f"/api/series/{cfg.id}/chapters/{cid}/pages/0/bubbles"
    with TestClient(app) as client:
        bid = client.post(path, json={"box": [100, 100, 400, 300]}).json()["pages"][0]["bubbles"][0]["id"]
        ch = client.post(f"{path}/{bid}/ocr").json()["chapter"]
    assert ch["pages"][0]["bubbles"][0]["src"] == "Valid"
