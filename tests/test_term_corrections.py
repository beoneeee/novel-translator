import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from app.models import SeriesConfig, GlossaryEntry, TermCorrection
from app.storage import Store, BadRequest
from app.term_corrections import extract_proposals, normalize_terms, review_proposals, preview_proposals, apply_saved_rules
from app.translator import repair_terms, translate_chapter
from app.prompts import format_glossary


def book(store):
    cfg = store.create_series(SeriesConfig(title='Rules', provider='mock', use_summary=False,
        detect_new_terms=False, auto_graph=False, auto_repair_terms=False, context_mode='prompt'))
    store.add_glossary(cfg.id, [GlossaryEntry(source='Water Spirit', target='Thủy Tinh Linh', locked=True)])
    ch = store.create_chapter(cfg.id, 1, 'Chapter', ['Water Spirit arrived.', 'Their members.', 'Water Spirit returned.'])
    def fill(c):
        c.paragraphs[0].vi = 'Tinh linh nước đã đến.'
        c.paragraphs[1].vi = 'Tinh linh nước ở đây.'  # unrelated source must not change
        c.paragraphs[2].vi = 'Tinh linh nướcc quay lại.'  # whole-word boundary must hold
    store.update_chapter(cfg.id, ch.id, fill)
    return cfg, ch


def test_extract_only_canonical_changes_and_handle_shared_prefix():
    g = [GlossaryEntry(source='Water Spirit', target='Thủy Tinh Linh', locked=True)]
    assert extract_proposals('Water Spirit arrived.', 'Tinh linh nước đã đến.', 'Thủy Tinh Linh đã đến.', g, 'en') == [('Water Spirit', 'Thủy Tinh Linh', 'Tinh linh nước')]
    assert extract_proposals('Other person.', 'Tinh linh nước đã đến.', 'Thủy Tinh Linh đã đến.', g, 'en') == []
    assert extract_proposals('Water Spirit.', 'Thủy Linh đã đến.', 'Thủy Tinh Linh đã đến.', g, 'en') == [('Water Spirit', 'Thủy Tinh Linh', 'Thủy Linh')]


def test_propose_does_not_edit_and_deduplicates(tmp_path, monkeypatch):
    import app.context_review as review
    store = Store(tmp_path)
    cfg, ch = book(store)
    original = (store.series_dir(cfg.id) / 'chapters' / '0001.json').read_bytes()
    async def fake(ctx,payload):
        return [{'paragraph':1,'verdict':'error','error_type':'wrong_term','reason':'Cách gọi kỹ năng không nhất quán trong ngữ cảnh.',
            'source_quote':'Water Spirit','translation_quote':'Tinh linh nước','edits':[{'before':'Tinh linh nước','after':'Thủy Tinh Linh'}]}]
    monkeypatch.setattr(review,'review_call',fake)
    for _ in range(2): asyncio.run(repair_terms(store, cfg.id, ch.id, propose_only=True))
    assert (store.series_dir(cfg.id) / 'chapters' / '0001.json').read_bytes() == original
    proposals = store.get_corrections(cfg.id)
    assert len(proposals) == 1 and proposals[0].status == 'pending' and len(proposals[0].examples) == 1
    assert not store.get_glossary(cfg.id)[0].variants
    preview = preview_proposals(store, cfg.id, [proposals[0].id])
    assert preview['paragraphs'] == 1 and preview['chapters'] == 1
    assert store.get_chapter(cfg.id, ch.id).paragraphs[0].vi == 'Tinh linh nước đã đến.'
    review_proposals(store, cfg.id, [proposals[0].id], True)
    result = apply_saved_rules(store, cfg.id, [proposals[0].id])
    assert result['paragraphs'] == 1
    updated = store.get_chapter(cfg.id, ch.id)
    assert updated.paragraphs[0].vi == 'Thủy Tinh Linh đã đến.'
    assert updated.paragraphs[1].vi == 'Tinh linh nước ở đây.'
    assert updated.paragraphs[2].vi == 'Tinh linh nướcc quay lại.'
    backup = store.series_dir(cfg.id) / 'term-correction-backups' / result['backup'] / '0001.json'
    assert json.loads(backup.read_text(encoding='utf-8'))['paragraphs'][0]['vi'] == 'Tinh linh nước đã đến.'
    assert apply_saved_rules(store, cfg.id)['paragraphs'] == 0
    remembered = Store(tmp_path).get_glossary(cfg.id)
    assert 'Tinh linh nước' in remembered[0].variants
    assert 'chỉ tham khảo theo ngữ cảnh, không thay tự động: Tinh linh nước' in format_glossary(remembered)


