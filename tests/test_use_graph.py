"""Tắt Knowledge graph: không đưa vào prompt dịch nhưng giữ nguyên dữ liệu đồ thị."""
from fastapi.testclient import TestClient

from app.main import app, store
from app.models import GraphEntity
from app.prompts import build_system_prompt
from app.translator import load_context


def test_disabling_graph_keeps_data_but_drops_it_from_translation_context():
    with TestClient(app) as c:
        sid = c.post('/api/series', json={'title': 'Graph off', 'provider': 'mock', 'use_graph': True}).json()['id']
        c.post(f'/api/series/{sid}/chapters', json={'number': 1, 'text': 'Sa met the goddess.'})
        g = store.get_graph(sid); g.entities.append(GraphEntity(name_vi='Sa', names_src=['Sa'], kind='person')); store.save_graph(sid, g)
        chapter = store.get_chapter(sid, '0001')
        assert load_context(store, sid, chapter).graph is not None
        cfg = c.get(f'/api/series/{sid}').json()
        assert cfg['use_graph'] is True
        saved = c.put(f'/api/series/{sid}', json={**cfg, 'use_graph': False, 'auto_graph': False}).json()
        assert saved['use_graph'] is False and saved['context_mode'] == 'story'
        ctx = load_context(store, sid, chapter)
        assert ctx.graph is None and '<story_graph>' not in build_system_prompt(store.get_series(sid))
        assert len(c.get(f'/api/series/{sid}/graph').json()['entities']) == 1   # dữ liệu vẫn giữ
