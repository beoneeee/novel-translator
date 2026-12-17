"""Nhân vật cho bộ mới: gợi ý gộp trùng, thẻ tên chống spoiler, tab Nhân vật dạng thẻ trên điện thoại.
Chỉ dùng dữ liệu giả, server/profile tạm, NT_SKIP_DOTENV=1, provider mock."""
import base64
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
import uvicorn
from app.main import app,store
from app.models import SeriesConfig,Chapter,Paragraph,Character
sid='cast'
store.create_series(SeriesConfig(id=sid,title='Dàn nhân vật',provider='mock',track_characters=True))
for n in range(1,26):
    store.save_chapter(sid,Chapter(id=f'{n:04}',number=n,title_src=f'C{n}',title_vi=f'Chương {n}',status='done',
        paragraphs=[Paragraph(src=f'Lyra meets Bran {n}.',vi=f'Lyra gặp Bran ở chương {n}. Geralt Valentine và Bạch Long-chan cũng tới.')]))
store.save_characters(sid,[
    Character(id='lyra',name_src='Lyra',name_vi='Lyra',gender='Nữ',faction='Tháp Bạc',first_ch=3,description='BÍ MẬT chương 20',
              notes=[{'ch':3,'text':'Pháp sư trẻ.'},{'ch':20,'text':'BÍ MẬT chương 20'}]),
    Character(id='bran',name_src='Bran',name_vi='Bran',first_ch=15,description='Kỵ sĩ phản bội.'),
    Character(id='geralt-short',name_src='Geralt',notes=[{'ch':2,'text':'Lính đánh thuê.'}]),
    Character(id='geralt-full',name_src='Geralt Valentine',description='Kiếm sĩ <b>lang thang</b>.',notes=[{'ch':4,'text':'Kiếm sĩ.'}]),
    Character(id='dragon-chan',name_src='Bạch Long-chan'),Character(id='dragon-san',name_src='Bạch Long-san')])
