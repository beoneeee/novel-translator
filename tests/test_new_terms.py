import asyncio
import json

from app.models import Character, GlossaryEntry, GraphEntity, NewTerm, SeriesConfig, StoryGraph
from app.new_terms import TranslatedHistory, reconcile_pending, term_key
from app.providers import LLMResult
from app.storage import Store
from app.translator import Context, detect_new_terms, suggest_terms


def book(tmp_path, **options):
    store = Store(tmp_path)
    cfg = store.create_series(SeriesConfig(title='New term filtering', provider='mock', **options))
    return store, cfg


def translated(store, sid, number, source):
    chapter = store.create_chapter(sid, number, '', [source])
    def fill(ch):
        ch.paragraphs[0].vi = 'Bản dịch đã có.'
        ch.status = 'done'
    return store.update_chapter(sid, chapter.id, fill)


def context(cfg):
    return Context(cfg=cfg, glossary=[], characters=[], system='', summaries=[])


def test_detect_filters_known_names_aliases_and_old_chapters_but_keeps_real_new_terms(tmp_path, monkeypatch):
    import app.translator as tr
    store, cfg = book(tmp_path)
    store.add_glossary(cfg.id, [GlossaryEntry(source='Moon Princess', target='Nguyệt Công Chúa')])
    store.add_character(cfg.id, Character(name_src='Eir', aliases=['Eir-sama']))
    store.save_graph(cfg.id, StoryGraph(entities=[GraphEntity(name_vi='Nico', names_src=['Nico'])]))
    translated(store, cfg.id, 231.5, 'The Spirit Arm was already here.')
    chapter = translated(store, cfg.id, 232, 'MOON   PRINCESS, Eir–sama, Spirit Arm, Nico and Newcomer arrived.')
    async def fake(*args, **kwargs):
        return LLMResult(text=json.dumps([{'source': word, 'used': word, 'suggestions': ['Khác']}
            for word in ['MOON   PRINCESS', 'Eir–sama', 'Spirit Arm', 'Nico', 'Newcomer', 'newcomer', 'Invented Name']]))
    monkeypatch.setattr(tr, 'complete_for', fake)
    ctx = context(cfg)
    assert asyncio.run(detect_new_terms(store, cfg.id, chapter, ctx)) == 1
    assert [(n.source, n.status) for n in store.get_new_terms(cfg.id)] == [('Newcomer', 'pending')]
    next_chapter = translated(store, cfg.id, 233, 'Newcomer returned.')
    assert asyncio.run(detect_new_terms(store, cfg.id, next_chapter, ctx)) == 0
    assert store.get_new_terms(cfg.id)[0].chapters == [chapter.id, next_chapter.id]


def test_history_only_checks_earlier_translated_source_with_word_boundaries(tmp_path):
    store, cfg = book(tmp_path)
    translated(store, cfg.id, 1, 'Their followers carried the Spirit Arm.')
    store.create_chapter(cfg.id, 2, '', ['Eir and Newcomer.'])
    translated(store, cfg.id, 5, 'Eir appeared in a later chapter.')
    history = TranslatedHistory(store, cfg.id)
    assert history.appeared_before('Spirit Arm', 3)
    assert not history.appeared_before('Eir', 3)
    assert not history.appeared_before('Newcomer', 3)
    assert history.appeared_before('Eir', 6)
    assert not history.appeared_before('Armament', 6)


def test_reconcile_old_pending_records_preserves_unreviewed_first_appearances(tmp_path):
    store, cfg = book(tmp_path)
    store.add_glossary(cfg.id, [GlossaryEntry(source='Moon Princess', target='Nguyệt Công Chúa')])
    translated(store, cfg.id, 1, 'Spirit Arm existed. Newcomer appeared.')
    translated(store, cfg.id, 2, 'Spirit Arm and Newcomer returned.')
    items = [NewTerm(source='MOON  PRINCESS', first_ch=2),
             NewTerm(source='Spirit Arm', first_ch=2),
             NewTerm(source='Newcomer', first_ch=1, chapters=['0001']),
             NewTerm(source='newcomer', first_ch=2, chapters=['0002'])]
    store.save_new_terms(cfg.id, items)
    result = reconcile_pending(store, cfg.id, store.get_new_terms(cfg.id))
    assert [n.status for n in result] == ['accepted', 'dismissed', 'pending', 'dismissed']
    assert result[2].chapters == ['0001', '0002']
    assert all(n.status == 'pending' for n in store.get_new_terms(cfg.id))  # Read path never overwrites concurrent decisions.


def test_detector_rechecks_saved_decisions_after_model_returns(tmp_path, monkeypatch):
    import app.translator as tr
    store, cfg = book(tmp_path)
    chapter = translated(store, cfg.id, 1, 'Star Wand appeared.')
    async def fake(*args, **kwargs):
        store.add_glossary(cfg.id, [GlossaryEntry(source='Star Wand', target='Tinh Trượng')])
        return LLMResult(text='[{"source":"STAR WAND","used":"Star Wand"}]')
    monkeypatch.setattr(tr, 'complete_for', fake)
    assert asyncio.run(detect_new_terms(store, cfg.id, chapter, context(cfg))) == 0
    assert store.get_new_terms(cfg.id) == []


def test_manual_suggestions_also_respect_canonical_known_names(tmp_path, monkeypatch):
    import app.translator as tr
    store, cfg = book(tmp_path)
    store.add_glossary(cfg.id, [GlossaryEntry(source='Noël', target='Noël')])
    chapter = translated(store, cfg.id, 1, 'Noël met Alice.')
    async def fake(*args, **kwargs):
        return LLMResult(text=json.dumps([{'source':'NOE\u0308L','target':'Noël'},
                                         {'source':'Alice','target':'Alice'},
                                         {'source':' ALICE ','target':'Khác'}]))
    monkeypatch.setattr(tr, 'complete_for', fake)
    assert [n['source'] for n in asyncio.run(suggest_terms(store, cfg.id, chapter.id))] == ['Alice']
    assert term_key('Eir – sama') == term_key('Eir-sama')


def test_cjk_history_matches_names_without_spaces(tmp_path):
    store, cfg = book(tmp_path, source_lang='ja')
    translated(store, cfg.id, 1, 'アリスは魔王城に戻った。')
    assert TranslatedHistory(store, cfg.id).appeared_before('魔王城', 2)
