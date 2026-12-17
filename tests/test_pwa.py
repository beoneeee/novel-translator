"""Offline downloads depend on stable content revisions and delayed reading sync."""
from fastapi.testclient import TestClient

from app.main import app


def test_pwa_assets_available_to_phone():
    with TestClient(app, client=("192.168.1.20", 1234)) as phone:
        manifest = phone.get("/manifest.webmanifest").json()
        assert manifest["display"] == "standalone"
        assert manifest["start_url"] == "/"
        for asset in ["/sw.js", "/offline.js", "/ui-shell.js", "/ui-shell.css", "/workspace.css", "/icons/apple-touch-icon.png"] + [i["src"] for i in manifest["icons"]]:
            response = phone.get(asset)
            assert response.status_code == 200
            assert len(response.content) > 0
        # Installing the PWA must not grant a phone editing access.
        assert phone.post("/api/series", json={"title": "Blocked"}).status_code == 403


def test_revision_changes_for_same_second_edits():
    with TestClient(app) as client:
        sid = client.post("/api/series", json={"title": "PWA revision"}).json()["id"]
        url = f"/api/series/{sid}/chapters"
        client.post(url, json={"text": "Original", "translated": True})
        before = client.get(url).json()[0]
        client.patch(url + "/0001/paragraphs/1", json={"vi": "Revised!"})
        after = client.get(url).json()[0]
        assert before["revision"] != after["revision"]
        assert len(after["revision"]) == 64


def test_delayed_offline_sync_does_not_replace_newer_reading():
    with TestClient(app) as client:
        sid = client.post("/api/series", json={"title": "PWA sync"}).json()["id"]
        url = f"/api/series/{sid}/reading"
        newer = {"bookmark": {"cid": "0002", "para": 20}, "bookmark_at": 2000,
                 "pos": {"0002": 20}, "pos_at": {"0002": 2000},
                 "last": {"cid": "0002", "para": 20, "at": 2000}}
        assert client.patch(url, json=newer).status_code == 200
        with TestClient(app, client=("192.168.1.20", 1234)) as phone:
            stale = {"bookmark": None, "bookmark_at": 1000, "pos": {"0002": 5}, "pos_at": {"0002": 1000},
                     "last": {"cid": "0002", "para": 5, "at": 1000}}
            result = phone.patch(url, json=stale).json()
            assert result["bookmark"] == newer["bookmark"]
            assert result["pos"]["0002"] == 20
            assert result["last"]["para"] == 20
            # Newer offline action, including clearing a bookmark, must be applied.
            result = phone.patch(url, json={**stale, "bookmark_at": 3000, "pos_at": {"0002": 3000}}).json()
            assert result["bookmark"] is None and result["pos"]["0002"] == 5
            assert phone.patch(url, json={"bookmark": None, "bookmark_at": "NaN"}).status_code == 400


def test_service_worker_version_follows_shell_content(monkeypatch, tmp_path):
    """Sửa app.js / style.css thì sw.js đổi phiên bản, để PWA đã cài trên điện thoại nhận bản mới."""
    import shutil
    import app.main as m

    static = tmp_path / "static"
    shutil.copytree(m.STATIC_DIR, static, ignore=shutil.ignore_patterns("fonts", "icons"))
    monkeypatch.setattr(m, "STATIC_DIR", static)
    with TestClient(app) as c:
        r1 = c.get("/sw.js")
        assert r1.status_code == 200 and "javascript" in r1.headers["content-type"]
        assert r1.headers["cache-control"] == "no-cache"
        assert "nt-shell-v1" not in r1.text and "const SHELL = 'nt-shell-" in r1.text
        assert c.get("/sw.js").text == r1.text          # không đổi gì thì giữ nguyên phiên bản
        (static / "app.js").write_text((static / "app.js").read_text(encoding="utf-8") + "\n// sửa\n", encoding="utf-8")
        previous = c.get("/sw.js").text
        assert previous != r1.text
        for name in ("ui-shell.js", "ui-shell.css", "workspace.css", "sw.js"):
            asset = static / name
            asset.write_text(asset.read_text(encoding='utf-8') + '\n/* UI build changed */\n', encoding='utf-8')
            current = c.get('/sw.js').text
            assert current != previous, f'{name} must invalidate the offline app shell'
            previous = current


def test_importer_zip_is_a_download_instead_of_app_html():
    with TestClient(app) as c:
        # /api/ bypasses even the old service worker already installed in the user's browser.
        for path in ['/novel-importer-extension.zip', '/api/web-import/extension.zip']:
            response = c.get(path)
            assert response.status_code == 200 and response.content.startswith(b'PK\x03\x04')
            assert response.headers['content-type'] == 'application/zip'
            assert 'attachment;' in response.headers['content-disposition']
            assert 'novel-importer-extension.zip' in response.headers['content-disposition']
            assert response.headers['cache-control'] == 'no-cache'