def test_future_translation_keeps_model_prose_instead_of_applying_saved_replacements(tmp_path, monkeypatch):
    import app.translator as tr
    store = Store(tmp_path)
    cfg, ch = book(store)
    g = store.get_glossary(cfg.id)[0]
    store.update_glossary(cfg.id, g.id, {'variants': ['Tinh linh nước']})
    ch2 = store.create_chapter(cfg.id, 2, '', ['Water Spirit arrived.'])
    async def fake(ctx, chapter, items): return {1: 'Tinh linh nước đã đến.'}
    monkeypatch.setattr(tr, 'translate_items', fake)
    asyncio.run(translate_chapter(store, cfg.id, ch2.id))
    assert store.get_chapter(cfg.id, ch2.id).paragraphs[0].vi == 'Tinh linh nước đã đến.'
    other = store.create_series(SeriesConfig(title='Other'))
    assert not store.get_glossary(other.id)
    assert normalize_terms('Water Spirit.', 'Tinh linh nước.', [], 'en') == 'Tinh linh nước.'


def test_simultaneous_rules_do_not_chain_and_ambiguous_rules_skip():
    a = GlossaryEntry(source='One', target='B', locked=True, variants=['A'])
    b = GlossaryEntry(source='Two', target='C', locked=True, variants=['B'])
    assert normalize_terms('One Two.', 'A B.', [a,b], 'en') == 'B B.'  # B is already canonical for One.
    b.variants = ['A']
    assert normalize_terms('One Two.', 'A.', [a,b], 'en') == 'A.'
    short = GlossaryEntry(source='Spirit', target='Thủy Tinh Linh', locked=True, variants=['Tinh Linh'])
    assert normalize_terms('Spirit.', 'Thủy Tinh Linh và Tinh Linh.', [short], 'en') == 'Thủy Tinh Linh và Thủy Tinh Linh.'


def test_rules_api_review_forget_and_changed_target():
    from app.main import app, store
    cfg, ch = book(store)
    rule = TermCorrection(source='Water Spirit', target='Thủy Tinh Linh', variant='Tinh linh nước')
    store.save_corrections(cfg.id, [rule])
    root = f'/api/series/{cfg.id}'
    with TestClient(app) as client:
        assert client.get(root+'/corrections').json()[0]['status'] == 'pending'
        assert client.post(root+'/corrections/preview', json={'ids':[rule.id]}).json()['paragraphs'] == 1
        approved = client.post(root+'/corrections/review', json={'ids':[rule.id]})
        assert approved.status_code == 200 and approved.json()['paragraphs'] == 1
        g = store.get_glossary(cfg.id)[0]
        assert client.put(root+'/glossary/'+g.id, json={'source':g.source,'target':g.target,'locked':True,'note':'edited'}).status_code == 200
        assert store.get_glossary(cfg.id)[0].variants == ['Tinh linh nước']
        assert client.delete(root+'/corrections/'+rule.id).status_code == 200
        assert store.get_glossary(cfg.id)[0].variants == []
        assert store.get_corrections(cfg.id)[0].status == 'rejected'
        assert store.get_chapter(cfg.id,ch.id).paragraphs[0].vi == 'Thủy Tinh Linh đã đến.'
        store.save_corrections(cfg.id,[rule])
        client.put(root+'/glossary/'+g.id,json={'source':g.source,'target':'Thủy Linh','locked':True})
        assert client.post(root+'/corrections/review',json={'ids':[rule.id]}).status_code == 400
        assert client.post(root+'/translate',json={'propose_only':True}).status_code == 400
    with TestClient(app, client=('192.168.1.20',1234)) as phone:
        assert phone.post(root+'/corrections/review',json={'ids':[rule.id]}).status_code == 403


