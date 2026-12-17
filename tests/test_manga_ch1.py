"""Hồi quy báo cáo CH1, chỉ ảnh/text giả; không mở truyện thật hay gọi AI thật."""
import asyncio
import json
import pytest
from app.manga import normalize_ocr,box_warning,merge_ocr,sync_bubbles,ocr_model
from app.models import Bubble,SeriesConfig
from tests.test_manga import manga_book


def test_native_yxyx_preferred_converted_before_clipping():
    rows=[{'box_2d':[386,139,571,287],'box':[1,1,999,999],'text':'IT HAS ALWAYS BEEN…'}]
    assert normalize_ocr(rows)[0].box==[139,386,148,185]
    assert normalize_ocr([{'box_2d':[750,620,628,486],'text':'Reversed'}])[0].box==[486,628,134,122]
    assert not normalize_ocr([{'box_2d':[10,20,10,50],'text':'Empty'}])


def test_native_geometry_samples_the_bubble_not_colored_art():
    from PIL import Image,ImageDraw
    from app.manga import background_color
    image=Image.new('RGB',(1000,1000),'#73976f')
    ImageDraw.Draw(image).rectangle((139,386,287,571),fill='white')
    bubble=normalize_ocr([{'box_2d':[386,139,571,287],'text':'Test'}])[0]
    assert background_color(image,bubble.box)=='#ffffff'


def test_reject_large_box_before_clipping_and_warn_edges_overlap():
    rows=[{'box_2d':[0,0,900,900],'text':'Oversized'},{'box_2d':[50,50,150,200],'text':'Valid'}]
    assert [b.src for b in normalize_ocr(rows)]==['Valid']
    assert normalize_ocr(rows[:1])[0].box==[0,0,900,900]
    assert box_warning([Bubble(box=[0,10,300,100],src='A'),Bubble(box=[400,0,100,100],src='B')])
    assert box_warning([Bubble(box=[100,100,200,200],src='A'),Bubble(box=[140,140,100,100],src='B')])
    assert not box_warning([Bubble(box=[100,100,200,100],src='A'),Bubble(box=[500,500,200,100],src='B')])
    # Khung rác "......" to trùm nửa trang (hay gặp ở OCR) và khung SFX ẩn không gây cảnh báo lệch.
    assert not box_warning([Bubble(box=[100,100,200,100],src='A'),Bubble(box=[50,50,800,800],src='......'),Bubble(box=[120,120,50,50],src='DON',hidden=True)])
    overlapping=normalize_ocr([{'box_2d':[100,100,300,300],'text':'First sentence'}, {'box_2d':[100,100,300,300],'text':'Different sentence'}])
    assert len(overlapping)==2 and box_warning(overlapping)  # Không xóa chữ khác chỉ vì model gán trùng vị trí.


def test_merge_one_to_one_preserves_translations_ids_and_manual_geometry():
    old=[Bubble(box=[800,800,200,200],src='EXPERI-\nENCES!',vi='Trải nghiệm',order=0),Bubble(box=[100,100,100,100],src='Manual',vi='Sửa tay',edited=True,order=1),Bubble(box=[200,200,100,100],src='Missing',vi='Đừng mất',order=2)]
    new=[Bubble(box=[100,200,200,200],src='EXPERIENCES!',order=0),Bubble(box=[300,300,100,100],src='Manual',order=1)]
    merged,missing=merge_ocr(old,new,positions_only=True)
    assert len(merged)==3 and missing==1
    assert merged[0].box==new[0].box and merged[0].id==old[0].id and merged[0].vi=='Trải nghiệm'
    assert merged[1].model_dump()==old[1].model_dump() and merged[2].vi=='Đừng mất'


def test_force_ocr_job_preserves_text_and_done_status(tmp_path,monkeypatch):
    from app.jobs import JobManager
    from app.providers.base import LLMResult
    store,cfg,cid=manga_book(tmp_path);ch=store.get_chapter(cfg.id,cid)
    ch.pages[0].bubbles=[Bubble(box=[800,800,200,200],src='Same text!',vi='Bản dịch đã lưu')]
    for p in ch.pages:p.ocr_done=True
    sync_bubbles(ch,from_bubbles=True);ch.status='done';store.save_chapter(cfg.id,ch)
    async def call(*a,**kw):
        assert 'box_2d' in kw['system'] and 'existing_texts' in kw['user']
        return LLMResult(text=json.dumps([{'box_2d':[100,100,200,300],'text':'Same text!'}]))
    monkeypatch.setattr('app.providers.complete_for',call)
    async def run():
        jobs=JobManager(store);j=jobs.start_manga_ocr(cfg.id,cid,[0],True,True);await jobs._tasks[j.id];assert j.status=='done',j.errors
    asyncio.run(run());current=store.get_chapter(cfg.id,cid)
    assert current.status=='done' and current.paragraphs[0].vi=='Bản dịch đã lưu' and current.pages[0].bubbles[0].box==[100,100,200,100]


