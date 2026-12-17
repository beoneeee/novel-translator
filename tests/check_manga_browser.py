"""Manga end-to-end smoke test with synthetic pages and Mock only."""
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
import zipfile
from PIL import Image
from check_pwa_browser import CDP, http, port, ROOT


def stop(process):
    if process.poll() is not None:return
    if os.name=='nt':
        subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False)
    else:process.terminate()
    process.wait(timeout=10)


def main():
    chrome = next(p for p in [r'C:\Program Files\Google\Chrome\Application\chrome.exe',
        r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'] if Path(p).exists())
    with tempfile.TemporaryDirectory(prefix='nt-manga-') as tmp, tempfile.TemporaryDirectory(prefix='nt-fmd-source-') as fmd_tmp:
        folder=Path(tmp)
        shutil.copytree(ROOT/'app',folder/'app',ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copytree(ROOT/'static',folder/'static')
        a,b=port(),port();origin=f'http://127.0.0.1:{a}'
        env={**os.environ,'NT_SKIP_DOTENV':'1','NT_DATA_DIR':str(folder/'data')}
        shutil.copyfile(ROOT/'tests/test_mangadex.py',folder/'mangadex_fixture.py')
        (folder/'serve_test.py').write_text('''import time
import uvicorn
from app.main import app, jobs
from app import manga
from mangadex_fixture import fake_client
jobs.mangadex_client_factory = lambda **kw: fake_client(**kw)
original = manga.storage_image
def slow_image(data):
    time.sleep(.5)
    return original(data)
manga.storage_image = slow_image
uvicorn.run(app, host='127.0.0.1', port='''+str(a)+')\n',encoding='utf8')
        with (folder/'log').open('w') as log:
            server=subprocess.Popen([sys.executable,str(folder/'serve_test.py')],cwd=folder,env=env,stdout=log,stderr=log)
            browser=None
            try:
                for _ in range(100):
                    try:http(origin+'/api/meta');break
                    except OSError:time.sleep(.1)
                browser=subprocess.Popen([chrome,'--headless=new','--disable-gpu','--no-first-run',f'--user-data-dir={folder/"profile"}',f'--remote-debugging-port={b}',origin+'/?workspace=translate'],stdout=log,stderr=log)
                for _ in range(100):
                    try:tab=next(t for t in http(f'http://127.0.0.1:{b}/json/list') if t['type']=='page');break
                    except (OSError,StopIteration):time.sleep(.1)
                c=CDP(tab['webSocketDebuggerUrl']);c.call('Network.enable');c.wait("typeof Manga!=='undefined' && S.meta && navigator.serviceWorker.controller")
                c.evaluate("setSection('manga')");c.evaluate('showNew()');c.wait("document.querySelector('#n-title')")
                c.evaluate("$('#n-title').value='Synthetic manga';$('#n-provider').value='mock';$('#n-model').value='mock';createSeries()")
                c.wait("document.querySelector('#mg-files')")
                sid=c.evaluate('S.cur.id');bookurl=origin+'/api/series/'+sid
                cfg=http(bookurl);cfg.update(use_summary=False,detect_new_terms=False,auto_repair_terms=False,auto_graph=False,track_characters=False);http(bookurl,cfg,'PUT')
                c.evaluate("Manga.settings('reading_direction','ltr')")
                assert http(bookurl)['reading_direction']=='ltr'
                pages=[]
                for name,size in [('2.png',(500,700)),('1.png',(400,600))]:
                    out=io.BytesIO();Image.new('RGB',size,'white').save(out,format='PNG')
                    pages.append({'name':name,'data':base64.b64encode(out.getvalue()).decode()})
                c.evaluate(f"Manga.choose({json.dumps(pages)}.map(p=>new File([Uint8Array.from(atob(p.data),c=>c.charCodeAt(0))],p.name,{{type:'image/png'}})))")
                c.evaluate('window.importPromise=Manga.upload();true')
                c.wait("S.job?.kind==='manga_import' && S.job.status==='running' && document.querySelector('#jobbar').textContent.includes('Hủy nhập')")
                c.evaluate('window.importPromise');c.wait('S.chapters.length===1 && !jobActive()')
                cid=c.evaluate('S.chapters[0].id')
                assert http(bookurl+'/chapters/'+cid)['pages'][0]['width']==400
                c.evaluate('window.confirm=text=>{window.lastConfirm=text;return true}');c.evaluate(f'Manga.ocr({json.dumps(cid)},2)')
                assert c.evaluate("lastConfirm.includes('2.600') && lastConfirm.includes('mock') && lastConfirm.includes('token')")
                c.wait("S.job?.status==='done'",60)
                c.evaluate(f'doTranslate([{json.dumps(cid)}],false,true,true);void 0')
                c.wait("!!document.querySelector('.tq-start')")
                c.evaluate("document.querySelector('.tq-polish').click(); document.querySelectorAll('.tq-price input').forEach(e=>{e.value=2;e.dispatchEvent(new Event('input',{bubbles:true}))})")
                assert c.evaluate("document.querySelector('.tq-totals').textContent.includes('USD')")
                c.evaluate("window.priorJob=S.job?.id;document.querySelector('.tq-start').click()")
                c.wait("S.job?.id!==priorJob && S.job?.status==='done'",60)
                assert c.evaluate('S.job.polish')
                print('Token estimate and optional text review OK')
                original=http(bookurl+'/chapters/'+cid)['pages'][0]['bubbles'][0]['vi']
                c.evaluate("setTab('warnings')")
                c.wait("!!document.querySelector('.tq-scan button')")
                c.evaluate("document.querySelector('.tq-scan button').click()")
                c.wait("!!document.querySelector('.tq-list')")
                c.evaluate("TranslationReview.memory({source:'An',listener:'Lan',target:'xưng em, gọi chị'})")
                c.wait("!!document.querySelector('.tq-mform button')")
                c.evaluate("document.querySelector('.tq-mform button').click()")
                c.wait("!!document.querySelector('.tq-rules [data-remove]')")
                assert http(bookurl+'/translation-memory')['rules'][0]['source']=='An'
                c.evaluate("document.querySelector('.tq-rules [data-remove]').click()")
                c.wait("!document.querySelector('.tq-rules [data-remove]')")
                c.evaluate("document.querySelector('.tq-memory .tq-dismiss').click()")
                c.evaluate(f"TranslationReview.open({json.dumps(cid)})")
                c.wait("!!document.querySelector('.tq-dialog[open] article input')")
                c.evaluate("document.querySelector('.tq-dialog article input').click();document.querySelector('.tq-dialog [data-act=verify]').click()")
                c.wait("document.querySelector('.tq-status').textContent.includes('AI lưu ý 0/1')")
                c.evaluate("document.querySelector('.tq-dialog [data-act=polish]').click()")
                c.wait("document.querySelector('.tq-status').textContent.includes('AI lưu ý 0/1')")
                c.evaluate("document.querySelector('.tq-dialog [data-act=suggest]').click()")
                c.wait("document.querySelector('.tq-status').textContent.includes('AI trả 1/1')")
                assert http(bookurl+'/chapters/'+cid)['pages'][0]['bubbles'][0]['vi']==original
                c.evaluate("document.querySelector('.tq-dialog article textarea').value='Câu duyệt thử.';document.querySelector('.tq-dialog [data-act=save]').click()")
                c.wait("!!document.querySelector('.tq-dialog [data-act=history]')")
                assert http(bookurl+'/chapters/'+cid)['pages'][0]['bubbles'][0]['vi']=='Câu duyệt thử.'
                c.evaluate("document.querySelector('.tq-dialog [data-act=history]').click()")
                c.wait("!!document.querySelector('.tq-popup .tq-whole')")
                assert c.evaluate("!!document.querySelector('.tq-popup .tq-diff')")
                c.evaluate("document.querySelector('.tq-popup .tq-whole').click()")
                c.wait("document.querySelector('.tq-status').textContent.includes('Đã khôi phục')")
                assert http(bookurl+'/chapters/'+cid)['pages'][0]['bubbles'][0]['vi']==original
                c.evaluate("document.querySelector('.tq-dialog [data-act=close]').click();setTab('chapters')")
                print('Comparison, suggestion, approval and restore OK')
                c.evaluate(f'openChapter({json.dumps(cid)})');c.wait("document.querySelector('.manga-image')?.naturalWidth===400")
                c.evaluate("document.querySelector('.mg-check-frames').click()")
                c.wait("document.querySelector('.tq-frame-status')?.textContent.includes('2/2')")
                assert c.evaluate("!document.querySelector('.tq-frame-status').textContent.includes('chưa đọc được')")
                c.evaluate("document.querySelector('.tq-dismiss').click()")
                print('Layout scan OK')
                c.evaluate('Manga.edit()');c.wait("document.querySelector('.mg-vi')")
                c.evaluate("(()=>{let t=document.querySelector('.mg-vi');t.value='Xin chào Việt Nam!';t.dispatchEvent(new Event('change',{bubbles:true}));})()")
                c.wait("S.chapter.pages[0].bubbles[0].vi==='Xin chào Việt Nam!' && !S.pendingSave")
                box=c.evaluate("(()=>{let r=document.querySelector('.manga-bubble').getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2};})()")
                before=c.evaluate('S.chapter.pages[0].bubbles[0].box')
                c.call('Input.dispatchMouseEvent',{'type':'mousePressed','button':'left','clickCount':1,**box})
                c.call('Input.dispatchMouseEvent',{'type':'mouseMoved','buttons':1,'x':box['x']-20,'y':box['y']+10})
                c.call('Input.dispatchMouseEvent',{'type':'mouseReleased','button':'left','clickCount':1,'x':box['x']-20,'y':box['y']+10})
                c.wait(f'S.chapter.pages[0].bubbles[0].box[0]!=={before[0]} && !S.pendingSave')
                assert http(bookurl+'/chapters/'+cid)['pages'][0]['bubbles'][0]['edited']
                c.evaluate("Manga.patch(S.chapter.pages[0].bubbles[0].id,{bg:'#000000'})")
                assert c.evaluate("getComputedStyle(document.querySelector('.manga-bubble')).color")=="rgb(255, 255, 255)"
                assert c.evaluate("getComputedStyle(document.querySelector('.mg-fill')).borderRadius")=="50%"
                assert c.evaluate("(async()=>{let canvas=await Manga.exportCanvas(0),b=S.chapter.pages[0].bubbles[0],x=b.box[0]*canvas.width/1000,y=b.box[1]*canvas.height/1000,w=b.box[2]*canvas.width/1000,h=b.box[3]*canvas.height/1000,ctx=canvas.getContext('2d'),d=ctx.getImageData(Math.ceil(x+w*.22),Math.ceil(y+h*.22),Math.floor(w*.56),Math.floor(h*.56)).data,corner=ctx.getImageData(Math.ceil(x)+1,Math.ceil(y)+1,1,1).data;return corner[0]===255&&Array.from(d).some((v,i)=>i%4===0&&v>240&&d[i+1]>240&&d[i+2]>240)&&Array.from(d).some((v,i)=>i%4===0&&v<20);})()")
                extra=http(bookurl+'/chapters/'+cid+'/pages/0/bubbles',{'box':[400,600,200,100],'src':'Temporary bubble','vi':'Xóa khung thử'})['pages'][0]['bubbles'][-1]['id']
                selector=json.dumps(f'[data-bid="{extra}"]');editor_selector=json.dumps(f'[data-edit-bid="{extra}"]')
                c.evaluate('reloadChapter()')
                c.evaluate(f'document.querySelector({selector}).scrollIntoView({{block:"center"}})')
                point=c.evaluate(f'(()=>{{let r=document.querySelector({selector}).getBoundingClientRect();return {{x:r.x+r.width/2,y:r.y+r.height/2}};}})()')
                for kind in ('mousePressed','mouseReleased'):c.call('Input.dispatchMouseEvent',{'type':kind,'button':'left','clickCount':1,**point})
                c.wait(f'document.querySelector({editor_selector}).classList.contains("is-selected")')
                c.call('Input.dispatchKeyEvent',{'type':'keyDown','key':'Delete','code':'Delete','windowsVirtualKeyCode':46})
                c.call('Input.dispatchKeyEvent',{'type':'keyUp','key':'Delete','code':'Delete','windowsVirtualKeyCode':46})
                c.wait(f'!S.chapter.pages[0].bubbles.some(b=>b.id==="{extra}")')
                # Tone overrides persist, do not rewrite dialogue and can be cleared.
                def set_tone(value):
                    c.evaluate("(()=>{const s=document.querySelector('.mg-lettering');s.value="+json.dumps(value)+";s.dispatchEvent(new Event('change',{bubbles:true}));})()")
                    c.wait("!S.pendingSave && document.querySelector('.mg-lettering').value==="+json.dumps(value))
                set_tone('shout')
                c.wait("document.querySelector('.manga-bubble').dataset.lettering==='shout'")
                assert 'Bangers' in c.evaluate("getComputedStyle(document.querySelector('.manga-bubble')).fontFamily")
                assert c.evaluate("document.querySelector('.mg-letters').textContent.includes('XIN CHÀO VIỆT NAM!')")
                set_tone('thought')
                c.wait("getComputedStyle(document.querySelector('.manga-bubble')).fontStyle==='italic'")
                set_tone('')
                assert http(bookurl+'/chapters/'+cid)['pages'][0]['bubbles'][0]['vi']=='Xin chào Việt Nam!'
                # The masking canvas removes internal letters but not the frame or exterior dots.
                assert c.evaluate('''(async()=>{
                  const cv=document.createElement('canvas');cv.width=cv.height=100;const g=cv.getContext('2d');
                  g.fillStyle='white';g.fillRect(0,0,100,100);g.lineWidth=2;g.strokeRect(10,10,80,80);
                  g.fillStyle='black';g.fillRect(4,4,2,2);g.fillRect(40,40,3,15);
                  const img=new Image();img.src=cv.toDataURL();await img.decode();
                  const bubble={kind:'speech',box:[0,0,1000,1000],bg:'#ffffff'};
                  const mask=MangaLettering.inkMask(img,bubble,cv);
                  g.drawImage(mask.canvas,0,0);
                  const pixel=(x,y)=>g.getImageData(x,y,1,1).data[0];
                  return pixel(41,44)===255 && pixel(10,10)===0 && pixel(4,4)===0;
                })()''')
                original_bubbles=http(bookurl+'/chapters/'+cid)['pages'][0]['bubbles']
                c.evaluate("document.querySelector('.mg-reposition-page').click()")
                c.wait("S.job?.kind==='manga_ocr' && S.job.status==='done'",60)
                c.wait("!jobActive() && document.querySelector('.mg-editor')")
                repaired=http(bookurl+'/chapters/'+cid)['pages'][0]['bubbles']
                assert [(b['id'],b['src'],b['vi']) for b in repaired]==[(b['id'],b['src'],b['vi']) for b in original_bubbles]
                assert repaired[0]['box']==original_bubbles[0]['box']  # Khung đã kéo tay không bị đè.
                caps=http(bookurl+'/chapters/'+cid+'/pages/0/bubbles',{'box':[50,700,800,160],'src':'EXISTENCE IN SHADOW','vi':'Kẻ tồn tại trong bóng tối','caps':True})['pages'][0]['bubbles'][-1]['id']
                c.evaluate('reloadChapter()');c.wait(f'document.querySelector(\'[data-bid="{caps}"] .mg-letters\')')
                c.evaluate(f'document.querySelector(\'[data-bid="{caps}"]\').scrollIntoView({{block:"center"}});Manga.fitAll()')
                assert c.evaluate(f'getComputedStyle(document.querySelector(\'[data-bid="{caps}"] .mg-letters\')).textTransform')=='uppercase'
                assert c.evaluate(f'document.querySelector(\'[data-bid="{caps}"] .mg-letters\').textContent.includes("KẺ TỒN TẠI")')
                assert c.evaluate(f'getComputedStyle(document.querySelector(\'[data-bid="{caps}"]\')).fontFamily.includes("Be Vietnam Pro")')
                (ROOT/'.pytest_cache/manga-vietnamese-caps.png').write_bytes(base64.b64decode(c.call('Page.captureScreenshot')['data']))
                c.evaluate("Manga.settings('manga_keep_caps',false)");c.evaluate('renderMain();Manga.fitAll()')
                assert c.evaluate(f'document.querySelector(\'[data-bid="{caps}"] .mg-letters\').textContent.includes("Kẻ tồn tại")')
                assert http(bookurl+'/chapters/'+cid)['pages'][0]['bubbles'][-1]['vi']=='Kẻ tồn tại trong bóng tối'
                c.evaluate("Manga.settings('manga_keep_caps',true)");c.evaluate(f'Manga.remove({json.dumps(caps)})')
                # Bóng có hình dạng thật (đa giác hình thoi): lớp phủ theo đa giác, mọi dòng nằm trong hình, không cắt đôi từ.
                vi='Một câu tiếng Việt khá dài để kiểm tra việc xếp chữ trong bóng thoại có hình dạng thật'
                diamond=http(bookurl+'/chapters/'+cid+'/pages/0/bubbles',{'box':[100,80,800,420],'src':'A FAIRLY LONG ENGLISH LINE','vi':vi,'shape':[[500,0],[1000,500],[500,1000],[0,500]]})['pages'][0]['bubbles'][-1]['id']
                sel=json.dumps(f'[data-bid="{diamond}"]')
                c.evaluate('reloadChapter()');c.wait(f'document.querySelector({sel}) && document.querySelector({sel}+" .mg-line")')
                c.evaluate(f'document.querySelector({sel}).scrollIntoView({{block:"center"}});Manga.fitAll()')
                assert 'polygon' in c.evaluate(f'getComputedStyle(document.querySelector({sel}+" .mg-fill")).clipPath')
                layout=c.evaluate(f'''(()=>{{const el=document.querySelector({sel}),b=el.getBoundingClientRect();
                  return [...el.querySelectorAll('.mg-line')].map(line=>{{const r=document.createRange();r.selectNodeContents(line);const t=r.getBoundingClientRect();
                    return {{text:line.textContent,pts:[[t.left,t.top],[t.right,t.top],[t.left,t.bottom],[t.right,t.bottom]].map(([x,y])=>[(x-b.left)/b.width,(y-b.top)/b.height])}};}});}})()''')
                assert ' '.join(l['text'] for l in layout).casefold().split()==vi.casefold().split(), layout   # không từ nào bị cắt đôi
                outside=[(l['text'],p) for l in layout for p in l['pts'] if abs(p[0]-.5)+abs(p[1]-.5)>.53]
                assert not outside, outside
                c.wait("document.querySelector('.mg-fit-page') && document.querySelector('.mg-missing-page')")
                c.evaluate("document.querySelector('.mg-fit-page').click()");c.wait("document.querySelector('#toast')?.textContent.includes('Đã căn')")
                c.evaluate(f'Manga.remove({json.dumps(diamond)})')
                real_job=c.evaluate('S.job')
                c.evaluate("S.job={...S.job,status:'running',wait_message:'Đang chờ giới hạn tốc độ Gemini (còn ~40s)…'};renderJobBar()")
                assert c.evaluate("document.querySelector('#jobbar').textContent.includes('40s')")
                c.evaluate(f'S.job={json.dumps(real_job)};renderJobBar()')
                print('PASS CH1: native OCR reposition preserves translations/manual boxes; Vietnamese caps/fallback and rate-wait UI')
                (ROOT/'.pytest_cache/manga-studio.png').write_bytes(base64.b64decode(c.call('Page.captureScreenshot')['data']))
                assert c.evaluate('(async()=>{let c=await Manga.exportCanvas(0);return [c.width,c.height]})()')==[400,600]
                download=folder/'downloads';download.mkdir();c.call('Browser.setDownloadBehavior',{'behavior':'allow','downloadPath':str(download)})
                c.evaluate('Manga.exportPage()');c.evaluate('Manga.exportCbz()')
                for _ in range(100):
                    if (download/'page-1.png').exists() and list(download.glob('*.cbz')):break
                    time.sleep(.1)
                assert Image.open(download/'page-1.png').size==(400,600)
                with zipfile.ZipFile(next(download.glob('*.cbz'))) as z:
                    assert z.testzip() is None and len(z.namelist())==2
                    assert Image.open(io.BytesIO(z.read('0002.png'))).size==(500,700)
                c.evaluate("window.realToBlob=HTMLCanvasElement.prototype.toBlob;HTMLCanvasElement.prototype.toBlob=function(...args){setTimeout(()=>realToBlob.apply(this,args),200)};window.jpegExport=Manga.exportCbz('jpeg');true")
                c.wait("document.querySelector('#mg-export-label').textContent.includes('Đang xuất') && document.querySelector('#mg-export-progress').max===2")
                c.evaluate('window.jpegExport');c.evaluate('HTMLCanvasElement.prototype.toBlob=window.realToBlob')
                for _ in range(100):
                    if list(download.glob('*-jpeg.cbz')):break
                    time.sleep(.1)
                with zipfile.ZipFile(next(download.glob('*-jpeg.cbz'))) as z:
                    assert z.testzip() is None and z.namelist()==['0001.jpg','0002.jpg']
                    image=Image.open(io.BytesIO(z.read('0001.jpg')));assert image.format=='JPEG' and image.size==(400,600)
                assert c.evaluate("document.querySelector('#mg-export-progress').value") == 2
                # Lô CBZ giả: chờ cả job và lần nạp lại danh sách, không kiểm tra quá sớm.
                fmd_book=http(origin+'/api/series',{'title':'FMD browser fixture','content_type':'manga','provider':'mock'})['id']
                c.evaluate(f'openSeries({json.dumps(fmd_book)})');c.wait("document.querySelector('#mf-preview')")
                archives=[]
                for n in [12,13,14]:
                    raw=io.BytesIO()
                    with zipfile.ZipFile(raw,'w') as z:z.writestr('01.png',base64.b64decode(pages[0]['data']))
                    archives.append({'name':f'Chapter {n:03}.cbz','data':base64.b64encode(raw.getvalue()).decode()})
                c.evaluate(f"Manga.choose({json.dumps(archives)}.map(p=>new File([Uint8Array.from(atob(p.data),c=>c.charCodeAt(0))],p.name,{{type:'application/zip'}})))")
                c.wait("document.querySelectorAll('#mf-results tbody tr').length===3 && !document.querySelector('#mf-import').disabled")
                assert c.evaluate("[...document.querySelectorAll('#mf-results input[type=number]')].map(i=>+i.value)")==[12,13,14]
                c.call('Emulation.setDeviceMetricsOverride',{'width':1440,'height':1000,'deviceScaleFactor':1,'mobile':False})
                c.evaluate("document.querySelector('#mf-results').scrollIntoView({block:'center',behavior:'instant'})")
                assert c.evaluate('document.documentElement.scrollWidth<=1440')
                (ROOT/'.pytest_cache/manga-fmd-preview.png').write_bytes(base64.b64decode(c.call('Page.captureScreenshot')['data']))
                c.evaluate("MangaFiles.edit(2,'number',14.5);MangaFiles.run()")
                c.wait("S.job?.kind==='manga_files_import' && S.job.status==='done'",60)
                c.wait('S.chapters.length===3 && S.chapters.some(ch=>ch.number===14.5)',20)
                print('PASS FMD archives: automatic preview, three files/chapters, editable decimal number and asynchronous refresh')
                source=Path(fmd_tmp);(source/'Chapter 20.cbz').write_bytes(base64.b64decode(archives[0]['data']))
                (source/'Chapter 21').mkdir();(source/'Chapter 21'/'01.png').write_bytes(base64.b64decode(pages[0]['data']))
                scan_book=http(origin+'/api/series',{'title':'FMD folder fixture','content_type':'manga','provider':'mock'})['id']
                c.evaluate(f'openSeries({json.dumps(scan_book)})');c.wait("document.querySelector('#mf-folder')")
                c.evaluate(f"$('#mf-folder').value={json.dumps(str(source))};MangaFiles.saveFolder()")
                c.evaluate('MangaFiles.scan()');c.wait("document.querySelectorAll('#mf-results tbody tr').length===2 && !document.querySelector('#mf-import').disabled")
                c.evaluate('MangaFiles.run()');c.wait("S.job?.kind==='manga_files_import' && S.job.status==='done'",60)
                c.wait('S.chapters.length===2 && S.chapters.map(ch=>ch.number).join() === "20,21"',20)
                assert (source/'Chapter 20.cbz').read_bytes()==base64.b64decode(archives[0]['data'])
                c.evaluate("$('#mf-auto').checked=true;MangaFiles.saveFolder()")
                c.evaluate(f'openSeries({json.dumps(scan_book)})')
                c.wait("document.querySelector('#mf-folder-status').textContent.includes('0 chương mới')")
                assert len(http(origin+'/api/series/'+scan_book+'/chapters'))==2
                print('PASS FMD folder: local scan, archive + image folder, import, original files preserved, automatic scan never imports')
                MANGA='00000064-0000-4000-8000-000000000064'
                def uid(n):return f'{n:08x}-0000-4000-8000-{n:012x}'
                md_book=http(origin+'/api/series',{'title':'MangaDex browser fixture','content_type':'manga','provider':'mock',
                    'use_summary':False,'detect_new_terms':False,'track_characters':False,'auto_repair_terms':False})['id']
                c.evaluate(f'openSeries({json.dumps(md_book)})');c.wait("document.querySelector('#md-preview')")
                c.evaluate(f"$('#md-url').value='https://mangadex.org/title/{MANGA}';MangaDex.preview()")
                c.wait("document.querySelectorAll('.md-check').length===3")
                assert c.evaluate("document.querySelector('#md-results').textContent.includes('Đã có bản Việt trên MangaDex') && document.querySelector('#md-results').textContent.includes('Link ngoài')")
                c.evaluate(f"MangaDex.pick('{uid(2)}',true);$('#md-translate').checked=true;MangaDex.update()")
                assert c.evaluate("document.querySelector('#md-cost').textContent.includes('4 trang')")
                c.evaluate('MangaDex.run()');c.wait("S.job?.kind==='mangadex_import' && S.job.status==='done'",60)
                c.wait('S.chapters.length===2 && S.chapters.every(ch=>ch.pages===2 && ch.status==="done")',20)
                c.evaluate('MangaDex.preview()')
                assert c.evaluate("[...document.querySelectorAll('#md-results .badge')].filter(e=>e.textContent==='Đã có').length") == 2
                assert c.evaluate("[...document.querySelectorAll('.md-check')].filter(e=>e.checked).length") == 0
                lang_book=http(origin+'/api/series',{'title':'Language consent fixture','content_type':'manga','source_lang':'ja','provider':'mock'})['id']
                http(origin+'/api/series/'+lang_book+'/chapters',{'number':99,'text':'Existing chapter'})
                c.evaluate(f'openSeries({json.dumps(lang_book)})');c.wait("document.querySelector('#md-preview')")
                c.evaluate(f"$('#md-url').value='https://mangadex.org/title/{MANGA}';MangaDex.preview()")
                c.wait("document.querySelectorAll('.md-check').length===3")
                c.evaluate("window.confirm=text=>{window.languagePrompt=text;return false};MangaDex.run()")
                assert c.evaluate("languagePrompt.includes('Đổi ngôn ngữ') && !S.job")
                assert http(origin+'/api/series/'+lang_book)['source_lang']=='ja'
                c.evaluate("window.confirm=()=>true;MangaDex.run()")
                c.wait("S.job?.kind==='mangadex_import' && S.job.status==='done'",60);c.wait('S.chapters.length===2',20)
                assert http(origin+'/api/series/'+lang_book)['source_lang']=='en'
                print('PASS MangaDex language consent: declining preserves settings, accepting imports with explicit consent')
                c.evaluate(f'openSeries({json.dumps(sid)})');c.evaluate(f'openChapter({json.dumps(cid)})');c.evaluate('Manga.edit()')
                c.wait("document.querySelector('.mg-editor')")
                print('PASS MangaDex: local Mock preview, Vietnamese/external labels, select two, OCR/translate, persisted chapters and rerun badges')
                c.evaluate('Manga.go(1)');c.wait("document.querySelector('.manga-image')?.naturalWidth===500")
                c.call('Emulation.setDeviceMetricsOverride',{'width':375,'height':812,'deviceScaleFactor':1,'mobile':True})
                c.wait('document.documentElement.clientWidth===375')
                assert c.evaluate('document.documentElement.scrollWidth<=375'),c.evaluate('document.documentElement.scrollWidth')
                c.evaluate('Manga.edit()');c.wait("!document.querySelector('.mg-editor')")
                (ROOT/'.pytest_cache/manga-reader-375.png').write_bytes(base64.b64decode(c.call('Page.captureScreenshot')['data']))
                print('PASS manga: import, Mock OCR/translation, saved edit/drag, PNG/CBZ, page navigation, 375px')
                c.evaluate('Manga.bookmark()');c.wait('getBm()===1')
                c.evaluate("Manga.settings('reading_direction','vertical')")
                c.evaluate(f'NTOffline.download({json.dumps(sid)})')
                assert c.evaluate(f'NTOffline.index()[{json.dumps(sid)}].images')==2
                c.wait('!NTOffline.busy')
                stop(server)
                c.offline(True);c.reload()
                c.wait("typeof S!=='undefined' && S.meta && NTOffline.offline",45)
                c.evaluate(f'openSeries({json.dumps(sid)})');c.wait('S.chapters.length===1')
                c.evaluate(f'openChapter({json.dumps(cid)})');c.wait("document.querySelector('.manga-stage[data-page=\"1\"] .manga-image')?.naturalWidth===500")
                assert c.evaluate('Manga.position()')==1
                assert c.evaluate("document.querySelector('.manga-bubble .mg-text').textContent.length>0")
                for family in ('Patrick Hand','Bangers','Comic Neue'):
                    assert c.evaluate(f'''(async()=> (await document.fonts.load('16px "{family}"', 'MẸ KIẾP!')).length>0)()''')
                c.evaluate("Manga.setMode('original')")
                assert c.evaluate("getComputedStyle(document.querySelector('.manga-bubble')).visibility==='hidden'")
                c.evaluate("Manga.setMode('translated');Manga.go(-1)");c.wait("document.querySelector('.manga-image')?.naturalWidth===400")
                c.evaluate('Manga.go(1)')
                c.wait("document.querySelector('.manga-stage[data-page=\"1\"]').getBoundingClientRect().top<innerHeight/2")
                c.wait('getPos()===1')
                c.evaluate("(()=>{const sample=structuredClone(S.chapter.pages[0]);S.chapter.pages=Array.from({length:100},(_,i)=>({...structuredClone(sample),bubbles:sample.bubbles.map((b,j)=>({...b,id:i.toString(16).padStart(8,'0')+j.toString(16).padStart(2,'0')}))}));renderMain();Manga.go(-1)})()")
                c.wait("document.querySelector('.manga-stage[data-page=\"0\"] .manga-bubble').style.fontSize!==''")
                assert c.evaluate("document.querySelector('.manga-stage[data-page=\"99\"] .manga-bubble').style.fontSize===''"),'Far pages were eagerly fitted'
                c.evaluate("document.querySelector('.manga-stage[data-page=\"99\"]').scrollIntoView({block:'start',behavior:'instant'})")
                c.wait("document.querySelector('.manga-stage[data-page=\"99\"] .manga-bubble').style.fontSize!==''")
                print('PASS review: dark/oval overlays and pixels, OCR estimate, click/Delete, JPEG CBZ/progress, 100-page lazy fitting')
                print('PASS manga: cold launch with server stopped, page images, Vietnamese overlay/font, bookmark and original toggle')
            except Exception:
                log.flush();print((folder/'log').read_text(encoding='utf8',errors='replace')[-6000:]);raise
            finally:
                if browser:stop(browser)
                stop(server)


if __name__=='__main__':main()
