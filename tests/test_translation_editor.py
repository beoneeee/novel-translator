"""All calls are local fixtures. Avoid using singleton production storage or provider keys."""
import asyncio
import json
from unittest.mock import AsyncMock
import pytest
from app.models import SeriesConfig,Chapter,Paragraph
from app.storage import Store,BadRequest,Conflict
from app import translator as tr
from app import translation_editor as editor
from app import translation_memory as memory
from app import translation_review as review
from app.translation_estimate import estimate
from app.translation_draft import restore,revision,versions
from app.translation_quality import issues,echo
from app.translation_checks import meaning
from app.models import TranslateRequest
from app.providers import LLMResult,ProviderError


def book(tmp_path):
    db=Store(tmp_path)
    cfg=db.create_series(SeriesConfig(title='Checks',provider='mock',source_lang='en',
        use_summary=False,detect_new_terms=False,auto_graph=False,track_characters=False,auto_repair_terms=False))
    ch=db.create_chapter(cfg.id,1,'',['I never betrayed you.', 'We waited 15 days.'])
    return db,cfg.id,ch


@pytest.mark.parametrize('src,vi',[('I never betrayed you.','Tôi đã phản bội cậu.'),
    ('We waited 15 days.','Họ chờ 50 ngày.'),("I didn’t go.",'Tôi đi rồi.'),
    ('I have 5 cats.','Tôi có 6 mèo.'),('The gate opened at 17:30.','Cửa mở lúc 17:40.')])
def test_changed_facts(src,vi):
    assert meaning(src,vi,'en')


@pytest.mark.parametrize('src,vi',[("No problem.",'Ổn cả.'),("Can't be helped.",'Đành chịu.'),('May 25th','Ngày 25 tháng 5'),('4/25/2024','25/04/2024'),('1,000 coins.','1.000 xu.'),
    ('I never eat meat.','Tôi không bao giờ ăn thịt.'),('Not only her.','Đâu chỉ cô ấy.')])
def test_respect_context(src,vi):
    assert not meaning(src,vi,'en')


def test_short_copies_and_turns(tmp_path):
    db,sid,ch=book(tmp_path)
    assert all(echo(s,s.upper(),'en') for s in ('Good morning!', 'My little sister!', 'Open the door!'))
    assert not echo('Silver Garden','Silver Garden','en')
    assert not echo('[Open the door!]','[Open the door!]','en')
    ch.paragraphs=[Paragraph(src='“Please follow me.”',vi='Cô quay đi.'),Paragraph(src='She turned.',vi='“Đi theo tôi.”')]
    assert set(issues(ch,db.get_series(sid),[],[]))=={1,2}


def test_long_term_edits_rules_and_stale_memory(tmp_path):
    db,sid,ch=book(tmp_path)
    ch.paragraphs[0].vi='Tôi chưa từng phản bội cậu.'
    ch.paragraphs[0].edited=True
    db.save_chapter(sid,ch)
    for n in range(2,9):
        c=db.create_chapter(sid,n,'',['Line'])
        c.paragraphs[0].vi='Dòng'
        db.save_chapter(sid,c)
    current=db.create_chapter(sid,9,'',['I never betrayed you.'])
    before=memory.preferences(db,sid)
    pair={'kind':'pair','source':'Alice','listener':'Bob','target':'xưng em gọi anh','revision':before['revision']}
    after=memory.change(db,sid,pair)
    with pytest.raises(Conflict):memory.change(db,sid,pair)
    ctx=tr.load_context(db,sid,current)
    text=tr.build_chunk_prompt(ctx,[(1,'I never betrayed you.')],[],'Alice Bob')
    assert 'Tôi chưa từng phản bội cậu.' in text and 'xưng em gọi anh' in text
    assert 'xưng em gọi anh' not in tr.build_chunk_prompt(ctx,[(1,'Alice')],[])
    assert not tr.load_context(db,sid,ch).memory['exact']
    ch.paragraphs[0].vi='Tôi không phản bội cậu.'
    db.save_chapter(sid,ch)
    changed=tr.build_chunk_prompt(tr.load_context(db,sid,current),[(1,'I never betrayed you.')],[])
    assert 'Tôi không phản bội cậu.' in changed and 'Tôi chưa từng' not in changed
    assert memory.change(db,sid,{'revision':after['revision'],'delete':0})['rules']==[]