def test_ocr_model_separate_default_and_explicit_choice():
    cfg=SeriesConfig(title='Test',content_type='manga',provider='gemini',model='gemini-3.5-flash-lite')
    assert ocr_model(cfg)=='gemini-flash-latest'
    cfg.ocr_model='custom-vision';assert ocr_model(cfg)=='custom-vision'


@pytest.mark.parametrize('source,expected',[
 ('EXPERI-\nENCES','EXPERIENCES'),('HOWEV- ER','HOWEVER'),('AP-PRENTICE','APPRENTICE'),
 ('WAVE- LENGTH','WAVELENGTH'),('CON- TROL','CONTROL'),('GENTLE-\nMEN','GENTLEMEN'),
 ('B- BASTARD','B- BASTARD'),('WHA-...','WHA-...'),('Onee-chan','Onee-chan')])
def test_source_line_wrapping(source,expected):
    from app.manga_quality import clean_source
    assert clean_source(source)==expected


def test_sentence_case_keeps_names_acronyms_and_spelling_candidates():
    from app.manga_quality import sentence_source,spelling_issues,syllables
    assert sentence_source('ALPHA AND LEO SAY OK TO THE MC!',['Alpha','Leo'])=='Alpha and Leo say OK to the MC!'
    assert 6500<len(syllables())<8500
    for text,src in [('TỐN TẠI','exist'),('GIẤU ĐI NHEO NÓH','hide his fangs'),('cơn sốtất','fever'),('BÍ HIẨN','mysterious')]:assert spelling_issues(text,src),text
    assert not spelling_issues('Alerion và Silver Garden gặp Alpha.','',['Alerion','Silver Garden','Alpha'])


def test_spelling_retry_once_then_visible_warning(tmp_path,monkeypatch):
    from app.translator import translate_chapter
    from app.providers.base import LLMResult
    store,cfg,cid=manga_book(tmp_path);ch=store.get_chapter(cfg.id,cid)
    ch.title_src='';ch.pages[0].bubbles=[Bubble(box=[100,100,100,100],src='HIDE HIS FANGS',caps=True)]
    for page in ch.pages:page.ocr_done=True
    sync_bubbles(ch,from_bubbles=True);store.save_chapter(cfg.id,ch)
    calls=[]
    async def call(config,**kw):
        calls.append(kw);return LLMResult(text='[1] Giấu đi nheo nóh')
    monkeypatch.setattr('app.translator.complete_for',call)
    asyncio.run(translate_chapter(store,cfg.id,cid));current=store.get_chapter(cfg.id,cid)
    assert len(calls)==2 and '[1] Hide his fangs' in calls[0]['user']
    assert current.pages[0].bubbles[0].caps and current.pages[0].bubbles[0].spelling_error
    assert any('Chính tả manga:' in w for w in current.warnings)


def test_spelling_retry_fixes_frame_and_flattens_lines(tmp_path,monkeypatch):
    from app.translator import translate_chapter
    from app.providers.base import LLMResult
    store,cfg,cid=manga_book(tmp_path);ch=store.get_chapter(cfg.id,cid);ch.title_src=''
    ch.pages[0].bubbles=[Bubble(box=[100,100,100,100],src='Fever')]
    for p in ch.pages:p.ocr_done=True
    sync_bubbles(ch,from_bubbles=True);store.save_chapter(cfg.id,ch);calls=[]
    async def call(config,**kw):
        calls.append(kw);return LLMResult(text='[1] Cơn sốtất' if len(calls)==1 else '[1] Cơn\nsốt')
    monkeypatch.setattr('app.translator.complete_for',call)
    asyncio.run(translate_chapter(store,cfg.id,cid));current=store.get_chapter(cfg.id,cid)
    assert current.paragraphs[0].vi=='Cơn sốt' and not current.pages[0].bubbles[0].spelling_error


