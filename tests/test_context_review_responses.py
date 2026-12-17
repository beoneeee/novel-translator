import asyncio
import json

import pytest

import app.context_review as review
import app.providers as providers
from app.models import SeriesConfig
from app.providers import LLMResult, ProviderError
from app.translator import repair_terms
from tests.test_term_repair import fixture, verdict


@pytest.mark.parametrize('shape',['array','single','results','reviews','items','fenced','explanation'])
def test_single_candidate_review_accepts_common_json_response_shapes_without_changing_text(tmp_path,monkeypatch,shape):
    store,cfg,ch,glossary=fixture(tmp_path)
    row=verdict('2')
    data=[row] if shape=='array' else {shape:[row]} if shape in ('results','reviews','items') else row
    text=json.dumps(data)
    if shape=='fenced': text='```json\n'+text+'\n```'
    if shape=='explanation': text='Review result:\n'+text
    async def fake(*args,**kwargs): return LLMResult(text=text,input_tokens=5,output_tokens=7)
    monkeypatch.setattr(providers,'complete_for',fake)
    usage=asyncio.run(repair_terms(store,cfg.id,ch.id))
    after=store.get_chapter(cfg.id,ch.id)
    assert after.paragraphs==ch.paragraphs and usage.context_reviewed==1 and usage.context_failed==0
    assert after.context_reviews['2'].verdict=='ok' and not after.context_reviews['2'].review_error
    assert usage.calls==1


def test_wrong_number_is_retried_using_original_absolute_id_and_not_remapped(tmp_path,monkeypatch):
    sources=['Olga arrived.']*117
    translations=['Olga đã đến.']*116+['Cô đã đến.']
    store,cfg,ch,g=fixture(tmp_path,sources,translations)
    calls=[]
    async def fake(ctx,payload):
        calls.append(payload)
        return [verdict(1)] if len(calls)==1 else [verdict('117')]
    monkeypatch.setattr(review,'review_call',fake)
    result=asyncio.run(repair_terms(store,cfg.id,ch.id))
    assert len(calls)==2 and calls[1]['requested_paragraphs']==[117] and calls[1]['items'][0]['paragraph']==117
    assert 'format_retry' in calls[1]
    after=store.get_chapter(cfg.id,ch.id)
    assert after.paragraphs==ch.paragraphs and set(after.context_reviews)=={'117'}
    assert result.context_reviewed==1 and result.context_failed==0


def test_missing_items_only_are_retried_and_valid_results_are_retained(tmp_path,monkeypatch):
    store,cfg,ch,g=fixture(tmp_path,['Olga nodded.','Ira smiled.'],['Cô gật đầu.','Cô mỉm cười.'])
    calls=[]
    async def fake(ctx,payload):
        ids=payload['requested_paragraphs'];calls.append(ids)
        return [verdict(1)] if len(calls)==1 else [verdict(2)]
    monkeypatch.setattr(review,'review_call',fake)
    result=asyncio.run(repair_terms(store,cfg.id,ch.id))
    assert calls==[[1,2],[2]] and result.context_reviewed==2 and result.context_failed==0
    assert not review.pending_context(store.get_chapter(cfg.id,ch.id),g,'en')


def test_repeated_bad_format_keeps_prose_and_candidate_without_claiming_success(tmp_path,monkeypatch):
    store,cfg,ch,g=fixture(tmp_path)
    calls=[]
    async def fake(ctx,payload): calls.append(payload); return []
    monkeypatch.setattr(review,'review_call',fake)
    result=asyncio.run(repair_terms(store,cfg.id,ch.id))
    after=store.get_chapter(cfg.id,ch.id)
    assert len(calls)==2 and after.paragraphs==ch.paragraphs
    assert result.context_reviewed==0 and result.context_kept==0 and result.context_failed==1 and result.term_issues_fixed==0
    assert after.context_reviews['2'].review_error and after.context_reviews['2'].verdict=='uncertain'
    assert 'sau 2 lần' in after.context_reviews['2'].reason
    assert review.pending_context(after,g,'en')==[2] and after.warnings==[]


