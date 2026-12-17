import time

import pytest
from fastapi.testclient import TestClient

from app import providers
from app.main import app
from app.providers.base import LLMResult, Provider


class FlakyProvider(Provider):
    """Lần gọi đầu bỏ đoạn [2]; các lần sau trả đủ. Dùng để kiểm tra cơ chế thử lại."""
    id = "flaky"
    label = "flaky"
    calls = 0

    def configured(self):
        return True

    async def complete(self, *, system, user, model, temperature, max_tokens, task="translate"):
        if task != "translate":
            return LLMResult(text="Tóm tắt.")
        FlakyProvider.calls += 1
        import re
        src = user.split("<source>\n")[1].split("\n</source>")[0]
        lines = [f"[{m.group(1)}] VI {m.group(2)}" for m in re.finditer(r"^\[(\d+)\] (.*)$", src, re.M)]
        if FlakyProvider.calls == 1:
            lines = [l for l in lines if not l.startswith("[2]")]
        return LLMResult(text="\n".join(lines))


class NeverTranslatesPara3(Provider):
    id = "stubborn"
    label = "stubborn"

    def configured(self):
        return True

    async def complete(self, *, system, user, model, temperature, max_tokens, task="translate"):
        if task != "translate":
            return LLMResult(text="Tóm tắt.")
        import re
        src = user.split("<source>\n")[1].split("\n</source>")[0]
        lines = [f"[{m.group(1)}] VI {m.group(2)}" for m in re.finditer(r"^\[(\d+)\] (.*)$", src, re.M)]
        return LLMResult(text="\n".join(l for l in lines if not l.startswith("[3]")))