def test_whole_chapter_terms_consistent_across_three_pages_and_reviewable(tmp_path,monkeypatch):
    from app.manga import import_pages
    from app.storage import Store
    from app.translator import translate_chapter
    from app.providers.base import LLMResult
    from tests.test_manga import png
    store=Store(tmp_path);cfg=store.create_series(SeriesConfig(title='Hiệp sĩ bình minh',content_type='manga',provider='mock',use_summary=False,detect_new_terms=False,auto_repair_terms=False))
    cid=import_pages(store,cfg.id,[(str(i)+'.png',png()) for i in range(3)])['created'][0]
    ch=store.get_chapter(cfg.id,cid);ch.title_src=''
    for page in ch.pages:
        page.ocr_done=True;page.bubbles=[Bubble(box=[700,100,100,100],src='Knight of Dawn and Leo.',kind='narration')]
    sync_bubbles(ch,from_bubbles=True);store.save_chapter(cfg.id,ch);calls=[]
    async def call(config,**kw):
        calls.append(kw)
        if kw['task']=='chapter_prepare':
            user=json.loads(kw['user']);assert user['chapter_source'].count('Knight of Dawn')==3 and user['series_title_vi']=='Hiệp sĩ bình minh'
            return LLMResult(text=json.dumps({'terms':[{'source':'Knight of Dawn','target':'Hiệp Sĩ Bình Minh','kind':'title'}],
                'characters':[{'name_src':'Leo','name_vi':'Leo','address':'Kể chuyện xưng tôi; với chị gái xưng em.'}]},ensure_ascii=False))
        assert kw['images'] and 'Hiệp Sĩ Bình Minh' in kw['user'] and 'Kể chuyện xưng tôi' in kw['user']
        assert 'manga_bubbles' in kw['user'] and 'phải-trên' in kw['user']
        source=kw['user'].split('<source>\n')[1].split('\n</source>')[0];index=source.split(']')[0][1:]
        return LLMResult(text=f'[{index}] Leo là Hiệp Sĩ Bình Minh.')
    monkeypatch.setattr('app.chapter_preparation.complete_for',call);monkeypatch.setattr('app.translator.complete_for',call)
    asyncio.run(translate_chapter(store,cfg.id,cid))
    current=store.get_chapter(cfg.id,cid);assert len(current.paragraphs)==3 and all('Hiệp Sĩ Bình Minh' in p.vi for p in current.paragraphs)
    assert [k['task'] for k in calls]==['chapter_prepare','translate','translate','translate']
    assert '<recent_translation>' in calls[-1]['user']
    assert not store.get_glossary(cfg.id) and store.get_new_terms(cfg.id)[0].status=='pending'
    assert store.get_characters(cfg.id)[0].auto and store.get_characters(cfg.id)[0].address
    calls.clear();asyncio.run(translate_chapter(store,cfg.id,cid,force=True))
    assert all(kw['task']=='translate' for kw in calls)  # Không quét lại chương đã chuẩn bị cùng source.


def test_new_manga_images_default_preserves_explicit_old_opt_out():
    assert SeriesConfig(title='New',content_type='manga').manga_translate_images
    assert not SeriesConfig(title='Old',content_type='manga',manga_translate_images=False).manga_translate_images


def test_credits_page_numbers_symbols_hidden_and_page_tagged(tmp_path,monkeypatch):
    from app.jobs import JobManager
    from app.providers.base import LLMResult
    assert not normalize_ocr([{'box_2d':[10,10,50,50],'text':'★'}])
    assert normalize_ocr([{'box_2d':[10,10,50,50],'text':'33'}])[0].hidden
    store,cfg,cid=manga_book(tmp_path)
    async def call(*a,**kw):return LLMResult(text=json.dumps([
        {'box_2d':[10,10,100,300],'text':'Join Discord','kind':'credit'},
        {'box_2d':[200,10,300,300],'text':'Donate via Paypal','kind':'credit'},
        {'box_2d':[400,10,500,300],'text':'Patreon','kind':'credit'}]))
    monkeypatch.setattr('app.providers.complete_for',call)
    async def run():
        jobs=JobManager(store);j=jobs.start_manga_ocr(cfg.id,cid,[0]);await jobs._tasks[j.id];assert j.status=='done'
    asyncio.run(run());ch=store.get_chapter(cfg.id,cid)
    assert ch.pages[0].kind=='credit' and all(b.hidden for b in ch.pages[0].bubbles) and not ch.paragraphs


