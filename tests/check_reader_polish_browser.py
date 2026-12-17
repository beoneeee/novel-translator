"""Reader phase 1, isolated fixtures/Chrome/server; never reads .env or production data."""
import base64
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from PIL import Image
from check_pwa_browser import CDP, ROOT, http, port
from check_manga_browser import stop


BOOTSTRAP = r'''
import io
import uvicorn
from PIL import Image
from app.main import app,store
from app.models import SeriesConfig,Chapter,Paragraph,GlossaryEntry,Character,ReadingState,Bookmark
for sid,color in [('paper-light','white'),('paper-dark','black')]:
    cfg=store.create_series(SeriesConfig(id=sid,title='Thư viện ánh sáng' if color=='white' else 'Thư viện bóng đêm',provider='mock',description='Một câu chuyện dùng để kiểm tra giao diện. <script>public synopsis</script>',context_notes='PRIVATE_CONTEXT_NEVER_READER',style_prompt='PRIVATE_STYLE_NEVER_READER',genre='Phiêu lưu'))
    image=io.BytesIO();Image.new('RGB',(220,330),color).save(image,format='PNG')
    cfg.cover=store.save_image(sid,image.getvalue(),'.png');store.save_series(cfg)
    if color=='white':
        terms=[GlossaryEntry(source='Term '+str(i),target=f'Thuật Ngữ {i:03}',locked=True,note='Nghĩa của thuật ngữ') for i in range(200)]
        terms.extend([GlossaryEntry(source='Garden',target='Silver Garden',locked=True,note='<img src=x onerror=alert(1)>'),GlossaryEntry(source='Silver',target='Silver',locked=True),GlossaryEntry(source='amp',target='amp',locked=True),GlossaryEntry(source='unsafe',target='<script>alert(2)</script>',locked=True),GlossaryEntry(source='unapproved',target='Chưa Chốt',locked=False)])
        store.add_glossary(sid,terms)
        store.save_characters(sid,[Character(id='geralt-short',name_src='Geralt'),Character(id='geralt-full',name_src='Geralt Valentine',description='Ghi chú A'),Character(name_src='Radiance',name_vi='Ánh',aliases=['Nữ Vương Ánh'],gender='Nữ',faction='Vương quốc Ánh Sáng',description='Một nhân vật giả để kiểm tra tra cứu.',address='Tự xưng tôi, gọi đối phương là bạn.',first_ch=2)])
    for number in range(1,421 if color=='white' else 3):
        text=['Ánh bước vào Silver Garden. Ánh nhìn Silver Garden và Silver. BÁnh và b\u0301Ánh không phải tên. ánh viết thường. &. Chưa Chốt. <script>alert(2)</script> Nữ Vương Ánh.']
        if number==210:
            text.extend([f'Thuật Ngữ {i%200:03}. Ánh đi qua khu vườn trong buổi sớm, dừng lại nhìn những chiếc lá và lắng nghe câu chuyện. '*2 for i in range(299)])
        store.save_chapter(sid,Chapter(id=f'{number:04}',number=number,title_src='Radiance and Silver Garden',title_vi=f'Chương {number}: Ánh và Silver Garden',status='done',paragraphs=[Paragraph(src='Fixture original '+str(i),vi=t.replace('b\\u0301','b\u0301')) for i,t in enumerate(text)]))
    store.save_reading(sid,ReadingState(last={'sid':sid,'cid':'0210' if color=='white' else '0001','para':0,'at':1},bookmark=Bookmark(cid='0209' if color=='white' else '0001',para=1)))
store.create_series(SeriesConfig(id='paper-empty',title='Truyện chưa có bìa',provider='mock'))
uvicorn.run(app,host='127.0.0.1',port=PORT)
'''


