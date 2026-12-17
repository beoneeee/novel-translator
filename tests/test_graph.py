"""Đồ thị tri thức + chế độ dịch "Theo mạch truyện"."""
import time

import pytest
from fastapi.testclient import TestClient

from app.graph import format_graph, merge, relevant
from app.main import app
from app.models import StoryGraph


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def wait_job(c, job_id, timeout=10):
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = c.get(f"/api/jobs/{job_id}").json()
        if j["status"] not in ("queued", "running"):
            return j
        time.sleep(0.05)
    raise AssertionError("job không xong")


def mk(c, title, **kw):
    r = c.post("/api/series", json={"title": title, "source_lang": "en", "provider": "mock", "model": "mock", "use_graph": True, "auto_graph": True, **kw})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_merge_keeps_names_flips_reversed_pairs_and_tracks_address_change():
    g = StoryGraph()
    merge(g, {"entities": [
        {"name_vi": "Renato", "names_src": ["Renato"], "kind": "person", "description": "anh hùng"},
        {"name_vi": "Sa-san", "aliases_vi": ["Sasa"], "kind": "person"},
    ], "relations": [
        {"a": "Renato", "b": "Sa-san", "kind": "bạn đồng hành", "a_self": "tôi", "a_calls_b": "Sa-san",
         "b_self": "tớ", "b_calls_a": "Belmont-kun"},
    ]}, [1, 2])
    assert len(g.entities) == 2 and len(g.relations) == 1
    r = g.relations[0]
    # lượt sau mô hình trả cặp theo chiều ngược lại và đổi cách gọi → đảo đúng chiều, ghi nhận từ chương mới
    merge(g, {"entities": [{"name_vi": "Sasa", "kind": "person"}], "relations": [
        {"a": "Sa-san", "b": "Renato", "b_calls_a": "", "a_calls_b": "Renato", "a_self": "tớ"},
    ]}, [7])
    assert len(g.entities) == 2                      # "Sasa" là bí danh đã biết, không tạo trùng
    assert r.b_calls_a == "Renato" and r.a_calls_b == "Sa-san" and r.b_self == "tớ"
    assert r.since_ch == 7 and r.last_ch == 7
    mk_ = next(e for e in g.entities if e.name_vi == "Renato")
    assert mk_.first_ch == 1 and mk_.last_ch == 2

    ents, rels = relevant(g, "Renato looked at the sky.", "en")
    text = format_graph(g, ents, rels)
    assert "Renato ↔ Sa-san (bạn đồng hành)" in text and "gọi Renato là “Renato”" in text


def test_locked_entries_survive_merge():
    g = StoryGraph()
    merge(g, {"entities": [{"name_vi": "Nico", "kind": "person", "description": "nữ thần"}]}, [1])
    g.entities[0].description = "Nữ thần Nico, sửa tay"
    g.entities[0].locked = True
    merge(g, {"entities": [{"name_vi": "Nico", "kind": "person", "description": "mô tả mới"}]}, [2])
    assert g.entities[0].description == "Nữ thần Nico, sửa tay"