uvicorn.run(app,host='127.0.0.1',port=PORT)
'''


def main():
    chrome=next(p for p in [r'C:\Program Files\Google\Chrome\Application\chrome.exe',r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'] if Path(p).exists())
    with tempfile.TemporaryDirectory(prefix='nt-characters-') as temporary:
        folder=Path(temporary)
        for name in ('app','static'):shutil.copytree(ROOT/name,folder/name,ignore=shutil.ignore_patterns('__pycache__'))
        app_port,debug=port(),port();origin=f'http://127.0.0.1:{app_port}'
        env={**os.environ,'NT_DATA_DIR':str(folder/'data'),'NT_SKIP_DOTENV':'1','NT_RELOAD':'0'}
        for provider in ('GEMINI','ANTHROPIC','OPENAI','COMPAT'):
            for suffix in ('_API_KEY','_API_KEYS'):env[provider+suffix]=''
        script=folder/'serve.py';script.write_text(BOOTSTRAP.replace('port=PORT','port='+str(app_port)),encoding='utf8')
        server=browser=c=None
        with (folder/'server.log').open('w',encoding='utf8') as log:
            try:
                server=subprocess.Popen([sys.executable,str(script)],cwd=folder,env=env,stdout=log,stderr=log)
                for _ in range(200):
                    try:http(origin+'/api/meta');break
                    except OSError:time.sleep(.1)
                else:raise AssertionError('Mock server failed')
                browser=subprocess.Popen([chrome,'--headless=new','--disable-gpu','--no-first-run',f'--user-data-dir={folder/"profile"}',f'--remote-debugging-port={debug}',origin+'/?workspace=translate&section=novel'],stdout=log,stderr=log)
                for _ in range(100):
                    try:tab=next(t for t in http(f'http://127.0.0.1:{debug}/json/list') if t['type']=='page');break
                    except (OSError,StopIteration):time.sleep(.1)
                c=CDP(tab['webSocketDebuggerUrl'])
                def view(w,h=900):c.call('Emulation.setDeviceMetricsOverride',{'width':w,'height':h,'deviceScaleFactor':1,'mobile':w<761})
                def shot(name):
                    c.evaluate('document.fonts.ready')
                    assert c.evaluate('document.documentElement.scrollWidth<=innerWidth'),name+' horizontal overflow'
                    path=ROOT/'.pytest_cache'/('characters-'+name+'.png');path.write_bytes(base64.b64decode(c.call('Page.captureScreenshot')['data']));print('Screenshot:',path)
                view(1440);c.wait("typeof S!=='undefined' && S.meta && S.series?.length")
                c.evaluate("window.confirm=()=>true;openSeries('cast','characters')")
                c.wait("document.querySelectorAll('.duplicate-suggestions article').length===2")
                text=c.evaluate("document.querySelector('.duplicate-suggestions').textContent")
                assert 'Geralt' in text and 'Bạch Long' in text,text
                # 1. Gộp, giữ tên đầy đủ do người dùng chọn: mô tả, lịch sử mô tả được giữ, tên ngắn thành biệt danh.
                c.evaluate("[...document.querySelectorAll('.duplicate-suggestions button')].find(b=>b.textContent==='Giữ “Geralt Valentine”').click()")
                c.wait("S.charOv.characters.length===5 && document.querySelectorAll('.duplicate-suggestions article').length===1")
                chars={x['id']:x for x in http(origin+'/api/series/cast/characters')}
                assert 'geralt-short' not in chars and 'Geralt' in chars['geralt-full']['aliases'],chars['geralt-full']
                assert sorted(n['ch'] for n in chars['geralt-full']['notes'])==[2,4],chars['geralt-full']['notes']
                # Không phải cùng người: không gợi ý lại kể cả sau khi tải lại trang.
                c.evaluate("[...document.querySelectorAll('.duplicate-suggestions button')].find(b=>b.textContent==='Không phải cùng người').click()")
                c.wait("!document.querySelector('.duplicate-suggestions')")
                assert http(origin+'/api/series/cast/characters/duplicates')==[]
                assert '&lt;b&gt;' in c.evaluate("[...document.querySelectorAll('.chars-table')].map(t=>t.innerHTML).join('')"),'description escaped'
                shot('studio-1440')
                # 2. Chống spoiler trong trình đọc.
                def popover(name):
                    c.evaluate("closeTermPopover(false)")
                    c.evaluate(f"[...document.querySelectorAll('.term-link')].find(b=>b.textContent==={name!r}).click()")
                    c.wait("document.querySelector('#term-popover')")
                    return c.evaluate("document.querySelector('#term-popover').textContent")
                c.evaluate("switchWorkspace('read').then(()=>openChapter('0005'))");c.wait("S.chapter?.id==='0005' && document.querySelector('.term-link')")
                lyra=popover('Lyra')
                assert 'Pháp sư trẻ.' in lyra and 'BÍ MẬT' not in lyra and 'Tháp Bạc' in lyra and 'Từ chương 3' in lyra,lyra
                bran=popover('Bran')
                assert 'Chưa có thông tin đến chương này' in bran and 'phản bội' not in bran,bran
                shot('reader-spoiler-safe-1440')
                c.evaluate("setPref('spoilerSafe',false)");assert 'BÍ MẬT chương 20' in popover('Lyra')
                c.evaluate("setPref('spoilerSafe',true)");assert 'BÍ MẬT' not in popover('Lyra')
                assert c.evaluate("JSON.parse(localStorage.getItem('nt.prefs')).spoilerSafe===true")
                c.evaluate("closeTermPopover(false);openChapter('0020')");c.wait("S.chapter?.id==='0020' && document.querySelector('.term-link')")
                assert 'BÍ MẬT chương 20' in popover('Lyra') and 'phản bội' in popover('Bran')
                c.evaluate("closeTermPopover(false)")
                # 3. Điện thoại: thẻ thay bảng, không tràn ngang, sửa trong màn hình riêng, vùng bấm >= 44px, theme tối.
                view(375,812);c.evaluate("setPref('theme','dark');switchWorkspace('translate').then(()=>closeChapter()).then(()=>openSeries('cast','characters'))")
                c.wait("S.workspace==='translate' && S.tab==='characters' && document.querySelector('.chars-table tbody tr')")
                assert c.evaluate("getComputedStyle(document.querySelector('.chars-table thead')).display==='none'")
                assert c.evaluate("[...document.querySelectorAll('.chars-table .char-act button')].every(b=>{const r=b.getBoundingClientRect();return r.width>=44&&r.height>=44&&r.right<=375})"),c.evaluate("JSON.stringify([...document.querySelectorAll('.chars-table .char-act button')].slice(0,3).map(b=>{const r=b.getBoundingClientRect();return [b.textContent,r.width,r.height,r.right,getComputedStyle(b.closest('tr')).display,innerWidth]}))")
                c.evaluate("document.querySelector('.chars-group').scrollIntoView()");time.sleep(.3)
                shot('studio-cards-dark-375')
                c.evaluate("[...document.querySelectorAll('.chars-table tr')].find(t=>t.textContent.includes('Lyra')).querySelector('.char-act button').click()")
                c.wait("document.querySelector('tr.char-edit')")
                assert c.evaluate("(()=>{const r=document.querySelector('tr.char-edit').getBoundingClientRect();return getComputedStyle(document.querySelector('tr.char-edit')).position==='fixed'&&r.left<=0&&r.width>=375})()"),'edit sheet'
                assert c.evaluate("(()=>{const b=document.querySelector('tr.char-edit .row-flex .primary').getBoundingClientRect();return b.bottom<=innerHeight&&b.top>=0})()"),'save visible without scrolling'
                shot('studio-edit-dark-375')
                c.evaluate("(()=>{const f=document.querySelector('#cf-lyra');f.querySelector('[data-k=description]').value='Sửa tay trên điện thoại';saveChar('lyra')})()")
                c.wait("!document.querySelector('tr.char-edit')")
                lyra=next(x for x in http(origin+'/api/series/cast/characters') if x['id']=='lyra')
                assert lyra['description']=='Sửa tay trên điện thoại' and lyra['locked'] and [n['ch'] for n in lyra['notes']]==[3,20],lyra
                print('PASS characters: duplicate suggestions keep/merge/dismiss, spoiler-safe reader cards and toggle, mobile cards/edit sheet keep note history')
                # Xóa một chương ngay trên dòng (chế độ Dịch), có xác nhận; chế độ Đọc không có nút xóa.
                view(1440);c.evaluate("window.confirm=t=>{window.lastConfirm=t;return true};openSeries('cast','chapters')")
                c.wait("document.querySelectorAll('#chtable .row-more').length===25")
                # Menu ⋯ nổi của dòng cuối không bị khung bảng cắt; Xóa chương nằm trong menu.
                c.evaluate("document.querySelector('#chtable .row-more[aria-label*=\"Chương 25\"]').click()")
                c.wait("document.querySelector('.row-menu .ch-delete')")
                assert c.evaluate("(()=>{const r=document.querySelector('.row-menu').getBoundingClientRect();return r.top>=0&&r.bottom<=innerHeight&&getComputedStyle(document.querySelector('.row-menu')).position==='fixed'})()")
                c.evaluate("document.querySelector('.row-menu .ch-delete').click()")
                c.wait("S.chapters.length===24 && document.querySelectorAll('#chtable .row-more').length===24 && !document.querySelector('.row-menu')")
                assert 'Chương 25' in c.evaluate('lastConfirm') and len(http(origin+'/api/series/cast/chapters'))==24
                c.evaluate("window.confirm=()=>false;document.querySelector('#chtable .row-more').click()");c.wait("document.querySelector('.row-menu')")
                c.evaluate("document.querySelector('.row-menu .ch-delete').click()")
                assert c.evaluate('S.chapters.length')==24 and c.evaluate('S.chSel.size')==0
                c.evaluate("document.querySelector('#chtable .row-more').click()");c.wait("document.querySelector('.row-menu')")
                c.evaluate("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}))");c.wait("!document.querySelector('.row-menu')")
                # 3 nhóm thay cho 9 tab; tab con theo nhóm.
                assert c.evaluate("[...document.querySelectorAll('.studio-group')].map(b=>b.dataset.group).join()")=='content,quality,setup'
                c.evaluate("document.querySelector('[data-group=quality]').click()");c.wait("S.tab==='glossary' && document.querySelector('.studio-subtabs [data-tab=characters]')")
                c.evaluate("document.querySelector('[data-group=content]').click()");c.wait("S.tab==='chapters'")
                c.evaluate("switchWorkspace('read')");c.wait("S.workspace==='read'")
                assert c.evaluate("!document.querySelector('.row-more, .ch-delete') && rowMoreButton(S.chapters[0])===''")
                print('PASS studio: 3 groups + subtabs, floating row menu (fixed, Escape), delete with confirm/cancel, hidden in read mode')
            except Exception:
                if c:
                    try:
                        (ROOT/'.pytest_cache'/'characters-failure.png').write_bytes(base64.b64decode(c.call('Page.captureScreenshot')['data']))
                        print('UI failure:',c.evaluate("({book:S.cur?.id,tab:S.tab,chapter:S.chapter?.id,ws:S.workspace})"))
                    except Exception:pass
                log.flush();print((folder/'server.log').read_text(encoding='utf8',errors='replace')[-1500:]);raise
            finally:
                if browser:stop(browser)
                if server:stop(server)


if __name__=='__main__':main()
