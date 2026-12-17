"""Căn khung theo lòng bóng thoại, màu nền, chia dải trang dài và tìm chữ bị sót. Ảnh tổng hợp, provider giả."""
import asyncio
import io
import json

from PIL import Image, ImageDraw

from app.models import Bubble
from app.providers.base import LLMResult


def page_with_bubbles(bubbles, size=(1000, 1400), bg=(150, 150, 150), outline=(0, 0, 0), width=4):
    """Trang nền xám; mỗi bóng là elip trắng viền đen, trong có vài vạch đen giả làm dòng chữ."""
    image = Image.new('RGB', size, bg)
    draw = ImageDraw.Draw(image)
    for (x0, y0, x1, y1), text in bubbles:
        draw.ellipse((x0, y0, x1, y1), fill='white', outline=outline, width=width)
        tx0, ty0, tx1, ty1 = text
        for y in range(ty0, ty1, 24):           # các "từ" rộng 26 px cách nhau 10 px, nét chữ cao 10 px
            for x in range(tx0, tx1 - 10, 36):
                draw.rectangle((x, y, min(tx1, x + 26), y + 10), fill='black')
    return image


def units(image, x0, y0, x1, y1):
    W, H = image.size
    return [round(x0 * 1000 / W), round(y0 * 1000 / H), round((x1 - x0) * 1000 / W), round((y1 - y0) * 1000 / H)]


def close(a, b, tol=12):
    return all(abs(p - q) <= tol for p, q in zip(a, b))


def test_tight_text_box_grows_to_bubble_interior():
    from app.manga_regions import bubble_region
    image = page_with_bubbles([((300, 300, 700, 650), (420, 430, 580, 520))])
    tight = units(image, 410, 420, 590, 530)
    region, shape = bubble_region(image, tight, '#ffffff')
    assert close(region, units(image, 304, 304, 696, 646)), region
    # Đa giác bám elip: điểm trái/phải ở giữa chiều cao, điểm trên/dưới ở giữa chiều ngang (thang 0–1000 theo khung).
    assert 12 <= len(shape) <= 32 and all(0 <= v <= 1000 for p in shape for v in p)
    xs, ys = [p[0] for p in shape], [p[1] for p in shape]
    assert min(xs) < 40 and max(xs) > 960 and min(ys) < 40 and max(ys) > 960, shape
    # Elip chứ không phải chữ nhật: góc khung bao nằm ngoài đa giác.
    assert not any(x < 150 and y < 150 for x, y in shape), shape


def test_box_spilling_onto_art_shrinks_to_bubble():
    """Khung OCR lấn ra nền tranh: lớp phủ trắng sẽ tràn khỏi bóng — phải thu về đúng lòng bóng."""
    from app.manga_regions import bubble_region
    image = page_with_bubbles([((300, 300, 700, 650), (420, 430, 580, 520))])
    loose = units(image, 280, 290, 720, 665)
    region, _ = bubble_region(image, loose, '#ffffff')
    assert close(region, units(image, 304, 304, 696, 646)), region


def test_text_on_art_or_blank_page_is_left_alone():
    from app.manga_regions import bubble_region
    image = page_with_bubbles([])
    ImageDraw.Draw(image).rectangle((420, 430, 580, 450), fill='black')
    assert bubble_region(image, units(image, 410, 420, 590, 460), '#ffffff') is None   # chữ trên nền xám, không có bóng
    blank = Image.new('RGB', (1000, 1400), 'white')
    assert bubble_region(blank, [400, 300, 200, 100], '#ffffff') is None                 # trang trắng trơn


def test_joined_bubbles_are_split_between_their_text_boxes():
    from app.manga_regions import fit_regions
    image = page_with_bubbles([((200, 200, 560, 520), (300, 320, 460, 400)), ((470, 430, 830, 750), (570, 550, 730, 630))])
    a = Bubble(box=units(image, 290, 310, 470, 410), src='FIRST LINE', bg='#ffffff')
    b = Bubble(box=units(image, 560, 540, 740, 640), src='SECOND LINE', bg='#ffffff')
    assert fit_regions(image, [a, b]) == 2
    for bubble, other in ((a, b), (b, a)):
        x, y, w, h = bubble.box
        assert bubble.text_box and w > bubble.text_box[2] and h > bubble.text_box[3] and bubble.shape
        ox, oy, ow, oh = other.text_box
        inter = max(0, min(x + w, ox + ow) - max(x, ox)) * max(0, min(y + h, oy + oh) - max(y, oy))
        assert inter / (ow * oh) < .5, 'khung nới đè lên chữ của bóng bên cạnh'


