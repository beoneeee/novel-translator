"""Multi-site imports, opaque URLs and recoverable illustration failures."""
import asyncio
import base64
import socket

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app, store
from app.storage import BadRequest
from app.web_import import chapter_url, image_url, parse_chapter, download_image, _check_public_destination
from tests.test_web_import import PROSE, pending, send, finished


@pytest.mark.parametrize('address', [
    'https://fiction.example/novel/chapter_1.html',
    'https://read.example/view?id=382&book=73',
    'http://stories.example/works/a/episode/xyz',
    'https://fiction.example/novel/第一章',
])
def test_public_chapters_do_not_require_a_slug_format(address):
    assert chapter_url(chapter_url(address)) == chapter_url(address)


@pytest.mark.parametrize('title,number', [('Chapter 23.5: Side story',23.5), ('Chương 7: Test',7),
    ('第123話 テスト',123), ('第123章 测试',123), ('제12화 제목',12), ('Prologue',0)])
def test_multilingual_heading_numbers(title, number):
    assert parse_chapter('https://fiction.example/read?id=42', title, f'<p>{PROSE}</p>').number == number


def test_opaque_titles_can_use_explicit_start_number_and_relative_next_link():
    p=parse_chapter('https://fiction.example/reader?id=4','A meeting under the rain',f'<p>{PROSE}</p>',
        fallback_number=50,next_url='/reader?id=5')
    assert p.number == 50 and p.next_url == 'https://fiction.example/reader?id=5'
    assert image_url('//cdn.other.example/novel/image.webp?size=900',p.url) == 'https://cdn.other.example/novel/image.webp?size=900'


@pytest.mark.parametrize('address',[
    'https://fiction.example/old-chapter-1',
    'https://read.example/view?id=99999',
    'https://reigokaitranslations.com/2021/11/23/unrelated-prefix-chapter-1-old/',
])
@pytest.mark.parametrize('title',['Chapter 314.5: Meeting','A novel – 314.5: Meeting','314.5 – Meeting'])
def test_number_from_visible_heading_is_independent_of_website_and_url(address,title):
    assert parse_chapter(address,title,f'<p>{PROSE}</p>').number==314.5


@pytest.mark.parametrize('heading',[
    '<h2>Chapter <em>24.5</em>: Side story</h2>',
    '<h3>Novel – 24.5: Side story</h3>',
    '<p>Chương 24.5: Chuyện bên lề</p>',
])
def test_chapter_label_inside_article_is_used_when_page_title_has_no_number(heading):
    parsed=parse_chapter('https://fiction.example/chapter-999','A novel',heading+f'<p>{PROSE}</p>')
    assert parsed.number==24.5 and '24.5' in parsed.title


def test_numberless_page_never_uses_number_from_url_or_story_dialogue():
    with pytest.raises(BadRequest,match='không đoán số từ URL'):
        parse_chapter('https://fiction.example/chapter-999','An unexpected meeting',
            f'<p>{PROSE} She remembered Chapter 3 of the old guide.</p>')


def test_numberless_job_requires_an_explicit_start_instead_of_guessing_from_library():
    with TestClient(app) as c:
        sid=c.post('/api/series',json={'title':'No guessing','provider':'mock'}).json()['id']
        c.post(f'/api/series/{sid}/chapters',json={'number':80,'text':'Existing translation','translated':True})
        job=c.post(f'/api/series/{sid}/web-import',json={'url':'https://fiction.example/chapter-999','count':1}).json()
        assert send(c,pending(c),{'url':'https://fiction.example/chapter-999','title':'An unexpected meeting','html':f'<p>{PROSE}</p>'}).status_code==200
        result=finished(c,job['id'])
        assert result['status']=='error' and not result['created_ids']
        assert 'không đoán số từ URL' in result['errors'][0]


def test_changing_slug_prefix_does_not_change_book_identity_or_chapter_number():
    with TestClient(app) as c:
        sid=c.post('/api/series',json={'title':'Renamed slugs','provider':'mock'}).json()['id']
        addresses=['https://reigokaitranslations.com/2021/11/01/old-name-chapter-1/',
            'https://reigokaitranslations.com/2021/11/02/new-name-chaptr-999/']
        job=c.post(f'/api/series/{sid}/web-import',json={'url':addresses[0],'count':2}).json()
        for i in range(2):
            assert send(c,pending(c),{'url':addresses[i],'title':f'The same novel – {50+i}: Meeting',
                'html':f'<p>{PROSE}</p>','next_url':addresses[i+1] if i==0 else ''}).status_code==200
        result=finished(c,job['id'])
        assert result['status']=='done' and result['created_ids']==['0050','0051']


