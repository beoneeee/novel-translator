"""Chapter chain imports through a local-only Chrome bridge, using synthetic prose."""
import base64
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from app.main import app, STATIC_DIR
from app.storage import BadRequest
from app.web_import import chapter_url, parse_chapter, image_url


def url(n, prefix="wm"):
    return f"https://reigokaitranslations.com/2020/12/08/{prefix}-chapter-{n}-test/"


PROSE = "The traveller stopped by the river and carefully opened the old map. A new path appeared beyond the forest."
LEGACY_IMAGE = 'https://isekailunatic.files.wordpress.com/2021/05/235k8ayzlg6bcp3mfxl3e7gr80qi_1cuz_nk_xc_hean.jpg.580.jpg?w=410'


def test_legacy_wordpress_image_url_and_protocol_normalization():
    assert image_url(LEGACY_IMAGE, url(291)) == LEGACY_IMAGE
    assert image_url(LEGACY_IMAGE.replace('https:', 'http:'), url(291)) == LEGACY_IMAGE
    assert image_url(LEGACY_IMAGE + '#photo', url(291)) == LEGACY_IMAGE
    moved = LEGACY_IMAGE.replace('isekailunatic.files.wordpress.com/', 'isekailunatic.wordpress.com/wp-content/uploads/')
    assert image_url(moved, url(291)) == moved
    p = parse_chapter(url(291), 'WM – Chapter 291: Test', f'<p>{PROSE}</p><img src="{LEGACY_IMAGE}"><p>{PROSE}</p>')
    assert p.blocks[1] == {'url': LEGACY_IMAGE}


@pytest.mark.parametrize('address', [
    'https://images.local/image.jpg',
    'https://192.168.1.1/image.jpg', 'https://127.0.0.1/image.jpg',
    'https://user:password@isekailunatic.files.wordpress.com/image.jpg',
    'https://isekailunatic.files.wordpress.com:8443/image.jpg',
    'file:///tmp/image.jpg', 'http://isekailunatic.files.wordpress.com:443/image.jpg',
    'https://isekailunatic.wordpress.com/wp-admin/', 'https://isekailunatic.wordpress.com/wp-login.php',
])
def test_image_support_rejects_private_or_invalid_urls(address):
    with pytest.raises(BadRequest): image_url(address, url(291))


def test_import_legacy_wordpress_image_without_losing_next_chapter():
    with TestClient(app) as c:
        sid = c.post('/api/series', json={'title': 'Legacy media import', 'provider': 'mock'}).json()['id']
        job = c.post(f'/api/series/{sid}/web-import', json={'url': url(291), 'count': 1}).json()
        body = page(291, 292)
        body['html'] = f'<p>{PROSE}</p><img src="{LEGACY_IMAGE}"><p><a href="{url(292)}">Next Chapter</a></p>'
        body['images'] = [{'url': LEGACY_IMAGE, 'mime': 'image/jpeg', 'data': base64.b64encode(b'\xff\xd8\xfflegacy-jpeg-fixture').decode()}]
        assert send(c, pending(c), body).status_code == 200
        result = finished(c, job['id'])
        assert result['status'] == 'done' and result['next_url'] == url(292)
        chapter = c.get(f'/api/series/{sid}/chapters/0291').json()
        saved = chapter['paragraphs'][1]['img']
        assert saved.endswith('.jpg')
        assert c.get(f'/api/series/{sid}/images/{saved}').content == b'\xff\xd8\xfflegacy-jpeg-fixture'


def page(n, next_n=None, image=False, next_prefix="wm"):
    nav = f'<p><a href="{url(n - 1)}">Previous Chapter</a> | <a href="{url(next_n, next_prefix)}">Next Chapter</a></p>' if next_n else ""
    html = f'<p>The traveller <em>stopped</em> by the river.</p><p>{PROSE}</p>'
    images = []
    if image:
        image_url = "https://i0.wp.com/reigokaitranslations.com/example.png"
        html += f'<figure><img src="{image_url}"></figure><p>{PROSE}</p>'
        images = [{"url": image_url, "mime": "image/png", "data": base64.b64encode(b"\x89PNG\r\n\x1a\nillustration").decode()}]
    html += nav + '<p>Support my translations on Patreon!</p><p>Not novel text.</p><div class="sharedaddy">Share this!</div>'
    return {"url": url(n), "title": f"WM – Chapter {n}: Test", "html": html, "images": images}