def test_apply_reports_real_warning_counts_and_persists_remaining_warnings(tmp_path):
    store = Store(tmp_path)
    cfg, ch = book(store)
    rule = TermCorrection(source='Water Spirit', target='Thủy Tinh Linh', variant='Tinh linh nước')
    store.save_corrections(cfg.id, [rule])
    review_proposals(store, cfg.id, [rule.id], True)
    result = apply_saved_rules(store, cfg.id)
    assert result['paragraphs'] == 1
    assert result['warnings_before'] == 0 and result['warnings_fixed'] == 0 and result['warnings_remaining'] == 0
    assert result['warning_rows'] == []  # Manual replacements do not establish semantic correctness.
    chapter = store.get_chapter(cfg.id, ch.id)
    assert chapter.paragraphs[0].edited
    assert store.list_chapters(cfg.id)[0].warnings == 0
    again = apply_saved_rules(store, cfg.id)
    assert again['paragraphs'] == 0 and again['warnings_fixed'] == 0 and again['warnings_remaining'] == 0


def test_apply_refreshes_stale_warning_metadata_even_when_no_variant_matches(tmp_path):
    store = Store(tmp_path)
    cfg, ch = book(store)
    store.update_chapter(cfg.id, ch.id, lambda c: setattr(c, 'warnings', ['Đoạn 99: thiếu thuật ngữ bắt buộc “Cũ → Cũ”']))
    result = apply_saved_rules(store, cfg.id)
    assert result['paragraphs'] == 0 and result['warnings_remaining'] == 0
    assert len(store.get_chapter(cfg.id, ch.id).warnings) == 0
    assert store.get_chapter(cfg.id, ch.id).paragraphs[0].vi == 'Tinh linh nước đã đến.'


def test_unsafe_names_pronouns_and_source_names_are_not_learned_or_applied(tmp_path):
    from app.term_corrections import rule_issue
    store = Store(tmp_path)
    cfg = store.create_series(SeriesConfig(title='Unsafe rules', provider='mock'))
    glossary = [GlossaryEntry(source='ira',target='Ira',locked=True,variants=['Renato']),
                GlossaryEntry(source='Olga',target='Olga',locked=True,variants=['Cô ấy']),
                GlossaryEntry(source='Eir',target='Eir',locked=True,variants=['Althena']),
                GlossaryEntry(source='Althena',target='Althena',kind='name')]
    store.add_glossary(cfg.id, glossary)
    rules = [TermCorrection(source='ira',target='Ira',variant='Renato',status='approved',examples=[{'src':'Belmont Renato. (Ira)'}]),
             TermCorrection(source='Olga',target='Olga',variant='Cô ấy',status='approved'),
             TermCorrection(source='Eir',target='Eir',variant='Althena',status='approved')]
    store.save_corrections(cfg.id, rules)
    chapter = store.create_chapter(cfg.id, 1, '', ['Ira and Belmont Renato spoke. Olga met Eir and Althena.'])
    before = 'Renato và cô ấy gặp Althena.'
    store.update_chapter(cfg.id, chapter.id, lambda c: setattr(c.paragraphs[0], 'vi', before))
    assert all(rule_issue(r, glossary, 'en') for r in rules)
    result = apply_saved_rules(store, cfg.id)
    assert len(result['blocked_rules']) == 3 and result['paragraphs'] == 0
    assert store.get_chapter(cfg.id, chapter.id).paragraphs[0].vi == before
    assert normalize_terms(chapter.paragraphs[0].src, before, glossary, 'en') == before
    assert extract_proposals('Belmont Renato. (Ira)', 'Belmont Renato. (Renato)',
                             'Belmont Renato. (Ira)', glossary, 'en') == []
    for r in rules:
        r.status = 'pending'
        store.save_corrections(cfg.id, [r])
        with pytest.raises(BadRequest):
            review_proposals(store, cfg.id, [r.id], True)


def test_short_variant_does_not_overwrite_another_correct_canonical_phrase():
    glossary = [GlossaryEntry(source='Knight',target='Kỵ Sĩ',variants=['Hiệp Sĩ'],locked=True),
                GlossaryEntry(source='Holy Knight',target='Thánh Hiệp Sĩ',locked=True)]
    assert normalize_terms('Knight arrived.', 'Thánh Hiệp Sĩ và Hiệp Sĩ.', glossary, 'en') == 'Thánh Hiệp Sĩ và Kỵ Sĩ.'
