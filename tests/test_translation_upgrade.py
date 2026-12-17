"""Regression cases for publication, quality checks, and bilingual review, no paid calls."""
import asyncio
import json
import pytest
from unittest.mock import AsyncMock
from app.models import SeriesConfig, Bubble, MangaPage
from app.storage import Store, BadRequest, Conflict
from app.providers import ProviderError, LLMResult
from app import translator as tr
from app import translation_review as review
from app.translation_draft import restore, revision
from app.translation_quality import echo, issues, numbered, misaligned
from app.manga import sync_bubbles, normalize_ocr
from app.manga_quality import plausible_fix


def book(tmp_path, manga=False):
    db = Store(tmp_path)
    cfg = db.create_series(SeriesConfig(title='Draft', provider='mock', source_lang='en',
        use_summary=False, auto_repair_terms=False, detect_new_terms=False, track_characters=False,
        manga_translate_images=False,content_type='manga' if manga else 'novel'))
    ch=db.create_chapter(cfg.id,1,'',['I am here!', 'Stay still.'])
    if manga:
        ch.kind='manga'
        ch.pages=[MangaPage(image='a'*20+'.png',width=800,height=1200,ocr_done=True,
            bubbles=[Bubble(src=p.src,order=i,box=[100,100+i*200,200,100],speaker='Ava',listener='Lin',lettering='shout')
                     for i,p in enumerate(ch.paragraphs)])]
        sync_bubbles(ch,from_bubbles=True)
    ch.paragraphs[0].vi='Tôi ở đây!'
    ch.paragraphs[1].vi='Đứng yên.'
    ch.paragraphs[1].edited=True
    ch.status='done'
    db.save_chapter(cfg.id,ch)
    return db,cfg.id,ch


@pytest.mark.parametrize('manga',[False,True])
@pytest.mark.parametrize('case',['quota','partial','cancel','race'])
def test_old_stays_live_while_regenerating(tmp_path,monkeypatch,manga,case):
    db,sid,ch=book(tmp_path,manga)
    stop=False
    async def call(*a,**kw):
        nonlocal stop
        assert db.get_chapter(sid,ch.id)==ch
        if case=='quota':raise ProviderError('quota')
        if case=='partial':return LLMResult(text='[1] Đang',truncated=True)
        if case=='cancel':stop=True
        if case=='race':db.update_chapter(sid,ch.id,lambda c:setattr(c.paragraphs[0],'vi','Sửa mới'))
        return LLMResult(text='[1] Tôi đây!')
    monkeypatch.setattr(tr,'complete_for',call)
    with pytest.raises(dict(quota=ProviderError,partial=BadRequest,cancel=tr.Cancelled,race=Conflict)[case]):
        asyncio.run(tr.translate_chapter(db,sid,ch.id,force=True,should_stop=lambda:stop))
    cur=db.get_chapter(sid,ch.id)
    if case=='race':assert cur.paragraphs[0].vi=='Sửa mới'
    else:assert cur==ch


@pytest.mark.parametrize('manga',[False,True])
def test_publish_restore_and_conflict(tmp_path,monkeypatch,manga):
    db,sid,ch=book(tmp_path,manga)
    mock=AsyncMock(return_value=LLMResult(text='[1] Tôi đây!'))
    monkeypatch.setattr(tr,'complete_for',mock)
    asyncio.run(tr.translate_chapter(db,sid,ch.id,force=True))
    new=db.get_chapter(sid,ch.id)
    assert [p.vi for p in new.paragraphs]==['Tôi đây!','Đứng yên.']
    assert new.paragraphs[1].edited
    if manga:
        assert new.pages[0].bubbles[0].vi=='Tôi đây!'
        user=mock.call_args.kwargs['user']
        assert '"speaker": "Ava"' in user and '"listener": "Lin"' in user and '"delivery": "shout"' in user
    assert revision(restore(db,sid,ch.id))==revision(ch)
    assert revision(restore(db,sid,ch.id))==revision(new)
    db.update_chapter(sid,ch.id,lambda c:setattr(c,'title_vi','Thay đổi'))
    with pytest.raises(Conflict):restore(db,sid,ch.id)


def test_duplicate_foreign_shift_truncated_and_partial():
    items=[(1,'One'),(2,'Two')]
    assert numbered(LLMResult(text='[1] A\n[1] B\n[2] C'),items)=={2:'C'}
    assert numbered(LLMResult(text='[1] A\n[9] B\n[2] C'),items)=={}
    assert numbered(LLMResult(text='[2] B\n[1] A'),items)=={}
    assert numbered(LLMResult(text='[1] A\n[2] B',truncated=True),items)=={}
    assert misaligned([(1,'“Hi.” (Bo)'),(2,'He turns.')],{1:'Anh quay đi.',2:'“Xin chào.” (Bo)'},{})=={1,2}


@pytest.mark.parametrize('text',['I am here!', 'Stay still.', 'No!', "What's this?",'Wait!'])
def test_short_echo(text):
    assert echo(text,text.upper(),'en')


def test_edited_and_stale_comparisons(tmp_path):
    db,sid,ch=book(tmp_path,True)
    payload={'indices':[1],'revision':revision(ch)}
    assert asyncio.run(review.suggest(db,sid,ch.id,payload))['calls']==1
    assert db.get_chapter(sid,ch.id)==ch
    with pytest.raises(BadRequest):review.approve(db,sid,ch.id,dict(payload,indices=[2],changes={'2':'Sai.'}))
    review.approve(db,sid,ch.id,dict(payload,changes={'1':'Em ở đây!'}))
    cur=db.get_chapter(sid,ch.id)
    assert cur.pages[0].bubbles[0].vi=='Em ở đây!' and cur.paragraphs[0].edited
    with pytest.raises(Conflict):review.approve(db,sid,ch.id,dict(payload,changes={'1':'Khác.'}))
    assert revision(restore(db,sid,ch.id))==revision(ch)