def wait(c, predicate, timeout=4):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = predicate()
        if value:
            return value
        time.sleep(0.015)
    raise AssertionError("Background import did not reach expected state")


BRIDGE = {"X-Novel-Importer": "1"}


def pending(c):
    return wait(c, lambda: c.get("/api/web-import/bridge", headers=BRIDGE).json())


def send(c, session, body):
    return c.post(f"/api/web-import/bridge/{session['id']}/page", json=body,
                  headers={**BRIDGE, "X-Import-Token": session["token"]})


def finished(c, jid):
    return wait(c, lambda: (j if (j := c.get(f"/api/jobs/{jid}").json())["status"] not in ("queued", "running") else None))


def create(c, **kw):
    sid = c.post("/api/series", json={"title": "Web import fixture", "provider": "mock", "source_lang": "en"}).json()["id"]
    job = c.post(f"/api/series/{sid}/web-import", json={"url": url(187), "count": 2, **kw})
    assert job.status_code == 200, job.text
    return sid, job.json()["id"]


def test_parser_keeps_paragraphs_inline_text_images_and_only_chapter_navigation():
    p = page(187, 188, image=True)
    parsed = parse_chapter(p["url"], p["title"], p["html"])
    assert parsed.blocks[0] == "The traveller stopped by the river."
    assert isinstance(parsed.blocks[2], dict)
    assert parsed.next_url == url(188)
    assert all("Patreon" not in b and "Not novel" not in b and "Share this" not in b for b in parsed.blocks if isinstance(b, str))
    # A navigation row at the top is removed without dropping the following prose.
    parsed = parse_chapter(p["url"], p["title"], f'<p><a href="{url(186)}">Previous Chapter</a> | <a href="{url(188)}">Next Chapter</a></p><p>{PROSE}</p>')
    assert parsed.blocks == [PROSE]


@pytest.mark.parametrize("value", ["http://127.0.0.1:8000", "https://library.local/chapter-1/", "https://reigokaitranslations.com:8443/2020/12/08/wm-chapter-1-test/", "https://user@reigokaitranslations.com/2020/12/08/wm-chapter-1-test/"])
def test_only_supported_public_chapter_links(value):
    with pytest.raises(BadRequest):
        chapter_url(value)


@pytest.mark.parametrize('number,slug', [(232.5, '232.5'), (232.5, '232-5'), (232.25, '232.25'), (232.25, '232-25')])
def test_decimal_chapter_urls_and_titles(number, slug):
    p = page(number, 233)
    address = url(slug)
    parsed = parse_chapter(address, p['title'], p['html'])
    assert parsed.number == number and parsed.url == address
    assert parsed.next_url == url(233)


@pytest.mark.parametrize('slug,title_number', [('232.5', 232.6), ('232-5', 232.6), ('232.5', 232), ('232', 232.5)])
def test_corrected_heading_takes_precedence_over_an_old_slug(slug, title_number):
    parsed = parse_chapter(url(slug), f'Chapter {title_number}: Test', f'<p>{PROSE}</p>')
    assert parsed.number == title_number and parsed.url == url(slug)


def test_chapter_with_numeric_title_is_still_integer():
    assert parse_chapter(url('232-5-years-later'), 'Chapter 232: 5 years later', f'<p>{PROSE}</p>').number == 232
    with pytest.raises(BadRequest):
        parse_chapter(url('232-555'), 'Chapter 232.555: Test', f'<p>{PROSE}</p>')


SIDE_CHAPTER_URL = 'https://reigokaitranslations.com/2021/02/17/wm-231-5-gossip-the-depression-of-a-certain-holy-maiden/'
TYPO_UNICODE_URL = 'https://reigokaitranslations.com/2021/11/09/wm-chaptr-312-great-demon-lord-subjugation-after-%e2%91%a0/'
TYPO_UNICODE_CANONICAL = TYPO_UNICODE_URL.replace('%e2%91%a0', '%E2%91%A0')


