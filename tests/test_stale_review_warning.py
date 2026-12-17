"""Cảnh báo "Chưa kiểm tra được ngữ cảnh" tự hết khi chương không còn đoạn chờ AI đọc."""
from fastapi.testclient import TestClient

from app.main import app, store


def test_stale_review_failure_warning_is_cleared_and_dismissable():
    with TestClient(app) as c:
        sid = c.post('/api/series', json={'title': 'Stale warn', 'provider': 'mock'}).json()['id']
        c.post(f'/api/series/{sid}/chapters', json={'number': 1, 'text': 'Alice smiled.'})
        def fill(ch):
            ch.paragraphs[0].vi = 'Alice mỉm cười.'
            ch.warnings = ['Chưa kiểm tra được ngữ cảnh: Mô hình chưa trả kết quả kiểm tra ngữ cảnh hợp lệ.']
        store.update_chapter(sid, '0001', fill)
        assert c.get(f'/api/series/{sid}/warnings').json() == []
        assert store.get_chapter(sid, '0001').warnings == []          # đã dọn trong file
        store.update_chapter(sid, '0001', lambda ch: setattr(ch, 'warnings', ['1 đoạn chưa dịch được']))
        assert len(c.get(f'/api/series/{sid}/warnings').json()) == 1
        r = c.post(f'/api/series/{sid}/chapters/0001/warnings/dismiss').json()
        assert r['warnings'] == [] and c.get(f'/api/series/{sid}/warnings').json() == []
