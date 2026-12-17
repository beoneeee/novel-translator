import asyncio
import base64

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.storage import BadRequest
from app.web_import import download_image
from tests.test_web_import import LEGACY_IMAGE, BRIDGE, create, pending, page, send, finished


def test_public_image_download_follows_supported_redirect_and_preserves_identity():
    seen = []
    def handle(request):
        seen.append(str(request.url))
        if len(seen) == 1:
            return httpx.Response(302, headers={'Location':'https://isekailunatic.wordpress.com/wp-content/uploads/2021/05/example.jpg'})
        return httpx.Response(200, headers={'Content-Type':'image/jpeg'}, content=b'\xff\xd8\xffexample')
    result = asyncio.run(download_image(LEGACY_IMAGE, 'https://reigokaitranslations.com/', transport=httpx.MockTransport(handle)))
    assert result['url'] == LEGACY_IMAGE and result['mime'] == 'image/jpeg'
    assert base64.b64decode(result['data']) == b'\xff\xd8\xffexample'
    assert len(seen) == 2


def test_unsupported_redirect_never_gets_requested():
    seen = []
    def handle(request):
        seen.append(str(request.url))
        return httpx.Response(302, headers={'Location':'https://127.0.0.1/private'})
    with pytest.raises(BadRequest):
        asyncio.run(download_image(LEGACY_IMAGE, 'https://reigokaitranslations.com/', transport=httpx.MockTransport(handle)))
    assert seen == [LEGACY_IMAGE]


@pytest.mark.parametrize('response', [
    httpx.Response(403),
    httpx.Response(200, headers={'Content-Type':'text/html'}, content=b'<html>not an image</html>'),
    httpx.Response(200, headers={'Content-Type':'image/jpeg'}, content=b''),
    httpx.Response(200, headers={'Content-Type':'image/jpeg','Content-Length':str(11*1024*1024)}),
    httpx.Response(200, headers={'Content-Type':'image/jpeg'}, content=b'x'*(10*1024*1024+1)),
])
def test_invalid_or_oversize_image_is_not_imported(response):
    with pytest.raises(BadRequest):
        asyncio.run(download_image(LEGACY_IMAGE, 'https://reigokaitranslations.com/', transport=httpx.MockTransport(lambda request: response)))


def test_image_download_error_is_actionable():
    def fail(request): raise httpx.ConnectError('offline')
    with pytest.raises(BadRequest, match='ConnectError'):
        asyncio.run(download_image(LEGACY_IMAGE, 'https://reigokaitranslations.com/', transport=httpx.MockTransport(fail)))


def test_image_bridge_requires_live_job_token_and_imports_downloaded_bytes(monkeypatch):
    import app.web_import as importer
    calls = []
    async def fake_download(url, source):
        calls.append((url, source))
        return {'url':url,'mime':'image/jpeg','data':base64.b64encode(b'\xff\xd8\xfffixture').decode()}
    monkeypatch.setattr(importer, 'download_image', fake_download)
    with TestClient(app) as c:
        sid, jid = create(c)
        session = pending(c)
        endpoint = f'/api/web-import/bridge/{jid}/image'
        assert c.post(endpoint, headers=BRIDGE, json={'url':LEGACY_IMAGE}).status_code == 400
        assert not calls
        headers = {**BRIDGE, 'X-Import-Token':session['token']}
        r = c.post(endpoint, headers=headers, json={'url':LEGACY_IMAGE})
        assert r.status_code == 200 and calls == [(LEGACY_IMAGE, session['url'])]
        body = page(187)
        body['html'] = f'<p>{"A long chapter paragraph with prose. " * 4}</p><img src="{LEGACY_IMAGE}">'
        body['images'] = [r.json()]
        assert send(c, session, body).status_code == 200
        assert finished(c,jid)['status'] == 'done'
        image = c.get(f'/api/series/{sid}/chapters/0187').json()['paragraphs'][1]['img']
        assert c.get(f'/api/series/{sid}/images/{image}').content == b'\xff\xd8\xfffixture'
        assert c.post(endpoint, headers=headers, json={'url':LEGACY_IMAGE}).status_code in (400,409)
        assert len(calls) == 1