providers._PROVIDERS["flaky"] = FlakyProvider()
providers._PROVIDERS["stubborn"] = NeverTranslatesPara3()


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def mk_series(c, title="Truyện thử", **kw):
    body = {"title": title, "source_lang": "zh", "provider": "mock", "model": "mock", **kw}
    r = c.post("/api/series", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def wait_job(c, job_id, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        j = c.get(f"/api/jobs/{job_id}").json()
        if j["status"] not in ("queued", "running"):
            return j
        time.sleep(0.05)
    raise AssertionError("job không kết thúc")


def test_slug_vietnamese_title_and_collision(client):
    a = mk_series(client, "Đấu Phá Thương Khung")
    b = mk_series(client, "Đấu Phá Thương Khung")
    assert a["id"] == "dau-pha-thuong-khung"
    assert b["id"] == "dau-pha-thuong-khung-2"


def test_path_traversal_rejected(client):
    r = client.get("/api/series/..%2f..%2fetc")
    assert r.status_code in (400, 404)
    r = client.get("/api/series/NOT_A_SLUG")
    assert r.status_code == 400


def test_full_flow_with_mock(client):
    s = mk_series(client, "Flow A")
    sid = s["id"]
    client.post(f"/api/series/{sid}/glossary", json=[{"source": "艾伦", "target": "Allen", "locked": True}])
    r = client.post(f"/api/series/{sid}/chapters", json={"title": "第一章", "text": "艾伦走了。\n他笑了。\n\n结束。"})
    assert r.json()["created"] == ["0001"]

    job = client.post(f"/api/series/{sid}/translate", json={}).json()
    done = wait_job(client, job["id"])
    assert done["status"] == "done", done

    ch = client.get(f"/api/series/{sid}/chapters/0001").json()
    assert ch["status"] == "done"
    assert ch["title_vi"].startswith("(VI)")
    assert all(p["vi"].startswith("(VI)") for p in ch["paragraphs"])
    assert ch["summary"].startswith("Tóm tắt")
    # Review the meaning; a missing spelling alone is no longer an error.
    assert not any('thiếu thuật ngữ bắt buộc' in w for w in ch['warnings'])
    assert 'context_reviews' in ch

    # sửa tay một đoạn, rồi xóa trắng một đoạn → chương quay lại partial
    assert client.patch(f"/api/series/{sid}/chapters/0001/paragraphs/1", json={"vi": "Allen bỏ đi."}).status_code == 200
    ch = client.patch(f"/api/series/{sid}/chapters/0001/paragraphs/2", json={"vi": ""}).json()
    assert ch["status"] == "partial" and ch["paragraphs"][0]["vi"] == "Allen bỏ đi."

    # dịch tiếp chỉ đụng đoạn thiếu, giữ nguyên chỉnh sửa tay
    job = client.post(f"/api/series/{sid}/translate", json={}).json()
    wait_job(client, job["id"])
    ch = client.get(f"/api/series/{sid}/chapters/0001").json()
    assert ch["paragraphs"][0]["vi"] == "Allen bỏ đi."
    assert ch["paragraphs"][1]["vi"].startswith("(VI)")

    txt = client.get(f"/api/series/{sid}/export").text
    assert "Chương 1" in txt and "Allen bỏ đi." in txt


def test_series_are_isolated(client):
    a, b = mk_series(client, "Iso A"), mk_series(client, "Iso B")
    client.post(f"/api/series/{a['id']}/glossary", json=[{"source": "灵气", "target": "linh khí"}])
    client.post(f"/api/series/{b['id']}/glossary", json=[{"source": "灵气", "target": "tiên lực"}])
    for s in (a, b):
        client.post(f"/api/series/{s['id']}/chapters", json={"text": "灵气很浓。"})
    pa = client.get(f"/api/series/{a['id']}/chapters/0001/prompt-preview").json()
    pb = client.get(f"/api/series/{b['id']}/chapters/0001/prompt-preview").json()
    assert "linh khí" in pa["user"] and "tiên lực" not in pa["user"]
    assert "tiên lực" in pb["user"] and "linh khí" not in pb["user"]


def test_per_series_style_prompt_in_system(client):
    s = mk_series(client, "Style", style_prompt="Giọng hài hước, nhiều từ lóng", address_rules="Tự xưng 'tao'")
    client.post(f"/api/series/{s['id']}/chapters", json={"text": "你好"})
    p = client.get(f"/api/series/{s['id']}/chapters/0001/prompt-preview").json()
    assert "Giọng hài hước" in p["system"] and "Tự xưng 'tao'" in p["system"]


def test_missing_paragraph_is_retried(client):
    FlakyProvider.calls = 0
    s = mk_series(client, "Flaky", provider="flaky", model="x", use_summary=False)
    client.post(f"/api/series/{s['id']}/chapters", json={"text": "一\n二\n三"})
    job = client.post(f"/api/series/{s['id']}/translate", json={}).json()
    done = wait_job(client, job["id"])
    ch = client.get(f"/api/series/{s['id']}/chapters/0001").json()
    assert done["status"] == "done" and ch["status"] == "done"
    assert [p["vi"] for p in ch["paragraphs"]] == ["VI 一", "VI 二", "VI 三"]
    assert FlakyProvider.calls == 2  # 1 lần đầu thiếu [2] + 1 lần thử lại cho đoạn thiếu


def test_unrecoverable_paragraph_marks_partial(client):
    s = mk_series(client, "Stubborn", provider="stubborn", model="x")
    client.post(f"/api/series/{s['id']}/chapters", json={"text": "一\n二\n三\n四"})
    job = client.post(f"/api/series/{s['id']}/translate", json={}).json()
    wait_job(client, job["id"])
    ch = client.get(f"/api/series/{s['id']}/chapters/0001").json()
    assert ch["status"] == "partial"
    assert ch["paragraphs"][2]["vi"] is None
    assert ch["paragraphs"][3]["vi"] == "VI 四"
    assert any("chưa dịch được" in w for w in ch["warnings"])
    assert not ch["summary"]  # không tóm tắt khi còn đoạn thiếu


def test_provider_not_configured_is_clear_error(client):
    s = mk_series(client, "NoKey", provider="claude", model="claude-sonnet-5-5")
    client.post(f"/api/series/{s['id']}/chapters", json={"text": "你好"})
    import os
    os.environ.pop("ANTHROPIC_API_KEY", None)
    r = client.post(f"/api/series/{s['id']}/translate", json={})
    assert r.status_code == 400 and "chưa được cấu hình" in r.json()["detail"]


def test_glossary_bulk_and_dedupe(client):
    s = mk_series(client, "Bulk")
    r = client.post(
        f"/api/series/{s['id']}/glossary/bulk",
        json={"text": "# comment\n剑 = kiếm | vũ khí\n灵气 → linh khí\nhỏng dòng\n剑 = thanh kiếm", "kind": "item"},
    ).json()
    assert r["added"] == 3 and r["bad_lines"] == [4]
    g = client.get(f"/api/series/{s['id']}/glossary").json()
    assert len(g) == 2  # "剑" trùng nên được cập nhật, không tạo thêm
    assert {x["source"]: x["target"] for x in g}["剑"] == "thanh kiếm"


def test_import_files_and_split(client):
    s = mk_series(client, "Import")
    files = [
        ("files", ("ch5.txt", "第五章\n甲".encode("gb18030"), "text/plain")),
        ("files", ("ch6.txt", "乙\n丙".encode("utf-8"), "text/plain")),
    ]
    r = client.post(f"/api/series/{s['id']}/chapters/import", files=files, data={"first_line_is_title": "true"}).json()
    assert r["created"] == ["0005", "0006"] or sorted(r["created"]) == ["0005", "0006"]
    ch5 = client.get(f"/api/series/{s['id']}/chapters/0005").json()
    assert ch5["title_src"] == "第五章" and ch5["paragraphs"][0]["src"] == "甲"

    big = "第1章 A\n一\n第2章 B\n二\n第3章 C\n三"
    r = client.post(f"/api/series/{s['id']}/chapters", json={"text": big, "split": True, "number": 10}).json()
    assert r["created"] == ["0010", "0011", "0012"]


def test_force_retranslate_requires_explicit_ids(client):
    s = mk_series(client, "Force")
    client.post(f"/api/series/{s['id']}/chapters", json={"text": "你好"})
    r = client.post(f"/api/series/{s['id']}/translate", json={"force": True})
    assert r.status_code == 400


def test_learn_from_reference_returns_proposals_without_saving(client):
    s = mk_series(client, "Learn A", source_lang="en")
    sid = s["id"]
    client.post(f"/api/series/{sid}/chapters", json={"text": "Mock smiled.\nHe left."})
    assert client.post(f"/api/series/{sid}/learn", json={"vi_text": "  "}).status_code == 400

    r = client.post(f"/api/series/{sid}/learn", json={"vi_text": "Mốc mỉm cười.\nCậu ta rời đi.", "chapter_id": "0001"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["had_source"] is True
    assert "tôi" in d["address_rules"] and d["style"]
    assert d["terms"][0] == {"source": "Mock", "target": "Giả lập", "kind": "skill", "note": "mẫu", "existing": False}
    assert d["characters"][0]["name_vi"] == "Mốc" and d["characters"][0]["existing_id"] is None
    # chỉ đề xuất, chưa lưu gì
    assert client.get(f"/api/series/{sid}/glossary").json() == []
    assert client.get(f"/api/series/{sid}/characters").json() == []

    # nhân vật đã có → trả về existing_id để giao diện cập nhật thay vì tạo trùng
    c = client.post(f"/api/series/{sid}/characters", json={"name_src": "mock"}).json()
    d = client.post(f"/api/series/{sid}/learn", json={"vi_text": "x"}).json()
    assert d["characters"][0]["existing_id"] == c["id"] and d["had_source"] is False


def test_force_retranslate_keeps_hand_edited_paragraphs(client):
    s = mk_series(client, "Keep edits", provider="flaky")
    sid = s["id"]
    client.post(f"/api/series/{sid}/chapters", json={"text": "一\n二\n三"})
    wait_job(client, client.post(f"/api/series/{sid}/translate", json={}).json()["id"])

    ch = client.patch(f"/api/series/{sid}/chapters/0001/paragraphs/2", json={"vi": "Bản sửa tay"}).json()
    assert ch["paragraphs"][1] == {"src": "二", "vi": "Bản sửa tay", "edited": True, "img": None}
    assert ch["paragraphs"][0]["edited"] is False

    job = client.post(f"/api/series/{sid}/translate", json={"chapter_ids": ["0001"], "force": True}).json()
    wait_job(client, job["id"])
    ch = client.get(f"/api/series/{sid}/chapters/0001").json()
    assert ch["paragraphs"][1]["vi"] == "Bản sửa tay" and ch["paragraphs"][1]["edited"] is True

    job = client.post(f"/api/series/{sid}/translate", json={"chapter_ids": ["0001"], "force": True, "keep_edited": False}).json()
    wait_job(client, job["id"])
    ch = client.get(f"/api/series/{sid}/chapters/0001").json()
    assert ch["paragraphs"][1]["vi"] != "Bản sửa tay" and ch["paragraphs"][1]["edited"] is False

    # xóa trắng một đoạn = bỏ đánh dấu sửa tay
    ch = client.patch(f"/api/series/{sid}/chapters/0001/paragraphs/1", json={"vi": "  "}).json()
    assert ch["paragraphs"][0] == {"src": "一", "vi": None, "edited": False, "img": None}


def test_import_existing_vietnamese_translation_is_kept_verbatim(client):
    s = mk_series(client, "Ban Viet co san", provider="flaky", source_lang="en")
    sid = s["id"]
    vi = "Chương 1: Khởi đầu\n“Chào cậu,” cô ấy nói.\nTôi gật đầu."
    r = client.post(f"/api/series/{sid}/chapters", json={"text": vi, "number": 1, "first_line_is_title": True, "translated": True})
    assert r.json()["created"] == ["0001"]
    ch = client.get(f"/api/series/{sid}/chapters/0001").json()
    assert ch["status"] == "done" and ch["title_vi"] == "Chương 1: Khởi đầu" and ch["title_src"] == ""
    assert [p["vi"] for p in ch["paragraphs"]] == ["“Chào cậu,” cô ấy nói.", "Tôi gật đầu."]
    assert all(p["src"] == "" and p["edited"] for p in ch["paragraphs"])
    meta = client.get(f"/api/series/{sid}/chapters").json()[0]
    assert meta["vi_only"] is True and meta["translated"] == meta["total"] == 2

    # không có gì để dịch, kể cả khi ép dịch lại và bỏ giữ đoạn sửa tay
    assert client.post(f"/api/series/{sid}/translate", json={}).status_code == 400
    job = client.post(f"/api/series/{sid}/translate", json={"chapter_ids": ["0001"], "force": True, "keep_edited": False}).json()
    wait_job(client, job["id"])
    again = client.get(f"/api/series/{sid}/chapters/0001").json()
    assert [p["vi"] for p in again["paragraphs"]] == ["“Chào cậu,” cô ấy nói.", "Tôi gật đầu."]
    assert again["title_vi"] == "Chương 1: Khởi đầu" and again["status"] == "done"

    # chương gốc phía sau: dịch bình thường, chương Việt trước đó được tóm tắt để làm ngữ cảnh
    client.post(f"/api/series/{sid}/chapters", json={"text": "Hello.\nBye.", "number": 2})
    wait_job(client, client.post(f"/api/series/{sid}/translate", json={}).json()["id"])
    assert client.get(f"/api/series/{sid}/chapters/0002").json()["status"] == "done"
    assert client.get(f"/api/series/{sid}/chapters/0001").json()["summary"] == "Tóm tắt."


def test_import_vietnamese_files_skip_existing_numbers_and_split_chuong(client):
    s = mk_series(client, "Nhap file Viet", source_lang="en")
    sid = s["id"]
    client.post(f"/api/series/{sid}/chapters", json={"text": "Source three.", "number": 3})
    files = [
        ("files", ("ch3.txt", "Bản Việt chương ba.".encode("utf-8"), "text/plain")),
        # cp1258 lưu dấu thanh tách rời: "ơ" + dấu huyền (U+0300); khi nhập phải gộp lại (NFC)
        ("files", ("ch4.txt", "Mưa rơi.\nTrời tối.".encode("cp1258"), "text/plain")),
    ]
    r = client.post(f"/api/series/{sid}/chapters/import", files=files, data={"translated": "true"}).json()
    assert r["created"] == ["0004"]
    assert len(r["skipped"]) == 1 and "ch3.txt" in r["skipped"][0]
    assert client.get(f"/api/series/{sid}/chapters/0003").json()["paragraphs"][0]["src"] == "Source three."
    ch4 = client.get(f"/api/series/{sid}/chapters/0004").json()
    assert [p["vi"] for p in ch4["paragraphs"]] == ["Mưa rơi.", "Trời tối."]

    big = "Chương 10 Mở đầu\nMột.\nChương 11 Tiếp theo\nHai."
    r = client.post(f"/api/series/{sid}/chapters", json={"text": big, "split": True, "number": 10, "translated": True}).json()
    assert r["created"] == ["0010", "0011"]
    assert client.get(f"/api/series/{sid}/chapters/0011").json()["title_vi"] == "Chương 11 Tiếp theo"


def test_decimal_chapter_numbers_order_and_labels(client):
    from app.models import chapter_label

    s = mk_series(client, "So thap phan", source_lang="en", provider="flaky")
    sid = s["id"]
    client.post(f"/api/series/{sid}/chapters", json={"text": "Twenty five.", "number": 25, "title": "Chương 25: Cây Diều", "translated": True})
    client.post(f"/api/series/{sid}/chapters", json={"text": "Bạt.", "number": 25.1, "title": "Lời Bạt", "translated": True})
    client.post(f"/api/series/{sid}/chapters", json={"text": "Ngắn.", "number": 25.15, "title": "Truyện ngắn", "translated": True})
    client.post(f"/api/series/{sid}/chapters", json={"text": "Hello.", "number": 26, "title": "Rain"})
    metas = client.get(f"/api/series/{sid}/chapters").json()
    assert [(m["id"], m["number"], m["label"]) for m in metas] == [
        ("0025", 25, "Chương 25: Cây Diều"),
        ("0025.1", 25.1, "Lời Bạt"),
        ("0025.15", 25.15, "Truyện ngắn"),
        ("0026", 26, "Chương 26: Rain"),               # tiêu đề không tự gọi tên → ghép số
    ]
    assert client.get(f"/api/series/{sid}/chapters/0025.1").json()["title_vi"] == "Lời Bạt"
    assert client.post(f"/api/series/{sid}/chapters", json={"text": "x", "number": 25.1}).status_code == 409
    # dịch theo id thập phân + xuất .txt dùng tên hiển thị
    wait_job(client, client.post(f"/api/series/{sid}/translate", json={"chapter_ids": ["0026"]}).json()["id"])
    out = client.get(f"/api/series/{sid}/export").text
    assert out.index("Lời Bạt") < out.index("Truyện ngắn") < out.index("Chương 26:")   # tiêu đề đã được dịch
    assert chapter_label(3, "") == "Chương 3" and chapter_label(0, "Mở Đầu: Lớp 1-A") == "Mở Đầu: Lớp 1-A"


def test_bulk_delete_chapters(client):
    s = mk_series(client, "Xoa hang loat")
    sid = s["id"]
    for n in (1, 2, 3, 4):
        client.post(f"/api/series/{sid}/chapters", json={"text": f"Đoạn {n}.", "number": n, "translated": True})
    client.post(f"/api/series/{sid}/chapters", json={"text": "Ngoại lề.", "number": 2.1, "translated": True})
    r = client.post(f"/api/series/{sid}/chapters/delete", json={"ids": ["0002", "0002.1", "0003", "0099"]}).json()
    assert r == {"deleted": ["0002", "0002.1", "0003"], "missing": ["0099"]}
    assert [m["id"] for m in client.get(f"/api/series/{sid}/chapters").json()] == ["0001", "0004"]
    assert client.post(f"/api/series/{sid}/chapters/delete", json={"ids": []}).status_code == 400


def test_reading_state_synced_between_devices(client):
    sid = mk_series(client, "Dong bo doc")["id"]
    assert client.get(f"/api/series/{sid}/reading").json()["bookmark"] is None
    # máy tính đánh dấu + ghi chỗ đọc
    client.patch(f"/api/series/{sid}/reading", json={"bookmark": {"cid": "0010", "para": 16},
                                                       "last": {"cid": "0010", "para": 16, "at": 2000}, "pos": {"0010": 16}})
    # điện thoại đọc được đúng như vậy
    r = client.get(f"/api/series/{sid}/reading").json()
    assert r["bookmark"] == {"cid": "0010", "para": 16} and r["pos"] == {"0010": 16} and r["last"]["at"] == 2000
    # ghi chú cũ hơn không đè ghi chú mới hơn
    client.patch(f"/api/series/{sid}/reading", json={"last": {"cid": "0009", "at": 1000}})
    assert client.get(f"/api/series/{sid}/reading").json()["last"]["cid"] == "0010"
    # bỏ đánh dấu
    client.patch(f"/api/series/{sid}/reading", json={"bookmark": None})
    all_ = client.get("/api/reading").json()
    assert all_[sid]["bookmark"] is None and all_[sid]["pos"] == {"0010": 16}


def test_other_devices_are_read_only(client):
    sid = mk_series(client)["id"]
    assert client.get("/api/meta").json()["reader_only"] is False
    with TestClient(app, client=("192.168.1.50", 40000)) as phone:
        assert phone.get("/api/meta").json()["reader_only"] is True
        assert phone.get(f"/api/series/{sid}").status_code == 200
        r = phone.post("/api/series", json={"title": "x", "source_lang": "zh", "provider": "mock", "model": "mock"})
        assert r.status_code == 403 and "chỉ dùng để đọc" in r.json()["detail"]
        assert phone.delete(f"/api/series/{sid}").status_code == 403
        assert phone.patch(f"/api/series/{sid}", json={"title": "y"}).status_code == 403
        # tiến độ đọc vẫn được lưu để đồng bộ
        r = phone.patch(f"/api/series/{sid}/reading", json={"bookmark": {"cid": "0001", "para": 3}})
        assert r.status_code == 200
    assert client.get(f"/api/series/{sid}/reading").json()["bookmark"]["para"] == 3


def test_find_replace_in_translation(client):
    sid = mk_series(client)["id"]
    text = "Hiệp Sĩ Hộ Vệnh đứng đó.\nCô gái elf nhìn Hiệp Sĩ Hộ Vệnh.\nMột con elfish? Không, elf."
    r = client.post(f"/api/series/{sid}/chapters", json={"text": text, "translated": True})
    assert r.status_code == 200, r.text
    url = f"/api/series/{sid}/replace"
    # xem trước: không đổi gì
    r = client.post(url, json={"find": "Hộ Vệnh", "replace": "Hộ Vệ"}).json()
    assert r["total"] == 2 and not r["applied"] and "Hộ Vệnh" in r["chapters"][0]["sample"]
    # nguyên từ: "elf" không khớp trong "elfish"
    r = client.post(url, json={"find": "elf", "replace": "Elf", "apply": True}).json()
    assert r["total"] == 2
    ch = client.get(f"/api/series/{sid}/chapters/0001").json()
    vis = [p["vi"] for p in ch["paragraphs"]]
    assert vis[1] == "Cô gái Elf nhìn Hiệp Sĩ Hộ Vệnh." and vis[2] == "Một con elfish? Không, Elf."
    assert ch["paragraphs"][1]["edited"]
    assert client.post(url, json={"find": "  "}).status_code == 400
