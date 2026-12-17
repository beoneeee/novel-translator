"""Xóa bộ truyện = chuyển vào thùng rác; khôi phục, xóa vĩnh viễn, tự dọn sau 30 ngày."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.main import app, store


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def mk(c, title):
    sid = c.post("/api/series", json={"title": title, "source_lang": "en", "provider": "mock", "model": "mock"}).json()["id"]
    c.post(f"/api/series/{sid}/chapters", json={"number": 1, "text": "Hello there.\n\nSecond paragraph."})
    return sid


def test_delete_moves_to_trash_and_restore_brings_everything_back(client):
    sid = mk(client, "Thung rac khoi phuc")
    r = client.delete(f"/api/series/{sid}").json()
    assert r["ok"] and r["trash_id"].startswith(sid + "__")
    assert client.get(f"/api/series/{sid}").status_code == 404
    assert sid not in [s["id"] for s in client.get("/api/series").json()]
    item = next(t for t in client.get("/api/trash").json() if t["id"] == r["trash_id"])
    assert item["title"] == "Thung rac khoi phuc" and item["chapters"] == 1 and item["days_left"] >= 29

    restored = client.post(f"/api/trash/{r['trash_id']}/restore").json()
    assert restored["id"] == sid
    assert len(client.get(f"/api/series/{sid}/chapters").json()) == 1
    assert r["trash_id"] not in [t["id"] for t in client.get("/api/trash").json()]
    assert not (store.series_dir(sid) / "deleted.json").exists()
    client.delete(f"/api/trash/{client.delete(f'/api/series/{sid}').json()['trash_id']}")


def test_restore_with_taken_id_gets_new_id(client):
    sid = mk(client, "Thung rac trung ten")
    tid = client.delete(f"/api/series/{sid}").json()["trash_id"]
    again = mk(client, "Thung rac trung ten")
    assert again == sid
    restored = client.post(f"/api/trash/{tid}/restore").json()
    assert restored["id"] != sid and restored["id"].startswith(sid)
    assert client.get(f"/api/series/{restored['id']}").json()["id"] == restored["id"]
    for s in (sid, restored["id"]):
        client.delete(f"/api/trash/{client.delete(f'/api/series/{s}').json()['trash_id']}")


def test_purge_and_expiry(client):
    sid = mk(client, "Thung rac xoa han")
    tid = client.delete(f"/api/series/{sid}").json()["trash_id"]
    assert client.delete(f"/api/trash/{tid}").json()["ok"]
    assert not store.trash_dir(tid).exists()
    assert client.post(f"/api/trash/{tid}/restore").status_code == 404

    old = client.delete(f"/api/series/{mk(client, 'Thung rac qua han')}").json()["trash_id"]
    meta_f = store.trash_dir(old) / "deleted.json"
    meta = json.loads(meta_f.read_text(encoding="utf-8"))
    meta["deleted_ts"] = time.time() - 31 * 86400
    meta_f.write_text(json.dumps(meta), encoding="utf-8")
    assert old not in [t["id"] for t in client.get("/api/trash").json()]
    assert not store.trash_dir(old).exists()


def test_bad_trash_id_rejected(client):
    # đường dẫn có ../ không tới được hàm xử lý (định tuyến từ chối), id sai định dạng bị chặn 400
    assert client.post("/api/trash/..%2F..%2Fseries/restore").status_code in (400, 404, 405)
    assert client.post("/api/trash/a..b__20260101T000000/restore").status_code == 400
    assert client.delete("/api/trash/not-valid").status_code == 400
