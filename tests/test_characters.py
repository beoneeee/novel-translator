"""Danh sách nhân vật thay Knowledge graph: tự thêm khi dò từ mới, đếm xuất hiện trên máy, gộp, arc."""
import asyncio
import json

import httpx
from fastapi.testclient import TestClient

from app import characters as cl
from app.main import app, store as app_store
from app.models import Character, GlossaryEntry, SeriesConfig
from app.providers import LLMResult
from app.storage import BadRequest, Store
from app.translator import Context, detect_new_terms


def book(tmp_path, **options):
    store = Store(tmp_path)
    cfg = store.create_series(SeriesConfig(title='Characters', provider='mock', **options))
    return store, cfg


def translated(store, sid, number, source, vi='Bản dịch.'):
    ch = store.create_chapter(sid, number, '', [source])
    def fill(c):
        c.paragraphs[0].vi = vi
        c.status = 'done'
    return store.update_chapter(sid, ch.id, fill)


def ctx(cfg):
    return Context(cfg=cfg, glossary=[], characters=[], system='', summaries=[])


def test_new_series_tracks_characters_old_series_do_not():
    with TestClient(app) as c:
        cfg = c.post('/api/series', json={'title': 'Track new', 'provider': 'mock'}).json()
        assert cfg['track_characters'] is True and cfg['use_graph'] is False
    assert SeriesConfig(title='old').track_characters is None


def test_detection_adds_characters_in_same_call_and_aliases(tmp_path, monkeypatch):
    import app.translator as tr
    store, cfg = book(tmp_path, track_characters=True)
    store.add_character(cfg.id, Character(name_src='Eir', name_vi='Eir'))
    chapter = translated(store, cfg.id, 1, 'Eir met Alice and Lady Eir near the Moon Gate.')
    calls = []
    async def fake(*args, **kw):
        calls.append(kw)
        return LLMResult(text=json.dumps([
            {'source': 'Alice', 'used': 'Alice', 'kind': 'name', 'gender': 'nữ', 'description': 'Hiệp sĩ.', 'faction': 'Vương quốc A'},
            {'source': 'Lady Eir', 'used': 'Tiểu thư Eir', 'kind': 'name', 'alias_of': 'Eir'},
            {'source': 'Ghost', 'used': 'Ma', 'kind': 'name'},           # không có trong chương → bỏ
            {'source': 'Moon Gate', 'used': 'Nguyệt Môn', 'kind': 'place', 'suggestions': ['Cổng Trăng']}]))
    monkeypatch.setattr(tr, 'complete_for', fake)
    assert asyncio.run(detect_new_terms(store, cfg.id, chapter, ctx(cfg))) >= 1
    assert len(calls) == 1 and '<known_characters>' in calls[0]['user'] and 'Character list' in calls[0]['system']
    chars = {c.name_src: c for c in store.get_characters(cfg.id)}
    assert set(chars) == {'Eir', 'Alice'}
    assert chars['Alice'].auto and chars['Alice'].first_ch == 1 and chars['Alice'].faction == 'Vương quốc A'
    assert chars['Eir'].aliases == ['Lady Eir']
    assert chars['Alice'].notes == [{'ch': 1, 'text': 'Hiệp sĩ.'}] and chars['Eir'].notes == []
    assert 'Moon Gate' in [n.source for n in store.get_new_terms(cfg.id)]


def test_tracking_off_keeps_old_prompt(tmp_path, monkeypatch):
    import app.translator as tr
    store, cfg = book(tmp_path)
    chapter = translated(store, cfg.id, 1, 'Alice arrived.')
    seen = []
    async def fake(*args, **kw):
        seen.append(kw); return LLMResult(text='[{"source": "Alice", "used": "Alice", "kind": "name"}]')
    monkeypatch.setattr(tr, 'complete_for', fake)
    asyncio.run(detect_new_terms(store, cfg.id, chapter, ctx(cfg)))
    assert '<known_characters>' not in seen[0]['user'] and store.get_characters(cfg.id) == []


