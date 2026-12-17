import asyncio

from fastapi.testclient import TestClient

import app.context_review as review
from app.context_review import candidate_indices, pending_context, review_key
from app.models import Chapter, ContextReview, Paragraph, GlossaryEntry, SeriesConfig
from app.storage import Store
from app.translator import check_locked_terms, refresh_term_warnings, repair_terms


def fixture(tmp_path, sources=None, translations=None):
    store = Store(tmp_path)
    cfg = store.create_series(SeriesConfig(title='Context review',provider='mock',use_summary=False,context_mode='prompt'))
    glossary = [GlossaryEntry(source='Olga',target='Olga',kind='name',locked=True,note='Nhân vật nữ, bạn đồng hành.'),
                GlossaryEntry(source='Ira',target='Ira',kind='name',locked=True)]
    store.add_glossary(cfg.id,glossary)
    chapter = store.create_chapter(cfg.id,1,'',sources or ['Olga looked up.','Olga nodded.','Ira entered.'])
    for p,vi in zip(chapter.paragraphs,translations or ['Olga ngẩng lên.','Cô gật đầu.','Ira bước vào.']): p.vi=vi
    store.save_chapter(cfg.id,chapter)
    return store,cfg,chapter,glossary


def verdict(index,value='ok',**fields):
    return {'paragraph':index,'verdict':value,'error_type':'wrong_referent','reason':'Đại từ chỉ nhân vật ở đoạn trước.','edits':[],**fields}


def test_literal_misses_are_candidates_not_errors_and_word_boundaries_still_hold():
    glossary=[GlossaryEntry(source='Eir',target='Eir',locked=True)]
    ch=Chapter(id='0001',number=1,paragraphs=[Paragraph(src='Their members.',vi='Các thành viên.')])
    assert candidate_indices(ch,glossary,'en') == []
    ch.paragraphs[0]=Paragraph(src='Eir arrived.',vi='Cô đã đến.')
    assert candidate_indices(ch,glossary,'en') == [1]
    assert check_locked_terms(ch, glossary,'en') == []
    ch.warnings=['Đoạn 1: thiếu thuật ngữ bắt buộc “Eir → Eir”','Không dò được từ mới: lỗi mạng']
    refresh_term_warnings(ch,glossary,'en')
    assert ch.warnings == ['Không dò được từ mới: lỗi mạng']


def test_contextually_correct_pronoun_is_kept_and_cached(tmp_path,monkeypatch):
    store,cfg,ch,glossary=fixture(tmp_path)
    calls=[]
    async def fake(ctx,payload):
        calls.append(payload)
        item=payload['items'][0]
        assert item['paragraph']==2
        assert item['previous'][0]['translation']=='Olga ngẩng lên.'
        assert item['following'][0]['source']=='Ira entered.'
        assert item['terms'][0]['note']=='Nhân vật nữ, bạn đồng hành.'
        return [verdict(2)]
    monkeypatch.setattr(review,'review_call',fake)
    result=asyncio.run(repair_terms(store,cfg.id,ch.id))
    after=store.get_chapter(cfg.id,ch.id)
    assert after.paragraphs[1].vi=='Cô gật đầu.'
    assert not after.warnings and not pending_context(after,glossary,'en')
    assert (result.context_reviewed,result.context_kept,result.term_issues_fixed)==(1,1,0)
    asyncio.run(repair_terms(store,cfg.id,ch.id))
    assert len(calls)==1
    store.update_chapter(cfg.id,ch.id,lambda c:setattr(c.paragraphs[0],'vi','Ira ngẩng lên.'))
    assert pending_context(store.get_chapter(cfg.id,ch.id),glossary,'en')==[1,2]


def test_minimal_speaker_correction_does_not_replace_the_name_in_dialogue(tmp_path,monkeypatch):
    store,cfg,ch,glossary=fixture(tmp_path,['Hello, Belmont Renato. (Ira)','Olga slept.'],
        ['Chào, Belmont Renato. (Renato)','Olga ngủ.'])
    async def fake(ctx,payload):
        return [verdict(1,'error',reason='Nhãn người nói là Ira.',source_quote='(Ira)',translation_quote='(Renato)',edits=[{'before':'(Renato)','after':'(Ira)'}])]
    monkeypatch.setattr(review,'review_call',fake)
    result=asyncio.run(repair_terms(store,cfg.id,ch.id))
    after=store.get_chapter(cfg.id,ch.id)
    assert after.paragraphs[0].vi=='Chào, Belmont Renato. (Ira)'
    assert after.paragraphs[1].vi=='Olga ngủ.' and not after.warnings
    assert (result.term_issues_before,result.term_issues_fixed,result.term_issues_remaining)==(1,1,0)
    backups=list((store.series_dir(cfg.id)/'context-review-backups').glob('*/*.json'))
    assert len(backups)==1


