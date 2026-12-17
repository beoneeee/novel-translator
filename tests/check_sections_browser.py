"""Hai khu truyện: Chrome/profile/server/dữ liệu giả riêng, không đọc .env hoặc truyện thật."""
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
import httpx
from PIL import Image
from check_pwa_browser import CDP,http,port,ROOT
from check_manga_browser import stop


def wait_job(origin,job):
    for _ in range(200):
        result=http(origin+'/api/jobs/'+job['id'])
        if result['status'] not in ('queued','running'):
            assert result['status']=='done',result
            return
        time.sleep(.05)
    raise AssertionError('Fixture job timeout')


def main():
    chrome=next(p for p in [r'C:\Program Files\Google\Chrome\Application\chrome.exe',r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'] if Path(p).exists())
    with tempfile.TemporaryDirectory(prefix='nt-sections-') as tmp:
        folder=Path(tmp);shutil.copytree(ROOT/'app',folder/'app',ignore=shutil.ignore_patterns('__pycache__'));shutil.copytree(ROOT/'static',folder/'static')
        app_port,debug=port(),port();origin=f'http://127.0.0.1:{app_port}'
        env={**os.environ,'NT_SKIP_DOTENV':'1','NT_DATA_DIR':str(folder/'data')}
        server=browser=None
        with (folder/'log').open('w',encoding='utf8') as log:
            try:
                server=subprocess.Popen([sys.executable,'-m','uvicorn','app.main:app','--host','127.0.0.1','--port',str(app_port)],cwd=folder,env=env,stdout=log,stderr=log)
                for _ in range(100):
                    try:http(origin+'/api/meta');break
                    except OSError:time.sleep(.1)
                books=[]
                for title,kind in [('River Light Novel','novel'),('Hidden Light Novel','novel'),('Galaxy Manga','manga')]:
                    cfg=http(origin+'/api/series',{'title':title,'content_type':kind,'provider':'mock','use_summary':False,'detect_new_terms':False,'auto_repair_terms':False,'track_characters':False});books.append(cfg['id'])
                    if kind=='novel':http(origin+f'/api/series/{cfg["id"]}/chapters',{'number':1,'text':'Một câu chuyện giả để kiểm tra giao diện.','translated':True})
                a,b,manga=books
                image=io.BytesIO();Image.new('RGB',(400,600),'white').save(image,format='PNG')
                with httpx.Client(trust_env=False) as client:
                    r=client.post(origin+f'/api/series/{manga}/manga/import',files={'files':('1.png',image.getvalue(),'image/png')});r.raise_for_status()
                cid=r.json()['created'][0]
                wait_job(origin,http(origin+f'/api/series/{manga}/chapters/{cid}/manga/ocr',{}))
                wait_job(origin,http(origin+f'/api/series/{manga}/translate',{'chapter_ids':[cid]}))
                browser=subprocess.Popen([chrome,'--headless=new','--disable-gpu','--no-first-run',f'--user-data-dir={folder/"profile"}',f'--remote-debugging-port={debug}',origin+'/?workspace=read'],stdout=log,stderr=log)
                for _ in range(100):
                    try:tab=next(t for t in http(f'http://127.0.0.1:{debug}/json/list') if t['type']=='page');break
                    except (OSError,StopIteration):time.sleep(.1)
                c=CDP(tab['webSocketDebuggerUrl']);c.call('Network.enable');c.call('Emulation.setDeviceMetricsOverride',{'width':1440,'height':1000,'deviceScaleFactor':1,'mobile':False})
                c.wait("typeof S!=='undefined' && S.meta && document.querySelector('.nt-library') && navigator.serviceWorker.controller")
                def click(selector):
                    point=c.evaluate(f"(()=>{{const r=document.querySelector({json.dumps(selector)}).getBoundingClientRect();return {{x:r.x+r.width/2,y:r.y+r.height/2}}}})()")
                    c.call('Input.dispatchMouseEvent',{'type':'mouseMoved',**point})
                    c.call('Input.dispatchMouseEvent',{'type':'mousePressed','button':'left','clickCount':1,**point})
                    c.call('Input.dispatchMouseEvent',{'type':'mouseReleased','button':'left','clickCount':1,**point})
                def key(value):
                    codes={'Enter':13,' ':32,'Escape':27,'ArrowDown':40,'ArrowUp':38,'Home':36,'End':35}
                    params={'key':value,'windowsVirtualKeyCode':codes[value]}
                    if value==' ':params.update(code='Space',text=' ')
                    c.call('Input.dispatchKeyEvent',{'type':'keyDown',**params})
                    c.call('Input.dispatchKeyEvent',{'type':'keyUp','key':value,'windowsVirtualKeyCode':codes[value]})
                def menu():
                    click('.nt-translate-trigger')
                    c.wait("document.querySelector('.nt-translate-menu [role=menuitemradio]') && document.querySelector('.nt-translate-trigger').getAttribute('aria-expanded')==='true'")
                def studio(kind):
                    menu();click(f'[data-translate-section={kind}]')
                    c.wait(f"S.workspace==='translate' && S.section==='{kind}' && S.view==='home' && !S.cur && document.querySelector('.nt-studio-home') && !document.querySelector('.nt-translate-menu')")
                    assert not c.evaluate("document.querySelector('.nt-section-switch')")
                    label='Dịch' if c.evaluate('innerWidth<=760') else 'Dịch truyện'
                    assert c.evaluate("document.querySelector('.nt-translate-trigger').innerText").strip().replace('\n',' ')==label+' · '+('Manga' if kind=='manga' else 'Light Novel')
                def read_menu():
                    click('.nt-read-trigger')
                    c.wait("document.querySelector('.nt-read-menu [role=menuitemradio]') && document.querySelector('.nt-read-trigger').getAttribute('aria-expanded')==='true'")
                def reading(kind=None):
                    kind=kind or c.evaluate('S.section')
                    read_menu();click(f'[data-read-section={kind}]')
                    c.wait(f"S.workspace==='read' && S.section==='{kind}' && !S.cur && document.querySelector('.nt-reading-home') && !document.querySelector('.nt-read-menu')")
                    assert not c.evaluate("document.querySelector('.nt-section-switch')")
                    label='Đọc' if c.evaluate('innerWidth<=760') else 'Đọc truyện'
                    assert c.evaluate("document.querySelector('.nt-read-trigger').innerText").strip().replace('\n',' ')==label+' · '+('Manga' if kind=='manga' else 'Light Novel')
                def section(kind):
                    if c.evaluate("S.workspace==='translate'"):studio(kind)
                    else:reading(kind)
                def titles(selector):return c.evaluate(f'[...document.querySelectorAll({json.dumps(selector)})].map(e=>e.textContent.trim())')
                def wait_titles(expected,selector='.nt-book-title'):
                    js=f'JSON.stringify([...document.querySelectorAll({json.dumps(selector)})].map(e=>e.textContent.trim()))==={json.dumps(json.dumps(expected,ensure_ascii=False))}'
                    c.wait(js)
                def shot(name):
                    c.evaluate('document.fonts.ready.then(()=>Promise.all(document.getAnimations().map(a=>a.finished.catch(()=>{})))).then(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))))')
                    assert c.evaluate('document.documentElement.scrollWidth<=innerWidth'),name
                    output=ROOT/'.pytest_cache'/('sections-'+name+'.png');output.write_bytes(base64.b64decode(c.call('Page.captureScreenshot')['data']));print('Screenshot:',output)
                # Không còn công tắc khu riêng: cả Đọc và Dịch đều chọn khu qua menu trên header.
                assert c.evaluate("S.section==='novel' && !document.querySelector('.nt-section-switch')")
                read_menu()
                assert c.evaluate("[...document.querySelectorAll('.nt-read-menu [role=menuitemradio]')].map(e=>[e.dataset.readSection,e.getAttribute('aria-checked'),e.querySelector('.nt-section-count').textContent])")==[['novel','true','2'],['manga','false','1']]
                key('Escape');c.wait("!document.querySelector('.nt-read-menu') && S.workspace==='read'")
                assert set(titles('.nt-book-title'))=={'River Light Novel','Hidden Light Novel'}
                assert len(titles('.nt-recent-book'))==2
                # Clicking Translate only opens the menu; reading remains active until an item is chosen.
                menu()
                assert c.evaluate("S.workspace==='read' && !document.querySelector('.nt-section-switch') && document.querySelector('.nt-translate-trigger').getAttribute('aria-haspopup')==='menu' && document.querySelector('.nt-read-trigger').getAttribute('aria-haspopup')==='menu'")
                assert c.evaluate("[...document.querySelectorAll('[role=menuitemradio]')].map(e=>[e.dataset.translateSection,e.getAttribute('aria-checked'),e.querySelector('.nt-section-count').textContent])")==[['novel','true','2'],['manga','false','1']]
                assert c.evaluate("!!document.querySelector('[data-translate-section=novel] .lucide-book-open') && !!document.querySelector('[data-translate-section=manga] .lucide-images') && !!document.querySelector('[aria-checked=true] .lucide-check')")
                click('.nt-library-search');c.wait("!document.querySelector('.nt-translate-menu')")
                assert c.evaluate("S.workspace==='read' && document.querySelector('.nt-translate-trigger').getAttribute('aria-expanded')==='false'")
                studio('manga');assert len(titles('.nt-studio-row'))==1 and len(titles('.nt-recent-book'))==1
                studio('novel');assert len(titles('.nt-studio-row'))==2 and len(titles('.nt-recent-book'))==2
                reading('novel')
                # Real key events exercise Radix focus, arrow navigation, Enter/Space and Escape.
                c.evaluate("document.querySelector('.nt-translate-trigger').focus()")
                key('Enter');c.wait("document.querySelector('.nt-translate-menu')")
                key('Home');c.wait("document.activeElement.dataset.translateSection==='novel'")
                key('ArrowDown');c.wait("document.activeElement.dataset.translateSection==='manga'")
                key('ArrowUp');c.wait("document.activeElement.dataset.translateSection==='novel'")
                key('Escape');c.wait("!document.querySelector('.nt-translate-menu') && document.activeElement.matches('.nt-translate-trigger')")
                key(' ');c.wait("document.querySelector('.nt-translate-menu')")
                key('Home');c.wait("document.activeElement.dataset.translateSection==='novel'")
                key('ArrowDown');c.wait("document.activeElement.dataset.translateSection==='manga'")
                key('Enter')
                c.wait("S.workspace==='translate' && S.section==='manga' && document.querySelector('.nt-studio-home') && !document.querySelector('.nt-translate-menu')")
                assert not c.evaluate("document.querySelector('.nt-section-switch')")
                reading('manga');c.wait("document.querySelector('.nt-manga-grid')")
                section('manga');wait_titles(['Galaxy Manga']);assert len(titles('.nt-recent-book'))==1
                assert c.evaluate("!!document.querySelector('.nt-manga-grid') && document.querySelector('.nt-book-meta').textContent.includes('1/1 chương')")
                shot('manga-read-1440')
                section('novel')
                c.evaluate("S.libraryQuery='Galaxy';renderMain()")
                c.wait("document.querySelector('.nt-cross-results')?.textContent.includes('trong Manga')")
                c.evaluate("document.querySelector('.nt-cross-results').click()")
                c.wait("S.section==='manga' && document.querySelector('.nt-library-search input').value==='Galaxy'")
                wait_titles(['Galaxy Manga'])
                studio('manga')
                c.wait("document.querySelector('.nt-studio-row') && document.querySelector('[data-import=mangadex]')")
                assert len(titles('.nt-studio-row'))==1 and not c.evaluate("document.querySelector('[data-import=epub]')")
                for tool,selector in [('files','#mg-files'),('folder','#mf-folder'),('mangadex','.md-import'),('web','#wi-url')]:
                    c.evaluate(f"document.querySelector('[data-import={tool}]').click()")
                    c.wait(f"S.cur?.id==={json.dumps(manga)} && document.querySelector({json.dumps(selector)})")
                    assert not c.evaluate("document.querySelector('#e-file')")
                    assert c.evaluate(f"!document.querySelector('#add-panel').hidden && S.addTab==={json.dumps(tool)} && !document.querySelector('[data-pane={tool}]').hidden")
                    c.evaluate('goHome()');c.wait("document.querySelector('[data-import=files]')")
                section('novel');assert len(titles('.nt-studio-row'))==2
                assert c.evaluate("!!document.querySelector('[data-import=epub]') && !document.querySelector('[data-import=mangadex]')")
                c.evaluate("document.querySelector('[data-import=epub]').click()")
                c.wait("document.querySelector('#section-import-dialog').open")
                assert len(titles('#section-import-dialog .section-import-books button'))==2
                c.evaluate(f"chooseImportTool({json.dumps(a)},'epub')")
                c.wait("S.cur?.id==="+json.dumps(a)+" && S.addTab==='epub' && !document.querySelector('[data-pane=epub]').hidden")
                assert not c.evaluate("document.querySelector('#mg-files')")
                c.evaluate('goHome()');c.wait("document.querySelector('.nt-library')")
                c.evaluate('cmdkOpen()');c.wait("document.querySelector('#cmdk-list .cmdk-item')")
                assert c.evaluate("cmdkSource().filter(it=>it.group==='Bộ truyện').map(it=>it.hint).join()")=='Light Novel,Light Novel,Manga'
                c.evaluate("cmdkFilter('Galaxy')");c.evaluate('cmdkRun(0)')
                c.wait(f"S.cur?.id==={json.dumps(manga)} && S.section==='manga'")
                # Re-selecting the current section from a book still goes to the studio overview.
                studio('manga');c.reload()
                c.wait("typeof S!=='undefined' && S.meta && document.querySelector('.nt-library') && S.section==='manga'")
                assert c.evaluate("localStorage.getItem('nt.section')==='manga' && new URL(location.href).searchParams.get('section')==='manga'")
                c.call('Page.navigate',{'url':origin+f'/?workspace=read&section=novel&series={manga}'})
                c.wait(f"typeof S!=='undefined' && S.cur?.id==={json.dumps(manga)} && S.section==='manga' && document.querySelector('.reader-series')")
                c.evaluate('goHome()');c.wait("document.querySelector('.nt-library')")
                c.call('Page.navigate',{'url':origin+'/?workspace=read&section=bad'})
                c.wait("typeof S!=='undefined' && S.meta && S.section==='novel' && document.querySelector('.nt-library')")
                c.call('Page.navigate',{'url':origin+'/?workspace=read&section=manga'})
                c.wait("typeof S!=='undefined' && S.meta && S.section==='manga' && document.querySelector('.nt-manga-grid')")
                c.evaluate("switchWorkspace('translate');setSection('manga')")
                c.wait("document.querySelector('[data-import=files]')")
                c.evaluate('showNew()');c.wait("document.querySelector('#n-title')")
                assert c.evaluate("!document.querySelector('#n-type') && document.querySelector('#n-manga') && document.querySelector('#n-section').textContent.includes('Manga')")
                c.evaluate("newInSection('novel')");c.wait("document.querySelector('#n-section')?.textContent.includes('Light Novel')")
                assert not c.evaluate("document.querySelector('#n-manga')")
                c.evaluate("newInSection('manga')");c.wait("document.querySelector('#n-manga')")
                c.evaluate("$('#n-title').value='Created Manga';$('#n-provider').value='mock';createSeries()")
                c.wait("S.cur?.title==='Created Manga' && document.querySelector('#mg-files')")
                created=c.evaluate('S.cur.id');assert http(origin+'/api/series/'+created)['content_type']=='manga'
                c.evaluate("setTab('settings')");c.wait("document.querySelector('#change-series-type')")
                assert not c.evaluate("document.querySelector('#change-series-type').disabled")
                c.evaluate('window.confirm=()=>true;changeSeriesType()')
                c.wait("S.cur?.content_type==='novel' && S.section==='novel'")
                c.wait(f"!desktopSaving && NTOffline.index()[{json.dumps(created)}]?.series.content_type==='novel'")
                assert http(origin+'/api/series/'+created)['content_type']=='novel'
                c.evaluate(f"openSeries({json.dumps(a)},'info')");c.wait("document.querySelector('#change-series-type')?.disabled")
                c.evaluate('goHome()');c.wait("document.querySelector('.nt-library')");shot('novel-studio-1440')
                c.evaluate("switchWorkspace('read');setSection('manga');goHome()")
                c.call('Emulation.setDeviceMetricsOverride',{'width':375,'height':812,'deviceScaleFactor':1,'mobile':True})
                c.wait("document.querySelector('.nt-manga-grid')")
                assert c.evaluate("[...document.querySelectorAll('.nt-workspace-switch .nt-mode')].every(b=>b.getBoundingClientRect().height>=44)")
                shot('manga-read-375')
                c.evaluate("setPref('theme','dark')");shot('manga-dark-375')
                assert c.evaluate("getComputedStyle(document.querySelector('#app-header .nt-workspace-switch .is-active')).color !== getComputedStyle(document.querySelector('#app-header .nt-workspace-switch')).backgroundColor")
                contrast=c.evaluate("(()=>{const b=document.querySelector('#app-header .nt-workspace-switch .is-active'),s=getComputedStyle(b),c=document.createElement('canvas');c.width=c.height=1;const x=c.getContext('2d');const l=color=>{x.fillStyle=color;x.fillRect(0,0,1,1);const a=[...x.getImageData(0,0,1,1).data].slice(0,3).map(v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4});return a[0]*.2126+a[1]*.7152+a[2]*.0722};const a=l(s.color),d=l(s.backgroundColor);return (Math.max(a,d)+.05)/(Math.min(a,d)+.05)})()")
                assert contrast>=4.5,('Dark section button contrast',contrast)
                menu()
                assert c.evaluate("(()=>{const r=document.querySelector('.nt-translate-menu').getBoundingClientRect();return r.left>=0 && r.right<=innerWidth && [...document.querySelectorAll('[role=menuitemradio]')].every(e=>e.getBoundingClientRect().height>=44)})()")
                shot('translate-menu-dark-375')
                menu_contrast=c.evaluate("(()=>{const item=document.querySelector('[role=menuitemradio][aria-checked=true]'),menu=document.querySelector('.nt-translate-menu'),c=document.createElement('canvas');c.width=c.height=1;const x=c.getContext('2d'),l=color=>{x.fillStyle=color;x.fillRect(0,0,1,1);const a=[...x.getImageData(0,0,1,1).data].slice(0,3).map(v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4});return a[0]*.2126+a[1]*.7152+a[2]*.0722};const a=l(getComputedStyle(item).color),b=l(getComputedStyle(menu).backgroundColor);return (Math.max(a,b)+.05)/(Math.min(a,b)+.05)})()")
                assert menu_contrast>=4.5,('Dark menu contrast',menu_contrast)
                click('[data-translate-section=manga]');c.wait("S.workspace==='translate' && document.querySelector('.nt-studio-home') && !document.querySelector('.nt-translate-menu')")
                assert not c.evaluate("document.querySelector('.nt-section-switch')")
                shot('manga-studio-dark-375')
                studio('novel');shot('novel-studio-dark-375')
                assert c.evaluate("(()=>{const buttons=[...document.querySelectorAll('.nt-workspace-switch .nt-mode')].map(e=>e.getBoundingClientRect());return buttons.every(r=>r.height>=44 && r.left>=0 && r.right<=innerWidth) && buttons[0].right<=buttons[1].left+1})()")
                c.evaluate("document.querySelector('.nt-translate-trigger').focus()")
                key('Enter');c.wait("document.querySelector('.nt-translate-menu')")
                key('Home');key('ArrowDown');c.wait("document.activeElement.dataset.translateSection==='manga'")
                key('Escape');c.wait("!document.querySelector('.nt-translate-menu')")
                reading('manga')
                section('manga')
                c.evaluate("setPref('theme','light')")
                for sid in books:c.evaluate(f'NTOffline.download({json.dumps(sid)})')
                c.wait('!NTOffline.busy && !desktopSaving')
                stop(server);c.offline(True);c.reload()
                c.wait("typeof S!=='undefined' && S.meta && NTOffline.offline && document.querySelector('.nt-manga-grid')",45)
                wait_titles(['Galaxy Manga'])
                section('novel');assert set(titles('.nt-book-title'))=={'River Light Novel','Hidden Light Novel','Created Manga'}
                shot('offline-novel-375')
                print('PASS sections: Radix read/translate menus, no duplicate switches, pointer/outside/keyboard/ARIA, counts, both workspaces/sidebar, cross-search, quick imports, Ctrl+K, deep links, creation/conversion, 375px/dark and cold offline')
            except Exception:
                if 'c' in locals():
                    try:
                        (ROOT/'.pytest_cache'/'sections-failure.png').write_bytes(base64.b64decode(c.call('Page.captureScreenshot')['data']))
                        print('UI failure state:',json.dumps(c.evaluate("({workspace:S.workspace,section:S.section,view:S.view,focus:document.activeElement?.outerHTML,menu:!!document.querySelector('.nt-translate-menu')})")))
                    except Exception:pass
                log.flush();print((folder/'log').read_text(encoding='utf8',errors='replace')[-3500:]);raise
            finally:
                if browser:stop(browser)
                if server:stop(server)


if __name__=='__main__':main()
