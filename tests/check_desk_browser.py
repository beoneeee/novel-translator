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
                click('[data-tool=shelf]');click('.desk-book [data-tag]')
                c.evaluate("let f=document.querySelector('.desk-book form');f.querySelector('input').value='Cuối tuần, Kỳ ảo';f.requestSubmit()")
                c.wait("document.querySelectorAll('.desk-chip').length===2")
                click('[data-tabid=sync]');click('.desk-sync')
                c.wait("document.querySelector('.desk-panel [role=status]')?.textContent.includes('Đã đồng bộ')")
                click('[data-tabid=history]');c.wait("!!document.querySelector('.desk-result')")
                click('[data-tabid=usage]');c.wait("!!document.querySelector('.desk-limit')")
                click('[data-tabid=vault]');click('.desk-save')
                c.wait("!!document.querySelector('[data-restore]')")
                click('[data-restore]');c.wait("S.series.length===5")
                assert c.evaluate("S.series.filter(b=>b.title.includes('khôi phục')).length")==1
                click('.desk-window .tq-dismiss')
                print('PASS library, collections, history, sync, metrics, snapshot, restore copy')
                c.evaluate(f"openSeries({json.dumps(unused)})");c.evaluate("openChapter('0001')")
                c.wait("!!document.querySelector('.desk-mode')")
                click('.desk-mode')
                c.wait("document.querySelector('.reading').scrollWidth>document.querySelector('.reading').clientWidth*2")
                click('.desk-next')
                c.wait("document.querySelector('.desk-current').textContent.startsWith('2 /')")
                shot('book')
                click('.desk-search')
                c.evaluate("let input=document.querySelector('.desk-query');input.value='paragraph 12:';input.dispatchEvent(new Event('input'))")
                click('.desk-found button')
                c.wait("NTDesk.visible()>6")
                view(390,844);time.sleep(.6)
                assert c.evaluate("NTDesk.visible()>5")
                shot('mobile')
                click('.desk-mode');c.wait('!NTDesk.paged()')
                print('PASS text pagination, find, position after resize, scroll')
                path=folder/'data'/'series'/manga
                (path/'images').mkdir(exist_ok=True);(path/'chapters').mkdir(exist_ok=True)
                pages=[]
                for i in range(3):
                    name=('%020x'%i)+'.png'
                    Image.new('RGB',(500,720),('pink','gray','white')[i]).save(path/'images'/name)
                    pages.append(dict(image=name,width=500,height=720,ocr_done=True,bubbles=[dict(id='%010x'%(i+1),src='Hello',vi='Xin chào',box=[100,100,200,150])]))
                (path/'chapters/0001.json').write_text(json.dumps(dict(id='0001',number=1,kind='manga',pages=pages,status='done')),encoding='utf8')
                c.evaluate(f"openSeries({json.dumps(manga)})");c.evaluate("openChapter('0001')")
                c.wait("document.querySelector('.manga-image')?.naturalWidth===500")
                c.evaluate("Manga.arrange('spread')")
                c.wait("document.querySelectorAll('.mg-spread .manga-stage').length===2")
                c.evaluate('Manga.go(1)');c.wait('Manga.position()===2')
                c.evaluate("Manga.arrange('compare');Manga.zoomBy(25)")
                c.wait("document.querySelectorAll('.mg-spread .manga-image').length===2")
                assert c.evaluate("document.querySelectorAll('.mg-spread .manga-bubble').length===1")
                assert c.evaluate("document.querySelector('.mg-pages').scrollWidth>document.querySelector('.mg-pages').clientWidth")
                shot('compare')
                c.evaluate("Manga.zoomBy(0);Manga.arrange('vertical')")
                c.wait("document.querySelectorAll('.manga-stage').length===3")
                print('PASS spread, page advance, zoom, comparison, vertical')
            except Exception:
                if c:
                    try:(ROOT/'.pytest_cache'/'desk-failure.png').write_bytes(base64.b64decode(c.call('Page.captureScreenshot')['data']))
                    except Exception:pass
                log.flush();print((folder/'log').read_text(encoding='utf8',errors='replace')[-1300:]);raise
            finally:
                if browser:stop(browser)
                if server:stop(server)


if __name__=='__main__':main()