def test_uncertain_context_is_not_rewritten_or_claimed_to_be_an_error(tmp_path,monkeypatch):
    store,cfg,ch,glossary=fixture(tmp_path)
    async def fake(ctx,payload):
        return [verdict(2,'uncertain',reason='Chưa rõ người được nhắc đến.',edits=[{'before':'Cô','after':'Olga'}])]
    monkeypatch.setattr(review,'review_call',fake)
    result=asyncio.run(repair_terms(store,cfg.id,ch.id))
    after=store.get_chapter(cfg.id,ch.id)
    assert after.paragraphs[1].vi=='Cô gật đầu.' and not after.warnings
    assert result.context_uncertain==1 and result.term_issues_before==0
    assert pending_context(after,glossary,'en')==[2]


def test_error_without_source_evidence_is_uncertain_not_an_instruction_to_insert_a_name(tmp_path,monkeypatch):
    store,cfg,ch,glossary=fixture(tmp_path)
    async def fake(ctx,payload):
        return [verdict(2,'error',source_quote='Not in the source',translation_quote='Cô',edits=[{'before':'Cô','after':'Olga'}])]
    monkeypatch.setattr(review,'review_call',fake)
    result=asyncio.run(repair_terms(store,cfg.id,ch.id))
    assert store.get_chapter(cfg.id,ch.id).paragraphs[1].vi=='Cô gật đầu.'
    assert result.term_issues_fixed==0 and result.context_uncertain==1


def test_ambiguous_replacement_stays_a_confirmed_error_without_global_substitution(tmp_path,monkeypatch):
    store,cfg,ch,glossary=fixture(tmp_path,['Olga and Ira spoke.'],['Cô nói, cô nghe.'])
    calls=[]
    async def overlapping(ctx,payload):
        calls.append(payload)
        return [verdict(1,'error',reason='Nhầm vai người nghe.',source_quote='Ira',translation_quote='Cô nói, cô nghe.',edits=[{'before':'Cô nói','after':'Olga nói'},{'before':'nói','after':'hỏi'}])]
    monkeypatch.setattr(review,'review_call',overlapping)
    result=asyncio.run(repair_terms(store,cfg.id,ch.id))
    after=store.get_chapter(cfg.id,ch.id)
    assert after.paragraphs[0].vi=='Cô nói, cô nghe.'
    assert result.term_issues_fixed==0 and result.term_issues_remaining==1
    assert 'Nhầm vai người nghe' in after.warnings[0] and len(calls)==1


def test_concurrent_manual_or_context_edit_is_not_overwritten(tmp_path,monkeypatch):
    store,cfg,ch,glossary=fixture(tmp_path)
    async def fake(ctx,payload):
        store.update_chapter(cfg.id,ch.id,lambda c:setattr(c.paragraphs[1],'vi','Bản vừa sửa tay.'))
        return [verdict(2,'error',reason='Sai tên.',source_quote='Olga',translation_quote='Cô',edits=[{'before':'Cô','after':'Olga'}])]
    monkeypatch.setattr(review,'review_call',fake)
    result=asyncio.run(repair_terms(store,cfg.id,ch.id))
    after=store.get_chapter(cfg.id,ch.id)
    assert after.paragraphs[1].vi=='Bản vừa sửa tay.'
    assert '2' not in after.context_reviews and result.term_issues_fixed==0


def test_automatic_pass_keeps_user_edited_prose_even_if_model_flags_it(tmp_path,monkeypatch):
    store,cfg,ch,glossary=fixture(tmp_path)
    store.update_chapter(cfg.id,ch.id,lambda c:setattr(c.paragraphs[1],'edited',True))
    async def fake(ctx,payload):
        return [verdict(2,'error',reason='Cần xác nhận chủ thể.',source_quote='Olga',translation_quote='Cô',edits=[{'before':'Cô','after':'Olga'}])]
    monkeypatch.setattr(review,'review_call',fake)
    result=asyncio.run(repair_terms(store,cfg.id,ch.id,automatic=True))
    assert store.get_chapter(cfg.id,ch.id).paragraphs[1].vi=='Cô gật đầu.'
    assert result.term_issues_fixed==0 and result.term_issues_remaining==1


def test_incomplete_review_does_not_discard_unreviewed_candidates(tmp_path,monkeypatch):
    store,cfg,ch,glossary=fixture(tmp_path,['Olga nodded.','Ira smiled.'],['Cô gật đầu.','Cô mỉm cười.'])
    async def fake(ctx,payload): return [verdict(1)]
    monkeypatch.setattr(review,'review_call',fake)
    result=asyncio.run(repair_terms(store,cfg.id,ch.id))
    assert result.context_reviewed==1
    assert pending_context(store.get_chapter(cfg.id,ch.id),glossary,'en')==[2]


