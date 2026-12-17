"""Chạy extractor.js của tiện ích trong Chrome thật trên các trang mẫu mô phỏng website khó.

Chạy tay: .venv/Scripts/python.exe tests/check_extractor_browser.py
Không dùng mạng ngoài: trang mẫu phục vụ từ 127.0.0.1, dữ liệu là chữ tổng hợp.
"""
import functools
import http.server
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.check_pwa_browser import CDP, port, ROOT  # noqa: E402

EXT = ROOT / 'browser-extension'
PROSE = 'The traveller stopped by the river and carefully opened the old map. A new path appeared beyond the forest. '

PAGES = {
    'title/book/chapter/fixture.html': '''<!doctype html><title>Fixture Fire - Chapter 2.5</title>
      <style>.reader-page{width:420px;height:620px}.reader-surface img{width:400px;height:600px}</style>
      <button aria-label="Reader settings" onclick="document.querySelector('#settings').hidden=false">Settings</button>
      <aside id="settings" hidden><button onclick="document.querySelector('main').className='reader-surface reader-surface--strip'">Long strip</button><button class="settings__done" onclick="this.parentElement.hidden=true">Done</button></aside>
      <main class="reader-surface reader-surface--paged"><div class="reader-strip">
        <div class="reader-page" data-index="0"><img class="reader-page__image" src="/fixture/z.png" width="400" height="600"></div>
        <div class="reader-page" data-index="1"><img class="reader-page__image" data-src="/fixture/a.png" src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==" width="400" height="600"></div>
        <div class="reader-page" data-index="2"><canvas width="400" height="600"></canvas></div>
        <div class="reader-ad"><img src="/fixture/z.png" width="400" height="600"></div>
        <a href="https://ads.example.org"><img src="/fixture/z.png" width="400" height="600"></a>
        <img src="/fixture/banner.png" width="900" height="60">
      </div></main><button class="reader-progress__segment" aria-label="Page 1 of 3"></button>
      <button aria-label="Next chapter (3)" onclick="history.pushState({},'', '/title/book/chapter/next')">Next</button>
      <script>new IntersectionObserver(entries=>entries.forEach(e=>{if(!e.isIntersecting)return;const img=e.target.querySelector('[data-src]');if(img){img.src=img.dataset.src;img.removeAttribute('data-src')}const c=e.target.querySelector('canvas');if(c){c.getContext('2d').fillStyle='#557799';c.getContext('2d').fillRect(0,0,400,600)}})).observe(document.querySelector('[data-index="1"]'));
      new IntersectionObserver(entries=>entries.forEach(e=>{if(e.isIntersecting){let c=e.target;c.getContext('2d').fillStyle='#557799';c.getContext('2d').fillRect(0,0,400,600)}})).observe(document.querySelector('canvas'));</script>''',
    'read/book/one': '''<!doctype html><title>Fixture Atsu - Chapter 3.5</title>
      <button onclick="document.querySelector('#atsu-page-group-0').id='reader-scroll-inner'"><svg data-icon="read-ttb"></svg>Vertical</button>
      <select><option value="0">Page 1</option><option value="1">Page 2</option></select>
      <select><option value="one">Chapter 3.5</option><option value="two">Chapter 4</option></select>
      <div id="atsu-page-group-0"><img src="/fixture/z.png" width="400" height="600"><img src="/fixture/a.png" width="400" height="600"><div class="ads"><img src="/fixture/z.png"></div></div>''',
    'title/book/chapter/blank.html': '''<!doctype html><title>Blank - Chapter 1</title><main class="reader-surface reader-surface--strip"><div class="reader-page"><canvas width="400" height="600"></canvas></div></main><button class="reader-progress__segment" aria-label="Page 1 of 1"></button>''',
    'read/book/stale': '''<!doctype html><title>Stale - Chapter 3</title><select><option>Page 1</option></select><div id="reader-scroll-inner"><img src="/static/pages/book/old/0.png" width="400" height="600"></div>''',
    'manga/1.html': '''<!doctype html><title>Chapter 1</title><h1>Chapter 1</h1>
      <div class="reader-area"><img src="/img/page-2.jpg" width="900" height="1200"><img src="/img/page-1.jpg" width="900" height="1200"></div>
      <a href="/manga/2.html">Next Chapter</a>''',
    # h1 là tên truyện có số, tiêu đề chương nằm trong bài; ảnh lazy-load, icon nhỏ, chữ ẩn chống sao chép,
    # nút chương tiếp chỉ có icon, breadcrumb trỏ về chính trang
    'c/5.html': f'''<!doctype html><title>Eighty Six Chapter 5 - Reader</title>
      <nav class="breadcrumb"><a href="/">Home</a> › <a href="/book/86">Eighty Six</a> › <a href="/c/5.html">Chapter 5</a></nav>
      <h1>86 – Eighty Six</h1>
      <div id="chapter-content"><h2>Chapter 5: Rain</h2><p>{PROSE}<span style="display:none">JUNK-TEXT</span></p>
        <p><img src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" data-src="/img/real-5.jpg" width="800" height="600"></p>
        <p><a href="https://ko-fi.com/x"><img src="/img/kofi.png" width="30" height="30"></a></p>
        <p>{PROSE}</p></div>
      <a class="btn-prev" href="/c/4.html"><i class="icon-left"></i></a><a class="btn-next" href="/c/6.html"><i class="icon-right"></i></a>''',
    # chương chỉ có ảnh minh họa
    'v1/illustrations.html': '''<!doctype html><title>Volume 1 Illustrations</title><h1 class="entry-title">Chapter 0.5: Illustrations</h1>
      <div class="entry-content"><p>Color pages</p><img src="/img/1.jpg" width="900" height="1200"><img src="/img/2.jpg" width="900" height="1200"></div>
      <a href="/c/1.html">Next Chapter »</a>''',
    # nút tiếp tiếng Việt, một nút "tiếp" bị vô hiệu đứng trước, ảnh chỉ có trong <noscript>
    'vn/12.html': f'''<!doctype html><title>Chương 12</title><h1 class="chapter-title">Chương 12: Mưa</h1>
      <a href="javascript:void(0)">Chương sau</a>
      <div class="chapter-c"><p>{PROSE}</p><img class="lazy" src="/img/placeholder.gif" width="700" height="400"><noscript><img src="/img/thuc.jpg"></noscript><p>{PROSE}</p></div>
      <div class="nav"><a href="/vn/11.html">‹ Chương trước</a> <a href="/vn/13.html">Chương sau ›</a></div>''',
    # tiếng Nhật: ruby, nút 次の話, chương cuối có "tiếp" trỏ về chính trang
    'ja/3.html': f'''<!doctype html><title>第３話</title><h1>第３話 旅立ち</h1>
      <div id="chapter-content"><p><ruby>漢字<rt>かんじ</rt></ruby>を読む。{PROSE}</p><p>{PROSE}</p></div>
      <a href="/ja/3.html">次の話</a>''',
}