def main():
    chrome=next(p for p in [r'C:\Program Files\Google\Chrome\Application\chrome.exe',r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'] if Path(p).exists())
    with tempfile.TemporaryDirectory(prefix='nt-reader-polish-') as temporary:
        folder=Path(temporary)
        for name in ('app','static'):shutil.copytree(ROOT/name,folder/name,ignore=shutil.ignore_patterns('__pycache__'))
        app_port,debug_port=port(),port();origin=f'http://127.0.0.1:{app_port}'
        environment={**os.environ,'NT_DATA_DIR':str(folder/'data'),'NT_SKIP_DOTENV':'1'}
        for provider in ('GEMINI','ANTHROPIC','OPENAI','COMPAT'):
            for suffix in ('_API_KEY','_API_KEYS'):environment[provider+suffix]=''
        script=folder/'serve.py';script.write_text(BOOTSTRAP.replace('port=PORT','port='+str(app_port)),encoding='utf8')
        server=browser=None;c=None
        with (folder/'server.log').open('w',encoding='utf8') as log:
            try:
                server=subprocess.Popen([sys.executable,str(script)],cwd=folder,env=environment,stdout=log,stderr=log)
                for _ in range(200):
                    try:http(origin+'/api/meta');break
                    except OSError:time.sleep(.1)
                else:raise AssertionError('Fixture server failed to start')
                browser=subprocess.Popen([chrome,'--headless=new','--disable-gpu','--no-first-run',f'--user-data-dir={folder/"profile"}',f'--remote-debugging-port={debug_port}',origin+'/?workspace=read&section=novel'],stdout=log,stderr=log)
                for _ in range(100):
                    try:tab=next(t for t in http(f'http://127.0.0.1:{debug_port}/json/list') if t['type']=='page');break
                    except (OSError,StopIteration):time.sleep(.1)
                c=CDP(tab['webSocketDebuggerUrl']);c.call('Network.enable')
                def viewport(width,height=1000):c.call('Emulation.setDeviceMetricsOverride',{'width':width,'height':height,'deviceScaleFactor':1,'mobile':width<761})
                def key(value,shift=False):
                    codes={'Enter':13,'Escape':27,'Tab':9,'ArrowRight':39}
                    for event in ('keyDown','keyUp'):
                        params={'type':event,'key':value,'code':value,'windowsVirtualKeyCode':codes[value],'modifiers':8 if shift else 0}
                        if event=='keyDown' and value=='Enter':params['text']='\r'
                        c.call('Input.dispatchKeyEvent',params)
                def shot(name):
                    c.evaluate('document.fonts.ready.then(()=>Promise.all(document.getAnimations().map(a=>a.finished.catch(()=>{}))))')
                    assert c.evaluate('document.documentElement.scrollWidth<=innerWidth'),name
                    output=ROOT/'.pytest_cache'/('reader-polish-'+name+'.png');output.write_bytes(base64.b64decode(c.call('Page.captureScreenshot')['data']))
                    print('Screenshot:',output)
                def contrast(selector,background=None):
                    return c.evaluate("""(()=>{const a=getComputedStyle(document.querySelector(SELECTOR)),b=getComputedStyle(document.querySelector(BACKGROUND)),canvas=document.createElement('canvas');canvas.width=canvas.height=1;const x=canvas.getContext('2d');const l=color=>{x.clearRect(0,0,1,1);x.fillStyle=color;x.fillRect(0,0,1,1);const v=[...x.getImageData(0,0,1,1).data].slice(0,3).map(v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4});return v[0]*.2126+v[1]*.7152+v[2]*.0722};const p=l(a.color),q=l(b.backgroundColor);return (Math.max(p,q)+.05)/(Math.min(p,q)+.05)})()""".replace('SELECTOR',json.dumps(selector)).replace('BACKGROUND',json.dumps(background or selector)))
                viewport(1440)
                c.wait("typeof S!=='undefined' && S.meta && document.querySelectorAll('.nt-book-card').length===3 && navigator.serviceWorker.controller")
                c.evaluate("window.__readerErrors=[];window.addEventListener('error',e=>__readerErrors.push(e.message));")
                assert c.evaluate("getComputedStyle(document.querySelector('.nt-header-logo')).display==='none'")
                # Real library selection uses a named cover transition; reduced motion bypasses it.
                c.evaluate("window.__vt=0;window.__startVT=document.startViewTransition?.bind(document);if(__startVT)document.startViewTransition=callback=>{__vt++;return __startVT(callback)}")
                c.evaluate("[...document.querySelectorAll('.nt-book-open')].find(e=>e.textContent.includes('Thư viện ánh sáng')).click()")
                c.wait("S.cur?.id==='paper-light' && document.querySelector('.reader-hero-backdrop') && document.querySelectorAll('.reader-chapter-row').length===420")
                assert c.evaluate("!window.__startVT || __vt===1")
                assert c.evaluate("document.querySelector('.reader-book-mark').style.viewTransitionName.includes('nt-cover-')")
                assert c.evaluate("getComputedStyle(document.querySelector('.reader-toc-panel')).position==='sticky'")
                assert c.evaluate("document.querySelector('.reader-toc-panel').getBoundingClientRect().left>document.querySelector('.reader-hero').getBoundingClientRect().right")
                c.wait("document.querySelector('.reader-chapter-list').scrollTop>0")
                assert c.evaluate("document.querySelectorAll('.reader-chapter-row.is-read').length===209 && document.querySelector('.reader-chapter-row.is-current').dataset.chapterId==='0210'")
                assert c.evaluate("!!document.querySelector('[data-chapter-id=\"0209\"] .chapter-state i')")
                assert c.evaluate("document.querySelectorAll('.reader-character-cards article').length===3 && !!document.querySelector('[data-reader-tab=about]')")
                assert c.evaluate("!document.querySelector('.reader-series').textContent.includes('PRIVATE_') && document.querySelector('.reader-description').textContent.includes('<script>public synopsis</script>') && !document.querySelector('.reader-description script')")
                c.evaluate('reverseReaderChapters()')
                assert c.evaluate("document.querySelector('.reader-chapter-row').dataset.chapterId==='0420' && S.chapters[0].id==='0001'")
                c.evaluate("filterReaderChapters('missing');scrollReaderCurrent(true)")
                assert c.evaluate("!document.querySelector('.reader-chapter-row.is-current').hidden")
                shot('hero-light-1440')
                # Composite actual blurred hero pixels with its ink; test white and black covers in both themes.
                for theme in ('light','dark'):
                    c.evaluate(f"setPref('theme',{json.dumps(theme)})")
                    for sid in ('paper-light','paper-dark'):
                        c.evaluate(f'openSeries({json.dumps(sid)})');c.wait(f"S.cur?.id==={json.dumps(sid)} && document.querySelector('.reader-hero')")
                        c.evaluate('document.fonts.ready.then(()=>Promise.all(document.getAnimations().map(a=>a.finished.catch(()=>{}))))')
                        point=c.evaluate("(()=>{const h=document.querySelector('.reader-hero').getBoundingClientRect(),r=document.querySelector('.reader-hero-copy').getBoundingClientRect();return {x:Math.round(r.left+r.width/2),y:Math.round(h.top+12)}})()")
                        picture=Image.open(io.BytesIO(base64.b64decode(c.call('Page.captureScreenshot')['data']))).convert('RGB')
                        background=picture.getpixel((point['x'],point['y']))
                        foreground=c.evaluate("(()=>{const c=document.createElement('canvas');c.width=c.height=1;const x=c.getContext('2d');x.fillStyle=getComputedStyle(document.querySelector('.reader-hero-copy')).color;x.fillRect(0,0,1,1);return [...x.getImageData(0,0,1,1).data].slice(0,3)})()")
                        def luminance(rgb):
                            v=[x/255/12.92 if x/255<=.04045 else ((x/255+.055)/1.055)**2.4 for x in rgb]
                            return v[0]*.2126+v[1]*.7152+v[2]*.0722
                        a,b=luminance(foreground),luminance(background)
                        assert (max(a,b)+.05)/(min(a,b)+.05)>=4.5,(theme,sid,foreground,background)
                shot('hero-dark-1440')
                c.evaluate("openSeries('paper-empty')");c.wait("S.cur?.id==='paper-empty' && document.querySelector('.hero-fallback')")
                assert not c.evaluate("document.querySelector('.reader-hero-backdrop, [data-reader-tab=about]')")
                c.evaluate("openSeries('paper-light')");c.wait("S.cur?.id==='paper-light' && document.querySelector('.reader-hero')")
                c.evaluate("openChapter('0210')");c.wait("document.querySelector('.reading .term-link')")
                names=c.evaluate("[...document.querySelectorAll('.reading .term-link')].map(e=>e.textContent)")
                assert names.count('Ánh')==1 and names.count('Silver Garden')==1 and names.count('Silver')==1 and names.count('Nữ Vương Ánh')==1,names[:12]
                assert 'Chưa Chốt' not in names and 'amp' not in names
                assert c.evaluate("readerTermFormatter()('BÁnh b\\u0301Ánh ánh').includes('term-link')===false")
                assert c.evaluate("!document.querySelector('.reading h3 .term-link, .reading a .term-link, .reading script') && document.querySelector('.reading').textContent.includes('<script>alert(2)</script>')")
                c.evaluate("document.querySelector('.term-link').focus()")
                assert c.evaluate("document.querySelector('.term-link').getBoundingClientRect().height>=44 && getComputedStyle(document.querySelector('.term-link')).fontSize===getComputedStyle(document.querySelector('.reading p')).fontSize")
                key('Enter');c.wait("document.querySelector('#term-popover')")
                assert c.evaluate("document.querySelector('#term-popover').textContent.includes('Vương quốc Ánh Sáng') && document.querySelector('#term-popover').textContent.includes('Tự xưng tôi') && document.querySelector('#term-popover').textContent.includes('chương 2')")
                key('ArrowRight');assert c.evaluate("S.chapter.id==='0210' && !!document.querySelector('#term-popover')")
                key('Tab');assert c.evaluate("document.querySelector('#term-popover').contains(document.activeElement)")
                key('Escape');c.wait("!document.querySelector('#term-popover') && document.activeElement.matches('.term-link')")
                c.evaluate("[...document.querySelectorAll('.term-link')].find(e=>e.textContent==='Silver Garden').click()")
                assert c.evaluate("!!document.querySelector('#term-popover') && !document.querySelector('#term-popover img') && document.querySelector('#term-popover').textContent.includes('<img')")
                c.evaluate("document.querySelector('.reading h3').click()")
                assert not c.evaluate("document.querySelector('#term-popover')")
                c.evaluate('togglePrefs(true)');c.wait("document.querySelector('#pref-terms')")
                c.evaluate("document.querySelector('#pref-terms').click()")
                assert c.evaluate("!S.prefs.terms && !document.querySelector('.term-link') && JSON.parse(localStorage.getItem('nt.prefs')).terms===false")
                c.evaluate("document.querySelector('#pref-terms').click();togglePrefs(false)")
                assert c.evaluate("!!document.querySelector('.term-link')")
                bench=c.evaluate("(()=>{const text=Array.from({length:300},(_,i)=>`Thuật Ngữ ${String(i%200).padStart(3,'0')}. Ánh và Silver Garden đi qua khu vườn.`);readerTermCache=null;let start=performance.now(),format=readerTermFormatter();text.map(format);const cold=performance.now()-start;start=performance.now();format=readerTermFormatter();text.map(format);return {cold,ms:performance.now()-start}})()")
                assert bench['ms']<30,bench
                print('PASS matcher 300 paragraphs / 200 terms:',bench)
                assert c.evaluate("(()=>{const before=S.cur.content_type;S.cur.content_type='manga';const disabled=readerTermFormatter()('Ánh')==='Ánh';S.cur.content_type=before;return disabled})()")
                c.evaluate("switchWorkspace('translate').then(()=>openChapter('0210')).then(()=>setChMode('edit'))")
                c.wait("S.chMode==='edit' && document.querySelector('#rows textarea')")
                assert not c.evaluate("document.querySelector('.term-link')")
                c.evaluate("closeChapter()");c.wait("!S.chapter && document.querySelector('.studio-nav [data-group=setup]')")
                c.evaluate("setTab('info')");c.wait("document.querySelector('#s-description')")
                assert c.evaluate("document.querySelector('#s-description').value.includes('public synopsis')")
                c.evaluate("setTab('characters')");c.wait("document.querySelector('.duplicate-suggestions')")
                assert c.evaluate("document.querySelector('.duplicate-suggestions').textContent.includes('Geralt')")
                c.evaluate("document.querySelector('.duplicate-suggestions button.ghost').click()")
                c.wait("!document.querySelector('.duplicate-suggestions')")
                assert http(origin+'/api/series/paper-light/characters/duplicates')==[]
                c.evaluate("switchWorkspace('read').then(()=>openChapter('0210'))")
                c.wait("S.chMode==='read' && document.querySelector('.term-link')")
                # Drawer focus trap, current marker, read states, bookmark, search, progress transforms.
                c.evaluate("document.querySelector('[aria-controls=toc]').focus();toggleToc(true)")
                c.wait("document.querySelector('#toc:not([hidden]) .cur')")
                assert c.evaluate("document.querySelectorAll('#toc .is-read').length===209 && getComputedStyle(document.querySelector('#toc')).right==='0px' && document.querySelector('.toc-list').scrollTop>0")
                c.evaluate("document.querySelector('.toc-foot button').focus()")
                key('Tab');assert c.evaluate("document.activeElement.matches('.toc-x')")
                key('Tab',True);assert c.evaluate("document.activeElement.matches('.toc-foot button')")
                c.evaluate("filterToc('Chương 210:')")
                assert c.evaluate("[...document.querySelectorAll('.toc-list li')].filter(e=>!e.hidden).length===1")
                shot('toc-dark-1440')
                key('Escape');c.wait("document.querySelector('#toc').hidden && document.activeElement.getAttribute('aria-controls')==='toc'")
                c.evaluate("const s=scroller();s.scrollTop=(s.scrollHeight-s.clientHeight)/2;onReadScroll()")
                c.wait("+document.querySelector('#read-progress').style.transform.match(/scaleX\\(([^)]+)/)[1]>.1")
                assert c.evaluate("getComputedStyle(document.querySelector('#read-progress')).height==='2px' && +document.querySelector('#read-progress').style.transform.match(/scaleX\(([^)]+)/)[1]>.1")
                viewport(375,812);c.evaluate("scrollToPara(1,{instant:true,focus:false,flash:false})")
                c.evaluate("document.querySelector('.term-link').click()")
                c.wait("document.querySelector('#term-popover').getBoundingClientRect().right<=innerWidth && Math.abs(document.querySelector('#term-popover').getBoundingClientRect().bottom-innerHeight)<2")
                shot('term-dark-375');key('Escape')
                c.evaluate('toggleToc(true)');c.wait("document.querySelector('#toc:not([hidden])')")
                shot('toc-dark-375');key('Escape');c.wait("document.querySelector('#toc').hidden")
                c.evaluate("setPref('size',26);setPref('ui','lg')");shot('reader-large-dark-375')
                c.evaluate('closeChapter()');c.wait("document.querySelector('.reader-hero')")
                c.evaluate("setReaderSeriesTab('about')")
                assert c.evaluate("getComputedStyle(document.querySelector('#reader-about')).display!=='none' && getComputedStyle(document.querySelector('#reader-toc')).display==='none'")
                shot('hero-dark-375')
                assert c.evaluate("getComputedStyle(document.querySelector('.nt-header-logo')).display!=='none' && document.querySelector('.nt-read-trigger .nt-mobile-label').textContent==='Đọc · Light Novel'")
                assert c.evaluate("[...document.querySelectorAll('.nt-mode')].every(e=>e.scrollWidth<=e.clientWidth+1)")
                c.evaluate("setPref('theme','light');setReaderSeriesTab('toc')");shot('hero-light-375')
                c.call('Emulation.setEmulatedMedia',{'features':[{'name':'prefers-reduced-motion','value':'reduce'}]})
                c.evaluate('goHome()');c.wait("document.querySelector('.nt-book-open')")
                before=c.evaluate('window.__vt')
                c.evaluate("[...document.querySelectorAll('.nt-book-open')].find(e=>e.textContent.includes('Thư viện ánh sáng')).click()")
                c.wait("document.querySelector('.reader-hero')")
                assert c.evaluate('window.__vt')==before
                # Cache glossary-only changes even when no chapter changed; old packs without references degrade quietly.
                c.wait('!desktopSaving && !NTOffline.busy',60)
                c.evaluate("NTOffline.download('paper-light')")
                g=http(origin+'/api/series/paper-light/glossary')[0];g['note']='Ghi chú mới trong gói offline'
                http(origin+'/api/series/paper-light/glossary/'+g['id'],g,method='PUT')
                c.evaluate("NTOffline.download('paper-light')")
                assert c.evaluate("caches.open(NTOffline.index()['paper-light'].cache).then(cache=>cache.match('/api/series/paper-light/glossary')).then(r=>r.json()).then(items=>items[0].note==='Ghi chú mới trong gói offline')")
                stop(server);server=None;c.offline(True);c.reload()
                c.wait("typeof S!=='undefined' && S.meta && NTOffline.offline && document.querySelector('.nt-book-open')",45)
                c.evaluate("openSeries('paper-light').then(()=>openChapter('0210'))")
                c.wait("document.querySelector('.term-link') && S.chars.length===3 && S.glossary.length>200")
                assert c.evaluate("S.cur.description.includes('public synopsis') && !readerSeriesHtml().includes('PRIVATE_')")
                c.evaluate("document.querySelector('.term-link').click()")
                assert c.evaluate("document.querySelector('#term-popover').textContent.includes('Vương quốc Ánh Sáng')")
                shot('offline-375');key('Escape')
                c.evaluate("caches.open(NTOffline.index()['paper-light'].cache).then(cache=>Promise.all(['/glossary','/characters'].map(t=>cache.delete('/api/series/paper-light'+t))))")
                c.evaluate("closeChapter()")
                c.wait("S.chars.length===0 && S.glossary.length===0 && document.querySelector('.reader-hero')")
                c.evaluate("openChapter('0210')");c.wait("document.querySelector('.reading')")
                assert not c.evaluate("document.querySelector('.term-link')")
                print('PASS reader phase 1: escaped Unicode matching, popover/prefs/performance/offline, hero/toc/420 chapters, drawer/focus/progress, mobile/large text/themes/reduced motion/transitions')
            except Exception:
                if c:
                    try:
                        (ROOT/'.pytest_cache'/'reader-polish-failure.png').write_bytes(base64.b64decode(c.call('Page.captureScreenshot')['data']))
                        print('UI failure:',json.dumps(c.evaluate("({errors:window.__readerErrors,focus:document.activeElement?.outerHTML,chapter:S.chapter?.id,term:document.querySelector('.term-link')?.outerHTML})")))
                    except Exception:pass
                log.flush();print((folder/'server.log').read_text(encoding='utf8',errors='replace')[-1800:]);raise
            finally:
                if browser:stop(browser)
                if server:stop(server)


if __name__=='__main__':main()