def test_manual_edit_invalidates_a_confirmed_error_instead_of_keeping_a_stale_counter():
    from app.main import app,store
    with TestClient(app) as client:
        sid=client.post('/api/series',json={'title':'Review metadata','provider':'mock'}).json()['id']
        glossary=store.add_glossary(sid,[GlossaryEntry(source='Olga',target='Olga',kind='name',locked=True)])
        client.post(f'/api/series/{sid}/chapters',json={'text':'Olga arrived.'})
        url=f'/api/series/{sid}/chapters/0001'
        assert client.patch(url+'/paragraphs/1',json={'vi':'Cô đã đến.'}).json()['warnings']==[]
        chapter=store.get_chapter(sid,'0001')
        chapter.context_reviews['1']=ContextReview(key=review_key(chapter,1,glossary,'en'),verdict='error',reason='Ví dụ lỗi đã xác nhận.')
        refresh_term_warnings(chapter,glossary,'en')
        store.save_chapter(sid,chapter)
        assert len(client.get(url).json()['warnings'])==1
        assert client.patch(url+'/paragraphs/1',json={'vi':'Olga đã đến.'}).json()['warnings']==[]
        status=client.get(f'/api/series/{sid}/warnings?include_candidates=true').json()
        assert status=={'chapters':[],'candidates':[]}


def test_cjk_names_can_use_natural_pronouns_without_string_match_warnings():
    glossary=[GlossaryEntry(source='アリス',target='Alice',locked=True,kind='name')]
    chapter=Chapter(id='0001',number=1,paragraphs=[Paragraph(src='アリスがうなずいた。',vi='Cô gật đầu.')])
    assert candidate_indices(chapter,glossary,'ja')==[1]
    assert check_locked_terms(chapter,glossary,'ja')==[]


def test_missing_glossary_spelling_is_not_accepted_as_a_semantic_error(tmp_path,monkeypatch):
    store,cfg,ch,glossary=fixture(tmp_path)
    async def fake(ctx,payload):
        return [verdict(2,'error',error_type='missing_glossary_string',reason='Không có đúng chữ Olga.',
            source_quote='Olga',translation_quote='Cô',edits=[{'before':'Cô','after':'Olga'}])]
    monkeypatch.setattr(review,'review_call',fake)
    result=asyncio.run(repair_terms(store,cfg.id,ch.id))
    assert result.context_uncertain==1 and result.term_issues_fixed==0
    after=store.get_chapter(cfg.id,ch.id)
    assert after.paragraphs[1].vi=='Cô gật đầu.' and not after.warnings


def test_full_translation_keeps_natural_paraphrase_despite_a_saved_replacement(tmp_path,monkeypatch):
    import app.translator as tr
    store=Store(tmp_path)
    cfg=store.create_series(SeriesConfig(title='Natural prose',provider='mock',use_summary=False,detect_new_terms=False,auto_graph=False,auto_repair_terms=True))
    store.add_glossary(cfg.id,[GlossaryEntry(source='Olga',target='Olga',kind='name',locked=True,variants=['người thiếu nữ'])])
    chapter=store.create_chapter(cfg.id,1,'Olga smiles.',['Olga arrived.','Olga smiled.'])
    async def translated(ctx,ch,items): return {0:'Nụ cười của người thiếu nữ',1:'Olga đã đến.',2:'Người thiếu nữ mỉm cười.'}
    async def checked(ctx,payload): return [verdict(2)]
    monkeypatch.setattr(tr,'translate_items',translated)
    monkeypatch.setattr(review,'review_call',checked)
    result=asyncio.run(tr.translate_chapter(store,cfg.id,chapter.id))
    after=store.get_chapter(cfg.id,chapter.id)
    assert after.title_vi=='Nụ cười của người thiếu nữ'
    assert after.paragraphs[1].vi=='Người thiếu nữ mỉm cười.'
    assert after.status=='done' and not after.warnings and result.context_kept==1


def test_translation_retry_reads_following_source_without_translating_context_twice(tmp_path,monkeypatch):
    import app.translator as tr
    store,cfg,chapter,glossary=fixture(tmp_path)
    ctx=tr.load_context(store,cfg.id,chapter)
    async def fake(context,user,items):
        assert '<following_context read_only="true">' in user
        assert 'Ira entered.' in user
        assert items==[(2,'Olga nodded.')]
        return {2:'Cô gật đầu.'}
    monkeypatch.setattr(tr,'_call',fake)
    assert asyncio.run(tr.translate_items(ctx,chapter,[(2,'Olga nodded.')]))=={2:'Cô gật đầu.'}
