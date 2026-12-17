"""Các trường hợp website thật hay gặp: tên truyện có số, chương chia phần, chương chỉ có ảnh,
số Hán tự, đánh số lại theo tập, ảnh địa chỉ lỗi, chương cuối trỏ về mục lục."""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.storage import BadRequest
from app.web_import import parse_chapter, same_site, title_number
from tests.test_web_import import PROSE, pending, send, finished


@pytest.mark.parametrize('title,number', [
    ('第一百二十三章 测试', 123), ('第十章', 10), ('第两千零五章', 2005), ('第１２話 テスト', 12), ('12.5話', 12.5),
    ('Chapter 12 Part 2: Rain', 12.2), ('Chapter 12 (2)', 12.2), ('Chapter 3 (1/2)', 3.1), ('第12章（下）', 12.3),
    ('第12章 上山', 12), ('Episode 7: Start', 7), ('Volume 2 Chapter 3', 3), ('Chapitre 4', 4), ('プロローグ', 0),
])
def test_more_heading_formats(title, number):
    assert title_number(title) == number


def test_number_in_novel_name_does_not_override_chapter_heading():
    # tiêu đề h1 là tên truyện có số, số chương thật nằm ở thẻ tiêu đề trong bài hoặc thẻ <title>
    parsed = parse_chapter('https://fiction.example/n/5', '86 – Eighty Six', f'<h2>Chapter 5: Rain</h2><p>{PROSE}</p>')
    assert parsed.number == 5 and parsed.title == 'Chapter 5: Rain'
    parsed = parse_chapter('https://fiction.example/n/5', 'Eighty Six', f'<p>{PROSE}</p>', titles=['Eighty Six Chapter 7 - Site'])
    assert parsed.number == 7 and parsed.title == 'Eighty Six'


def test_ruby_annotations_and_bad_image_addresses_do_not_break_the_chapter():
    html = (f'<p><ruby>漢字<rt>かんじ</rt></ruby>{PROSE}</p><img src="http://192.168.0.1/a.png">'
            '<img src="data:image/gif;base64,R0lGOD"><img src="https://img.example/ko-fi-button.png">'
            '<img src="https://img.example/real.png">')
    parsed = parse_chapter('https://fiction.example/c/1', 'Chapter 1', html)
    assert parsed.blocks[0].startswith('漢字The') and 'かんじ' not in parsed.blocks[0]
    assert parsed.blocks[1:] == [{'url': 'https://img.example/real.png'}]


def test_illustration_only_chapter_is_accepted_but_empty_page_is_not():
    parsed = parse_chapter('https://fiction.example/v1/illustrations', 'Chapter 0.5: Illustrations',
                           '<p>Color pages</p><img src="https://img.example/1.jpg"><img src="https://img.example/2.jpg">')
    assert parsed.number == 0.5 and len([b for b in parsed.blocks if isinstance(b, dict)]) == 2
    with pytest.raises(BadRequest):
        parse_chapter('https://fiction.example/c/1', 'Chapter 1', '<p>Loading…</p>')


def test_numberless_error_suggests_url_number_without_using_it():
    with pytest.raises(BadRequest, match='Link có vẻ là chương 42'):
        parse_chapter('https://fiction.example/novel/chapter-42', 'A quiet morning', f'<p>{PROSE}</p>')


def test_next_link_back_to_table_of_contents_means_last_chapter():
    parsed = parse_chapter('https://fiction.example/book/1/c9', 'Chapter 9', f'<p>{PROSE}</p>',
                           next_url='https://fiction.example/book/1/', series_url='https://fiction.example/book/1')
    assert parsed.next_url == ''


def test_subdomains_of_the_same_website_are_the_same_site():
    assert same_site('https://m.novel.example/c/1', 'https://www.novel.example/c/2')
    assert same_site('https://read.site.co.uk/a', 'https://site.co.uk/b')
    assert not same_site('https://a.co.uk/x', 'https://b.co.uk/x')


def _series(c, **kw):
    return c.post('/api/series', json={'title': 'Robust import', 'provider': 'mock', **kw}).json()['id']