def test_build_graph_from_vietnamese_chapters_and_story_mode_prompt(client):
    sid = mk(client, "Do thi", context_mode="prompt")
    # 2 chương bản Việt nhập sẵn + 1 chương gốc tiếng Anh
    client.post(f"/api/series/{sid}/chapters", json={"text": "Mốc gặp Thử.\n“Chào cậu,” Thử nói.", "number": 1, "translated": True})
    client.post(f"/api/series/{sid}/chapters", json={"text": "Mốc và Thử lên đường.", "number": 2, "translated": True})
    client.post(f"/api/series/{sid}/chapters", json={"text": "Mock smiled at Test.", "number": 3})

    job = client.post(f"/api/series/{sid}/graph/build", json={}).json()
    assert job["kind"] == "graph" and job["chapters_total"] == 2
    assert wait_job(client, job["id"])["status"] == "done"
    g = client.get(f"/api/series/{sid}/graph").json()
    assert {e["name_vi"] for e in g["entities"]} == {"Mốc", "Thử"}
    assert g["relations"][0]["a_calls_b"] == "Thử-san" and g["style"].startswith("- Ngôi thứ nhất")
    assert g["built_through"] == ["0001", "0002"]

    # chế độ theo prompt: không có khối đồ thị
    p = client.get(f"/api/series/{sid}/chapters/0003/prompt-preview").json()
    assert "<story_graph>" not in p["user"] and "Continuity with previous chapters" not in p["system"]

    # chế độ theo mạch truyện: đồ thị + hồ sơ văn phong + đoạn trích chương trước + quy tắc ưu tiên
    cfg = client.get(f"/api/series/{sid}").json()
    client.put(f"/api/series/{sid}", json={**cfg, "context_mode": "story"})
    p = client.get(f"/api/series/{sid}/chapters/0003/prompt-preview").json()
    assert "Continuity with previous chapters" in p["system"] and "never override the scene's meaning" in p["system"]
    assert "<story_graph>" in p["user"] and "Mốc ← Mock" in p["user"]
    assert "Mốc xưng “tôi”, gọi Thử là “Thử-san”" in p["user"]
    assert "<style_profile>" in p["user"] and "<style_reference>" in p["user"] and "Mốc và Thử lên đường." in p["user"]

    # dịch chương 3 → đồ thị tự cập nhật thêm chương này
    wait_job(client, client.post(f"/api/series/{sid}/translate", json={}).json()["id"])
    assert "0003" in client.get(f"/api/series/{sid}/graph").json()["built_through"]


def test_graph_edits_lock_and_rebuild_keeps_them(client):
    sid = mk(client, "Sua do thi")
    client.post(f"/api/series/{sid}/chapters", json={"text": "Mốc gặp Thử.", "number": 1, "translated": True})
    wait_job(client, client.post(f"/api/series/{sid}/graph/build", json={}).json()["id"])
    g = client.get(f"/api/series/{sid}/graph").json()
    moc = next(e for e in g["entities"] if e["name_vi"] == "Mốc")
    r = g["relations"][0]

    e = client.patch(f"/api/series/{sid}/graph/entities/{moc['id']}", json={"description": "Anh hùng nước Thủy"}).json()
    assert e["locked"] is True and e["description"] == "Anh hùng nước Thủy"
    rr = client.patch(f"/api/series/{sid}/graph/relations/{r['id']}", json={"a_calls_b": "cô Thử"}).json()
    assert rr["locked"] is True and rr["a_calls_b"] == "cô Thử"
    s = client.put(f"/api/series/{sid}/graph/style", json={"style": "- Giọng hài hước"}).json()
    assert s["style_locked"] is True

    wait_job(client, client.post(f"/api/series/{sid}/graph/build", json={"rebuild": True}).json()["id"])
    g = client.get(f"/api/series/{sid}/graph").json()
    moc = next(e for e in g["entities"] if e["name_vi"] == "Mốc")
    assert moc["description"] == "Anh hùng nước Thủy"
    assert g["relations"][0]["a_calls_b"] == "cô Thử"
    assert g["style"] == "- Giọng hài hước"

    # xóa thực thể kéo theo quan hệ của nó
    client.delete(f"/api/series/{sid}/graph/entities/{moc['id']}")
    g = client.get(f"/api/series/{sid}/graph").json()
    assert all(x["name_vi"] != "Mốc" for x in g["entities"]) and g["relations"] == []


def test_build_requires_translated_chapters(client):
    sid = mk(client, "Chua dich")
    client.post(f"/api/series/{sid}/chapters", json={"text": "Hello.", "number": 1})
    assert client.post(f"/api/series/{sid}/graph/build", json={}).status_code == 400