def test_rate_wait_visible_on_own_job_and_cancellable(tmp_path,monkeypatch):
    from app.providers.base import rate_wait
    from app.jobs import JobManager,Job
    from app.translator import Cancelled
    store,cfg,cid=manga_book(tmp_path)
    async def run():
        jobs=JobManager(store);job=Job(id='rate',series_id=cfg.id,chapter_ids=[cid],status='running')
        other=Job(id='other',series_id='other',chapter_ids=[])
        async def work():
            with pytest.raises(Cancelled):await rate_wait(40,'Gemini')
        task=jobs._schedule(job,work())
        await asyncio.sleep(.01)
        public=job.public();assert 'Gemini' in public['wait_message'] and public['wait_seconds']>=39
        assert not other.public()['wait_message']
        job.cancel_requested=True;await asyncio.wait_for(task,1)
        assert not job.public()['wait_message']
    asyncio.run(run())


def test_spelling_retry_provider_failure_keeps_first_result(tmp_path,monkeypatch):
    from app.translator import translate_chapter
    from app.providers.base import LLMResult,ProviderError
    store,cfg,cid=manga_book(tmp_path);ch=store.get_chapter(cfg.id,cid);ch.title_src=''
    ch.pages[0].bubbles=[Bubble(box=[100,100,100,100],src='Fever')]
    for page in ch.pages:page.ocr_done=True
    sync_bubbles(ch,from_bubbles=True);store.save_chapter(cfg.id,ch);calls=[]
    async def call(*a,**kw):
        calls.append(kw)
        if len(calls)>1:raise ProviderError('Mock unavailable')
        return LLMResult(text='[1] Cơn sốtất')
    monkeypatch.setattr('app.translator.complete_for',call)
    asyncio.run(translate_chapter(store,cfg.id,cid));current=store.get_chapter(cfg.id,cid)
    assert current.paragraphs[0].vi=='Cơn sốtất' and current.status=='done'
    assert any('Chưa đọc lại được chính tả' in w for w in current.warnings)


def test_manual_spelling_job_keeps_edited_text_and_only_retries_bad_frame(tmp_path,monkeypatch):
    from app.jobs import JobManager
    from app.providers.base import LLMResult
    store,cfg,cid=manga_book(tmp_path);ch=store.get_chapter(cfg.id,cid)
    ch.pages[0].bubbles=[Bubble(box=[100,100,100,100],src='Fever',vi='Cơn sốtất'),Bubble(box=[500,500,100,100],src='Fever',vi='Bản sửa tay sốtất',edited=True)]
    for p in ch.pages:p.ocr_done=True
    sync_bubbles(ch,from_bubbles=True);store.save_chapter(cfg.id,ch);calls=[]
    async def call(*a,**kw):calls.append(kw);return LLMResult(text='[1] Cơn sốt')
    monkeypatch.setattr('app.translator.complete_for',call)
    async def run():
        jobs=JobManager(store);j=jobs.start_manga_spelling(cfg.id,cid);await jobs._tasks[j.id];assert j.status=='done'
    asyncio.run(run());current=store.get_chapter(cfg.id,cid)
    assert len(calls)==1 and current.paragraphs[0].vi=='Cơn sốt' and current.paragraphs[1].vi=='Bản sửa tay sốtất'


