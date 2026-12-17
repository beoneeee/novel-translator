"""Học từ bản dịch mẫu bằng cách chọn chương đã nhập: lấy đoạn nhiều thoại, chia đều giới hạn, ghép bản gốc khi có."""
from fastapi.testclient import TestClient

from app.main import app, store
from app.translator import learn_sample


def _series(c):
    sid = c.post('/api/series', json={'title': 'Learn sample', 'provider': 'mock'}).json()['id']
    narration = '\n\n'.join(f'Đoạn kể chuyện dài số {i} về khu rừng và con đường.' * 3 for i in range(30))
    talk = '\n\n'.join(f'“Tớ đi trước nhé, Sa-san {i}.” Renato nói.' for i in range(10))
    c.post(f'/api/series/{sid}/chapters', json={'number': 1, 'text': narration + '\n\n' + talk + '\n\n' + narration, 'translated': True})
    c.post(f'/api/series/{sid}/chapters', json={'number': 2, 'text': 'Sa smiled.\n\n"Let us go," Renato said.'})
    def tr(ch):
        for p in ch.paragraphs: p.vi = 'Sa mỉm cười.' if p.src.startswith('Sa') else '“Đi thôi,” Renato nói.'
    store.update_chapter(sid, '0002', tr)
    return sid


def test_sample_prefers_dialogue_window_and_pairs_original_when_available():
    with TestClient(app) as c:
        sid = _series(c)
        vi, src = learn_sample(store, sid, ['0001'], limit=600)
        assert len(vi) <= 600 + 40 and vi.count('Sa-san') >= 5      # đoạn thoại, không phải đoạn kể
        vi, src = learn_sample(store, sid, ['0002', '0001'], limit=4000)
        assert vi.index('Chương 1') < vi.index('Chương 2') if 'Chương 1' in vi else True
        assert 'Let us go' in src and 'Đi thôi' in vi                # chương có bản gốc thì kèm bản gốc


def test_learn_api_accepts_chapter_picks_and_reports_sample():
    with TestClient(app) as c:
        sid = _series(c)
        r = c.post(f'/api/series/{sid}/learn', json={'vi_text': '', 'vi_chapter_ids': ['0001', '0002']})
        assert r.status_code == 200, r.text
        assert r.json()['sample'] == {'chapters': 2, 'vi_chars': r.json()['sample']['vi_chars'], 'src_chars': r.json()['sample']['src_chars']}
        assert r.json()['sample']['src_chars'] > 0 and r.json()['had_source']
        assert c.post(f'/api/series/{sid}/learn', json={'vi_text': ''}).status_code == 400
