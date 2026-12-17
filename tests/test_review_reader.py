"""Translation and reader regressions, no external model or production data."""
import asyncio
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app import translator as tr
from app import translation_review as review
from app.main import app
from app.models import SeriesConfig, TranslateRequest
from app.providers import LLMResult
from app.storage import Store, Conflict, BadRequest
from app.translation_draft import compare_history, revision, versions
from app.translation_estimate import estimate
from app.translation_memory import preferences, change
from app.translation_quality import echo
from tests.test_translation_upgrade import book


@pytest.mark.parametrize("src",["Over here!", "Behind you!", "All right!", "Right now!", "Not yet!", "Too late!"])
def test_short_dialogue_never_hidden(tmp_path,monkeypatch,src):
    db,sid,ch=book(tmp_path,True)
    ch.pages[0].bubbles[0].src=ch.paragraphs[0].src=src
    ch.paragraphs[0].vi=None
    db.save_chapter(sid,ch)
    fake=AsyncMock(return_value=LLMResult(text='[1] '+src))
    monkeypatch.setattr(tr,'complete_for',fake)
    asyncio.run(tr.translate_chapter(db,sid,ch.id))
    cur=db.get_chapter(sid,ch.id)
    assert fake.await_count>=2
    assert not cur.pages[0].bubbles[0].hidden and cur.status=='partial'
    assert tr.pending_items(cur)==[(1,src)]
    row=review.scan(db,sid)['all'][0]
    assert (row['available'],row['total'],row['missing'],row['coverage'])==(2,1,1,50)
    item=review.inspect(db,sid,ch.id)['items'][0]
    assert item['box']==[100,100,200,100] and item['image'] and item['reasons']
    assert not echo('Ava Lin','Ava Lin','en')


def test_no_work_never_calls_provider_or_discards_metadata(tmp_path,monkeypatch):
    db=Store(tmp_path)
    sid=db.create_series(SeriesConfig(title='No-op',provider='mock',source_lang='en',
        use_summary=True,detect_new_terms=True,auto_graph=True,track_characters=True,auto_repair_terms=True)).id
    ch=db.create_chapter(sid,1,'',['All right!'])
    plan=estimate(db,sid,TranslateRequest(chapter_ids=[ch.id]))
    assert plan['calls']==1 and plan['aux_calls']>=3 and plan['aux_input']>0
    ch.status='done'
    ch.paragraphs[0].vi='Được rồi!'
    ch.paragraphs[0].edited=True
    ch.summary='Giữ nguyên'
    db.save_chapter(sid,ch)
    before=db.get_chapter(sid,ch.id)
    fake=AsyncMock(side_effect=AssertionError('unexpected provider call'))
    monkeypatch.setattr(tr,'complete_for',fake)
    for force in [True,False]:
        plan=estimate(db,sid,TranslateRequest(chapter_ids=[ch.id],force=force,keep_edited=True))
        assert not plan['ids'] and plan['calls']==plan['aux_calls']==0
        usage=asyncio.run(tr.translate_chapter(db,sid,ch.id,force=force,keep_edited=True))
        assert usage.calls==0 and db.get_chapter(sid,ch.id)==before
    fake.assert_not_called()


def test_selective_history_preserves_unrelated_edits(tmp_path):
    db,sid,ch=book(tmp_path,True)
    review.approve(db,sid,ch.id,dict(indices=[1],revision=revision(ch),changes={'1':'Em tới rồi.'}))
    older=versions(db,sid,ch.id)[0]['revision']
    def edit(current):
        current.paragraphs[1].vi='Giữ nguyên câu này.'
    db.update_chapter(sid,ch.id,edit)
    preview=compare_history(db,sid,ch.id,older)
    assert not preview['can_restore'] and preview['changes'][1]=='Tôi ở đây!'
    body=dict(indices=[1],revision=preview['revision'],previous=older)
    review.approve(db,sid,ch.id,body)
    now=db.get_chapter(sid,ch.id)
    assert [b.vi for b in now.pages[0].bubbles]==['Tôi ở đây!','Giữ nguyên câu này.']
    with pytest.raises(Conflict):review.approve(db,sid,ch.id,body)
    with pytest.raises(BadRequest):review.checked(db,sid,ch.id,dict(revision=revision(now),indices=[1],manual=True))


def test_role_memory_and_misplaced_numbers(tmp_path):
    db,sid,ch=book(tmp_path,True)
    for p,b,s,v in zip(ch.paragraphs,ch.pages[0].bubbles,
                       ['I have 11 coins.','You have 42 coins.'],['Tôi có 42 đồng.','Chị có 11 đồng.']):
        p.src=b.src=s
        p.vi=v
    db.save_chapter(sid,ch)
    change(db,sid,dict(kind='pair',source='Ava',listener='Lin',target='xưng em, gọi chị',
                       revision=preferences(db,sid)['revision']))
    a,b=review.inspect(db,sid,ch.id)['items']
    assert any('xưng hô' in reason for reason in a['reasons'])
    assert all(any('bên cạnh' in reason for reason in x['reasons']) for x in (a,b))


def test_offline_offset_shares_paragraph_timestamp():
    with TestClient(app) as client:
        sid=client.post('/api/series',json={'title':'Offset check'}).json()['id']
        url=f'/api/series/{sid}/reading'
        def send(para,at,**kw):
            return client.patch(url,json=dict(pos={'0001':para},pos_at={'0001':at},**kw))
        assert send(2,500,offsets={'0001':114}).json()['offsets']['0001']==114
        old=send(1,400,offsets={'0001':11}).json()
        assert (old['pos']['0001'],old['offsets']['0001'])==(2,114)
        assert send(3,600,offsets={'0001':-10}).status_code==400
        assert send(5,700).json()['offsets']['0001']==0


def test_character_preferences_and_extra_sentences(tmp_path):
    from app.models import Character
    from app.translation_quality import issues
    db,sid,ch=book(tmp_path,False)
    ch.paragraphs[0].src='“I saw Alice there in the garden that night.” (Lin)'
    ch.paragraphs[0].vi='“Tôi thấy Alys ở đó. Trời mưa. Tôi bỏ chạy.” (Lin)'
    chars=[Character(name_src='Lin',address="tự xưng 'ta'",locked=True),
           Character(name_src='Alice',name_vi='Alice',locked=True)]
    hints=issues(ch,db.get_series(sid),[],chars)[1]
    assert any('tự xưng' in h for h in hints)
    assert any('Alice' in h for h in hints)
    assert any('Số câu' in h for h in hints)