def test_edited_hidden_and_sfx_bubbles_are_not_moved():
    from app.manga_regions import fit_regions
    image = page_with_bubbles([((300, 300, 700, 650), (420, 430, 580, 520))])
    box = units(image, 410, 420, 590, 530)
    bubbles = [Bubble(box=box, src='A', box_edited=True), Bubble(box=box, src='B', hidden=True), Bubble(box=box, src='C', kind='sfx')]
    assert fit_regions(image, bubbles) == 0 and all(b.box == box and b.text_box is None and b.shape is None for b in bubbles)
    # Chỉ sửa bản dịch (edited) không phải sửa khung: vẫn được căn theo bóng.
    text_only = Bubble(box=box, src='D', vi='Đã sửa chữ', edited=True)
    assert fit_regions(image, [text_only]) == 1 and text_only.shape and text_only.vi == 'Đã sửa chữ'


def test_background_color_ignores_dark_fuzzy_edge_of_thought_bubble():
    from app.manga import background_color
    image = Image.new('RGB', (600, 600), (20, 20, 20))
    draw = ImageDraw.Draw(image)
    draw.ellipse((100, 100, 500, 500), fill='white')
    for y in range(250, 350, 25):
        draw.rectangle((220, y, 380, y + 10), fill='black')
    # Khung OCR bao cả viền tối của bóng suy nghĩ: cách lấy dải sát mép cũ cho ra màu xám/đen.
    assert background_color(image, [150, 150, 700, 700]) == '#ffffff'


def test_page_tiles_only_split_long_pages():
    from app.manga import page_tiles
    assert page_tiles(1114, 1600) == [(0, 1600)]
    tiles = page_tiles(800, 6000)
    assert len(tiles) > 1 and tiles[0][0] == 0 and tiles[-1][1] == 6000
    assert all(b - a <= 1600 for a, b in tiles)
    assert all(tiles[i + 1][0] < tiles[i][1] - 200 for i in range(len(tiles) - 1)), 'các dải phải chồng nhau'


def test_merge_tiles_drops_bubble_cut_at_strip_edge():
    from app.manga import merge_tiles
    # Dải 0: 0–1600, dải 1: 1200–2800 (trang cao 2800). Bóng ở y 1450–1650 trang: dải 0 cắt ngang, dải 1 có trọn.
    cut = Bubble(box=[100, 906, 300, 94], src='HALF')                 # chạm mép dưới dải 0
    whole = Bubble(box=[100, 156, 300, 125], src='HALF OF A BUBBLE')  # nằm trọn trong dải 1
    top = Bubble(box=[100, 100, 300, 100], src='TOP')
    kept = merge_tiles([(0, 1600, [top, cut], False), (1200, 2800, [whole], True)], 2800)
    assert [b.src for b in kept] == ['TOP', 'HALF OF A BUBBLE']
    y = kept[1].box[1]
    assert abs(y - round((1200 + 156 * 1600 / 1000) * 1000 / 2800)) <= 1


def store_with_page(tmp_path, image):
    from app.storage import Store
    from app.models import SeriesConfig
    from app.manga import import_pages
    store = Store(tmp_path)
    cfg = store.create_series(SeriesConfig(title='Fixture', content_type='manga', provider='mock', source_lang='en',
                                           detect_new_terms=False, auto_repair_terms=False))
    out = io.BytesIO(); image.save(out, format='PNG')
    cid = import_pages(store, cfg.id, [('1.png', out.getvalue())], number=1)['created'][0]
    return store, cfg, cid


def run(store, sid, cid, **kw):
    from app.jobs import JobManager
    async def go():
        jobs = JobManager(store); job = jobs.start_manga_ocr(sid, cid, **kw); await jobs._tasks[job.id]; return job
    return asyncio.run(go())