def test_volume_change_in_label_and_missing_toc_link_do_not_stop_the_chain():
    with TestClient(app) as c:
        sid = _series(c)
        a = ['https://fiction.example/v2/c12', 'https://fiction.example/v3/c13', 'https://fiction.example/v3/c14']
        job = c.post(f'/api/series/{sid}/web-import', json={'url': a[0], 'count': 3}).json()
        pages = [
            {'title': 'My Novel Volume 2 Chapter 12', 'series_url': 'https://fiction.example/toc'},
            {'title': 'My Novel Volume 3 Chapter 13'},
            {'title': 'My Novel Volume 3 Chapter 14', 'series_url': 'https://fiction.example/toc'},
        ]
        for i, extra in enumerate(pages):
            body = {'url': a[i], 'html': f'<p>{PROSE}</p>', 'next_url': a[i + 1] if i < 2 else '', **extra}
            assert send(c, pending(c), body).status_code == 200
        result = finished(c, job['id'])
        assert result['status'] == 'done' and result['created_ids'] == ['0012', '0013', '0014']


def test_split_parts_become_decimal_chapters_in_order():
    with TestClient(app) as c:
        sid = _series(c)
        a = ['https://fiction.example/c/40-1', 'https://fiction.example/c/40-2', 'https://fiction.example/c/41']
        job = c.post(f'/api/series/{sid}/web-import', json={'url': a[0], 'count': 3}).json()
        for i, title in enumerate(['Chapter 40 Part 1', 'Chapter 40 Part 2', 'Chapter 41']):
            assert send(c, pending(c), {'url': a[i], 'title': title, 'html': f'<p>{PROSE}</p>',
                                        'next_url': a[i + 1] if i < 2 else ''}).status_code == 200
        result = finished(c, job['id'])
        assert result['status'] == 'done' and result['created_ids'] == ['0040.1', '0040.2', '0041']


def test_numberless_middle_page_continues_from_previous_number_with_warning():
    with TestClient(app) as c:
        sid = _series(c)
        a = ['https://fiction.example/r?id=1', 'https://fiction.example/r?id=2']
        job = c.post(f'/api/series/{sid}/web-import', json={'url': a[0], 'count': 2}).json()
        assert send(c, pending(c), {'url': a[0], 'title': 'Chapter 9', 'html': f'<p>{PROSE}</p>', 'next_url': a[1]}).status_code == 200
        assert send(c, pending(c), {'url': a[1], 'title': 'Interlude', 'html': f'<p>{PROSE}</p>'}).status_code == 200
        result = finished(c, job['id'])
        assert result['created_ids'] == ['0009', '0010'] and any('không ghi số' in w for w in result['warnings'])


def test_volume_restart_stops_with_advice_and_sequential_mode_imports_it():
    with TestClient(app) as c:
        sid = _series(c)
        a = ['https://fiction.example/v1/c12', 'https://fiction.example/v2/c1']
        job = c.post(f'/api/series/{sid}/web-import', json={'url': a[0], 'count': 2}).json()
        assert send(c, pending(c), {'url': a[0], 'title': 'Volume 1 Chapter 12', 'html': f'<p>{PROSE}</p>', 'next_url': a[1]}).status_code == 200
        assert send(c, pending(c), {'url': a[1], 'title': 'Volume 2 Chapter 1', 'html': f'<p>{PROSE}</p>'}).status_code == 200
        result = finished(c, job['id'])
        assert result['status'] == 'error' and 'Đánh số liên tục' in result['errors'][0] and result['created_ids'] == ['0012']
        assert c.post(f'/api/series/{sid}/web-import', json={'url': a[1], 'count': 1, 'numbering': 'sequential'}).status_code == 400
        job = c.post(f'/api/series/{sid}/web-import', json={'url': a[1], 'count': 1, 'numbering': 'sequential', 'start_number': 13}).json()
        assert send(c, pending(c), {'url': a[1], 'title': 'Volume 2 Chapter 1', 'html': f'<p>{PROSE}</p>'}).status_code == 200
        result = finished(c, job['id'])
        assert result['status'] == 'done' and result['created_ids'] == ['0013']
        assert c.get(f'/api/series/{sid}/chapters/0013').json()['title_src'] == 'Volume 2 Chapter 1'


def test_illustration_only_chapter_is_saved_and_not_sent_to_translation():
    import base64
    with TestClient(app) as c:
        sid = _series(c)
        image = 'https://img.example/color-1.png'
        job = c.post(f'/api/series/{sid}/web-import', json={'url': 'https://fiction.example/ill', 'count': 1, 'translate': True}).json()
        body = {'url': 'https://fiction.example/ill', 'title': 'Chapter 0.5: Illustrations', 'html': f'<img src="{image}">',
                'images': [{'url': image, 'mime': 'image/png', 'data': base64.b64encode(b'\x89PNG\r\n\x1a\nimg').decode()}]}
        assert send(c, pending(c), body).status_code == 200
        result = finished(c, job['id'])
        assert result['status'] == 'done' and result['created_ids'] == ['0000.5'] and result['calls'] == 0