@pytest.mark.parametrize('address', [TYPO_UNICODE_URL, TYPO_UNICODE_CANONICAL,
    TYPO_UNICODE_URL.replace('%e2%91%a0', '①'), TYPO_UNICODE_URL+'?share=1#top'])
def test_actual_chaptr_312_unicode_link_preserves_spelling_and_series(address):
    assert chapter_url(address) == TYPO_UNICODE_CANONICAL
    parsed = parse_chapter(address,'WM – Chapter 312: Great Demon Lord Subjugation After ①',f'<p>{PROSE}</p>')
    assert parsed.number == 312 and parsed.url == TYPO_UNICODE_CANONICAL
    assert parsed.series_key == 'title:wm'
    assert '/wm-chaptr-312-' in parsed.url  # Never invent a different chapter-312 URL.


def test_unicode_title_slug_with_normal_chapter_word_and_typo_heading():
    address = TYPO_UNICODE_URL.replace('chaptr-', 'chapter-')
    parsed=parse_chapter(address,'WM – Chaptr 312: After ①',f'<p>{PROSE}</p>')
    assert parsed.number == 312 and parsed.series_key == 'title:wm'
    assert parse_chapter(TYPO_UNICODE_URL,'WM – Chapter 313: Corrected heading',f'<p>{PROSE}</p>').number == 313


@pytest.mark.parametrize('suffix', ['%2fextra', '%5cextra', '%00', '%FF', '%zz'])
def test_unicode_slug_support_does_not_accept_invalid_or_encoded_path_separators(suffix):
    with pytest.raises(BadRequest):
        chapter_url(url(312).rstrip('/')+'-'+suffix+'/')


def test_chain_continues_through_chaptr_and_unicode_without_overwriting_existing_chapters():
    with TestClient(app) as c:
        sid = c.post('/api/series',json={'title':'Typo unicode chain','provider':'mock'}).json()['id']
        c.post(f'/api/series/{sid}/chapters',json={'number':312,'text':'Keep my existing translation.','translated':True})
        before = c.get(f'/api/series/{sid}/chapters/0312').json()
        job = c.post(f'/api/series/{sid}/web-import',json={'url':url(311),'count':3}).json()
        first = page(311)
        first['html'] = f'<p>{PROSE}</p><p><a href="{TYPO_UNICODE_URL}">Next Chapter</a></p>'
        assert send(c,pending(c),first).status_code == 200
        session = pending(c)
        assert session['url'] == TYPO_UNICODE_CANONICAL
        next_url = url(313).replace('-test/', '-after-%E2%91%A1/')
        middle = {'url':TYPO_UNICODE_URL.replace('%e2%91%a0','①'), 'title':'WM – Chapter 312: After ①',
            'html':f'<p>{PROSE}</p><p><a href="{next_url}">Next Chapter</a></p>', 'images':[]}
        assert send(c,session,middle).status_code == 200
        last = page(313,314)
        last['url'] = next_url
        assert send(c,pending(c),last).status_code == 200
        result = finished(c,job['id'])
        assert result['status'] == 'done' and result['created_ids'] == ['0311','0313']
        assert result['skipped_ids'] == ['0312']
        assert c.get(f'/api/series/{sid}/chapters/0312').json() == before


def test_import_can_start_directly_from_the_actual_chaptr_312_link():
    with TestClient(app) as c:
        sid = c.post('/api/series',json={'title':'Start typo chapter','provider':'mock'}).json()['id']
        response = c.post(f'/api/series/{sid}/web-import',json={'url':TYPO_UNICODE_URL,'count':1})
        assert response.status_code == 200
        payload = {'url':TYPO_UNICODE_URL,'title':'WM – Chapter 312: After ①','html':f'<p>{PROSE}</p>','images':[]}
        assert send(c,pending(c),payload).status_code == 200
        assert finished(c,response.json()['id'])['created_ids'] == ['0312']
        assert c.get(f'/api/series/{sid}/chapters/0312').json()['source_url'] == TYPO_UNICODE_CANONICAL