def test_overview_counts_presence_locally_and_ranks(tmp_path):
    store, cfg = book(tmp_path)
    for n in range(1, 7):
        translated(store, cfg.id, n, 'Alice walks.' if n != 3 else 'Bob alone.')
    vi_only = store.create_chapter(cfg.id, 7, '', ['x'])
    store.update_chapter(cfg.id, vi_only.id, lambda c: (setattr(c.paragraphs[0], 'src', ''), setattr(c.paragraphs[0], 'vi', 'Alice-chan đến.')))
    store.save_characters(cfg.id, [Character(name_src='Alice', name_vi='Alice-chan'), Character(name_src='Bob', aliases=['Bobby'])])
    o = cl.overview(store, cfg.id)
    rows = {r['name_src']: r for r in o['characters']}
    assert rows['Alice']['count'] == 6 and rows['Alice']['first'] == 1 and rows['Alice']['last'] == 7
    assert rows['Alice']['tier'] == 'main' and rows['Bob']['tier'] == 'minor'
    assert cl.overview(store, cfg.id)['characters'][0]['count'] == 6     # lần 2 dùng cache


def test_merge_from_glossary_and_rename(tmp_path):
    store, cfg = book(tmp_path)
    store.add_glossary(cfg.id, [GlossaryEntry(source='Alice', target='A-li-xơ', kind='name'), GlossaryEntry(source='Sword', target='Kiếm', kind='item')])
    assert cl.from_glossary(store, cfg.id) == 1 and cl.from_glossary(store, cfg.id) == 0
    store.add_character(cfg.id, Character(name_src='Ali', name_vi='Ali', description='bí danh'))
    a, b = store.get_characters(cfg.id)
    merged = cl.merge(store, cfg.id, a.id, b.id)
    assert 'Ali' in merged.aliases and len(store.get_characters(cfg.id)) == 1
    cl.rename_from_term(store, cfg.id, 'Alice', 'Alice')
    assert store.get_characters(cfg.id)[0].name_vi == 'Alice'
    store.update_character(cfg.id, a.id, {'locked': True})
    cl.rename_from_term(store, cfg.id, 'Alice', 'Khác')
    assert store.get_characters(cfg.id)[0].name_vi == 'Alice'
    try:
        cl.merge(store, cfg.id, a.id, a.id); assert False
    except BadRequest:
        pass


def test_duplicate_candidates_word_boundaries_ties_and_explicit_counts(tmp_path):
    chars=[Character(id='short',name_src='Geralt'),Character(id='full',name_src='Geralt Valentine'),
           Character(name_src='Ira'),Character(name_src='Iralia'),Character(name_src='Vua A'),Character(name_src='Vua B'),
           Character(name_src='Bạch Long-san'),Character(name_src='Bạch Long-chan')]
    found=cl.duplicate_candidates(chars,{'short':1,'full':5})
    assert any(x['keep']=='full' and x['other']=='short' for x in found)
    ids={frozenset((x['keep'],x['other'])) for x in found}
    assert frozenset(('short','full')) in ids
    assert not any(p['keep']==chars[2].id and p['other']==chars[3].id for p in found)
    assert frozenset((chars[2].id,chars[3].id)) not in ids
    assert frozenset((chars[4].id,chars[5].id)) not in ids

def test_duplicate_dismiss_sidecar_and_merge_retains_description_notes(tmp_path):
    store,cfg=book(tmp_path)
    a=Character(name_src='Bifrons',description='Vai trò cũ',locked=True,notes=[{'ch':1,'text':'Xuất hiện.'}])
    b=Character(name_src='Ma Vương Bifrons',description='Thông tin mới',notes=[{'ch':8,'text':'Bí mật.'}])
    store.save_characters(cfg.id,[a,b])
    store.dismiss_character_pair(cfg.id,a.id,b.id)
    assert store.get_character_dismissed(cfg.id)==[sorted([a.id,b.id])]
    merged=cl.merge(store,cfg.id,a.id,b.id)
    assert 'Vai trò cũ' in merged.description and 'Thông tin mới' in merged.description
    assert merged.locked and {n['ch'] for n in merged.notes}=={1,8}
    try: cl.merge(store, cfg.id, a.id, a.id); assert False
    except BadRequest: pass


def test_describe_skips_locked(tmp_path):
    store, cfg = book(tmp_path)
    translated(store, cfg.id, 1, 'Alice and Bob talk.', 'Alice và Bob nói chuyện.')
    store.save_characters(cfg.id, [Character(name_src='Alice'), Character(name_src='Bob', description='giữ', locked=True)])
    ids = [c.id for c in store.get_characters(cfg.id)]
    r = asyncio.run(cl.describe(store, cfg.id, ids))
    chars = {c.name_src: c for c in store.get_characters(cfg.id)}
    assert r['characters'] == 1 and chars['Alice'].description.startswith('Mô tả') and chars['Bob'].description == 'giữ'
    # mô tả AI mới được lưu kèm mốc chương để trình đọc chống spoiler
    assert chars['Alice'].notes and chars['Alice'].notes[-1]['ch'] == 1 and chars['Alice'].notes[-1]['text'] == chars['Alice'].description
    assert chars['Bob'].notes == []