def test_editor_does_not_overwrite(tmp_path,monkeypatch):
    db,sid,ch=book(tmp_path)
    ch.paragraphs[1].vi='Chúng tôi đợi 15 ngày.'
    ch.paragraphs[1].edited=True
    db.save_chapter(sid,ch)
    monkeypatch.setattr(tr,'complete_for',AsyncMock(return_value=LLMResult(text='[1] Tôi đã phản bội cậu.')))
    response={'1':dict(verdict='meaning',reason='Thiếu phủ định.',vi='Tôi chưa từng phản bội cậu.')}
    calls=AsyncMock(return_value=LLMResult(text=json.dumps(response),input_tokens=22,output_tokens=32))
    monkeypatch.setattr(editor,'complete_for',calls)
    usage=asyncio.run(tr.translate_chapter(db,sid,ch.id,polish=True))
    cur=db.get_chapter(sid,ch.id)
    assert usage.calls==2 and usage.input_tokens==22
    assert [r['id'] for r in json.loads(calls.call_args.kwargs['user'])['lines']]==[1]
    assert cur.paragraphs[0].vi=='Tôi đã phản bội cậu.'
    row=review.inspect(db,sid,ch.id)['items'][0]
    assert row['suggestion']==response['1']['vi']
    payload=dict(revision=revision(cur),indices=[1],mode='verify')
    assert asyncio.run(editor.selected(db,sid,ch.id,payload))['notes'][1]['verdict']=='meaning'
    assert cur==db.get_chapter(sid,ch.id)
    review.approve(db,sid,ch.id,dict(**payload,changes={'1':row['suggestion']}))
    assert not db.get_chapter(sid,ch.id).editor_notes
    assert review.scan(db,sid)['all'][0]['score']==100
    with pytest.raises(Conflict):asyncio.run(editor.selected(db,sid,ch.id,payload))


@pytest.mark.parametrize('response',[LLMResult(text='{}'),LLMResult(text='{"1":{"verdict":"ok"}}',truncated=True),
                                       LLMResult(text='{"1":{}, "1":{}}')])
def test_bad_editor_response_keeps_pass_one(tmp_path,monkeypatch,response):
    db,sid,ch=book(tmp_path)
    fake=AsyncMock(return_value=response)
    monkeypatch.setattr(editor,'complete_for',fake)
    asyncio.run(tr.translate_chapter(db,sid,ch.id))
    fake.assert_not_called()
    asyncio.run(tr.translate_chapter(db,sid,ch.id,force=True,polish=True))
    cur=db.get_chapter(sid,ch.id)
    assert cur.status=='done' and cur.paragraphs[0].vi and not cur.editor_notes
    assert any('Biên tập dừng' in w for w in cur.warnings)


def test_bounded_versions_and_legacy_hash(tmp_path):
    db,sid,ch=book(tmp_path)
    for n in range(7):
        ch=db.get_chapter(sid,ch.id)
        newer=ch.model_copy(deep=True)
        newer.paragraphs[0].vi=f'Có {n} câu.'
        from app.translation_draft import replace
        replace(db,sid,ch,newer)
    history=versions(db,sid,ch.id)
    assert len(history)==5
    with pytest.raises(Conflict):restore(db,sid,ch.id,version='invalid')
    restored=restore(db,sid,ch.id,version=history[-1]['revision'])
    assert restored.paragraphs[0].vi=='Có 1 câu.'
    assert restore(db,sid,ch.id).paragraphs[0].vi=='Có 6 câu.'


def test_estimate_read_only(tmp_path):
    db,sid,ch=book(tmp_path)
    plan=estimate(db,sid,TranslateRequest())
    assert plan['lines']==2 and plan['calls']==plan['editor_calls']==1
    assert plan['input']>0 and plan['editor_input']>0
    assert db.get_chapter(sid,ch.id)==ch
    with pytest.raises(BadRequest):estimate(db,sid,TranslateRequest(chapter_ids=['../x']))
    ch.paragraphs[0].vi='Tôi không phản bội cậu.'
    ch.paragraphs[0].edited=True
    db.save_chapter(sid,ch)
    assert estimate(db,sid,TranslateRequest(force=True,chapter_ids=['1']))['lines']==1