def test_truncated_response_is_retried_and_usage_counts_both_calls(tmp_path,monkeypatch):
    store,cfg,ch,g=fixture(tmp_path)
    calls=[]
    async def fake(*args,**kwargs):
        calls.append(kwargs)
        return LLMResult(text=json.dumps([verdict(2)]),truncated=len(calls)==1,input_tokens=5,output_tokens=7)
    monkeypatch.setattr(providers,'complete_for',fake)
    result=asyncio.run(repair_terms(store,cfg.id,ch.id))
    assert len(calls)==2 and result.calls==2 and result.input_tokens==10 and result.output_tokens==14
    assert result.context_reviewed==1 and result.context_failed==0


def test_quota_or_auth_errors_remain_fatal_without_format_retries_or_false_results(tmp_path,monkeypatch):
    store,cfg,ch,g=fixture(tmp_path)
    before=store.get_chapter(cfg.id,ch.id).model_dump()
    calls=[]
    async def fake(ctx,payload): calls.append(payload); raise ProviderError('Quota exhausted')
    monkeypatch.setattr(review,'review_call',fake)
    with pytest.raises(ProviderError,match='Quota'):
        asyncio.run(repair_terms(store,cfg.id,ch.id))
    assert len(calls)==1 and store.get_chapter(cfg.id,ch.id).model_dump()==before


def test_duplicate_or_unrequested_ids_cannot_replace_a_requested_paragraph(tmp_path,monkeypatch):
    store,cfg,ch,g=fixture(tmp_path)
    async def fake(ctx,payload): return [verdict(2),verdict(2),verdict(True),verdict(999)]
    monkeypatch.setattr(review,'review_call',fake)
    result=asyncio.run(repair_terms(store,cfg.id,ch.id))
    after=store.get_chapter(cfg.id,ch.id)
    assert after.paragraphs==ch.paragraphs and result.context_failed==1 and result.context_reviewed==0
    assert set(after.context_reviews)=={'2'} and after.context_reviews['2'].review_error


def test_cancellation_before_retry_preserves_candidate(tmp_path,monkeypatch):
    from app.translator import Cancelled
    store,cfg,ch,g=fixture(tmp_path)
    calls=[]
    async def fake(ctx,payload): calls.append(payload); return []
    monkeypatch.setattr(review,'review_call',fake)
    with pytest.raises(Cancelled):
        asyncio.run(repair_terms(store,cfg.id,ch.id,should_stop=lambda:len(calls)>0))
    assert len(calls)==1 and not store.get_chapter(cfg.id,ch.id).context_reviews


def test_bad_proposal_review_reports_failures_without_writing_the_chapter(tmp_path,monkeypatch):
    store,cfg,ch,g=fixture(tmp_path)
    before=(store.series_dir(cfg.id)/'chapters'/f'{ch.id}.json').read_bytes()
    async def fake(ctx,payload): return []
    monkeypatch.setattr(review,'review_call',fake)
    result=asyncio.run(repair_terms(store,cfg.id,ch.id,propose_only=True))
    assert result.context_failed==1
    assert (store.series_dir(cfg.id)/'chapters'/f'{ch.id}.json').read_bytes()==before


def test_failed_review_does_not_stop_other_chapters_in_the_same_job(tmp_path,monkeypatch):
    from app.jobs import JobManager
    store,cfg,ch,g=fixture(tmp_path)
    other=store.create_chapter(cfg.id,2,'',['Olga nodded.'])
    store.update_chapter(cfg.id,other.id,lambda c:setattr(c.paragraphs[0],'vi','Cô gật đầu.'))
    async def fake(ctx,payload):
        return [] if payload['requested_paragraphs']==[2] else [verdict(1)]
    monkeypatch.setattr(review,'review_call',fake)
    async def run():
        manager=JobManager(store)
        job=manager.start(cfg.id,[ch.id,other.id],False,repair_only=True)
        await manager._tasks[job.id]
        return job
    job=asyncio.run(run())
    assert job.status=='done' and job.chapters_done==2 and not job.errors
    assert job.context_failed==1 and job.context_reviewed==1 and job.context_kept==1
    assert store.get_chapter(cfg.id,ch.id).paragraphs==ch.paragraphs
    assert store.get_chapter(cfg.id,other.id).context_reviews['1'].verdict=='ok'