def main():
    chrome = next((p for p in [shutil.which('chrome'), r'C:\Program Files\Google\Chrome\Application\chrome.exe',
                               r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe'] if p and Path(p).exists()), None)
    if not chrome:
        print('SKIP Chrome not found'); return
    failures = 0

    def check(ok, label):
        nonlocal failures
        print(('PASS ' if ok else 'FAIL ') + label)
        failures += not ok

    with tempfile.TemporaryDirectory() as tmp:
        site = Path(tmp) / 'site'
        for name, html in PAGES.items():
            (site / name).parent.mkdir(parents=True, exist_ok=True)
            (site / name).write_text('<meta charset="utf-8">' + html, encoding='utf-8')
        (site/'fixture').mkdir()
        for name,color,size in [('z.png','#449988',(400,600)),('a.png','#994455',(400,600)),('banner.png','#888888',(900,60))]:
            Image.new('RGB',size,color).save(site/'fixture'/name)
        stale=site/'static/pages/book/old/0.png';stale.parent.mkdir(parents=True);shutil.copyfile(site/'fixture/z.png',stale)
        for name in ('vendor/Readability.js', 'manga-profiles.js', 'extractor.js'):
            (site / '_ext' / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(EXT / name, site / '_ext' / name)

        class Quiet(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *args): pass
            def handle(self):
                try:super().handle()
                except (ConnectionResetError,BrokenPipeError):pass
            def guess_type(self,path):
                return 'text/html' if Path(path).name in ('one','stale') else super().guess_type(path)
        handler = functools.partial(Quiet, directory=str(site))
        server = http.server.ThreadingHTTPServer(('127.0.0.1', port()), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        other=http.server.ThreadingHTTPServer(('127.0.0.1',port()),handler)
        threading.Thread(target=other.serve_forever,daemon=True).start()
        tainted=site/'title/book/chapter/tainted.html'
        tainted.write_text(f'''<title>Tainted - Chapter 1</title><main class="reader-surface reader-surface--strip"><div class="reader-page"><canvas id="c" width="400" height="600"></canvas></div></main><button class="reader-progress__segment" aria-label="Page 1 of 1"></button><img hidden src="http://127.0.0.1:{other.server_address[1]}/fixture/z.png" onload="document.querySelector('#c').getContext('2d').drawImage(this,0,0)">''',encoding='utf8')
        origin = f'http://127.0.0.1:{server.server_address[1]}'
        debug_port = port()
        browser = subprocess.Popen([chrome, '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
                                    f'--user-data-dir={Path(tmp) / "profile"}', f'--remote-debugging-port={debug_port}', 'about:blank'],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            from urllib.request import urlopen
            for _ in range(100):
                try:
                    targets = json.load(urlopen(f'http://127.0.0.1:{debug_port}/json', timeout=2)); break
                except OSError:
                    time.sleep(0.1)
            cdp = CDP(next(t for t in targets if t['type'] == 'page')['webSocketDebuggerUrl'])
            # CDP helper chỉ gửi được biểu thức < 64 KB: nạp script qua thẻ <script> từ máy chủ mẫu
            inject = ("['/_ext/vendor/Readability.js','/_ext/manga-profiles.js','/_ext/extractor.js'].reduce((p,src)=>p.then(()=>new Promise((ok,no)=>"
                      "{const s=document.createElement('script');s.src=src;s.onload=ok;s.onerror=no;document.head.append(s);})),Promise.resolve()).then(()=>0)")
            for name in ('runner.js', 'timer-worker.js', 'background.js'):
                (site / '_ext' / name).write_text((EXT / name).read_text(encoding='utf-8'), encoding='utf-8')
                cdp.call('Page.navigate', {'url': f'{origin}/c/5.html'}); cdp.wait("document.readyState === 'complete'")
                ok = cdp.evaluate(f"fetch('/_ext/{name}').then(r=>r.text()).then(t=>{{ try {{ new Function(t); return true; }} catch (e) {{ return String(e); }} }})")
                check(ok is True, f'{name} parses {"" if ok is True else ok}')

            def extract(path, options=None):
                cdp.call('Page.navigate', {'url': f'{origin}/{path}'})
                cdp.wait("document.readyState === 'complete' && document.body")
                cdp.evaluate(inject)
                return cdp.evaluate(f'globalThis.NovelImporter.extractPage({json.dumps(options or {})})')

            p = extract('c/5.html')
            check(p['next_url'] == f'{origin}/c/6.html', 'icon-only next button found')
            check('JUNK-TEXT' not in p['html'], 'hidden anti-copy text removed')
            check(p['imageUrls'] == [f'{origin}/img/real-5.jpg'], f'lazy image kept, tiny sponsor icon dropped: {p["imageUrls"]}')
            check('Eighty Six Chapter 5 - Reader' in p['titles'], 'page <title> sent as extra title')
            check(p['series_url'] == f'{origin}/book/86', f'breadcrumb ignores current page: {p["series_url"]}')

            p = extract('v1/illustrations.html')
            check(p is not None and len(p['imageUrls']) == 2, 'illustration-only chapter extracted')
            check(p and p['next_url'] == f'{origin}/c/1.html', 'next chapter with » arrow')
            p = extract('manga/1.html', {'content_type':'manga'})
            check(p and p['imageUrls']==[f'{origin}/img/page-2.jpg',f'{origin}/img/page-1.jpg'], 'manga image reader without prose, DOM page order preserved')

            p = extract('vn/12.html')
            check(p['next_url'] == f'{origin}/vn/13.html', f'Vietnamese next, disabled link skipped: {p["next_url"]}')
            check(p['imageUrls'] == [f'{origin}/img/thuc.jpg'], f'noscript image used instead of placeholder: {p["imageUrls"]}')
            check('Chương trước' not in p['html'] and 'Chương sau' not in p['html'], 'navigation removed from content')

            p = extract('ja/3.html')
            check(p['next_url'] == '', 'next link to the same page is ignored')
            check('漢字' in p['html'], 'Japanese text kept')

            p = extract('c/5.html', {'content_selector': '##bad'})
            check('error' in p and 'selector' in p['error'], 'invalid selector returns a readable error')
            cdp.evaluate('globalThis.__NovelImporterStale = true')
            check(cdp.evaluate('globalThis.NovelImporter.extractPage({})') == {'stale': True}, 'old page marked stale is never read')

            def profile_page(path,host,wait_ready=True):
                cdp.call('Page.navigate',{'url':origin+'/'+path});cdp.wait("document.readyState==='complete'")
                cdp.evaluate(inject)
                cdp.evaluate(f'NovelMangaProfiles.current=()=>NovelMangaProfiles.profiles[{json.dumps(host)}]')
                end=time.monotonic()+15
                while time.monotonic()<end:
                    result=cdp.evaluate("NovelImporter.extractPage({content_type:'manga'})")
                    if not wait_ready or not result.get('profile_progress'):return result
                    time.sleep(.15)
                raise AssertionError('Manga profile did not finish preparing local fixture')

            p=profile_page('title/book/chapter/fixture.html','mangafire.to')
            check('error' not in p and len(p.get('imageUrls',[]))==3,'MangaFire: switch Long strip, scroll lazy image, capture canvas, remove banner/ad')
            check(p['imageUrls'][0].endswith('/z.png') and p['imageUrls'][1].endswith('/a.png'),'manga pages keep DOM order, not filename order')
            canvas=cdp.evaluate('NovelImporter.captureImage('+json.dumps(p['imageUrls'][2])+')')
            check(canvas.get('mime')=='image/webp' and bool(canvas.get('data')),'canvas is sent as WebP base64')
            check(p['next_action'] and cdp.evaluate('NovelMangaProfiles.advance()'),'MangaFire icon next-chapter button is used after capture')
            check(cdp.evaluate("location.pathname.endsWith('/next')"),'MangaFire next button changes URL')
            p=profile_page('read/book/one','atsu.moe')
            check(len(p.get('imageUrls',[]))==2 and p['next_url']==origin+'/read/book/two','atsu: enable vertical reader, native chapter select, exclude ad')
            p=profile_page('title/book/chapter/tainted.html','mangafire.to')
            check('tainted' in p.get('error','') and not p.get('html'),'tainted canvas reports an error, never a blank page')
            profile_page('title/book/chapter/blank.html','mangafire.to',False)
            error=cdp.evaluate("(()=>{try{NovelMangaProfiles.step({content_type:'manga'},Date.now()+61000);return ''}catch(e){return e.message}})()")
            check('0/1' in error and '60' in error,'timeout reports incomplete N/M pages')
            p=profile_page('read/book/stale','atsu.moe',False)
            check(p.get('profile_progress',{}).get('loaded')==0,'atsu rejects already-loaded images from a previous SPA chapter')
        finally:
            browser.terminate(); server.shutdown();other.shutdown();server.server_close();other.server_close()
            try: browser.wait(10)
            except subprocess.TimeoutExpired: browser.kill()
    print('ALL PASS' if not failures else f'{failures} FAILED')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