def test_notes_validation_and_manual_edit_keeps_history():
    c = Character(name_src='X', notes=[{'ch': 3, 'text': ' A '}, {'ch': 'x', 'text': 'B'}, {'ch': 4, 'text': ''}, 'bad', {'ch': 2.5, 'text': 'C'}])
    assert c.notes == [{'ch': 3, 'text': 'A'}, {'ch': 2.5, 'text': 'C'}]
    assert Character(name_src='Old').notes == []
    with TestClient(app) as client:
        sid = client.post('/api/series', json={'title': 'Notes', 'provider': 'mock'}).json()['id']
        made = client.post(f'/api/series/{sid}/characters', json={'name_src': 'Alice', 'description': 'Cũ'}).json()
        app_store.update_character(sid, made['id'], {'notes': [{'ch': 1, 'text': 'Chương 1'}, {'ch': 9, 'text': 'Chương 9'}]})
        body = {k: made[k] for k in ('name_src', 'name_vi', 'aliases', 'gender', 'description', 'speech_style', 'address', 'faction', 'auto', 'locked', 'first_ch')}
        saved = client.put(f'/api/series/{sid}/characters/{made["id"]}', json={**body, 'description': 'Sửa tay', 'locked': True}).json()
        assert saved['description'] == 'Sửa tay' and [n['ch'] for n in saved['notes']] == [1, 9]
        saved = client.put(f'/api/series/{sid}/characters/{made["id"]}', json={**body, 'notes': []}).json()
        assert saved['notes'] == []


def test_arcs_guess_clean_and_api():
    assert [(a.start, a.end) for a in cl.clean_arcs([{'name': 'A', 'start': 1, 'end': 5}, {'name': 'B', 'start': 4, 'end': 9},
                                                      {'name': '', 'start': 1, 'end': 2}, {'name': 'C', 'start': 'x'}], [1, 2, 3, 4, 5, 6, 7, 8])] == [(1, 5), (6, 8)]
    with TestClient(app) as c:
        sid = c.post('/api/series', json={'title': 'Arcs', 'provider': 'mock'}).json()['id']
        for n in range(1, 5):
            c.post(f'/api/series/{sid}/chapters', json={'number': n, 'text': f'Chapter {n} text.'})
        d = c.post(f'/api/series/{sid}/arcs/guess', json={'reference': ''}).json()
        assert [a['name'] for a in d['arcs']] == ['Arc mở đầu', 'Arc thứ hai'] and d['arcs'][1]['start'] > d['arcs'][0]['end']
        saved = c.put(f'/api/series/{sid}/arcs', json={'arcs': d['arcs']}).json()
        assert len(saved) == 2 and c.get(f'/api/series/{sid}/characters/overview').json()['arcs'][0]['name'] == 'Arc mở đầu'
        assert c.put(f'/api/series/{sid}/arcs', json={'arcs': [{'name': 'x', 'start': 5, 'end': 1}]}).status_code == 400
        assert c.post(f'/api/series/{sid}/arcs/fetch', json={'url': 'http://127.0.0.1/wiki'}).status_code == 400


def test_fetch_reference_extracts_text():
    html = '<html><head><title>Wiki</title><script>x()</script></head><body><nav>menu</nav><h2>Arc 1</h2><p>' + 'Chuyện bắt đầu. ' * 30 + '</p></body></html>'
    t = httpx.MockTransport(lambda req: httpx.Response(200, headers={'content-type': 'text/html; charset=utf-8'}, content=html.encode()))
    r = asyncio.run(cl.fetch_reference('https://wiki.example.com/arcs', transport=t))
    assert r['title'] == 'Wiki' and '## Arc 1' in r['text'] and 'x()' not in r['text'] and 'menu' not in r['text']
    t403 = httpx.MockTransport(lambda req: httpx.Response(403, content=b'no'))
    try:
        asyncio.run(cl.fetch_reference('https://wiki.example.com/arcs', transport=t403)); assert False
    except BadRequest as e:
        assert '403' in str(e)