def test_new_terms_detected_suggested_and_accepted(client):
    sid = mk(client, "Tu moi")
    assert client.get(f"/api/series/{sid}").json()["context_mode"] == "story"      # mặc định mới
    client.post(f"/api/series/{sid}/chapters", json={"text": "Mock smiled.\nMock left.", "number": 1})
    client.post(f"/api/series/{sid}/chapters", json={"text": "Mock came back.", "number": 2})
    job = client.post(f"/api/series/{sid}/translate", json={}).json()
    j = wait_job(client, job["id"])
    assert j["new_terms"] == 1                                   # chỉ ghi nhận một lần dù xuất hiện ở 2 chương
    terms = client.get(f"/api/series/{sid}/new-terms").json()
    assert len(terms) == 1
    t = terms[0]
    assert (t["source"], t["used"], t["kind"], t["status"]) == ("Mock", "Mốc", "title", "pending")
    assert t["suggestions"] == ["Giả Lập Sư", "Mô Phỏng Giả"] and t["chapters"] == ["0001", "0002"]
    assert t["first_ch"] == 1

    # bản dịch đang dùng "Mốc" ở chương 1 → chốt phương án khác thì sửa luôn trong chương
    client.patch(f"/api/series/{sid}/chapters/0001/paragraphs/1", json={"vi": "Mốc mỉm cười."})
    r = client.post(f"/api/series/{sid}/new-terms/{t['id']}/accept", json={"target": "Giả Lập Sư"}).json()
    assert r["replaced"] == 1 and r["term"]["status"] == "accepted"
    assert client.get(f"/api/series/{sid}/chapters/0001").json()["paragraphs"][0]["vi"] == "Giả Lập Sư mỉm cười."
    g = client.get(f"/api/series/{sid}/glossary").json()
    assert [(x["source"], x["target"], x["kind"], x["locked"]) for x in g] == [("Mock", "Giả Lập Sư", "title", True)]

    # dịch lại chương khác: từ đã chốt không bị báo lại
    client.post(f"/api/series/{sid}/chapters", json={"text": "Mock again.", "number": 3})
    assert wait_job(client, client.post(f"/api/series/{sid}/translate", json={}).json()["id"])["new_terms"] == 0
    assert len(client.get(f"/api/series/{sid}/new-terms").json()) == 1


def test_new_term_dismiss_and_toggle(client):
    sid = mk(client, "Tu moi 2", detect_new_terms=False)
    client.post(f"/api/series/{sid}/chapters", json={"text": "Ordinary weather.", "number": 1})
    assert wait_job(client, client.post(f"/api/series/{sid}/translate", json={}).json()["id"])["new_terms"] == 0
    cfg = client.get(f"/api/series/{sid}").json()
    client.put(f"/api/series/{sid}", json={**cfg, "detect_new_terms": True})
    client.post(f"/api/series/{sid}/chapters", json={"text": "Mock two.", "number": 2})
    wait_job(client, client.post(f"/api/series/{sid}/translate", json={}).json()["id"])
    t = client.get(f"/api/series/{sid}/new-terms").json()[0]
    assert client.post(f"/api/series/{sid}/new-terms/{t['id']}/dismiss").json()["status"] == "dismissed"
    assert client.get(f"/api/series/{sid}/glossary").json() == []


def test_graph_scans_decimal_chapters_and_keeps_manual_edits_on_incremental_scan(client):
    sid = mk(client, 'Decimal graph')
    client.post(f'/api/series/{sid}/chapters', json={'text':'Mốc gặp Thử.', 'number':232.5, 'translated':True})
    job = client.post(f'/api/series/{sid}/graph/build', json={}).json()
    assert wait_job(client, job['id'])['status'] == 'done'
    graph = client.get(f'/api/series/{sid}/graph').json()
    assert graph['built_through'] == ['0232.5']
    assert all(e['first_ch'] == 232.5 for e in graph['entities'])
    assert graph['relations'][0]['since_ch'] == 232.5
    eid = graph['entities'][0]['id']
    client.patch(f'/api/series/{sid}/graph/entities/{eid}', json={'description':'Ghi chú đã chỉnh sửa'})
    client.post(f'/api/series/{sid}/chapters', json={'text':'Mốc lên đường.', 'number':233, 'translated':True})
    job = client.post(f'/api/series/{sid}/graph/build', json={'chapter_ids':['0233']}).json()
    assert job['chapters_total'] == 1
    assert wait_job(client, job['id'])['status'] == 'done'
    graph = client.get(f'/api/series/{sid}/graph').json()
    assert graph['built_through'] == ['0232.5', '0233']
    assert next(e for e in graph['entities'] if e['id'] == eid)['description'] == 'Ghi chú đã chỉnh sửa'