@pytest.mark.parametrize('title', ['WM – 231.5: Gossip - The depression of a certain holy maiden', 'WM - 231.5: Gossip', 'WM 231.5: Gossip', 'WM – Chapter 231.5: Gossip'])
def test_actual_side_chapter_link_without_chapter_word(title):
    assert chapter_url(SIDE_CHAPTER_URL) == SIDE_CHAPTER_URL
    chapter = parse_chapter(SIDE_CHAPTER_URL, title, f'<p>{PROSE}</p><p><a href="{url(232)}">Next Chapter</a></p>')
    assert chapter.number == 231.5 and chapter.next_url == url(232)
    assert chapter.series_key == 'title:wm'


def test_side_chapter_heading_can_be_corrected_but_still_requires_recognizable_number():
    assert parse_chapter(SIDE_CHAPTER_URL,'WM – 231.6: Gossip',f'<p>{PROSE}</p>').number == 231.6
    # The book label also comes from the page heading, never the slug prefix.
    assert parse_chapter(SIDE_CHAPTER_URL,'Other – 231.5: Gossip',f'<p>{PROSE}</p>').series_key=='title:other'
    with pytest.raises(BadRequest):
        parse_chapter(SIDE_CHAPTER_URL,'WM – 231.555: Gossip',f'<p>{PROSE}</p>')


def test_import_chain_changes_slug_style_at_side_chapter():
    with TestClient(app) as c:
        sid = c.post('/api/series', json={'title': 'Side chapter chain', 'provider': 'mock'}).json()['id']
        job = c.post(f'/api/series/{sid}/web-import', json={'url': url(231), 'count': 3}).json()
        first = page(231)
        first['html'] = f'<p>{PROSE}</p><p><a href="{SIDE_CHAPTER_URL}">Next Chapter</a></p>'
        assert send(c, pending(c), first).status_code == 200
        middle = page(231.5, 232)
        middle.update(url=SIDE_CHAPTER_URL, title='WM – 231.5: Gossip')
        session = pending(c)
        assert session['url'] == SIDE_CHAPTER_URL
        assert send(c, session, middle).status_code == 200
        assert send(c, pending(c), page(232, 233)).status_code == 200
        result = finished(c, job['id'])
        assert result['status'] == 'done' and result['created_ids'] == ['0231', '0231.5', '0232']


@pytest.mark.parametrize('decimal_slug', ['232.5', '232-5'])
def test_import_chain_includes_decimal_chapter_without_overwriting_integer(decimal_slug):
    with TestClient(app) as c:
        sid = c.post('/api/series', json={'title': 'Decimal chapter import', 'provider': 'mock'}).json()['id']
        job = c.post(f'/api/series/{sid}/web-import', json={'url': url(232), 'count': 3}).json()
        first = page(232)
        first['html'] = f'<p>{PROSE}</p><p><a href="{url(decimal_slug)}">Next Chapter</a></p>'
        assert send(c, pending(c), first).status_code == 200
        session = pending(c)
        assert session['url'] == url(decimal_slug)
        middle = page(232.5, 233)
        middle['url'] = url(decimal_slug)
        assert send(c, session, middle).status_code == 200
        last = pending(c)
        assert last['url'] == url(233)
        assert send(c, last, page(233, 234)).status_code == 200
        result = finished(c, job['id'])
        assert result['status'] == 'done' and result['created_ids'] == ['0232', '0232.5', '0233']
        assert result['next_url'] == url(234)
        metas = c.get(f'/api/series/{sid}/chapters').json()
        assert [m['number'] for m in metas] == [232, 232.5, 233]
        decimal = c.get(f'/api/series/{sid}/chapters/0232.5').json()
        assert decimal['number'] == 232.5 and decimal['source_url'] == url(decimal_slug)


