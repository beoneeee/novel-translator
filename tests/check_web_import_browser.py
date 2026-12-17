"""Real Chrome extraction tests against isolated synthetic chapter websites."""
import base64
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import tempfile
import threading
import time

try:
    from .check_pwa_browser import CDP, http, port, ROOT
except ImportError:
    from check_pwa_browser import CDP, http, port, ROOT


def main():
    chrome = Path(r'C:\Program Files\Google\Chrome\Application\chrome.exe')
    prose = 'The traveller stopped by the river and studied the old map. A new path appeared beyond the forest. '
    png = (ROOT / 'static/icons/icon-192.png').read_bytes()
    fixtures = {
        '/wp': '<h1>Site name</h1><article><h1 class="entry-title">WM – Chapter 313: Test ②</h1><div class="entry-content">'
            '<p><a href="/previous">Previous Chapter</a> | <a href="/proper-next">Next Chapter</a></p>'
            f'<p>{prose}</p><img src="/blank" data-src="/first.png"><p>{prose}</p><img src="/blank" data-original="/second.png">'
            '<p>Support my translations</p><img src="/sponsor.png"></div></article><a rel="next" href="/wrong-book">Next Post</a>',
        '/generic': f'<main><h1 class="chapter-title">Chapter 232.5: Meeting</h1><section class="chapter-content"><p>{prose}</p>'
            f'<figure><img src="/loaded.png"></figure><p>{prose}</p><div class="comments">Do not import comments.</div>'
            '</section><a rel="next" href="/ch/233">→</a><a href="/book">Table of Contents</a></main>',
        '/unknown': '<header>Site banner</header><main><article><h1>Chapter 9: A long journey</h1>'
            + ''.join(f'<p>{prose * 3}</p>' for _ in range(6))
            + '</article></main><nav><a href="/ten">Chương tiếp</a></nav><footer>Footer noise</footer>',
        '/custom': f'<h1>Site logo</h1><div id="heading">第12話 タイトル</div><div id="text"><p>{prose}</p></div><a id="go" href="/13">Continue the journey</a>',
        '/last': f'<h1 class="chapter-title">Chapter 100</h1><div class="chapter-content"><p>{prose}</p></div><a aria-disabled="true" href="#">Next Chapter</a>',
        # ảnh inline cỡ thật (ảnh 1×1 là pixel theo dõi/ảnh đệm nên bị bỏ có chủ đích)
        '/inline': f'<h1>Chapter 1</h1><div class="chapter-content"><p>{prose}</p><img src="data:image/png;base64,{base64.b64encode(png).decode()}"></div>',
        '/challenge': '<title>Just a moment...</title><h1>Checking your browser</h1><article><p>'+prose*4+'</p><form id="challenge-form"></form></article>',
    }
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/Readability.js':
                content=(ROOT/'browser-extension/vendor/Readability.js').read_bytes(); mime='text/javascript'
            elif self.path == '/loaded.png':
                # Browser context sends the site cookie; the extension/server need not export it.
                if 'chapter-session=yes' not in self.headers.get('Cookie',''):
                    self.send_response(403); self.end_headers(); return
                content=png; mime='image/png'
            else:
                content=fixtures.get(self.path,'').encode(); mime='text/html; charset=utf-8'
            self.send_response(200)
            self.send_header('Content-Type',mime)
            if mime.startswith('text/html'): self.send_header('Set-Cookie','chapter-session=yes; SameSite=Lax; Path=/')
            self.end_headers(); self.wfile.write(content)
        def log_message(self,*args): pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    with tempfile.TemporaryDirectory(prefix='nt-import-browser-') as tmp:
        debug=port()
        with (Path(tmp)/'chrome.log').open('w') as log:
            browser=subprocess.Popen([str(chrome),'--headless=new','--disable-gpu','--no-first-run','--no-default-browser-check',
                '--no-proxy-server','--host-resolver-rules=MAP fiction.example 127.0.0.1, MAP reigokaitranslations.com 127.0.0.1',
                f'--remote-debugging-port={debug}',f'--user-data-dir={Path(tmp)/"profile"}','about:blank'],stdout=log,stderr=log)
            try:
                for _ in range(100):
                    if browser.poll() is not None:
                        raise RuntimeError('Chrome could not start: '+(Path(tmp)/'chrome.log').read_text(errors='replace'))
                    try:
                        tab=next(t for t in http(f'http://127.0.0.1:{debug}/json/list') if t.get('type')=='page'); break
                    except (OSError,StopIteration): time.sleep(.1)
                cdp=CDP(tab['webSocketDebuggerUrl'])
                extractor=(ROOT/'browser-extension/extractor.js').read_text(encoding='utf-8')
                def extract(path,options=None,host='fiction.example'):
                    cdp.call('Page.navigate',{'url':f'http://{host}:{server.server_port}{path}'})
                    cdp.wait(f'location.pathname === {json.dumps(path)} && document.readyState === "complete"')
                    cdp.evaluate("new Promise((resolve,reject)=>{let s=document.createElement('script');s.src='/Readability.js';s.onload=()=>resolve(true);s.onerror=reject;document.head.append(s)})")
                    cdp.evaluate(extractor)
                    return cdp.evaluate('NovelImporter.extractPage('+json.dumps(options or {})+')')
                wp=extract('/wp',host='reigokaitranslations.com')
                assert wp['title'].startswith('WM – Chapter 313')
                assert wp['next_url'].endswith('/proper-next')
                assert len(wp['imageUrls'])==2 and wp['imageUrls'][0].endswith('/first.png') and wp['imageUrls'][1].endswith('/second.png')
                assert 'sponsor.png' not in wp['html'] and 'Next Chapter' not in wp['html']
                generic=extract('/generic')
                assert generic['next_url'].endswith('/ch/233') and generic['series_url'].endswith('/book')
                assert 'Do not import comments' not in generic['html'] and len(generic['imageUrls'])==1
                captured=cdp.evaluate('NovelImporter.captureImage('+json.dumps(generic['imageUrls'][0])+')')
                assert captured['mime']=='image/png' and captured['data']
                # A later request can fail while an image is already displayed; canvas preserves it.
                cdp.evaluate("window.realFetch=fetch; window.fetch=async()=>({ok:false,status:403})")
                fallback=cdp.evaluate('NovelImporter.captureImage('+json.dumps(generic['imageUrls'][0])+')')
                assert fallback['mime']=='image/png' and fallback['data']
                unknown=extract('/unknown')
                assert unknown['next_url'].endswith('/ten') and 'Footer noise' not in unknown['html'] and prose.strip() in unknown['html']
                custom=extract('/custom',{'content_selector':'#text','title_selector':'#heading','next_selector':'#go'})
                assert custom['title']=='第12話 タイトル' and custom['next_url'].endswith('/13')
                last=extract('/last')
                assert last['next_url']=='' and last['warnings']
                inline=extract('/inline')
                assert '/__novel_importer_inline__/' in inline['imageUrls'][0]
                captured=cdp.evaluate('NovelImporter.captureImage('+json.dumps(inline['imageUrls'][0])+')')
                assert captured['mime']=='image/png' and captured['data']
                assert extract('/challenge') is None, 'A verification page must never become a chapter'
                print('PASS: Chrome extracts WordPress, generic/readability/custom layouts, decimal/multilingual titles, lazy/inline images, next/end links and image session/canvas fallbacks.')
            finally:
                # Chrome subprocesses can retain chrome.log after the parent exits on Windows.
                from check_manga_browser import stop
                if 'cdp' in locals():
                    try:cdp.call('Browser.close')
                    except (OSError,RuntimeError):pass
                stop(browser)
                server.shutdown(); server.server_close()
                if os.name=='nt':time.sleep(.3)


if __name__=='__main__': main()
