"""Later design stages: isolated data, mock chapters, private Chrome profile; never .env."""
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from PIL import Image
from check_pwa_browser import CDP,ROOT,http,port
from check_manga_browser import stop


def main():
    chrome=next(p for p in [r'C:\Program Files\Google\Chrome\Application\chrome.exe',r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'] if Path(p).exists())
    with tempfile.TemporaryDirectory(prefix='nt-reading-features-') as temporary:
        folder=Path(temporary)
        for name in ('app','static'):shutil.copytree(ROOT/name,folder/name,ignore=shutil.ignore_patterns('__pycache__'))
        app_port,debug=port(),port();origin=f'http://127.0.0.1:{app_port}'
        env={**os.environ,'NT_SKIP_DOTENV':'1','NT_DATA_DIR':str(folder/'data'),'PYTHONIOENCODING':'utf8'}
        for provider in ('GEMINI','ANTHROPIC','OPENAI','COMPAT'):
            for key in ('_API_KEY','_API_KEYS'):env[provider+key]=''
        server=browser=None;c=None
        with (folder/'log').open('w',encoding='utf8') as log:
            def start():
                process=subprocess.Popen([sys.executable,'-m','uvicorn','app.main:app','--host','127.0.0.1','--port',str(app_port)],cwd=folder,env=env,stdout=log,stderr=log)
                for _ in range(150):
                    try:http(origin+'/api/meta');return process
                    except OSError:time.sleep(.1)
                raise AssertionError('Fixture server failed')
            try:
                server=start();ids=[]
                for title,kind in [('Book A','novel'),('Book B','novel'),('Book C','novel'),('Manga D','manga')]:
                    b=http(origin+'/api/series',{'title':title,'content_type':kind,'provider':'mock','description':'Public description','context_notes':'PRIVATE_NO_READER'});ids.append(b['id'])
                    if kind=='novel':
                        for n in range(1,4):
                            text='Alpha walks through a quiet garden. Beta follows Alpha.\n\nA second paragraph for reading notes.'
                            if title=='Book C' and n==1:text='\n\n'.join('Paragraph '+str(i)+': '+('A long paragraph for actual scroll completion. '*10) for i in range(20))
                            http(origin+f'/api/series/{b["id"]}/chapters',{'number':n,'title':'Chapter '+str(n),'text':text,'translated':True})
                a,b,unused,manga=ids
                http(origin+f'/api/series/{a}/glossary',[{'source':'Alpha','target':'Alpha','locked':True,'kind':'name'}])
                http(origin+f'/api/series/{a}/reading',{'last':{'sid':a,'cid':'0002','number':2,'para':5,'total':10,'at':1}},method='PATCH')
                browser=subprocess.Popen([chrome,'--headless=new','--disable-gpu','--no-first-run',f'--user-data-dir={folder/"profile"}',f'--remote-debugging-port={debug}',origin+'/?workspace=read&section=novel'],stdout=log,stderr=log)
                for _ in range(100):
                    try:tab=next(t for t in http(f'http://127.0.0.1:{debug}/json/list') if t['type']=='page');break
                    except (OSError,StopIteration):time.sleep(.1)
                c=CDP(tab['webSocketDebuggerUrl']);c.call('Network.enable')
                def view(width,height=1000):c.call('Emulation.setDeviceMetricsOverride',{'width':width,'height':height,'deviceScaleFactor':1,'mobile':width<761})
                def shot(name):
                    c.evaluate('document.fonts.ready.then(()=>Promise.all(document.getAnimations().map(a=>a.finished.catch(()=>{}))))')
                    assert c.evaluate('document.documentElement.scrollWidth<=innerWidth'),name
                    (ROOT/'.pytest_cache').mkdir(exist_ok=True);path=ROOT/'.pytest_cache'/('desk-'+name+'.png');path.write_bytes(base64.b64decode(c.call('Page.captureScreenshot')['data']));print('Screenshot:',path)
                view(1260,900)
                c.wait("!!document.querySelector('.desk-strip [data-tool=shelf]')")
                c.evaluate("window.confirm=()=>true")
                def click(q):
                    c.wait("!!document.querySelector("+json.dumps(q)+")",8)
                    c.evaluate("document.querySelector("+json.dumps(q)+").click()")

                view(390,844)
                c.evaluate(f"openSeries({json.dumps(unused)})");c.evaluate("openChapter('0001')")
                c.wait("!!document.querySelector('.desk-mode')")
                c.evaluate("document.fonts.ready.then(()=>true)");time.sleep(.35);click('.desk-mode');time.sleep(.4)
                def page():
                    return c.evaluate("[document.querySelector('.desk-current').textContent,NTDesk.visible(), getPos(),rd().last.progress]")
                print('Novel initial:',page())
                for _ in range(4):click('.desk-next')
                time.sleep(.45);print('Novel after turns:',page());c.evaluate("NTOffline.flushReading()")
                c.evaluate("closeChapter()");c.wait("!S.chapter");c.evaluate("openChapter('0001')");time.sleep(.6)
                print('Novel after reopen:',page())
                c.evaluate("NTOffline.flushReading()"); print('persisted',http(origin+f'/api/series/{unused}/reading')['pos'])
                c.evaluate("closeChapter()");c.wait("!S.chapter");c.evaluate("openChapter('0001')");time.sleep(.55);print('Reopened twice',page())
                assert page()[0].startswith('5 /')
                c.evaluate("setPref('size',23)");time.sleep(.25)
                print('Larger',page())
                c.evaluate("setPref('size',18)");time.sleep(.25)
                assert page()[0].startswith('5 /'),page()
                click('.desk-focus-btn');time.sleep(.25);shot('focus')
                click('.desk-focus-btn');time.sleep(.25);assert page()[0].startswith('5 /'),page()
                click('.desk-mode')
                c.evaluate("closeChapter()");c.wait("!S.chapter")
                path=folder/'data'/'series'/manga
                (path/'images').mkdir(exist_ok=True);(path/'chapters').mkdir(exist_ok=True)
                pages=[]
                for i in range(4):
                    name=('%020x'%i)+'.png'
                    Image.new('RGB',(500,720),('pink','gray','white','gray')[i]).save(path/'images'/name)
                    pages.append(dict(image=name,width=500,height=720,ocr_done=True,bubbles=[dict(id='%010x'%(i+1),src='Hello',vi='Xin chào',box=[100,100,200,150])]))
                (path/'chapters/0001.json').write_text(json.dumps(dict(id='0001',number=1,kind='manga',pages=pages,status='done',paragraphs=[dict(src='Hello',vi='Xin chào',page=i,bubble=p['bubbles'][0]['id']) for i,p in enumerate(pages)])),encoding='utf8')
                c.evaluate(f"openSeries({json.dumps(manga)})");c.evaluate("openChapter('0001')")
                c.wait("document.querySelector('.manga-image')?.naturalWidth===500")

                c.evaluate("Manga.arrange('spread')");c.evaluate("Manga.go(1)");time.sleep(.6)
                print('Manga spread:',c.evaluate("[...document.querySelectorAll('.manga-stage')].map(el=>el.dataset.page)"),c.evaluate("[Manga.position(),rd().last.progress,getPos(),document.querySelector('.mg-toolbar button[aria-label=\"Trang sau\"]').disabled]"))
                assert c.evaluate("rd().last.progress===100 && Manga.position()===2")
                click('.mg-flip');assert c.evaluate("document.querySelector('.manga-stage').dataset.mode==='original'")
                click('.mg-flip');click('.mg-preview')
                c.wait("document.querySelectorAll('.mg-thumbs button').length===4")
                click('.mg-thumbs button');c.evaluate('Manga.toggleCover()')
                assert c.evaluate("document.querySelectorAll('.manga-stage').length===1")
                c.evaluate('Manga.go(1)');assert c.evaluate("Manga.position()===1")
                c.evaluate("Manga.toggleCover();Manga.arrange('single')")
                c.evaluate("document.querySelector('.manga-bubble').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))")
                c.wait("!!document.querySelector('.tq-quick footer button')")
                click('.tq-quick footer button');c.wait("!!document.querySelector('.tq-manual textarea')")
                c.evaluate("document.querySelector('.tq-manual textarea').value='Chào bạn!'")
                click('.tq-quick footer button');c.wait("!document.querySelector('.tq-quick') && S.chapter.paragraphs[0].vi==='Chào bạn!'")
                c.evaluate("TranslationReview.open('0001')");c.wait("!!document.querySelector('.tq-frame')")
                click('.tq-frame');c.wait("document.querySelector('.tq-art img')?.naturalWidth===500")
                click('.tq-popup .tq-dismiss');click('[data-act=close]')
                c.evaluate("Manga.arrange('vertical');Manga.go(-1)");time.sleep(.4)
                print('Vertical before/after close:',c.evaluate("document.querySelector('.mg-arrange').value"))
                c.evaluate("closeChapter()");c.wait("!S.chapter")
                c.evaluate("openChapter('0001')");time.sleep(.3)
                print('Vertical after reopen same:',c.evaluate("document.querySelector('.mg-arrange').value"))
                c.evaluate("closeChapter()");c.wait("!S.chapter")
                c.evaluate("switchWorkspace('translate')")
                c.evaluate(f"openSeries({json.dumps(unused)})")
                c.evaluate("setTab('warnings')")
                c.wait("!!document.querySelector('.tq-scan')")
                time.sleep(.45)
                assert c.evaluate("document.documentElement.scrollWidth<=document.documentElement.clientWidth+1")
                print('Mobile translate widths (view, body, main)',c.evaluate("[innerWidth,document.documentElement.scrollWidth, document.querySelector('#main').scrollWidth]"))
                c.evaluate("window.scrollTo(0,0)")
                backup=folder/'data'/'series'/unused/'chapters/0001.json'
                obj=json.loads(backup.read_bytes())
                for ix,p in enumerate(obj['paragraphs']):
                    p.update(src='“Where were you yesterday?” (Mia)',vi='“Hôm qua anh đã ở đâu?” (Mia)',edited=False)
                backup.write_text(json.dumps(obj),encoding='utf8')
                click('.tq-scan button')
                c.wait("!!document.querySelector('.tq-results .tq-all')")
                assert c.evaluate("document.querySelector('.tq-scan .ghost').textContent.includes('Bộ nhớ')")
                c.evaluate("TranslationReview.open('0001')")
                c.wait("!!document.querySelector('.tq-dialog article input')")
                click(".tq-dialog article input")
                def metrics():return c.evaluate("(()=>{const d=document.querySelector('.tq-dialog');return ['dialog','header','.tq-tools','.tq-scroll','article','footer'].map(q=>{const e=q==='dialog'?d:d.querySelector(q);return [q,e.clientWidth,e.scrollWidth,e.clientHeight,e.scrollHeight]})})()")
                print('Comparison 390',metrics())
                shot('audit-compare')
                view(360,640);time.sleep(.5);print('Comparison 360',metrics())
                shot('audit-small')
                assert c.evaluate("document.querySelector('.tq-scroll').clientHeight>=390")
                click('.tq-ai summary')
                assert c.evaluate("document.querySelector('[data-act=verify]').offsetWidth>0")
                click('.tq-ai summary')
                view(1366,768);time.sleep(.45);print('Comparison desktop',metrics())
                shot('audit-wide')
                assert c.evaluate("document.querySelector('[data-act=verify]').offsetWidth>0")
                c.evaluate("window.confirm=()=>true;let field=document.querySelector('.tq-change textarea');field.value='Hôm qua anh đã đi đâu?';field.dispatchEvent(new Event('input',{bubbles:true}))")
                c.wait("!!document.querySelector('.tq-diff ins')")
                click('[data-act=save]')
                c.wait("!!document.querySelector('[data-act=history]')")
                click('[data-act=history]')
                c.wait("!!document.querySelector('.tq-popup input')")
                click('.tq-popup input');click('.tq-merge')
                c.wait("!document.querySelector('.tq-popup')&&document.querySelector('.tq-status').textContent.includes('lấy lại')")
                assert c.evaluate("document.querySelector('.tq-pair').textContent.includes('(Mia)')")
                click('[data-act=close]')
                c.evaluate("openChapter('0001')")
                c.wait("!!document.querySelector('.reading p[data-i]')")
                c.evaluate("let r=document.createRange();r.selectNodeContents(document.querySelector('.reading p[data-i]'));getSelection().removeAllRanges();getSelection().addRange(r)")
                c.wait("!!document.querySelector('[data-annotation-create=compare]')")
                click('[data-annotation-create=compare]');click('.tq-quick footer button')
                c.wait("!!document.querySelector('.tq-manual textarea')")
                c.evaluate("document.querySelector('.tq-manual textarea').value='Tôi đây.'")
                click('.tq-quick footer button');c.wait("S.chapter.paragraphs[0].vi==='Tôi đây.'")
                c.evaluate("togglePrefs()");c.wait("!!document.querySelector('#desk-profile')")
                c.evaluate("document.querySelector('#desk-profile').value='night';NTDesk.profile(false)")
                assert c.evaluate("S.prefs.theme==='dark'")
                print('PASS accurate reading, font change, focus, spreads, quick edit, frame, quality, diff and merge')
            except Exception:
                if c:
                    try:(ROOT/'.pytest_cache'/'desk-failure.png').write_bytes(base64.b64decode(c.call('Page.captureScreenshot')['data']))
                    except Exception:pass
                log.flush();print((folder/'log').read_text(encoding='utf8',errors='replace')[-1300:]);raise
            finally:
                if browser:stop(browser)
                if server:stop(server)


if __name__=='__main__':main()