def test_import_count_skip_existing_preserve_images_and_provenance():
    with TestClient(app) as c:
        sid, jid = create(c)
        c.post(f"/api/series/{sid}/chapters", json={"number": 187, "text": "Existing translation stays intact.", "translated": True})
        # The task's snapshot may precede this insertion; create duplicate must never overwrite.
        # Start after seeding, so this test also exercises the explicit skip path.
        c.post(f"/api/jobs/{jid}/cancel")
        finished(c, jid)
        job = c.post(f"/api/series/{sid}/web-import", json={"url": url(187), "count": 2}).json()
        one = pending(c); assert one["url"] == url(187)
        assert send(c, one, page(187, 188)).status_code == 200
        two = pending(c); assert two["url"] == url(188)
        assert send(c, two, page(188, 189, image=True)).status_code == 200
        done = finished(c, job["id"])
        assert done["status"] == "done"
        assert done["chapters_done"] == 2 and done["created_ids"] == ["0188"] and done["skipped_ids"] == ["0187"]
        assert done["next_url"] == url(189)
        old = c.get(f"/api/series/{sid}/chapters/0187").json()
        assert old["paragraphs"][0]["vi"] == "Existing translation stays intact."
        chapter = c.get(f"/api/series/{sid}/chapters/0188").json()
        assert chapter["source_url"] == url(188) and chapter["source_next_url"] == url(189)
        assert chapter["paragraphs"][2]["img"]
        assert c.get(f"/api/series/{sid}/images/" + chapter["paragraphs"][2]["img"]).status_code == 200
        assert c.get("/api/web-import/bridge", headers=BRIDGE).json() is None


def test_import_and_translate_new_chapters_with_mock():
    with TestClient(app) as c:
        sid, jid = create(c, translate=True)
        assert send(c, pending(c), page(187, 188)).status_code == 200
        assert send(c, pending(c), page(188)).status_code == 200
        assert finished(c, jid)["status"] == "done"
        assert all(m["status"] == "done" for m in c.get(f"/api/series/{sid}/chapters").json())
        assert all(p["vi"] for p in c.get(f"/api/series/{sid}/chapters/0188").json()["paragraphs"])


def test_cycle_and_cross_series_links_stop_without_losing_imported_chapter():
    for next_n, next_prefix in [(187, "wm"), (188, "tsuki")]:
        with TestClient(app) as c:
            sid, jid = create(c)
            assert send(c, pending(c), page(187, next_n, next_prefix=next_prefix)).status_code == 200
            if next_prefix != 'wm':
                other=page(next_n)
                other.update(url=url(next_n,next_prefix),title=f'Tsuki – Chapter {next_n}: Other book')
                assert send(c,pending(c),other).status_code == 200
            done = finished(c, jid)
            # "chương tiếp" trỏ về chính trang này = chương cuối hiện có: kết thúc bình thường, không báo lỗi
            assert done["status"] == ("done" if next_n == 187 else "error") and done["created_ids"] == ["0187"]
            assert len(c.get(f"/api/series/{sid}/chapters").json()) == 1


def test_cancel_waiting_browser_and_token_is_required():
    with TestClient(app) as c:
        sid, jid = create(c)
        session = pending(c)
        assert c.get("/api/web-import/bridge").status_code == 400
        assert c.post(f"/api/web-import/bridge/{jid}/page", json=page(187), headers=BRIDGE).status_code == 400
        assert send(c, session, page(188)).status_code == 400
        with TestClient(app, client=("192.168.1.50", 40000)) as phone:
            assert phone.get("/api/web-import/bridge", headers=BRIDGE).status_code == 400
            assert phone.post(f"/api/series/{sid}/web-import", json={"url": url(187)}).status_code == 403
        c.post(f"/api/jobs/{jid}/cancel")
        assert finished(c, jid)["status"] == "cancelled"
        assert c.get(f"/api/series/{sid}/chapters").json() == []


def test_bad_or_missing_images_and_page_errors_leave_source_unmodified():
    with TestClient(app) as c:
        sid, jid = create(c)
        session = pending(c)
        p = page(187, image=True); p["images"] = []
        assert send(c, session, p).status_code == 200
        assert finished(c, jid)["status"] == "error"
        assert c.get(f"/api/series/{sid}/chapters").json() == []
        job = c.post(f"/api/series/{sid}/web-import", json={"url": url(187)}).json()
        session = pending(c)
        assert c.post(f"/api/web-import/bridge/{job['id']}/fail", json={"message": "Website verification is still pending"},
                      headers={**BRIDGE, "X-Import-Token": session["token"]}).status_code == 200
        assert "verification" in finished(c, job["id"])["errors"][0]


def test_extension_archive_contains_only_extension_code():
    with zipfile.ZipFile(STATIC_DIR / "novel-importer-extension.zip") as archive:
        assert "novel-translator-importer/manifest.json" in archive.namelist()
        assert not any(".env" in name or "data/" in name for name in archive.namelist())