def test_preparation_keeps_editor_decisions_and_ignores_hallucinated_names(tmp_path,monkeypatch):
    from app.chapter_preparation import prepare_chapter
    from app.translator import load_context
    from app.providers.base import LLMResult
    from app.models import GlossaryEntry,NewTerm,Character
    store,cfg,cid=manga_book(tmp_path);ch=store.get_chapter(cfg.id,cid)
    ch.pages[0].bubbles=[Bubble(box=[100,100,100,100],src='Leo uses Star Sword of Dark Order.')];sync_bubbles(ch,from_bubbles=True);store.save_chapter(cfg.id,ch)
    store.add_glossary(cfg.id,[GlossaryEntry(source='Star Sword',target='Tinh Kiếm',locked=True)])
    store.save_new_terms(cfg.id,[NewTerm(source='Dark Order',used='Đã bỏ qua',status='dismissed')])
    store.save_characters(cfg.id,[Character(name_src='Leo',address='Tự xưng tôi do người dùng đặt',locked=True)])
    async def call(*a,**kw):return LLMResult(text=json.dumps({'terms':[{'source':'Star Sword','target':'Sai'},{'source':'Dark Order','target':'Sai'},{'source':'Invented Entity','target':'Không có'}],
        'characters':[{'name_src':'Leo','address':'Sai'},{'name_src':'Invented Person','address':'Không có'}]}))
    monkeypatch.setattr('app.chapter_preparation.complete_for',call)
    ctx=load_context(store,cfg.id,ch);asyncio.run(prepare_chapter(store,cfg.id,ch,ctx))
    assert [(g.source,g.target) for g in ctx.glossary]==[('Star Sword','Tinh Kiếm')]
    assert len(store.get_new_terms(cfg.id))==1 and store.get_new_terms(cfg.id)[0].status=='dismissed'
    assert len(ctx.characters)==1 and ctx.characters[0].address=='Tự xưng tôi do người dùng đặt'


def test_all_credit_chapter_makes_no_translation_calls(tmp_path,monkeypatch):
    from app.jobs import JobManager
    from app.providers.base import LLMResult
    from app.translator import translate_chapter
    store,cfg,cid=manga_book(tmp_path)
    async def ocr(*a,**kw):return LLMResult(text=json.dumps([{'box_2d':[100,100,300,300],'text':'Donate via Paypal','kind':'credit'}]))
    async def forbidden(*a,**kw):raise AssertionError('Credit-only content must not call translation')
    monkeypatch.setattr('app.providers.complete_for',ocr);monkeypatch.setattr('app.translator.complete_for',forbidden)
    async def run():
        jobs=JobManager(store);j=jobs.start_manga_ocr(cfg.id,cid);await jobs._tasks[j.id]
        usage=await translate_chapter(store,cfg.id,cid);assert usage.calls==0
    asyncio.run(run());ch=store.get_chapter(cfg.id,cid)
    assert ch.status=='done' and all(p.kind=='credit' for p in ch.pages) and not ch.paragraphs


def test_spelling_accepts_lone_vowels_new_tone_style_stutter_and_plural_loans():
    from app.manga_quality import spelling_issues
    for vi, src in [('Ở trường, ta ở đây ạ.', 'AT SCHOOL'), ('Cường hóa, phân hủy, tùy ý, thỏa hiệp, thủy', 'X'),
                    ('C-CÁI GÌ...?! Đ- ĐỒ KHỐN', 'WHA-'), ('MẤY CON SLIME NÀY', 'THESE SLIMES'), ('Ớ... lỡ tay à? Ả ta', 'UH')]:
        assert spelling_issues(vi, src) == [], vi
    assert spelling_issues('cơn sốtất', 'FEVER DREAM') == ['sốtất']
    assert 'HIẨN' in spelling_issues('BỆNH BÍ HIẨN', 'MYSTERIOUS ILLNESS')


def test_spelling_ignores_sound_effects_and_single_letters():
    from app.manga_quality import spelling_issues
    assert spelling_issues('OOOO!!', 'OOOH') == []
    assert spelling_issues('Ú S S A M M M ĐÃ VÃI', 'WOW') == []
    assert spelling_issues('CÔ GẢI ELF', 'GIRL') == ['GẢI', 'ELF']


def test_plausible_fix_accepts_typos_only():
    from app.manga_quality import plausible_fix
    assert plausible_fix('KẺ BÓN TỐI', 'KẺ BÓNG TỐI')
    assert plausible_fix('MỘT KẺ TỐN TẠI', 'MỘT KẺ TỒN TẠI')
    assert not plausible_fix('KẺ BÓN TỐI', 'KẺ BÓN TỐI')
    assert not plausible_fix('KẺ BÓN TỐI', 'KẺ ĐỨNG TRONG BÓNG TỐI SÂU THẲM')
    assert not plausible_fix('TA LÀ KẺ MẠNH', 'TÔI LÀ NGƯỜI YẾU')