def test_generic_chain_follows_metadata_and_keeps_decimal_chapter():
    with TestClient(app) as c:
        sid=c.post('/api/series',json={'title':'Different website','provider':'mock','source_lang':'ja'}).json()['id']
        addresses=['https://fiction.example/read?id=90','https://fiction.example/extra-episode','https://fiction.example/book/chapter_9.html']
        job=c.post(f'/api/series/{sid}/web-import',json={'url':addresses[0],'count':100,'content_selector':'.story','next_selector':'#next'}).json()
        for i,number in enumerate([8,8.5,9]):
            session=pending(c)
            assert session['options']['content_selector'] == '.story' and session['url']==addresses[i]
            assert send(c,session,{'url':addresses[i],'title':f'第{number}話', 'html':f'<p>{PROSE}</p>',
                'next_url':addresses[i+1] if i<2 else '', 'series_url':'https://fiction.example/books/1'}).status_code == 200
        result=finished(c,job['id'])
        assert result['status']=='done' and result['chapters_done']==3
        assert [m['number'] for m in c.get(f'/api/series/{sid}/chapters').json()]==[8,8.5,9]
        assert result['warnings'] and result['next_url']==''


def test_actual_313_5_slug_with_corrected_314_heading_continues_to_corrected_next_chapter():
    addresses=[
        'https://reigokaitranslations.com/2021/11/18/wm-chapter-313-great-demon-lord-subjugation-after-%E2%91%A1/',
        'https://reigokaitranslations.com/2021/11/23/wm-chapter-313-5-great-demon-lord-subjugation-after-%E2%91%A2/',
        'https://reigokaitranslations.com/2021/11/28/wm-chapter-314-test/',
    ]
    with TestClient(app) as c:
        sid=c.post('/api/series',json={'title':'Corrected publisher numbering','provider':'mock'}).json()['id']
        c.post(f'/api/series/{sid}/chapters',json={'number':313,'text':'Keep the existing edited translation.','translated':True})
        def seed_summary(chapter):
            chapter.summary='Existing chapter summary.'
            chapter.paragraphs[0].edited=True
        store.update_chapter(sid,'0313',seed_summary)
        before=c.get(f'/api/series/{sid}/chapters/0313').json()
        job=c.post(f'/api/series/{sid}/web-import',json={'url':addresses[0],'count':3,'translate':True}).json()
        for i,number in enumerate([313,314,315]):
            body={'url':addresses[i],'title':f'WM – Chapter {number}: After the battle',
                'html':f'<p>{PROSE}</p>','next_url':addresses[i+1] if i<2 else ''}
            assert send(c,pending(c),body).status_code==200
        result=finished(c,job['id'])
        assert result['status']=='done' and result['created_ids']==['0314','0315'] and result['skipped_ids']==['0313']
        assert c.get(f'/api/series/{sid}/chapters/0313').json()==before
        chapter=c.get(f'/api/series/{sid}/chapters/0314').json()
        assert chapter['number']==314 and chapter['source_url']==addresses[1] and chapter['status']=='done'
        # Retrying from the old URL finds the same chapter, rather than creating 313.5 or translating twice.
        retry=c.post(f'/api/series/{sid}/web-import',json={'url':addresses[1],'count':1,'translate':True}).json()
        assert send(c,pending(c),{'url':addresses[1],'title':'WM – Chapter 314: After the battle','html':f'<p>{PROSE}</p>'}).status_code==200
        result=finished(c,retry['id'])
        assert result['status']=='done' and result['skipped_ids']==['0314'] and result['calls']==0
        assert len(c.get(f'/api/series/{sid}/chapters').json())==3


def test_same_site_redirect_and_titleless_numbering():
    with TestClient(app) as c:
        sid=c.post('/api/series',json={'title':'Redirect book','provider':'mock'}).json()['id']
        job=c.post(f'/api/series/{sid}/web-import',json={'url':'http://fiction.example/reader?id=1','count':2,'start_number':20}).json()
        session=pending(c)
        assert send(c,session,{'url':'https://fiction.example/reader?id=1','requested_url':session['url'],
            'title':'An unfamiliar visitor','html':f'<p>{PROSE}</p>','next_url':'https://fiction.example/reader?id=2'}).status_code==200
        assert send(c,pending(c),{'url':'https://fiction.example/reader?id=2','title':'A new adventure','html':f'<p>{PROSE}</p>'}).status_code==200
        assert finished(c,job['id'])['created_ids']==['0020','0021']


