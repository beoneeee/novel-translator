"""Nhập EPUB: đọc spine + mục lục, bỏ furigana, gợi ý bỏ bìa/mục lục, xem trước rồi nhập."""
import io
import json
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from app.epub import EpubError, guess_number, looks_like_chapter, read_epub, section_kind
from app.main import app

CONTAINER = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""


def xhtml(body: str) -> str:
    return f"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>x</title><style>p {{ margin: 0 }}</style></head><body>{body}</body></html>"""


def make_epub3() -> bytes:
    long_p = "".join(f"<p>Đoạn văn số {i} của chương một, khá dài để được coi là nội dung thật.</p>" for i in range(6))
    files = {
        "mimetype": "application/epub+zip",
        "META-INF/container.xml": CONTAINER,
        "OEBPS/content.opf": """<?xml version="1.0"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0">
  <manifest>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <item id="cover" href="Text/cover.xhtml" media-type="application/xhtml+xml"/>
    <item id="c1" href="Text/ch%201.xhtml" media-type="application/xhtml+xml"/>
    <item id="c2" href="Text/ch2.xhtml" media-type="application/xhtml+xml"/>
    <item id="img" href="Images/a.jpg" media-type="image/jpeg"/>
  </manifest>
  <spine><itemref idref="cover"/><itemref idref="c1"/><itemref idref="c2"/></spine>
</package>""",
        "OEBPS/nav.xhtml": xhtml("""<nav epub:type="toc"><ol>
<li><a href="Text/cover.xhtml">Cover</a></li>
<li><a href="Text/ch%201.xhtml#top">Chương 1: Khởi đầu</a></li>
<li><a href="Text/ch2.xhtml">第2章 再会</a></li></ol></nav>"""),
        "OEBPS/Text/cover.xhtml": xhtml('<div><img src="../Images/a.jpg"/></div>'),
        "OEBPS/Text/ch 1.xhtml": xhtml("<h1>Chương 1: Khởi đầu</h1>" + long_p
                                       + "<p>Dòng một<br/>Dòng hai</p><div><p>Lồng&nbsp;nhau  &amp; khoảng trắng</p></div>"),
        "OEBPS/Text/ch2.xhtml": xhtml("<h2>再会</h2><p><ruby>漢字<rt>かんじ</rt></ruby>を読む。</p>"
                                      + "".join(f"<p>第{i}段落の本文はここにあります。長めの文章です。</p>" for i in range(8))),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def make_epub2() -> bytes:
    files = {
        "META-INF/container.xml": CONTAINER,
        "OEBPS/content.opf": """<?xml version="1.0"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0">
  <manifest>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
    <item id="a" href="a.html" media-type="application/xhtml+xml"/>
  </manifest>
  <spine toc="ncx"><itemref idref="a"/></spine>
</package>""",
        "OEBPS/toc.ncx": """<?xml version="1.0"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"><navMap>
<navPoint id="n1"><navLabel><text>Chapter 7 - The Duel</text></navLabel><content src="a.html"/></navPoint>
</navMap></ncx>""",
        "OEBPS/a.html": xhtml("<p>He drew his sword.</p><p>She smiled.</p>"),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def test_read_epub3_spine_titles_ruby_and_breaks():
    secs = read_epub(make_epub3())
    assert [s.title for s in secs] == ["Cover", "Chương 1: Khởi đầu", "第2章 再会"]
    assert secs[0].paragraphs == [] and not looks_like_chapter(secs[0])
    ch1 = secs[1].paragraphs
    assert ch1[0].startswith("Đoạn văn số 0")          # tiêu đề h1 không bị lặp thành đoạn đầu
    assert "Dòng một" in ch1 and "Dòng hai" in ch1      # <br> tách đoạn
    assert "Lồng nhau & khoảng trắng" in ch1            # thực thể HTML + khoảng trắng gộp
    ch2 = secs[2].paragraphs
    assert ch2[0] == "漢字を読む。"                        # furigana bị bỏ, dòng h2 trùng tiêu đề thẻ bị bỏ
    assert looks_like_chapter(secs[1]) and looks_like_chapter(secs[2])
    assert guess_number(secs[1].title) == 1 and guess_number(secs[2].title) == 2


def test_read_epub2_ncx_and_bad_file():
    secs = read_epub(make_epub2())
    assert secs[0].title == "Chapter 7 - The Duel" and guess_number(secs[0].title) == 7
    assert secs[0].paragraphs == ["He drew his sword.", "She smiled."]
    with pytest.raises(EpubError):
        read_epub(b"not a zip")


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def test_epub_preview_and_import(client):
    sid = client.post("/api/series", json={"title": "Sach EPUB", "source_lang": "ja", "provider": "mock"}).json()["id"]
    data = make_epub3()
    files = {"file": ("vol1.epub", data, "application/epub+zip")}
    r = client.post(f"/api/series/{sid}/epub/preview", files=files).json()
    assert [(s["title"], s["suggested"], s["number"]) for s in r["sections"]] == [
        ("Cover", False, None), ("Chương 1: Khởi đầu", True, 1), ("第2章 再会", True, 2)]

    client.post(f"/api/series/{sid}/chapters", json={"text": "既存", "number": 2})
    items = [{"index": 1, "number": 1, "title": "Chương 1: Khởi đầu"}, {"index": 2, "number": 2, "title": "第2章 再会"}]
    r = client.post(f"/api/series/{sid}/epub/import", files={"file": ("vol1.epub", data, "application/epub+zip")},
                    data={"items": json.dumps(items), "translated": "true"}).json()
    assert r["created"] == ["0001"]
    assert len(r["skipped"]) == 1 and "第2章 再会" in r["skipped"][0]    # trùng số → bỏ qua, không ghi đè
    ch = client.get(f"/api/series/{sid}/chapters/0001").json()
    assert ch["title_vi"] == "Chương 1: Khởi đầu" and ch["status"] == "done" and ch["paragraphs"][0]["src"] == ""
    assert client.get(f"/api/series/{sid}/chapters/0002").json()["paragraphs"][0]["src"] == "既存"

    # nhập bản gốc, đánh số khác
    r = client.post(f"/api/series/{sid}/epub/import", files={"file": ("vol1.epub", data, "application/epub+zip")},
                    data={"items": json.dumps([{"index": 2, "number": 10, "title": "第2章 再会"}])}).json()
    assert r["created"] == ["0010"]
    ch = client.get(f"/api/series/{sid}/chapters/0010").json()
    assert ch["title_src"] == "第2章 再会" and ch["paragraphs"][0]["src"] == "漢字を読む。" and ch["status"] == "new"

    assert client.post(f"/api/series/{sid}/epub/preview", files={"file": ("x.epub", b"junk", "application/epub+zip")}).status_code == 400


def fake_jpg(seed: int) -> bytes:
    return b"\xff\xd8\xff\xe0" + bytes((seed * 31 + i) % 256 for i in range(4000))


def make_illustrated_epub() -> bytes:
    """Cấu trúc hay gặp ở EPUB light novel của nhóm dịch: bìa, tranh màu, chương tách nhiều tệp, trang tranh chèn,
    trang phân hồi + "Minh Họa", rồi một phần manga chỉ có ảnh với mục lục "Chương 01", "Chương 02"."""
    svg_img = ('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 10 10">'
               '<image width="10" height="10" xlink:href="../Images/{}"/></svg>')
    text = lambda tag, n: "".join(f"<p>{tag} paragraph {i} with enough words to look like real prose.</p>" for i in range(n))
    order = [
        ("cover", "Cover", xhtml(svg_img.format("cover.jpg"))),
        ("color", "Color Illustrations", xhtml('<p><img src="../Images/color1.jpg"/></p><p><img src="../Images/color2.png"/></p>')),
        ("c1", "Chapter 1: Rain", xhtml("<h1>Chapter 1: Rain</h1>" + text("A", 3)
                                        + '<div class="ill"><img src="../Images/mid.jpg" alt=""/></div>'
                                        + text("B", 2) + '<p><img src="../Images/gaiji.png"/>tiny glyph</p>')),
        ("insmid", "Insert", xhtml(svg_img.format("insmid.jpg"))),      # giữa chương 1 (chương còn tiếp ở c1b)
        ("c1b", None, xhtml(text("C", 2))),
        ("insend", "Insert", xhtml(svg_img.format("insend.jpg"))),      # ngay trước chương 2
        ("c2", "Chapter 2: Sun", xhtml("<h1>Chapter 2: Sun</h1>" + text("D", 4))),
        ("arc", "Hồi Thứ Hai: Gió", xhtml("<h1>Hồi Thứ Hai: Gió</h1><p>Phần hai bắt đầu.</p>")),
        ("minh", "Minh Họa", xhtml(svg_img.format("minh.jpg"))),        # tranh của hồi → đầu chương 3
        ("c3", "Chapter 3: Wind", xhtml("<h1>Chapter 3: Wind</h1>" + text("E", 3))),
        ("manga", "Manga Tập 1", xhtml(svg_img.format("mcover.jpg"))),
        ("m1", "Chương 01", xhtml(svg_img.format("m1a.jpg") + svg_img.format("m1b.jpg"))),
        ("m2", "Chương 02", xhtml(svg_img.format("m2a.jpg"))),
    ]
    manifest = "".join(f'<item id="{i}" href="Text/{i}.xhtml" media-type="application/xhtml+xml"/>' for i, _, _ in order)
    spine = "".join(f'<itemref idref="{i}"/>' for i, _, _ in order)
    nav = "".join(f'<li><a href="Text/{i}.xhtml">{t}</a></li>' for i, t, _ in order if t)
    files = {
        "META-INF/container.xml": CONTAINER,
        "OEBPS/content.opf": f"""<?xml version="1.0"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0"><manifest>
<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>{manifest}</manifest>
<spine>{spine}</spine></package>""",
        "OEBPS/nav.xhtml": xhtml(f"<nav><ol>{nav}</ol></nav>"),
        **{f"OEBPS/Text/{i}.xhtml": body for i, _, body in order},
    }
    names = ["cover.jpg", "color1.jpg", "color2.png", "mid.jpg", "insmid.jpg", "insend.jpg", "minh.jpg",
             "mcover.jpg", "m1a.jpg", "m1b.jpg", "m2a.jpg"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, t in files.items():
            z.writestr(name, t)
        for k, name in enumerate(names):
            z.writestr(f"OEBPS/Images/{name}", fake_jpg(k + 1))
        z.writestr("OEBPS/Images/gaiji.png", b"\x89PNG tiny")
    return buf.getvalue()


def _shape(sec):
    return [(k, v.rsplit("/", 1)[-1] if k == "image" else v.split()[0]) for k, v in sec.blocks]


def test_images_kept_in_reading_order_and_manga_kept_apart():
    secs = read_epub(make_illustrated_epub())
    assert [(s.title, section_kind(s)) for s in secs] == [
        ("Cover", "front"),
        ("Chapter 1: Rain", "chapter"),
        ("Chapter 2: Sun", "chapter"),
        ("Hồi Thứ Hai: Gió", "short"),          # trang phân hồi: ít chữ, không chọn sẵn
        ("Chapter 3: Wind", "chapter"),
        ("Manga Tập 1", "images"),               # manga: giữ riêng, không gộp vào truyện chữ
        ("Chương 01", "images"),
        ("Chương 02", "images"),
    ]
    assert secs[0].blocks == [("image", "OEBPS/Images/cover.jpg")]
    assert _shape(secs[1]) == [
        ("image", "color1.jpg"), ("image", "color2.png"),        # tranh màu đầu tập → đầu chương 1
        ("text", "A"), ("text", "A"), ("text", "A"),
        ("image", "mid.jpg"),                                   # ảnh giữa chương đúng chỗ
        ("text", "B"), ("text", "B"), ("text", "tiny"),         # ảnh gaiji quá nhỏ bị bỏ, chữ giữ lại
        ("image", "insmid.jpg"),                                # trang tranh giữa hai tệp của chương 1
        ("text", "C"), ("text", "C"),
    ]
    assert _shape(secs[2])[0] == ("image", "insend.jpg")        # trang tranh ngay trước chương 2 → đầu chương 2
    assert _shape(secs[4])[0] == ("image", "minh.jpg")          # "Minh Họa" sau trang phân hồi → đầu chương 3
    assert secs[3].images == [] and secs[3].paragraphs == ["Phần hai bắt đầu."]
    assert _shape(secs[6]) == [("image", "m1a.jpg"), ("image", "m1b.jpg")]
    assert [looks_like_chapter(s) for s in secs] == [False, True, True, False, True, False, False, False]


def test_import_illustrated_epub_keeps_images(client):
    sid = client.post("/api/series", json={"title": "Sach co anh", "source_lang": "en", "provider": "mock"}).json()["id"]
    data = make_illustrated_epub()
    pv = client.post(f"/api/series/{sid}/epub/preview", files={"file": ("v.epub", data, "application/epub+zip")}).json()
    assert [(s["title"], s["kind"], s["images"], s["suggested"]) for s in pv["sections"]][:3] == [
        ("Cover", "front", 1, False), ("Chapter 1: Rain", "chapter", 4, True), ("Chapter 2: Sun", "chapter", 1, True)]
    assert [s["kind"] for s in pv["sections"][5:]] == ["images", "images", "images"]

    items = [{"index": 1, "number": 1, "title": "Chapter 1: Rain"}, {"index": 2, "number": 2, "title": "Chapter 2: Sun"}]
    r = client.post(f"/api/series/{sid}/epub/import", files={"file": ("v.epub", data, "application/epub+zip")},
                    data={"items": json.dumps(items)}).json()
    assert r["created"] == ["0001", "0002"]
    ch = client.get(f"/api/series/{sid}/chapters/0001").json()
    imgs = [(i, p["img"]) for i, p in enumerate(ch["paragraphs"]) if p["img"]]
    assert [i for i, _ in imgs] == [0, 1, 5, 9]
    img = client.get(f"/api/series/{sid}/images/{imgs[2][1]}")
    assert img.status_code == 200 and img.content == fake_jpg(4)
    assert client.get(f"/api/series/{sid}/images/../../series.json").status_code in (400, 404)
    assert client.get(f"/api/series/{sid}/images/series.json").status_code == 404

    meta = client.get(f"/api/series/{sid}/chapters").json()[0]
    assert meta["total"] == 8                       # chỉ đếm đoạn chữ
    # đoạn ảnh không sửa chữ được
    assert client.patch(f"/api/series/{sid}/chapters/0001/paragraphs/1", json={"vi": "x"}).status_code == 400

    # dịch: ảnh không gửi đi, chương xong trọn vẹn, ảnh vẫn ở chỗ cũ
    job = client.post(f"/api/series/{sid}/translate", json={"chapter_ids": ["0001"]}).json()
    t0 = time.time()
    while client.get(f"/api/jobs/{job['id']}").json()["status"] in ("queued", "running") and time.time() - t0 < 10:
        time.sleep(0.05)
    ch = client.get(f"/api/series/{sid}/chapters/0001").json()
    assert ch["status"] == "done"
    assert [(i, p["img"]) for i, p in enumerate(ch["paragraphs"]) if p["img"]] == imgs
    assert all(p["vi"] for p in ch["paragraphs"] if not p["img"])
    out = client.get(f"/api/series/{sid}/export").text
    assert out.count("[Tranh minh họa]") == 5       # 4 ảnh chương 1 + 1 ảnh đầu chương 2
