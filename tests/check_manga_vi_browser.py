"""Manga "bản Việt có sẵn": danh sách chương, trình đọc không phủ khung, sửa chữ OCR, xuất ảnh nguyên bản, đánh dấu chương.
Chỉ dữ liệu giả, server/profile tạm, NT_SKIP_DOTENV=1, provider mock."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from check_pwa_browser import CDP, ROOT, http, port
from check_manga_browser import stop

BOOTSTRAP = r'''
import io
import uvicorn
from PIL import Image
from app.main import app,store
from app.models import SeriesConfig,Chapter,MangaPage,Bubble
from app.manga import sync_bubbles
sid='vi-manga'
store.create_series(SeriesConfig(id=sid,title='Manga có bản Việt',content_type='manga',provider='mock',source_lang='en',
    use_summary=False,detect_new_terms=False,auto_repair_terms=False,auto_graph=False))
def page(color):
    out=io.BytesIO();Image.new('RGB',(400,600),color).save(out,format='PNG')
    return MangaPage(image=store.save_image(sid,out.getvalue(),'png'),width=400,height=600,ocr_done=True)
vi=Chapter(id='0001',number=1,kind='manga',vi_source=True,pages=[page('#ff0000')])
vi.pages[0].bubbles=[Bubble(box=[100,100,400,200],src='Ta là Bóng Tối.',vi='Ta là Bóng Tối.',bg='#ffffff')]
sync_bubbles(vi,from_bubbles=True);vi.status='done';store.save_chapter(sid,vi)
src=Chapter(id='0002',number=2,kind='manga',pages=[page('#00ff00')]);src.pages[0].ocr_done=False;store.save_chapter(sid,src)
old=Chapter(id='0003',number=3,kind='manga',pages=[page('#0000ff')])
old.pages[0].bubbles=[Bubble(box=[300,300,600,600],src='......',vi='......',order=0),Bubble(box=[94,968,26,15],src='33',vi='33',order=1),
    Bubble(box=[100,100,200,100],src='Hello',vi='Xin chào',order=2)]
sync_bubbles(old,from_bubbles=True);old.status='done';store.save_chapter(sid,old)
uvicorn.run(app,host='127.0.0.1',port=PORT)
'''


def main():
    chrome=next(p for p in [r'C:\Program Files\Google\Chrome\Application\chrome.exe',r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'] if Path(p).exists())
    with tempfile.TemporaryDirectory(prefix='nt-manga-vi-') as temporary:
        folder=Path(temporary)
        for name in ('app','static'):shutil.copytree(ROOT/name,folder/name,ignore=shutil.ignore_patterns('__pycache__'))
        app_port,debug=port(),port();origin=f'http://127.0.0.1:{app_port}'
        env={**os.environ,'NT_DATA_DIR':str(folder/'data'),'NT_SKIP_DOTENV':'1','NT_RELOAD':'0'}
        for provider in ('GEMINI','ANTHROPIC','OPENAI','COMPAT'):
            for suffix in ('_API_KEY','_API_KEYS'):env[provider+suffix]=''
        script=folder/'serve.py';script.write_text(BOOTSTRAP.replace('port=PORT','port='+str(app_port)),encoding='utf8')
        server=browser=None
        with (folder/'server.log').open('w',encoding='utf8') as log:
            try:
                server=subprocess.Popen([sys.executable,str(script)],cwd=folder,env=env,stdout=log,stderr=log)
                for _ in range(200):
                    try:http(origin+'/api/meta');break
                    except OSError:time.sleep(.1)
                else:raise AssertionError('Mock server failed')
                browser=subprocess.Popen([chrome,'--headless=new','--disable-gpu','--no-first-run',f'--user-data-dir={folder/"profile"}',f'--remote-debugging-port={debug}',origin+'/?workspace=translate&section=manga'],stdout=log,stderr=log)
                for _ in range(100):
                    try:tab=next(t for t in http(f'http://127.0.0.1:{debug}/json/list') if t['type']=='page');break
                    except (OSError,StopIteration):time.sleep(.1)
                c=CDP(tab['webSocketDebuggerUrl'])
                def view(w,h=900):c.call('Emulation.setDeviceMetricsOverride',{'width':w,'height':h,'deviceScaleFactor':1,'mobile':w<761})
                view(1440);c.wait("typeof Manga!=='undefined' && S.meta && S.series?.length")
                c.evaluate("window.confirm=t=>{window.lastConfirm=t;return true};openSeries('vi-manga','chapters')")
                c.wait("document.querySelectorAll('.mg-chapter-row').length===3")
                rows=c.evaluate("[...document.querySelectorAll('.mg-chapter-row')].map(r=>r.textContent)")
                assert 'Bản Việt có sẵn, không dịch' in rows[0] and 'Đọc' in rows[0] and 'Dịch' not in rows[0].replace('không dịch',''),rows[0]
                assert 'Bản Việt có sẵn' not in rows[1] and 'Chưa đọc chữ' in rows[1] and rows[1].rstrip().endswith('Đọc chữ'),rows[1]
                c.evaluate("document.querySelectorAll('.mg-chapter-row .row-more')[0].click()");c.wait("document.querySelector('.row-menu')")
                menu=c.evaluate("document.querySelector('.row-menu').textContent")
                assert 'Đọc lại chữ Việt (OCR)' in menu and 'Dịch lại' not in menu and 'vị trí khung' not in menu,menu
                c.evaluate("closeRowMenu()")
                assert c.evaluate("!!document.querySelector('#mg-vi-source')")
                print('PASS list: vi-source badge, Vietnamese OCR button, no translate button; import option present')
                # Trình đọc: ảnh nguyên bản, không phủ khung, không có chọn chế độ hiển thị hay sửa chính tả.
                c.evaluate("openChapter('0001')");c.wait("document.querySelector('.manga-image')?.naturalWidth===400")
                assert c.evaluate("!!document.querySelector('.mg-vi-badge') && !document.querySelector('.manga-bubble') && !document.querySelector('.mg-spelling')")
                assert c.evaluate("![...document.querySelectorAll('.mg-toolbar label')].some(l=>l.textContent.startsWith('Hiển thị'))")
                # Sửa khung: thấy khung, chỉ một ô chữ tiếng Việt, sửa được.
                c.evaluate('Manga.edit()');c.wait("document.querySelector('.manga-bubble') && document.querySelector('.mg-bubble-editor')")
                labels=c.evaluate("[...document.querySelectorAll('.mg-bubble-editor label')].map(l=>l.firstChild.textContent)")
                assert 'Chữ gốc' not in labels and any(l.startswith('Chữ tiếng Việt trên ảnh') for l in labels),labels
                c.evaluate("(()=>{const t=document.querySelector('.mg-bubble-editor .mg-vi');t.value='Ta chính là Bóng Tối.';t.dispatchEvent(new Event('change'))})()")
                c.wait("S.chapter.paragraphs[0].vi==='Ta chính là Bóng Tối.'")
                saved=http(origin+'/api/series/vi-manga/chapters/0001')
                assert saved['paragraphs'][0]['src']=='' and saved['vi_source'] and saved['pages'][0]['bubbles'][0]['spelling_error']==''
                c.evaluate('Manga.edit()')
                # Xuất ảnh: không vẽ chữ đè lên chữ Việt sẵn có (pixel trong khung vẫn đỏ).
                pixel=c.evaluate("Manga.exportCanvas(0).then(cv=>[...cv.getContext('2d').getImageData(200,180,1,1).data].slice(0,3))")
                assert pixel==[255,0,0],pixel
                print('PASS reader: original page without overlay, edit Vietnamese OCR text, export keeps original lettering')
                # Học từ bản dịch mẫu chọn chương bản Việt manga.
                c.evaluate("closeChapter();openSeries('vi-manga','learn')");c.wait("S.tab==='learn' && S.chapters.length===3")
                assert c.evaluate("learnPool().map(c=>c.id).join()")=='0001'
                print('PASS learn: vi-source manga chapter is the learning sample')
                # Đánh dấu chương 2 là bản Việt có sẵn.
                c.evaluate("openSeries('vi-manga','chapters')");c.wait("document.querySelectorAll('.mg-chapter-row').length===3")
                c.evaluate("openChapter('0002')");c.wait("document.querySelector('.mg-vi-toggle')")
                c.evaluate("Manga.viSource(true)");c.wait("S.chapter.vi_source===true && S.chapters.find(c=>c.id==='0002').vi_only")
                assert 'không được dịch' in c.evaluate('lastConfirm')
                assert http(origin+'/api/series/vi-manga/chapters/0002')['vi_source'] is True
                c.evaluate("Manga.viSource(false)");c.wait("S.chapter.vi_source===false")
                print('PASS toggle: mark/unmark an existing chapter as Vietnamese-lettered')
                # Chương thường có khung OCR cũ chỉ là "......"/số trang: không vẽ đè lên tranh; vẫn sửa được trong Sửa khung.
                c.evaluate("closeChapter();openChapter('0003')");c.wait("document.querySelector('.manga-image')?.naturalWidth===400 && document.querySelector('.manga-bubble')")
                got=c.evaluate("[...document.querySelectorAll('.manga-bubble')].map(b=>b.querySelector('.mg-letters').textContent).join('|')");assert got.replace(' ','')=='Xinchào',got
                pixel=c.evaluate("Manga.exportCanvas(0).then(cv=>[...cv.getContext('2d').getImageData(240,360,1,1).data].slice(0,3))")
                assert pixel==[0,0,255],pixel
                c.evaluate('Manga.edit()');c.wait("document.querySelectorAll('.manga-bubble').length===3");c.evaluate('Manga.edit()')
                print('PASS stale OCR junk: punctuation/page-number boxes not painted over art, still editable')
                # Xóa một chương manga ngay trên dòng.
                c.evaluate("closeChapter();openSeries('vi-manga','chapters')");c.wait("document.querySelectorAll('.mg-chapter-row .row-more').length===3")
                c.evaluate("window.confirm=t=>{window.lastConfirm=t;return true};document.querySelectorAll('.mg-chapter-row .row-more')[2].click()")
                c.wait("document.querySelector('.row-menu .ch-delete')");c.evaluate("document.querySelector('.row-menu .ch-delete').click()")
                c.wait("S.chapters.length===2 && document.querySelectorAll('.mg-chapter-row').length===2")
                assert [m['id'] for m in http(origin+'/api/series/vi-manga/chapters')]==['0001','0002']
                print('PASS delete manga chapter: per-row trash button with confirmation')
                view(375,800);c.evaluate("openChapter('0001')");c.wait("document.querySelector('.mg-vi-badge')")
                assert c.evaluate('document.documentElement.scrollWidth<=innerWidth'),'375px horizontal overflow'
                print('PASS 375px: no horizontal overflow')
            except Exception:
                log.flush();print((folder/'server.log').read_text(encoding='utf8',errors='replace')[-6000:]);raise
            finally:
                if browser:stop(browser)
                if server:stop(server)


if __name__=='__main__':main()