def test_book_change_and_foreign_site_stop_without_overwriting():
    with TestClient(app) as c:
        sid=c.post('/api/series',json={'title':'Book boundary','provider':'mock'}).json()['id']
        job=c.post(f'/api/series/{sid}/web-import',json={'url':'https://fiction.example/a','count':3}).json()
        assert send(c,pending(c),{'url':'https://fiction.example/a','title':'Chapter 1','html':f'<p>{PROSE}</p>',
            'next_url':'https://fiction.example/b','series_url':'https://fiction.example/book/one'}).status_code==200
        assert send(c,pending(c),{'url':'https://fiction.example/b','title':'Chapter 2','html':f'<p>{PROSE}</p>',
            'series_url':'https://fiction.example/book/two'}).status_code==200
        assert finished(c,job['id'])['status']=='error'
        assert len(c.get(f'/api/series/{sid}/chapters').json())==1


def test_failed_images_keep_positions_translate_and_can_be_repaired_without_text_changes():
    with TestClient(app) as c:
        sid=c.post('/api/series',json={'title':'Retry illustrations','provider':'mock'}).json()['id']
        address='https://fiction.example/episode-a'
        image1='https://images.other.example/one.png'
        image2='https://images.other.example/two.png'
        body={'url':address,'title':'Chapter 1','html':f'<p>{PROSE}</p><img src="{image1}"><p>{PROSE}</p><img src="{image2}">',
            'images':[], 'image_errors':{image1:'HTTP 403',image2:'HTTP 404'}}
        job=c.post(f'/api/series/{sid}/web-import',json={'url':address,'count':1,'translate':True,'continue_on_image_error':True}).json()
        assert send(c,pending(c),body).status_code==200
        result=finished(c,job['id'])
        assert result['status']=='done' and result['warnings']
        before=c.get(f'/api/series/{sid}/chapters/0001').json()
        assert before['status']=='done' and len(before['pending_images'])==2
        assert before['paragraphs'][1]['img']!=before['paragraphs'][3]['img']
        placeholder=c.get(f"/api/series/{sid}/images/{before['paragraphs'][1]['img']}")
        assert placeholder.status_code==200 and placeholder.content.startswith(b'\x89PNG')
        # A manual edit after translation must survive illustration repair.
        def edit(ch):
            ch.paragraphs[0].vi='Keep this manually edited sentence.'
            ch.paragraphs[0].edited=True
        store.update_chapter(sid,'0001',edit)
        edited=c.get(f'/api/series/{sid}/chapters/0001').json()
        body['images']=[{'url':image1,'mime':'image/png','data':base64.b64encode(b'\x89PNG\r\n\x1a\nreal image').decode()}]
        retry=c.post(f'/api/series/{sid}/web-import',json={'url':address,'count':1,'translate':True,'continue_on_image_error':True}).json()
        assert send(c,pending(c),body).status_code==200
        result=finished(c,retry['id'])
        assert result['status']=='done' and result['skipped_ids']==['0001'] and not result['created_ids'] and result['calls']==0
        after=c.get(f'/api/series/{sid}/chapters/0001').json()
        assert len(after['pending_images'])==1 and after['paragraphs'][1]['img']!=edited['paragraphs'][1]['img']
        for old,new in zip(edited['paragraphs'],after['paragraphs']):
            assert {k:v for k,v in old.items() if k!='img'}=={k:v for k,v in new.items() if k!='img'}


def test_download_from_arbitrary_public_cdn_sends_referrer():
    def handle(request):
        assert request.headers['Referer']=='https://fiction.example/part-1'
        return httpx.Response(200,headers={'Content-Type':'image/png'},content=b'\x89PNG\r\n\x1a\nfixture')
    result=asyncio.run(download_image('https://media.other.example/1.png','https://fiction.example/part-1',transport=httpx.MockTransport(handle)))
    assert result['mime']=='image/png'


def test_server_fallback_rejects_hostname_resolving_to_private_network(monkeypatch):
    monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**k:[(socket.AF_INET,socket.SOCK_STREAM,6,'',('192.168.1.5',443))])
    with pytest.raises(BadRequest,match='nội bộ'):
        asyncio.run(_check_public_destination('https://images.example/photo.jpg'))