def test_ocr_fits_boxes_to_bubbles_and_finds_missed_text(tmp_path, monkeypatch):
    # Bóng 1 khớp khung mock "Hello!" (box_2d 100,600,300,850); bóng 3 là bóng bị sót lần đầu.
    image = page_with_bubbles([((520, 80, 960, 480), (640, 180, 820, 320)), ((60, 520, 420, 900), (150, 600, 330, 760)),
                               ((560, 560, 940, 940), (660, 700, 840, 800))], size=(1000, 1000))
    store, cfg, cid = store_with_page(tmp_path, image)
    calls = []

    async def call(config, **kw):
        if kw.get('task') == 'manga_ocr':
            payload = json.loads(kw['user']); calls.append(payload)
            rows = [{'box_2d': [170, 630, 330, 830], 'text': 'Hello!', 'kind': 'speech', 'order': 0},
                    {'box_2d': [590, 140, 770, 340], 'text': 'Welcome.', 'kind': 'speech', 'order': 1}]
            if 'already_found' in payload:   # model trả cả khung đã có (phải bị lọc) lẫn khung mới
                rows = rows[:1] + [{'box_2d': [690, 650, 810, 850], 'text': 'Missed!', 'kind': 'speech', 'order': 2}]
            return LLMResult(text=json.dumps(rows))
        from app.providers import get_provider
        return await get_provider('mock').complete(model='mock', **kw)
    monkeypatch.setattr('app.providers.complete_for', call)
    job = run(store, cfg.id, cid)
    assert job.status == 'done', job.errors
    page = store.get_chapter(cfg.id, cid).pages[0]
    hello = next(b for b in page.bubbles if b.src == 'Hello!')
    assert hello.text_box == [630, 170, 200, 160] and hello.box[2] > 300 and hello.box[3] > 300 and hello.shape, hello
    job = run(store, cfg.id, cid, pages=[0], force=True, missing_only=True)
    assert job.status == 'done', job.errors
    assert calls[-1]['already_found'] == ['Hello!', 'Welcome.']
    page = store.get_chapter(cfg.id, cid).pages[0]
    assert [b.src for b in page.bubbles] == ['Hello!', 'Welcome.', 'Missed!']
    assert sorted(b.order for b in page.bubbles) == [0, 1, 2]
    assert 'Tìm thêm được 1 khung chữ bị sót (trang 1)' in job.message