def test_spelling_job_proofreads_valid_syllable_typos(tmp_path):
    """BÓN/TỐN đều là âm tiết hợp lệ: máy không thấy, lượt AI soát sửa; câu bị viết lại và khung sửa tay được giữ."""
    from app.jobs import JobManager
    store,cfg,cid=manga_book(tmp_path);ch=store.get_chapter(cfg.id,cid)
    ch.pages[0].bubbles=[Bubble(box=[100,100,100,100],src='THE SHADOW',vi='KẺ BÓN TỐI',order=0),
                         Bubble(box=[300,300,100,100],src='DWELLS',vi='MỘT KẺ TỐN TẠI',order=1),
                         Bubble(box=[500,500,100,100],src='REWRITE',vi='VIẾT LẠI',order=2),
                         Bubble(box=[700,700,100,100],src='MANUAL',vi='BÓN TỐI SỬA TAY',edited=True,order=3)]
    for p in ch.pages:p.ocr_done=True
    sync_bubbles(ch,from_bubbles=True);store.save_chapter(cfg.id,ch)
    async def run():
        jobs=JobManager(store);j=jobs.start_manga_spelling(cfg.id,cid);await jobs._tasks[j.id]
        assert j.status=='done',j.errors;assert j.calls>=1;assert 'sửa lỗi gõ ở 2 khung' in j.message
    asyncio.run(run());cur=store.get_chapter(cfg.id,cid)
    assert [p.vi for p in cur.paragraphs]==['KẺ BÓNG TỐI','MỘT KẺ TỒN TẠI','VIẾT LẠI','BÓN TỐI SỬA TAY']
    assert cur.pages[0].bubbles[0].vi=='KẺ BÓNG TỐI'


def test_chapter_get_flags_old_unchecked_manga_without_saving(tmp_path,monkeypatch):
    store,cfg,cid=manga_book(tmp_path);ch=store.get_chapter(cfg.id,cid)
    ch.pages[0].bubbles=[Bubble(box=[100,100,100,100],src='GIRL',vi='CÔ GẢI ĐÓ',order=0)]
    sync_bubbles(ch,from_bubbles=True);store.save_chapter(cfg.id,ch)
    import app.main as main
    monkeypatch.setattr(main,'store',store)
    got=main.api_chapter(cfg.id,cid)
    assert got.pages[0].bubbles[0].spelling_error=='GẢI' and any('GẢI' in w for w in got.warnings)
    assert store.get_chapter(cfg.id,cid).pages[0].bubbles[0].spelling_error==''


def test_reocr_drops_stale_junk_and_replaced_boxes_but_keeps_manual():
    """Chap 1 thật: "......"/"!?"/số trang cũ đặt lệch, và khung cũ chồng dưới khung mới (chữ OCR hơi khác) không được giữ thành hai lớp."""
    old=[Bubble(box=[387,384,613,485],src='......',vi='......',order=0),
         Bubble(box=[94,968,26,15],src='33',vi='33',order=1),
         Bubble(box=[100,100,200,200],src='WHEW... SO TIRED',vi='Phù... mệt quá',order=2),
         Bubble(box=[600,100,200,200],src='Lost line',vi='Dòng cũ không có khung mới',order=3),
         Bubble(box=[700,700,100,100],src='!?',vi='!?',edited=True,order=4)]
    new=[Bubble(box=[110,110,190,190],src='PHEW... I\'M BEAT',order=0)]
    merged,unmatched=merge_ocr(old,new)
    assert [b.src for b in merged]==['Lost line','!?',"PHEW... I'M BEAT"] and unmatched==1
    kept,_=merge_ocr(old,[],positions_only=True)
    assert [b.src for b in kept]==['WHEW... SO TIRED','Lost line','!?']


def test_foreign_logo_text_hidden_for_english_source_and_prompt_rules():
    rows=[{'box_2d':[36,585,295,1000],'text':'陰の実力者 になりたくて!','kind':'sign'},{'box_2d':[500,500,600,700],'text':'NEW SERIALISATION','kind':'sign'}]
    got=normalize_ocr(rows,'rtl','en')
    assert [b.hidden for b in got]==[True,False]
    assert not normalize_ocr(rows[:1],'rtl','ja')[0].hidden
    from app.manga import ocr_prompt
    prompt=ocr_prompt(SeriesConfig(title='x',content_type='manga'))
    assert 'only punctuation' in prompt and 'Do not miss small bubbles' in prompt and 'never span several bubbles' in prompt