def test_echo_does_not_hide_bubble(tmp_path,monkeypatch):
    db,sid,ch=book(tmp_path,True)
    ch.paragraphs[0].vi=None
    db.save_chapter(sid,ch)
    monkeypatch.setattr(tr,'complete_for',AsyncMock(return_value=LLMResult(text='[1] I am here!')))
    asyncio.run(tr.translate_chapter(db,sid,ch.id))
    cur=db.get_chapter(sid,ch.id)
    assert cur.status=='partial' and not cur.pages[0].bubbles[0].hidden and not cur.paragraphs[0].vi


def test_negation_digits_name_and_roles():
    assert not plausible_fix('Anh ấy chưa từng phản bội chúng ta.', 'Anh ấy đã từng phản bội chúng ta.')
    assert not plausible_fix('Chờ 5 phút nhé.', 'Chờ 6 phút nhé.')
    assert not plausible_fix('Cô ấy là Anna.', 'Cô ấy là Anne.', ['Anna'])
    assert not plausible_fix('Em ở đây.', 'Anh ở đây.')
    assert not echo('Celina-sama?', 'Celina-sama?', 'en')
    b=normalize_ocr([dict(box=[100,100,100,100],text='Go!',speaker='Ava',listener=None)])[0]
    assert (b.speaker,b.listener)==('Ava','')


def test_story_samples_and_local_scan(tmp_path):
    db,sid,ch=book(tmp_path)
    ch.paragraphs[0].src='“Here!” (Ava)'
    ch.paragraphs[0].vi='“Em đây!” (Ava)'
    ch.paragraphs[1].vi='Stay still.'
    db.save_chapter(sid,ch)
    assert review.scan(db,sid)['chapters'][0]['count']==1
    new=db.create_chapter(sid,2,'',['“Wait!” (Ava)'])
    ctx=tr.load_context(db,sid,new)
    assert 'Em đây!' in tr.build_chunk_prompt(ctx,[(1,'Ava')],[])
    assert 'Em đây!' not in tr.build_chunk_prompt(tr.load_context(db,sid,ch),[(1,'Ava')],[])


def test_joined_retries_cannot_hide_a_shift(tmp_path,monkeypatch):
    db,sid,ch=book(tmp_path)
    items=[(1,'“Hi.” (Bo)'),(2,'He turns.')]
    def bad(*a,**kw):
        prompt=kw['user'].split('<source>')[-1].split('</source>')[0]
        return LLMResult(text='\n'.join(t for t in ['[1] Anh quay đi.', '[2] “Chào.” (Bo)'] if t[:3] in prompt))
    monkeypatch.setattr(tr,'complete_for',AsyncMock(side_effect=bad))
    assert asyncio.run(tr.translate_items(tr.load_context(db,sid,ch),ch,items))=={}
    assert misaligned([(1,'“A” (Bo)'),(2,'“B” (Lin)')],{1:'“A” (Lin)',2:'“B” (Lin)'},{})=={1}


def test_confirmed_vietnamese_manga_samples_are_directional(tmp_path):
    from app.translation_quality import history,dialogue_examples
    db,sid,ch=book(tmp_path,True)
    ch.vi_source=True
    b=ch.pages[0].bubbles[0]
    b.vi='Em chào chị!'
    sync_bubbles(ch,from_bubbles=True)
    assert not history([ch])
    b.roles_edited=True
    assert not dialogue_examples(history([ch]),'Ava','en')
    assert dialogue_examples(history([ch]),'Ava Lin','en')[0]['example']=='Em chào chị!'


def test_wrong_revision_cannot_restore_another_edit(tmp_path):
    db,sid,ch=book(tmp_path)
    review.approve(db,sid,ch.id,dict(indices=[1],revision=revision(ch),changes={'1':'Em ở đây!'}))
    with pytest.raises(Conflict):restore(db,sid,ch.id,expected=revision(ch))
    assert db.get_chapter(sid,ch.id).paragraphs[0].vi=='Em ở đây!'


@pytest.mark.parametrize('cancel',[True,False])
def test_spelling_batch_is_atomic(tmp_path,monkeypatch,cancel):
    from types import SimpleNamespace
    from app.manga_quality import repair_spelling
    db,sid,ch=book(tmp_path,True)
    ch.paragraphs[0].vi='Cơn sốtất'
    db.save_chapter(sid,ch)
    job=SimpleNamespace(cancel_requested=False,chunk_done=0)
    monkeypatch.setattr(tr,'complete_for',AsyncMock(return_value=LLMResult(text='[1] Cơn sốt')))
    async def proof(*a):
        assert db.get_chapter(sid,ch.id)==ch
        job.cancel_requested=cancel
        return {}
    monkeypatch.setattr('app.manga_quality.proofread_lines',proof)
    if cancel:
        with pytest.raises(tr.Cancelled):asyncio.run(repair_spelling(db,sid,ch.id,job))
        assert db.get_chapter(sid,ch.id)==ch
    else:
        asyncio.run(repair_spelling(db,sid,ch.id,job))
        assert db.get_chapter(sid,ch.id).paragraphs[0].vi=='Cơn sốt'
        assert revision(restore(db,sid,ch.id))==revision(ch)