def test_fit_boxes_endpoint_refits_old_chapter_without_ai(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    image = page_with_bubbles([((300, 300, 700, 650), (420, 430, 580, 520))])
    store, cfg, cid = store_with_page(tmp_path, image)
    tight = units(image, 410, 420, 590, 530)

    def seed(ch):
        page = ch.pages[0]; page.ocr_done = True
        page.bubbles = [Bubble(box=tight, src='OLD TEXT', vi='Chữ cũ', bg='#333333', edited=True),
                        Bubble(box=[40, 40, 100, 50], src='MINE', vi='Của tôi', edited=True, box_edited=True, bg='#123456')]
    store.update_chapter(cfg.id, cid, seed)

    async def forbid(*a, **kw):
        raise AssertionError('căn khung không được gọi AI')
    monkeypatch.setattr('app.providers.complete_for', forbid)
    from app import manga_api
    from fastapi import FastAPI
    from app.jobs import JobManager
    api = FastAPI(); api.include_router(manga_api.router_for(store, JobManager(store)))
    client = TestClient(api)
    result = client.post(f'/api/series/{cfg.id}/chapters/{cid}/manga/fit-boxes', json={}).json()
    old, mine = result['chapter']['pages'][0]['bubbles']
    assert result['fitted'] == 1 and result['pages'] == 1
    assert old['bg'] == '#ffffff' and old['text_box'] == tight and close(old['box'], units(image, 304, 304, 696, 646))
    assert old['shape'] and len(old['shape']) >= 12
    assert mine['box'] == [40, 40, 100, 50] and mine['bg'] == '#123456' and mine['text_box'] is None and mine['shape'] is None   # khung sửa tay giữ nguyên
    assert old['vi'] == 'Chữ cũ'


def test_found_missed_bubble_resplits_joined_neighbour(tmp_path, monkeypatch):
    """Bóng dính đôi mà OCR chỉ đọc một bên: tìm được bên kia thì vùng của bên cũ phải chia lại, không phủ lên chữ mới."""
    image = page_with_bubbles([((200, 200, 560, 520), (300, 320, 460, 400)), ((470, 430, 830, 750), (570, 550, 730, 630))],
                              size=(1000, 1000))
    store, cfg, cid = store_with_page(tmp_path, image)
    first = {'box_2d': [310, 290, 410, 470], 'text': 'FIRST LINE', 'kind': 'speech', 'order': 0}
    second = {'box_2d': [540, 560, 640, 740], 'text': 'SECOND LINE', 'kind': 'speech', 'order': 1}

    async def call(config, **kw):
        if kw.get('task') == 'manga_ocr':
            payload = json.loads(kw['user'])
            return LLMResult(text=json.dumps([first, second] if 'already_found' in payload else [first]))
        from app.providers import get_provider
        return await get_provider('mock').complete(model='mock', **kw)
    monkeypatch.setattr('app.providers.complete_for', call)
    assert run(store, cfg.id, cid).status == 'done'
    assert run(store, cfg.id, cid, pages=[0], force=True, missing_only=True).status == 'done'
    a, b = store.get_chapter(cfg.id, cid).pages[0].bubbles
    assert (a.src, b.src) == ('FIRST LINE', 'SECOND LINE') and a.shape and b.shape
    x, y, w, h = a.box
    assert x + w < 640 and y + h < 600, f'vùng bóng cũ chưa chia lại: {a.box}'


def test_chapter_get_recomputes_stale_box_warning(tmp_path, monkeypatch):
    """Trang chỉ có khung SFX ẩn mang cảnh báo "khung lệch" cũ: mở chương không còn hiện cảnh báo (không ghi đĩa)."""
    from fastapi.testclient import TestClient
    from app.manga import BOX_WARNING
    import app.main as main
    store, cfg, cid = store_with_page(tmp_path, Image.new('RGB', (400, 600), 'white'))
    def seed(ch):
        page = ch.pages[0]; page.ocr_done = True
        page.bubbles = [Bubble(box=[0, 0, 300, 300], src='DON', kind='sfx', hidden=True), Bubble(box=[100, 100, 300, 300], src='GA', kind='sfx', hidden=True)]
        page.error = BOX_WARNING + ' 1 khung chưa khớp chữ; đã giữ nguyên để sửa tay.'
    store.update_chapter(cfg.id, cid, seed)
    monkeypatch.setattr(main, 'store', store)
    got = TestClient(main.app).get(f'/api/series/{cfg.id}/chapters/{cid}').json()
    assert got['pages'][0]['error'] == '1 khung chưa khớp chữ; đã giữ nguyên để sửa tay.'
    assert BOX_WARNING in store.get_chapter(cfg.id, cid).pages[0].error   # chỉ tính khi đọc, không ghi


def test_missed_bubble_under_junk_or_hidden_box_is_still_added(tmp_path, monkeypatch):
    image = page_with_bubbles([((100, 100, 450, 450), (180, 220, 370, 330))], size=(1000, 1000))
    store, cfg, cid = store_with_page(tmp_path, image)
    def seed(ch):
        page = ch.pages[0]; page.ocr_done = True
        page.bubbles = [Bubble(box=[50, 50, 900, 900], src='......', order=0),
                        Bubble(box=[60, 60, 500, 500], src='DOOON', kind='sfx', hidden=True, order=1)]
    store.update_chapter(cfg.id, cid, seed)

    async def call(config, **kw):
        if kw.get('task') == 'manga_ocr':
            return LLMResult(text=json.dumps([{'box_2d': [210, 170, 340, 380], 'text': 'Missed line', 'kind': 'speech', 'order': 0}]))
        from app.providers import get_provider
        return await get_provider('mock').complete(model='mock', **kw)
    monkeypatch.setattr('app.providers.complete_for', call)
    job = run(store, cfg.id, cid, pages=[0], force=True, missing_only=True)
    assert job.status == 'done', job.errors
    assert 'Missed line' in [b.src for b in store.get_chapter(cfg.id, cid).pages[0].bubbles]
