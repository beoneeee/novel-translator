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
                    path=ROOT/'.pytest_cache'/('reading-features-'+name+'.png');path.write_bytes(base64.b64decode(c.call('Page.captureScreenshot')['data']));print('Screenshot:',path)
                def filter_(value):
                    c.evaluate('S.libraryFilter='+json.dumps(value)+';renderMain()')
                    selector='.nt-filter-tabs button:first-child[aria-pressed=true]' if value=='all' else f'[data-library-filter={value}][aria-pressed=true]'
                    c.wait('document.querySelector('+json.dumps(selector)+')')
                def titles():return c.evaluate("[...document.querySelectorAll('.nt-book-title')].map(e=>e.textContent)")
                view(1440)
                c.wait("typeof S!=='undefined' && S.meta && document.querySelectorAll('.nt-book-title').length===3 && navigator.serviceWorker.controller")
                assert c.evaluate("document.querySelector('.nt-library-greeting').textContent.startsWith('Chào') && document.querySelectorAll('.nt-continue-book').length===1 && !!document.querySelector('[aria-label=\"50% chương đang đọc\"]')")
                assert c.evaluate("[...document.querySelectorAll('.nt-book-actions button,.nt-layout-switch button')].every(e=>e.getBoundingClientRect().width>=44 && e.getBoundingClientRect().height>=44)")
                c.evaluate("document.querySelector('[aria-label=\"Yêu thích Book A\"]').click()")
                c.wait("document.querySelector('[aria-label=\"Yêu thích Book A\"]').getAttribute('aria-pressed')==='true'")
                filter_('favorite');c.wait("document.querySelectorAll('.nt-book-title').length===1");assert titles()==['Book A']
                filter_('all');c.wait("document.querySelectorAll('.nt-book-title').length===3")
                c.evaluate("(()=>{const s=document.querySelector('[aria-label=\"Trạng thái Book B\"]');s.value='want';s.dispatchEvent(new Event('change',{bubbles:true}))})()")
                c.wait("rd('book-b').library?.status==='want'")
                filter_('want');c.wait("document.querySelectorAll('.nt-book-title').length===1");assert titles()==['Book B']
                filter_('all');c.evaluate("document.querySelector('[aria-label=\"Dạng danh sách\"]').click()")
                c.wait("document.querySelector('.nt-list-layout')")
                c.reload();c.wait("document.querySelector('.nt-list-layout') && document.querySelectorAll('.nt-book-title').length===3")
                c.evaluate("openSeries('book-a').then(()=>openChapter('0002'))")
                c.wait("document.querySelector('.reading')")
                c.evaluate('recordReadingActivity(120,true);recordReadingActivity(0,true)')
                assert c.evaluate('readerStats().chapters===1 && readerStats().minutes===2 && readerStats().streak===1')
                c.evaluate("openSeries('book-c').then(()=>openChapter('0001'))")
                c.wait("S.chapter?.id==='0001' && S.cur?.id==='book-c' && document.querySelectorAll('.reading p').length===20")
                c.wait('novelReadingSession?.ready')
                c.call('Input.dispatchMouseEvent',{'type':'mouseWheel','x':900,'y':500,'deltaX':0,'deltaY':100000})
                c.wait('readerStats().chapters===2')
                c.evaluate('setReadingGoal(9);goHome()');c.wait("document.querySelector('.nt-reading-stats')")
                assert c.evaluate("S.reading['book-c'].last.progress===100")
                assert c.evaluate("document.querySelector('.nt-reading-stats input').value==='9' && document.querySelector('.nt-reading-stats').textContent.includes('2 chương')")
                shot('library-light-1440')
                view(375,812);c.evaluate("setPref('theme','dark');setPref('ui','lg')");shot('library-dark-list-375')
                c.evaluate("setLibraryLayout('grid')");shot('library-dark-grid-375')
                assert c.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--bg').trim()==='#1c1c1e'")
                c.wait('!NTOffline.busy && !desktopSaving',60)
                c.evaluate("NTOffline.download('book-a')");c.evaluate("NTOffline.download('book-b')")
                c.evaluate('NTOffline.flushReading().then(()=>NTOffline.flushReading())')
                stop(server);server=None;c.offline(True);c.reload()
                c.wait("typeof S!=='undefined' && S.meta && NTOffline.offline && document.querySelector('.nt-book-title')",45)
                c.evaluate("setLibraryState('book-a',{status:'done'});setLibraryState('book-b',{favorite:true})")
                filter_('done');c.wait("document.querySelectorAll('.nt-book-title').length===1");assert titles()==['Book A']
                c.reload();c.wait("typeof S!=='undefined' && S.meta && NTOffline.offline && S.reading['book-a']?.library?.status==='done'")
                filter_('favorite');c.wait("document.querySelectorAll('.nt-book-title').length===2")
                shot('library-offline-375')
                server=start();c.offline(False);c.evaluate('pwaReconnect(true)')
                c.wait('!NTOffline.offline && !pwaConnecting',45)
                c.evaluate('NTOffline.flushReading().then(()=>NTOffline.flushReading())')
                assert http(origin+'/api/series/book-a/reading')['library']['status']=='done'
                assert http(origin+'/api/series/book-b/reading')['library']['favorite']
                print('PASS library: favorites/status/tabs/layout/continue/progress, local activity/goals, dark/mobile/large text and offline reconnect')
                # Reader selections create real anchored highlights/notes, including multiple paragraphs.
                filter_('all');c.evaluate("openSeries('book-a').then(()=>openChapter('0001'))")
                c.wait("document.querySelector('.reading #p-1') && window.NTNotebook")
                def select(from_,to,paragraph=1,end_paragraph=None):
                    end_paragraph=end_paragraph or paragraph
                    js="""(()=>{const first=document.querySelector('#p-PARA'),last=document.querySelector('#p-LAST');const locate=(p,offset)=>{const w=document.createTreeWalker(p,NodeFilter.SHOW_TEXT);let n,total=0;while(n=w.nextNode()){if(total+n.length>=offset)return [n,offset-total];total+=n.length}throw Error('offset missing')};const [a,from]=locate(first,FROM),[b,to]=locate(last,TO);const range=document.createRange();range.setStart(a,from);range.setEnd(b,to);const selection=getSelection();selection.removeAllRanges();selection.addRange(range);NTNotebook.showSelection()})()"""
                    c.evaluate(js.replace('PARA',str(paragraph)).replace('LAST',str(end_paragraph)).replace('FROM',str(from_)).replace('TO',str(to)))
                    c.wait("document.querySelector('#selection-actions')")
                select(0,11)
                c.evaluate("document.querySelector('.term-link').click()")
                assert not c.evaluate("document.querySelector('#term-popover')")
                c.evaluate("document.querySelector('[data-annotation-create=note]').click()")
                c.wait("document.querySelector('#notebook-text')")
                c.evaluate("document.querySelector('#notebook-text').value='<img src=x onerror=alert(1)> saved note';document.querySelector('[data-note-action=save]').click()")
                c.wait("document.querySelector('.reading mark[data-note-id]')")
                note=c.evaluate("Object.keys(rd().annotations).find(id=>!rd().annotations[id].deleted)")
                assert c.evaluate("document.querySelector('#notebook-dialog').textContent.includes('<img') && !document.querySelector('#notebook-dialog img')")
                c.evaluate('NTNotebook.close()')
                select(6,11);c.evaluate("document.querySelector('[data-annotation-create=highlight]').click()")
                c.wait("Object.values(rd().annotations).filter(n=>!n.deleted).length===2")
                select(0,8,1,2);c.evaluate("document.querySelector('[data-annotation-create=highlight]').click()")
                c.wait("Object.values(rd().annotations).some(n=>n.segments?.length===2)")
                assert c.evaluate("!!document.querySelector('#p-2 mark[data-note-id]')")
                assert c.evaluate("document.querySelectorAll('.reading .term-link').length===1")
                c.evaluate("openChapter('0002')");c.wait("S.chapter?.id==='0002'")
                c.evaluate('NTNotebook.open()');c.wait("document.querySelector('#notebook-dialog').open")
                view(1440);shot('notebook-dark-1440')
                assert c.evaluate("[...document.querySelectorAll('#notebook-dialog button')].every(e=>e.getBoundingClientRect().width>=44 && e.getBoundingClientRect().height>=44)")
                view(375,812)
                shot('notebook-dark-375')
                c.evaluate("document.querySelector('[data-note-action=go]').click()")
                c.wait("!document.querySelector('#notebook-dialog').open && S.chapter.id==='0001'")
                original=http(origin+'/api/series/book-a/chapters/0001')['paragraphs'][0]['vi']
                http(origin+'/api/series/book-a/chapters/0001/paragraphs/1',{'vi':'Changed story paragraph'},method='PATCH')
                c.evaluate('reloadChapter()')
                assert not c.evaluate("document.querySelector('#p-1 mark')")
                http(origin+'/api/series/book-a/chapters/0001/paragraphs/1',{'vi':original},method='PATCH');c.evaluate('reloadChapter()')
                assert c.evaluate("!!document.querySelector('#p-1 mark')")
                c.wait('!desktopSaving && !NTOffline.busy',60);c.evaluate("NTOffline.download('book-a')")
                c.evaluate('NTOffline.flushReading().then(()=>NTOffline.flushReading())')
                stop(server);server=None;c.offline(True);c.reload()
                c.wait("typeof S!=='undefined' && S.meta && NTOffline.offline && document.querySelector('.nt-book-title')",45)
                c.evaluate("openSeries('book-a').then(()=>openChapter('0001'))")
                c.wait("document.querySelector('mark[data-note-id]')")
                c.evaluate('NTNotebook.open('+json.dumps(note)+')')
                c.wait("document.querySelector('#notebook-text')")
                c.evaluate("document.querySelector('#notebook-text').value='Edited offline';document.querySelector('[data-note-action=save]').click();NTNotebook.close()")
                c.reload();c.wait("typeof S!=='undefined' && S.meta && NTOffline.offline && document.querySelector('.nt-library')",45)
                assert c.evaluate('S.reading["book-a"].annotations['+json.dumps(note)+'].note')=='Edited offline'
                server=start()
                http(origin+'/api/series/book-a/reading',{'annotations':{'remote-note':{'cid':'0003','para':1,'start':0,'end':5,'quote':'Alpha','note':'Another device','updated_at':1}}},method='PATCH')
                c.offline(False);c.evaluate('pwaReconnect(true)');c.wait('!NTOffline.offline && !pwaConnecting',45)
                c.evaluate('NTOffline.flushReading().then(()=>NTOffline.flushReading())')
                saved=http(origin+'/api/series/book-a/reading')['annotations']
                assert saved[note]['note']=='Edited offline' and 'remote-note' in saved
                assert c.evaluate('!!S.reading["book-a"].annotations["remote-note"]')
                print('PASS notebook: selection/highlight/note/multi-paragraph/overlap/escape/jump/stale quote, offline reload and per-id multi-device merge')
                # All volume membership and boundaries are chosen by the user.
                c.evaluate("switchWorkspace('translate').then(()=>openSeries('book-a','volumes'))")
                c.wait("document.querySelector('#volume-name')")
                assert c.evaluate("S.cur.volumes.length===0 && document.querySelectorAll('.volume-unassigned .volume-chapter').length===0")
                c.evaluate("document.querySelector('.volume-unassigned details').open=true")
                c.wait("document.querySelectorAll('.volume-unassigned .volume-chapter').length===3")
                c.evaluate("document.querySelector('#volume-name').value='Tập 1';document.querySelector('#volume-start').value='0001';document.querySelector('#volume-end').value='0002';NTVolumes.create()")
                c.wait("document.querySelectorAll('.volume-card').length===1")
                c.evaluate("window.confirm=()=>false;switchWorkspace('read')")
                assert c.evaluate("S.workspace==='translate' && !!document.querySelector('#volume-save')")
                c.evaluate('NTVolumes.save()');c.wait("S.cur.volumes.length===1 && document.querySelector('#volume-save').disabled")
                first=c.evaluate('S.cur.volumes[0].id')
                c.evaluate('NTVolumes.split('+json.dumps(first)+')');c.wait("document.querySelectorAll('.volume-card').length===2")
                second=c.evaluate("[...document.querySelectorAll('.volume-card')][1].dataset.volumeId")
                c.evaluate("(()=>{const transfer=new DataTransfer();document.querySelector('[data-volume-id=\""+second+"\"] .volume-editor-head').dispatchEvent(new DragEvent('dragstart',{dataTransfer:transfer,bubbles:true}));document.querySelector('[data-volume-id=\""+first+"\"]').dispatchEvent(new DragEvent('drop',{dataTransfer:transfer,bubbles:true,cancelable:true}))})()")
                c.evaluate('NTVolumes.save()');c.wait('S.cur.volumes.length===2 && S.cur.volumes[0].id==='+json.dumps(second))
                c.evaluate('NTVolumes.move('+json.dumps(second)+',1)')
                c.evaluate("(()=>{const input=document.querySelector('[data-volume-id=\""+first+"\"] .volume-editor-head input');input.value='Tập mở đầu';input.dispatchEvent(new Event('input',{bubbles:true}))})()")
                c.evaluate("(()=>{const transfer=new DataTransfer();document.querySelector('.volume-unassigned .volume-chapter').dispatchEvent(new DragEvent('dragstart',{dataTransfer:transfer,bubbles:true}));document.querySelector('[data-volume-id=\""+second+"\"]').dispatchEvent(new DragEvent('drop',{dataTransfer:transfer,bubbles:true,cancelable:true}))})()")
                c.evaluate("(()=>{const range=document.querySelector('.volume-boundary input');range.value='2';range.dispatchEvent(new Event('change',{bubbles:true}))})()")
                c.evaluate('NTVolumes.save()');c.wait("S.cur.volumes.length===2 && S.cur.volumes[0].chapter_ids.length===2")
                c.evaluate("document.querySelector('#volume-merge-"+second+"').value="+json.dumps(first)+";NTVolumes.merge("+json.dumps(second)+")")
                c.wait("document.querySelectorAll('.volume-card').length===1")
                c.evaluate('NTVolumes.moveChapter("0003","");NTVolumes.save()')
                c.wait("S.cur.volumes.length===1 && S.cur.volumes[0].chapter_ids.length===2 && document.querySelector('#volume-save').disabled")
                # Real file input uploads a cover for the saved volume, without converting its format.
                cover=folder/'volume-cover.png';Image.new('RGB',(220,330),'teal').save(cover)
                doc=c.call('DOM.getDocument');node=c.call('DOM.querySelector',{'nodeId':doc['root']['nodeId'],'selector':'.volume-card input[type=file]'})['nodeId']
                c.call('DOM.setFileInputFiles',{'nodeId':node,'files':[str(cover)]})
                c.wait("!!S.cur.volumes[0].cover && document.querySelector('.volume-cover-editor img')")
                volume_cover=c.evaluate('S.cur.volumes[0].cover')
                view(1440);shot('volumes-editor-dark-1440')
                assert c.evaluate("[...document.querySelectorAll('.volume-editor button')].every(e=>e.getBoundingClientRect().width>=44 && e.getBoundingClientRect().height>=44)")
                view(375,812)
                shot('volumes-editor-dark-375')
                # Importing a chapter later does not infer its volume.
                http(origin+'/api/series/book-a/chapters',{'number':4,'text':'New chapter stays unassigned.','translated':True})
                c.evaluate("switchWorkspace('read').then(()=>openSeries('book-a'))")
                c.wait("document.querySelectorAll('.reader-volume').length===2")
                assert c.evaluate("[...document.querySelectorAll('.reader-volume>summary strong')].map(e=>e.textContent).join('|')==='Tập mở đầu|Chưa xếp tập' && document.querySelector('[data-volume-group=unassigned]').querySelectorAll('.reader-chapter-row').length===2")
                assert c.evaluate("!!document.querySelector('[aria-label=\"Sổ tay\"]')")
                c.evaluate("filterReaderChapters('4')")
                assert c.evaluate("!document.querySelector('[data-volume-group=unassigned]').hidden && document.querySelector('[data-volume-group=unassigned]').open")
                c.evaluate("filterReaderChapters('')");shot('volumes-toc-dark-375')
                c.evaluate("openChapter('0001').then(()=>toggleToc(true))")
                c.wait("document.querySelector('#toc:not([hidden]) .reader-volume')")
                c.evaluate("filterToc('4')")
                assert c.evaluate("[...document.querySelectorAll('#toc li[data-search]')].filter(e=>!e.hidden).length===1 && [...document.querySelectorAll('#toc .toc-volume')].at(-1).querySelector('details').open")
                c.evaluate('toggleToc(false)');c.wait("document.querySelector('#toc').hidden")
                c.wait('!desktopSaving && !NTOffline.busy',60);c.evaluate("NTOffline.download('book-a')")
                assert c.evaluate('caches.open(NTOffline.index()["book-a"].cache).then(cache=>cache.match("/api/series/book-a/images/'+volume_cover+'")).then(Boolean)')
                c.evaluate('goHome()');c.wait("document.querySelector('.nt-library')")
                stop(server);server=None;c.offline(True);c.reload()
                c.wait("typeof S!=='undefined' && S.meta && NTOffline.offline && document.querySelector('.nt-library')",45)
                c.evaluate("openSeries('book-a')");c.wait("document.querySelectorAll('.reader-volume').length===2")
                c.wait("document.querySelector('.reader-volume summary img')?.complete && document.querySelector('.reader-volume summary img').naturalWidth>0")
                shot('volumes-offline-375')
                print('PASS manual volumes: create/split/merge/move/boundary/unsaved guard/cover/unassigned search/drawer and cold offline')
            except Exception:
                if c:
                    try:(ROOT/'.pytest_cache'/'reading-features-failure.png').write_bytes(base64.b64decode(c.call('Page.captureScreenshot')['data']))
                    except Exception:pass
                log.flush();print((folder/'log').read_text(encoding='utf8',errors='replace')[-1300:]);raise
            finally:
                if browser:stop(browser)
                if server:stop(server)


if __name__=='__main__':main()
