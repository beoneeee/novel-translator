import json

import pytest

from app.models import GlossaryEntry, SeriesConfig, TermCorrection
from app.storage import Store
from app.term_corrections import normalize_terms
from tools.recover_term_rule_damage import PreviousNormalizer, apply_recovery, plan_recovery


def fixture(tmp_path):
    store = Store(tmp_path)
    cfg = store.create_series(SeriesConfig(title='Recovery proof'))
    glossary = [GlossaryEntry(source='Ira',target='Ira',kind='name',locked=True,variants=['Renato']),
                GlossaryEntry(source='Olga',target='Olga',kind='name',locked=True,variants=['Cô ấy'])]
    store.add_glossary(cfg.id,glossary)
    store.save_corrections(cfg.id,[TermCorrection(source='Ira',target='Ira',variant='Renato',status='approved',examples=[{'src':'Belmont Renato. (Ira)'}]),
                                    TermCorrection(source='Olga',target='Olga',variant='Cô ấy',status='approved')])
    chapter = store.create_chapter(cfg.id,1,'',['Hello, Belmont Renato. (Ira)','Olga arrived.','Ira and Renato left.'])
    chapter.paragraphs[0].vi = 'Chào, Belmont Renato. (Renato)'
    chapter.paragraphs[1].vi = 'Cô ấy đã đến.'
    chapter.paragraphs[2].vi = 'Renato đã đi.'
    store.save_chapter(cfg.id,chapter)
    directory = store.series_dir(cfg.id)/'term-correction-backups'/'old-batch'
    directory.mkdir(parents=True)
    (directory/'0001.json').write_text(json.dumps(chapter.model_dump()),encoding='utf-8')
    previous = PreviousNormalizer(glossary,'en')
    for p in chapter.paragraphs:
        p.vi = previous(p.src,p.vi)
    chapter.paragraphs[2].vi = 'Bản dịch người dùng đã sửa riêng sau đó.'
    store.save_chapter(cfg.id,chapter)
    return store,cfg,chapter


def test_recovery_proves_old_substitution_and_keeps_other_edits(tmp_path):
    store,cfg,chapter = fixture(tmp_path)
    plan = plan_recovery(store,cfg.id)
    assert len(plan) == 1 and plan[0]['paragraph'] == 1
    assert plan[0]['after'] == 'Chào, Belmont Renato. (Ira)'
    backup = apply_recovery(store,cfg.id,plan)
    assert (store.series_dir(cfg.id)/'term-rule-recovery').is_dir()
    after = store.get_chapter(cfg.id,chapter.id)
    assert after.paragraphs[0].vi == 'Chào, Belmont Renato. (Ira)'
    assert after.paragraphs[1].vi == 'Olga đã đến.'
    assert after.paragraphs[2].vi == 'Bản dịch người dùng đã sửa riêng sau đó.'
    assert after.paragraphs[0].edited
    assert backup
    assert plan_recovery(store,cfg.id) == []


def test_recovery_stops_if_a_paragraph_changed_after_the_audit(tmp_path):
    store,cfg,chapter = fixture(tmp_path)
    plan = plan_recovery(store,cfg.id)
    store.update_chapter(cfg.id,chapter.id,lambda c:setattr(c.paragraphs[0],'vi','Sửa mới nhất.'))
    with pytest.raises(RuntimeError):
        apply_recovery(store,cfg.id,plan)
    assert store.get_chapter(cfg.id,chapter.id).paragraphs[0].vi == 'Sửa mới nhất.'


def test_explicit_speaker_tag_only_changes_the_tag():
    glossary = [GlossaryEntry(source='Ira',target='Ira',kind='name',locked=True,variants=['Renato'])]
    assert normalize_terms('Hello, Belmont Renato. (Ira)','Chào, Belmont Renato. (Renato)',glossary,'en') == 'Chào, Belmont Renato. (Ira)'
