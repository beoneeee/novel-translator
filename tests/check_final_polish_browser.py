"""Final polish A/B: synthetic novels only, isolated server/data/profile, no dotenv."""
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from check_pwa_browser import CDP, ROOT, http, port
from check_manga_browser import stop
from check_reader_polish_browser import BOOTSTRAP


def main():
    chrome=next(p for p in [r'C:\Program Files\Google\Chrome\Application\chrome.exe',r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'] if Path(p).exists())
    with tempfile.TemporaryDirectory(prefix='nt-final-polish-') as temporary:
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
                browser=subprocess.Popen([chrome,'--headless=new','--disable-gpu','--no-first-run',f'--user-data-dir={folder/"profile"}',f'--remote-debugging-port={debug}',origin+'/?workspace=read&section=novel'],stdout=log,stderr=log)
                for _ in range(100):
                    try:tab=next(t for t in http(f'http://127.0.0.1:{debug}/json/list') if t['type']=='page');break
                    except (OSError,StopIteration):time.sleep(.1)
                c=CDP(tab['webSocketDebuggerUrl']);c.call('Network.enable')
                def view(w,h=1000):c.call('Emulation.setDeviceMetricsOverride',{'width':w,'height':h,'deviceScaleFactor':1,'mobile':w<761})
                def shot(name):
                    c.evaluate('document.fonts.ready.then(()=>Promise.all(document.getAnimations().map(a=>a.finished.catch(()=>{}))))')
                    assert c.evaluate('document.documentElement.scrollWidth<=innerWidth')
                    path=ROOT/'.pytest_cache'/('final-polish-'+name+'.png');path.write_bytes(base64.b64decode(c.call('Page.captureScreenshot')['data']));print('Screenshot:',path)
                view(1440);c.wait("typeof S!=='undefined' && S.meta && document.querySelector('.nt-book-open')")
                c.evaluate("openSeries('paper-light')");c.wait("document.querySelectorAll('.reader-chapter-row').length===420")
                assert c.evaluate("(()=>{const a=document.querySelector('.reader-resume').getBoundingClientRect(),b=document.querySelector('.reader-notebook').getBoundingClientRect();return Math.abs(a.top-b.top)<2&&getComputedStyle(document.querySelector('.reader-toc-shortcut')).display==='none'&&document.querySelector('.reader-notebook').textContent.includes('Sổ tay')})()"),'A2/A3 hero actions'
                c.evaluate('scrollReaderCurrent()')
                assert c.evaluate("(()=>{const list=document.querySelector('.reader-chapter-list'),box=list.getBoundingClientRect(),rows=[...list.querySelectorAll('.reader-chapter-row')],first=rows.find(r=>r.getBoundingClientRect().bottom>box.top+list.clientTop+1);return first.getBoundingClientRect().top>=box.top-1})()"),'A6 full top row'
                shot('A-hero-1440')
                view(375,812);c.evaluate("openSeries('paper-empty')");c.wait("S.cur?.id==='paper-empty' && document.querySelector('.reader-detail-tabs')")
                assert c.evaluate("getComputedStyle(document.querySelector('.reader-detail-tabs')).display==='none'"),'A4 single tab hidden'
                c.evaluate("openSeries('paper-light')");c.wait("S.cur?.id==='paper-light' && document.querySelector('.reader-chapter-row.is-current')")
                assert c.evaluate("(()=>{const el=document.querySelector('.is-current .chapter-state'),r=el.getBoundingClientRect();return getComputedStyle(el).whiteSpace==='nowrap'&&r.height<24&&r.right<=375})()"),'A5 current label'
                shot('A-toc-dark-375')
                # Restore near the end: no completion from restoration or simply saving position.
                c.evaluate("openChapter('0210')");c.wait("document.querySelectorAll('.reading p').length===300 && novelReadingSession?.ready")
                c.evaluate("localStorage.removeItem('nt.activity.v1');(()=>{const s=scroller();s.scrollTop=(s.scrollHeight-s.clientHeight)*.96;onReadScroll();saveLast(295)})()")
                c.wait("novelReadingSession.top>0")
                assert c.evaluate('readerStats().chapters===0'),'A7 restoring does not complete'
                # A trusted wheel completes only after reading at least one screen in this session.
                c.call('Input.dispatchMouseEvent',{'type':'mouseWheel','x':180,'y':400,'deltaX':0,'deltaY':100000})
                c.wait('readerStats().chapters===1')
                c.evaluate("openChapter('0210')");c.wait('novelReadingSession?.ready')
                c.evaluate("localStorage.removeItem('nt.activity.v1');(()=>{const s=scroller();s.scrollTop=s.scrollHeight-812-20;onReadScroll()})()")
                c.call('Input.dispatchMouseEvent',{'type':'mouseWheel','x':180,'y':400,'deltaX':0,'deltaY':100})
                time.sleep(.3)
                assert c.evaluate('readerStats().chapters===0'),'A7 tiny scroll not enough'
                c.evaluate("switchWorkspace('translate').then(()=>closeChapter()).then(()=>setTab('settings'))")
                c.wait("document.querySelector('#settings-form')")
                for width in (1440,375):
                    view(width,812);c.evaluate("document.querySelector('details.advanced').open=true;document.querySelector('#prompt-card').hidden=false;(()=>{const s=scroller();s.scrollTop=s.scrollHeight})()")
                    c.wait("parseFloat(document.querySelector('.novel-studio').style.getPropertyValue('--save-bar-height'))>0")
                    assert c.evaluate("(()=>{const el=document.querySelector('#s-extra_rules').getBoundingClientRect(),bar=document.querySelector('#settings-save').getBoundingClientRect();return el.bottom<=bar.top&&el.bottom<=innerHeight})()"),'A1 prompt last input'
                    shot('A-settings-'+str(width))
                c.evaluate("setTab('volumes');document.querySelector('#volume-name').value='Fixture volume';document.querySelector('#volume-start').value='0001';document.querySelector('#volume-end').value='0420';NTVolumes.create();NTVolumes.save()")
                c.wait('S.cur.volumes.length===1 && document.querySelector("#volume-save").disabled')
                for width in (1440,375):
                    view(width,812);c.evaluate('(()=>{const s=scroller();s.scrollTop=s.scrollHeight})()')
                    assert c.evaluate("(()=>{const el=document.querySelector('.volume-cover-editor input').getBoundingClientRect(),bar=document.querySelector('.save-bar').getBoundingClientRect();return el.bottom<=bar.top})()"),'A1 volume cover visible'
                    shot('A-volumes-'+str(width))
                print('PASS final polish A1-A7: save bars, one-row hero/notebook, single tab, current label, aligned TOC, real-scroll completion')
                # B1: typed chapter numbers, lazy collapsed groups, shift range selection, quick next volume.
                view(1440,900);c.evaluate("window.confirm=()=>true;NTVolumes.remove(S.cur.volumes[0].id)")
                c.wait("document.querySelector('.volume-unassigned details')")
                assert c.evaluate("document.querySelector('#volume-start').tagName==='INPUT'&&document.querySelector('#volume-end').tagName==='INPUT'"),'B1 typed range inputs'
                assert c.evaluate("document.querySelector('#volume-end').value!==String(S.chapters.at(-1).number)"),'B1 end is not the last chapter'
                assert c.evaluate("!document.querySelector('.volume-unassigned details').open&&document.querySelector('.volume-unassigned [data-volume-rows]').children.length===0"),'B1 unassigned collapsed and lazy'
                c.evaluate("NTVolumes.quickCreate()");c.wait("document.querySelectorAll('.volume-card').length===1")
                first_count=c.evaluate("+document.querySelector('.volume-card .volume-chapters summary').textContent.match(/(\\d+) chương/)[1]")
                assert 15<=first_count<=25,first_count
                c.evaluate("(()=>{const d=document.querySelector('.volume-unassigned details');d.open=true})()")
                c.wait("document.querySelectorAll('.volume-unassigned [data-select-chapter]').length===420-%d"%first_count)
                c.evaluate("(()=>{const boxes=[...document.querySelectorAll('.volume-unassigned [data-select-chapter]')];boxes[0].click();boxes[4].dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true,shiftKey:true}))})()")
                c.wait("document.querySelector('#volume-selected-count').textContent.startsWith('5 ')")
                c.evaluate("(()=>{const sel=document.querySelector('#volume-bulk-target');sel.value=sel.options[1].value;NTVolumes.moveSelected()})()")
                c.wait("+document.querySelector('.volume-card .volume-chapters summary').textContent.match(/(\\d+) chương/)[1]===%d"%(first_count+5))
                c.evaluate("NTVolumes.save()");c.wait("S.cur.volumes.length===1&&S.cur.volumes[0].chapter_ids.length===%d"%(first_count+5))
                shot('B-volumes-1440')
                # B5: story info tab holds title/genre/description; prompt tab no longer does; old cover link lands here.
                c.evaluate("setTab('settings')");c.wait("document.querySelector('#settings-form')")
                assert c.evaluate("!document.querySelector('#s-description')&&!document.querySelector('#s-title')"),'B5 prompt tab has no story info'
                c.evaluate("setTab('cover')");c.wait("S.tab==='info'&&document.querySelector('#s-description')&&document.querySelector('.cover-settings')")
                c.evaluate("(()=>{const d=document.querySelector('#s-description');d.value='Giới thiệu <b>thử</b>';d.dispatchEvent(new Event('input',{bubbles:true}));saveStoryInfo()})()")
                c.wait("S.cur.description==='Giới thiệu <b>thử</b>'")
                shot('B-info-1440')
                # B4: detail page overview on desktop, with add-description link opening the info tab.
                c.evaluate("switchWorkspace('read').then(()=>openSeries('paper-empty'))");c.wait("S.cur?.id==='paper-empty'&&document.querySelector('.reader-book-overview')")
                assert c.evaluate("document.querySelector('.reader-book-overview').textContent.includes('Sổ tay')"),'B4 overview'
                c.evaluate("document.querySelector('.reader-add-description').click()");c.wait("S.workspace==='translate'&&S.tab==='info'&&document.activeElement?.id==='s-description'")
                c.evaluate("switchWorkspace('read').then(()=>openSeries('paper-light'))");c.wait("S.cur?.id==='paper-light'&&document.querySelector('.reader-description')")
                assert c.evaluate("document.querySelector('.reader-description').innerHTML.includes('&lt;b&gt;')"),'B5 description escaped on reader'
                shot('B-detail-1440')
                # B2/B3: mobile library: one scrolling tab row, layout toggle beside search, no eyebrow, single greeting.
                view(375,812);c.evaluate("goHome()");c.wait("document.querySelector('.nt-filter-tabs')")
                assert c.evaluate("(()=>{const tops=[...document.querySelectorAll('.nt-filter-tabs [data-slot=button]')].map(b=>Math.round(b.getBoundingClientRect().top));return new Set(tops).size===1})()"),'B2 tabs one row'
                assert c.evaluate("(()=>{const s=document.querySelector('.nt-library-search').getBoundingClientRect(),l=document.querySelector('.nt-layout-switch').getBoundingClientRect();return Math.abs(s.top+s.height/2-(l.top+l.height/2))<6})()"),'B2 layout toggle beside search'
                assert c.evaluate("getComputedStyle(document.querySelector('.nt-library-heading .nt-eyebrow')).display==='none'&&document.querySelectorAll('.nt-library-greeting').length===1"),'B3 compact heading'
                shot('B-library-375')
                print('PASS final polish B1-B5: typed/lazy/bulk volumes, mobile library row, compact heading, detail overview, story info tab')
            except Exception:
                if c:
                    try:
                        (ROOT/'.pytest_cache'/'final-polish-failure.png').write_bytes(base64.b64decode(c.call('Page.captureScreenshot')['data']))
                        print('UI failure:',c.evaluate("({book:S.cur?.id,tab:S.tab,chapter:S.chapter?.id,session:novelReadingSession})"))
                    except Exception:pass
                log.flush();print((folder/'server.log').read_text(encoding='utf8',errors='replace')[-1200:]);raise
            finally:
                if browser:stop(browser)
                if server:stop(server)


if __name__=='__main__':main()
