"""Workspace integration and visual QA in isolated Chromium, data, and app copy.

Run with .venv Python after building static/ui-shell.js and static/ui-shell.css.
No production data, .env file, API key, or user browser profile is read.
Screenshots are written to .pytest_cache/workspaces-*.png.
"""
from __future__ import annotations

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


VI_PARAGRAPHS = [
    'Buổi sớm, những tia nắng đầu tiên xuyên qua tán lá. Tôi mở cánh cửa dẫn vào thư viện, nơi các câu chuyện đang chờ được kể.',
    'Trên bàn là một cuốn sách đã cũ. Bìa sách có màu xanh dịu, góc giấy hơi sờn, nhưng những con chữ vẫn sáng rõ như ngày đầu.',
    '“Chúng ta sẽ bắt đầu từ đây,” cô nói. Ngoài cửa sổ, con đường nhỏ chạy qua khu vườn rồi biến mất giữa những ngọn đồi xa.',
]
SRC_PARAGRAPHS = [
    'At dawn the first sunlight passed through the leaves. I opened the door to a quiet library, where new stories were waiting to be told.',
    'An old book lay on the table. Its green cover was worn at the edges, but the words were as clear as on the first day.',
    'We shall begin here, she said. Outside the window a narrow path crossed the garden and disappeared among the distant hills.',
]


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def settle(cdp):
    cdp.evaluate('document.fonts.ready.then(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))))')


def viewport(cdp, width, height, mobile=False):
    cdp.call('Emulation.setDeviceMetricsOverride', {'width': width, 'height': height,
             'deviceScaleFactor': 1, 'mobile': mobile})
    settle(cdp)


def screenshot(cdp, name):
    settle(cdp)
    output = ROOT / '.pytest_cache' / f'workspaces-{name}.png'
    output.parent.mkdir(exist_ok=True)
    shot = cdp.call('Page.captureScreenshot', {'format': 'png', 'captureBeyondViewport': False})
    output.write_bytes(base64.b64decode(shot['data']))
    print('Screenshot:', output, flush=True)
    metrics = cdp.evaluate('''(() => ({width: innerWidth,
      document: document.documentElement.scrollWidth, body: document.body.scrollWidth,
      offenders: [...document.querySelectorAll('body *')].filter(e => e.getBoundingClientRect().right > innerWidth + 2
        && getComputedStyle(e).position !== 'fixed').slice(0, 12).map(e => ({tag:e.tagName,cls:e.className,
        right:Math.round(e.getBoundingClientRect().right)}))}))()''')
    check(max(metrics['document'], metrics['body']) <= metrics['width'] + 1,
          f'Horizontal overflow in {name}: {metrics}')
    clipped_cards = cdp.evaluate('''[...document.querySelectorAll('.nt-book-card')].map(card => {
      const bounds = card.getBoundingClientRect();
      const cover = card.querySelector('.nt-book-cover')?.getBoundingClientRect();
      const title = card.querySelector('.nt-book-title')?.getBoundingClientRect();
      const footer = card.querySelector('.nt-book-footer')?.getBoundingClientRect();
      return {height:Math.round(bounds.height), coverHeight:Math.round(cover?.height || 0),
        titleBottom:Math.round((title?.bottom || bounds.top)-bounds.top),
        footerBottom:Math.round((footer?.bottom || bounds.top)-bounds.top),
        text:card.querySelector('.nt-book-title')?.textContent};
    }).filter(c => c.height < 240 || c.coverHeight < 180 || c.titleBottom > c.height + 2 || c.footerBottom > c.height + 2)''')
    check(not clipped_cards, f'Clipped book cards in {name}: {clipped_cards}')


def navigate(cdp, url):
    cdp.call('Page.navigate', {'url': url})
    cdp.wait("typeof S !== 'undefined' && S.meta && document.querySelector('.nt-library')")
    settle(cdp)


def make_books(origin):
    titles = [
        ('Phá đảo dị giới cùng Nữ Thần không tín đồ', 'Isekai · Phiêu lưu'),
        ('Những ngày yên bình bên khu vườn mùa hạ', 'Đời thường · Chữa lành'),
        ('Bên kia chân trời, nơi những vì sao vẫn đang chờ đợi', 'Fantasy · Phiêu lưu'),
        ('Người lữ hành và bí mật của thành phố trong sương', 'Huyền bí · Kỳ ảo'),
    ]
    books = []
    for index, (title, genre) in enumerate(titles):
        series = http(origin + '/api/series', {'title': title, 'genre': genre,
            'provider': 'mock', 'source_lang': 'en', 'use_summary': False,
            'detect_new_terms': False, 'auto_graph': False, 'auto_repair_terms': False,
            'chunk_chars': 220})
        sid = series['id']
        books.append(sid)
        for chapter in range(1, 4):
            base = origin + f'/api/series/{sid}/chapters'
            http(base, {'number': chapter, 'title': f'Chapter {chapter}: A new beginning',
                        'text': '\n\n'.join(SRC_PARAGRAPHS)})
            path = base + f'/{chapter:04d}'
            http(path, {'title_vi': f'Chương {chapter}: Cánh cửa của những câu chuyện'}, 'PATCH')
            for paragraph, vi in enumerate(VI_PARAGRAPHS, 1):
                http(path + f'/paragraphs/{paragraph}', {'vi': vi}, 'PATCH')
        if index < 2:
            http(origin + f'/api/series/{sid}/reading', {
                'last': {'cid': '0002', 'para': 2, 'total': 3, 'number': 2,
                         'label': 'Chương 2: Cánh cửa của những câu chuyện',
                         'at': int(time.time() * 1000) - index * 20000},
                'pos': {'0002': 2},
            }, 'PATCH')
    return books


def main():
    chrome = next((p for p in [shutil.which('chrome'),
        r'C:\Program Files\Google\Chrome\Application\chrome.exe',
        r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'] if p and Path(p).exists()), None)
    if not chrome:
        raise SystemExit('Chrome or Edge is required for this browser check')
    for asset in ('ui-shell.js', 'ui-shell.css', 'workspace.css'):
        if not (ROOT / 'static' / asset).is_file():
            raise SystemExit(f'Build the UI first: missing static/{asset}')
    with tempfile.TemporaryDirectory(prefix='nt-workspaces-') as temporary:
        folder = Path(temporary)
        # Copy executable application code/assets, never .env or production story data.
        shutil.copytree(ROOT / 'app', folder / 'app', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        shutil.copytree(ROOT / 'static', folder / 'static', ignore=shutil.ignore_patterns('*.zip'))
        server_port, debug_port = port(), port()
        origin = f'http://127.0.0.1:{server_port}'
        environment = {**os.environ, 'NT_DATA_DIR': str(folder / 'data'), 'NT_SKIP_DOTENV':'1'}
        # Empty provider credentials also prevent inherited environment values being used.
        for provider in ('GEMINI', 'ANTHROPIC', 'OPENAI', 'COMPAT'):
            environment[provider + '_API_KEY'] = ''
            environment[provider + '_API_KEYS'] = ''
        bootstrap = folder / 'serve_test.py'
        bootstrap.write_text('''import asyncio
import json
import uvicorn
from app.main import app
from app.providers.mock import MockProvider
from app.providers.base import LLMResult
original_complete = MockProvider.complete
async def slow_mock(self, **kwargs):
    await asyncio.sleep(0.35)
    if kwargs.get('task') == 'context_review' and any('FORMAT_BAD_REVIEW' in item['source'] for item in json.loads(kwargs['user'])['items']):
        return LLMResult(text='not a valid review response')
    return await original_complete(self, **kwargs)
MockProvider.complete = slow_mock
@app.middleware('http')
async def phone_client(request, call_next):
    if request.headers.get('x-nt-test-phone') == '1':
        request.scope['client'] = ('192.168.1.20', 1234)
    return await call_next(request)
uvicorn.run(app, host='127.0.0.1', port=''' + str(server_port) + ''')
''', encoding='utf-8')
        browser = server = None
        cdp = None
        with (folder / 'server.log').open('w') as server_log, (folder / 'chrome.log').open('w') as browser_log:
            try:
                server = subprocess.Popen([sys.executable, str(bootstrap)], cwd=folder,
                                          env=environment, stdout=server_log, stderr=server_log)
                for _ in range(100):
                    try:
                        http(origin + '/api/meta')
                        break
                    except OSError:
                        if server.poll() is not None:
                            raise RuntimeError((folder / 'server.log').read_text(errors='replace'))
                        time.sleep(.1)
                else:
                    raise RuntimeError('Isolated server did not start')
                books = make_books(origin)
                sid = books[0]
                series_url = origin + '/api/series/' + sid
                browser = subprocess.Popen([chrome, '--headless=new', '--disable-gpu', '--no-first-run',
                    '--no-default-browser-check', f'--user-data-dir={folder / "profile"}',
                    f'--remote-debugging-port={debug_port}', '--window-size=1440,1100', origin],
                    stdout=browser_log, stderr=browser_log)
                for _ in range(100):
                    try:
                        tabs = http(f'http://127.0.0.1:{debug_port}/json/list')
                        target = next(t for t in tabs if t.get('type') == 'page')
                        break
                    except (OSError, StopIteration):
                        if browser.poll() is not None:
                            raise RuntimeError((folder / 'chrome.log').read_text(errors='replace'))
                        time.sleep(.1)
                else:
                    raise RuntimeError('Chrome debugger did not start')
                cdp = CDP(target['webSocketDebuggerUrl'])
                cdp.call('Network.enable')
                cdp.wait("typeof S !== 'undefined' && S.meta && window.NTUI && document.querySelector('.nt-book-card') && navigator.serviceWorker.controller")
                cdp.wait("document.querySelector('.nt-brand-mark img')?.naturalWidth > 0 && document.querySelector('.nt-header-logo')?.naturalWidth > 0")
                check(cdp.evaluate("getComputedStyle(document.querySelector('.nt-brand-mark img')).imageRendering === 'pixelated' && document.querySelector('link[rel=icon]').href.endsWith('/icons/pixel-cat-64.png')"), 'Pixel logo or favicon was not applied')
                viewport(cdp, 1440, 1100)
                check(cdp.evaluate("S.workspace === 'read' && readingWorkspace() && !canManage()"), 'Default must be Read')
                check(cdp.evaluate("document.querySelectorAll('.nt-book-card').length") == 4, 'Library must list four fixture books')
                check(cdp.evaluate("!document.querySelector('#side .nt-side-nav') && !document.querySelector('#side').textContent.includes('KHÔNG GIAN LÀM VIỆC')"), 'Duplicate workspace menu remains in sidebar')
                cdp.evaluate("document.querySelector('.nt-settings').click()")
                cdp.wait("!document.querySelector('#prefs').hidden")
                check(cdp.evaluate("document.querySelector('.nt-settings').getAttribute('aria-expanded') === 'true'"), 'Header settings does not announce open state')
                cdp.evaluate("document.querySelector('.sw-dark').closest('button').click()")
                check(cdp.evaluate("document.documentElement.dataset.theme === 'dark' && !document.querySelector('#prefs').hidden"), 'Home theme button failed')
                cdp.evaluate("document.querySelector('.sw-light').closest('button').click(); document.querySelector('.prefs-head button').click()")
                cdp.wait("document.querySelector('#prefs').hidden")
                check(cdp.evaluate("!document.querySelector('.nt-cover-edit, #cover-change')"), 'Read library exposes cover editing')
                cdp.evaluate("switchWorkspace('translate').then(() => openSeries(" + json.dumps(sid) + ", 'cover'))")
                cdp.wait("canManage() && document.querySelector('.cover-settings')")
                check(cdp.evaluate("S.tab === 'info' && ![...document.querySelectorAll('.tabs button')].some(b => b.textContent.trim() === 'Ảnh bìa') && [...document.querySelectorAll('.tabs button')].find(b => b.textContent.trim() === 'Thông tin truyện')?.nextElementSibling?.textContent.trim() === 'Văn phong & Prompt'"), 'Light Novel cover is not inside Story info tab')
                screenshot(cdp, 'studio-cover-1440')
                cdp.evaluate("document.querySelector('#cover-change').click()")
                cdp.wait("document.querySelector('#cover-dialog')?.open")
                cdp.evaluate("(async () => { const blob = await (await fetch('/icons/icon-192.png')).blob(); const dt = new DataTransfer(); dt.items.add(new File([blob], 'demo-cover.png', {type:'image/png'})); const input = document.querySelector('#cover-file'); input.files = dt.files; input.dispatchEvent(new Event('change',{bubbles:true})); })()")
                cdp.wait("!document.querySelector('#cover-save').disabled && document.querySelector('#cover-preview').naturalWidth > 0")
                screenshot(cdp,'cover-dialog')
                cdp.evaluate("document.querySelector('#cover-save').click()")
                cdp.wait("!document.querySelector('#cover-dialog').open && !desktopSaving && !NTOffline.busy && document.querySelector('.cover-settings img')?.naturalWidth > 0")
                cover_name= http(series_url)['cover']
                check(bool(cover_name), 'Cover upload did not save metadata')
                cdp.evaluate("switchWorkspace('read').then(goHome)")
                cdp.wait("document.querySelector('.nt-uploaded-cover img')?.naturalWidth > 0")
                print('PASS: single workspace navigation, actual header settings click, theme change and image cover upload',flush=True)
                check(cdp.evaluate("[...document.styleSheets].some(s => s.href?.endsWith('/ui-shell.css')) && [...document.styleSheets].some(s => s.href?.endsWith('/workspace.css'))"), 'New local stylesheets missing')
                screenshot(cdp, 'home-1440')

                cdp.evaluate(f'openSeries({json.dumps(sid)})')
                cdp.wait("document.querySelector('.reader-series') && document.querySelectorAll('.reader-chapter-row').length === 3")
                check(cdp.evaluate("!document.querySelector('.web-import') && !document.querySelector('.tabs') && !document.querySelector('.ch-bulk') && !document.querySelector('#cover-change, .cover-change')"), 'Read book view leaks management tools')
                screenshot(cdp, 'book-read-1440')
                cdp.evaluate("openChapter('0001')")
                cdp.wait("document.querySelector('.reading')")
                check(cdp.evaluate("S.chMode === 'read' && !document.querySelector('[onclick*=\"gotoPara\"]') && !document.querySelector('.read-missing button')"), 'Read chapter leaks edit/translate actions')
                cdp.evaluate("document.dispatchEvent(new KeyboardEvent('keydown', {key:'e', bubbles:true}));")
                check(cdp.evaluate("S.chMode === 'read' && !document.querySelector('#rows textarea')"), 'E shortcut must not edit from Read')
                cdp.evaluate('setBm(2)')
                screenshot(cdp, 'reader-1440')

                cdp.evaluate("switchWorkspace('translate')")
                cdp.wait("canManage() && document.querySelector('.web-import') && document.querySelector('.tabs')")
                check(cdp.evaluate("document.querySelector('.web-import summary').textContent === 'Nhập truyện từ link' && document.querySelector('#wi-allow-missing').checked"), 'Generic importer controls missing')
                cdp.evaluate("document.querySelector('#wi-url').value='https://fiction.example/ch/1'; webImportUrlChanged(); document.querySelector('#wi-content_selector').value='.story'; document.querySelector('#wi-next_selector').value='#next'; saveWebImportForm()")
                cdp.evaluate("document.querySelector('#wi-url').value='https://other.example/read/2'; webImportUrlChanged()")
                check(cdp.evaluate("document.querySelector('#wi-content_selector').value === ''"), 'Website selectors leaked into another site')
                cdp.evaluate("document.querySelector('#wi-url').value='https://fiction.example/ch/1'; webImportUrlChanged()")
                check(cdp.evaluate("document.querySelector('#wi-content_selector').value === '.story' && document.querySelector('#wi-next_selector').value === '#next'"), 'Website selector profile was not restored')
                cdp.evaluate("document.querySelector('#wi-count').value=1; document.querySelector('#wi-start-number').value=50; startWebImport()")
                cdp.wait("S.job?.kind === 'web_import' && jobActive()")
                bridge = cdp.evaluate("fetch('/api/web-import/bridge',{headers:{'X-Novel-Importer':'1'}}).then(r=>r.json())")
                check(bridge['options']['content_selector']=='.story' and bridge['options']['next_selector']=='#next' and bridge['options']['continue_on_image_error'], 'Importer request lost site options')
                cdp.evaluate('cancelJob()')
                cdp.wait('!jobActive()')
                print('PASS: generic importer form, per-site profiles, options sent to bridge and cancellation', flush=True)
                screenshot(cdp, 'studio-book-1440')
                cdp.evaluate("setTab('glossary')")
                cdp.wait("document.querySelector('#g-src') && !document.querySelector('#warning-review, #correction-rules')")
                check(cdp.evaluate("!document.querySelector('.reader-series')"), 'Glossary should remain a studio page')
                check(cdp.evaluate("!document.querySelector('.tabs [data-tab=graph]') && document.querySelector('.tabs [data-tab=characters]').textContent === 'Nhân vật'"), 'Characters tab should replace Knowledge graph')
                cdp.evaluate("setTab('warnings')")
                cdp.wait("S.warningReview !== null && document.querySelector('#warning-search') && document.querySelector('#correction-rules')")
                check(cdp.evaluate("S.tab === 'warnings' && !document.querySelector('#g-src')"), 'Warnings are not in a separate tab')
                http(series_url + '/characters', {'name_src': 'Mock', 'name_vi': 'Mốc', 'description': 'Nhân vật mẫu', 'faction': 'Vương quốc Mẫu'})
                cdp.evaluate("setTab('graph')")
                cdp.wait("S.tab === 'characters' && document.querySelector('.chars-table')")
                check(cdp.evaluate("document.querySelector('.chars-table').textContent.includes('Mốc')"), 'Character row missing')
                cdp.evaluate("S.charGroup='faction';renderMain()")
                cdp.wait("document.querySelector('.chars-group h4')?.textContent.includes('Vương quốc Mẫu')")
                cdp.evaluate("guessArcs()")
                cdp.wait("S.arcDraft && document.querySelector('.arc-draft')")
                cdp.evaluate("useArcDraft(); saveArcs()")
                cdp.wait("S.charOv && S.charOv.arcs.length === 2")
                cdp.evaluate("S.charGroup='arc';renderMain()")
                cdp.wait("document.querySelector('.chars-group h4')?.textContent.includes('Ngoài các arc') && [...document.querySelectorAll('.arcs-table input')].some(i => i.value === 'Arc mở đầu')")
                cdp.evaluate("document.querySelector('.char-act button').click()")
                cdp.wait("document.querySelector('.char-form')")
                note = 'Ghi chú nhân vật được chỉnh sửa tay.'
                cdp.evaluate("(() => { const i=document.querySelector('.char-form input[data-k=description]'); i.value=" + json.dumps(note) + "; document.querySelector('.char-form .primary').click(); })()")
                cdp.wait("S.charOv && S.charOv.characters.some(c => c.locked && c.description === " + json.dumps(note) + ")")
                screenshot(cdp, 'characters-1440')
                print('PASS: standalone warnings tab, characters tab replaces graph, grouping, AI arcs and manual edits', flush=True)
                cdp.evaluate("setTab('chapters'); openChapter('0001')")
                cdp.wait("S.chapter?.id === '0001'")
                cdp.evaluate("setChMode('edit')")
                cdp.wait("document.querySelector('#r-1 textarea')")
                edited = 'Bản dịch vừa được sửa và lưu trước khi chuyển sang khu vực đọc.'
                cdp.evaluate("(() => {const t=document.querySelector('#r-1 textarea');t.value=" + json.dumps(edited) + ";t.dispatchEvent(new Event('input',{bubbles:true}));})()")
                cdp.evaluate("void (window.workspaceSwitchPending = switchWorkspace('read'))")
                cdp.wait("document.querySelector('#leave-dlg')?.open")
                cdp.evaluate("document.querySelector('#leave-dlg button[value=stay]').click()")
                cdp.wait("!document.querySelector('#leave-dlg').open")
                check(cdp.evaluate("S.workspace === 'translate' && S.chMode === 'edit' && dirtyRows().length === 1"), 'Cancel must preserve unsaved studio edit')
                cdp.evaluate("void (window.workspaceSwitchPending = switchWorkspace('read'))")
                cdp.wait("document.querySelector('#leave-dlg')?.open")
                cdp.evaluate("document.querySelector('#leave-dlg button[value=save]').click()")
                cdp.wait("S.workspace === 'read' && document.querySelector('.reader-series')")
                check(http(series_url + '/chapters/0001')['paragraphs'][0]['vi'] == edited, 'Save-then-switch lost the paragraph')
                check(cdp.evaluate(f"S.reading[{json.dumps(sid)}].bookmark.para") == 2, 'Bookmark changed while switching workspace')
                print('PASS: real read/studio split, editing guards, glossary, dirty cancel and save, bookmark preservation', flush=True)

                cdp.evaluate("switchWorkspace('translate');")
                cdp.wait("canManage()")
                http(series_url + '/chapters', {'number': 4, 'text': '\n\n'.join(SRC_PARAGRAPHS)})
                cdp.evaluate("refreshCurrent().then(() => {renderMain(); renderJobBar();})")
                cdp.evaluate("doTranslate(['0004']);void 0")
                cdp.wait("!!document.querySelector('.tq-start')")
                cdp.evaluate("document.querySelector('.tq-start').click()")
                cdp.wait('jobActive()')
                job_id = cdp.evaluate('S.job.id')
                cdp.evaluate("switchWorkspace('read')")
                cdp.wait("readingWorkspace() && document.querySelector('.reader-series')")
                end = time.monotonic() + 20
                while time.monotonic() < end:
                    job = http(origin + '/api/jobs/' + job_id)
                    if job['status'] not in ('queued', 'running'):
                        break
                    time.sleep(.1)
                check(job['status'] == 'done', f'Translation stopped on workspace switch: {job}')
                cdp.wait("!jobActive() && S.chapters.some(c => c.id === '0004' && c.status === 'done')")
                print('PASS: mock translation completes while reading workspace is open', flush=True)

                cdp.evaluate("switchWorkspace('translate').then(goHome)")
                cdp.wait("document.querySelector('.nt-studio-row')")
                screenshot(cdp, 'studio-home-1440')
                check(cdp.evaluate("new URL(location.href).searchParams.get('workspace') === 'translate' && localStorage.getItem('nt.workspace') === 'translate'"), 'Workspace selection not remembered')
                cdp.reload()
                cdp.wait("S.workspace === 'translate' && document.querySelector('.nt-studio-row')")
                cdp.evaluate("switchWorkspace('read').then(goHome)")
                cdp.wait("document.querySelectorAll('.nt-book-card').length === 4")

                for theme in ('light', 'dark'):
                    cdp.evaluate(f"setPref('theme', {json.dumps(theme)})")
                    viewport(cdp, 375, 812, mobile=True)
                    screenshot(cdp, f'{theme}-home-375')
                viewport(cdp, 812, 375, mobile=True)
                screenshot(cdp, 'landscape-812')
                cdp.call('Emulation.setEmulatedMedia', {'features':[{'name':'prefers-reduced-motion','value':'reduce'}]})
                check(cdp.evaluate("matchMedia('(prefers-reduced-motion: reduce)').matches"), 'Reduced motion setting missing')
                viewport(cdp, 375, 812, mobile=True)
                cdp.evaluate("document.documentElement.style.fontSize = '200%'; setPref('ui','lg');")
                screenshot(cdp, 'large-text-375')
                cdp.evaluate("document.documentElement.style.fontSize = ''; setPref('ui','md'); setPref('theme','light');")
                viewport(cdp, 1440, 1100)

                # Test actual read-only middleware behavior through a fixture-only client header.
                cdp.call('Network.setExtraHTTPHeaders', {'headers':{'X-NT-Test-Phone':'1'}})
                cdp.call('Network.setUserAgentOverride', {'userAgent':'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1'})
                navigate(cdp, origin + '/?workspace=translate')
                check(cdp.evaluate("S.readerOnly && readingWorkspace() && !canManage() && S.workspace === 'read'"), 'Phone query parameter bypassed read-only workspace')
                cdp.evaluate("switchWorkspace('translate')")
                check(cdp.evaluate("!canManage() && S.workspace === 'read' && !document.querySelector('.nt-workspace-switch')"), 'Phone can enter Translate')
                viewport(cdp, 375, 812, mobile=True)
                screenshot(cdp, 'phone-read-only-375')
                check(cdp.evaluate("!document.querySelector('.nt-cover-edit')"), 'Phone exposes cover upload')
                cdp.evaluate(f'openSeries({json.dumps(sid)})')
                cdp.evaluate("openChapter('0001')")
                cdp.wait("document.querySelector('.rail-home')")
                check(cdp.evaluate("getComputedStyle(document.querySelector('.rail-menu')).display === 'none'"), 'Mobile More menu remains visible')
                nav = cdp.evaluate("[...document.querySelectorAll('.rail > .rail-btn')].filter(e => e.getBoundingClientRect().width > 0).map(e => ({width:e.getBoundingClientRect().width,height:e.getBoundingClientRect().height}))")
                check(len(nav)==6 and max(x['width'] for x in nav)-min(x['width'] for x in nav)<2, 'Mobile navigation is not evenly spaced')
                check(all(x['height']>=44 for x in nav),'Mobile navigation touch targets too small')
                check(cdp.evaluate("!document.querySelector('.rail-home .logo') && document.querySelector('.rail-home').getAttribute('aria-label') === 'Về trang chủ'"), 'Mobile home button is still a book icon')
                screenshot(cdp,'mobile-reader-toolbar')
                cdp.evaluate("document.querySelector('.rail-home').click()")
                cdp.wait("S.view === 'home' && document.querySelector('.nt-book-card')")
                print('PASS: mobile toolbar hides More, uses Home and equal touch targets; Home returns to main library',flush=True)
                cdp.call('Network.setExtraHTTPHeaders', {'headers':{}})
                cdp.call('Network.setUserAgentOverride', {'userAgent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/140.0.0.0 Safari/537.36'})
                navigate(cdp, origin + '/?workspace=read')
                cdp.wait('!S.readerOnly')
                cdp.evaluate('desktopOfflineSync()')
                cdp.wait(f"Object.keys(NTOffline.index()).length === {len(books)} && !desktopSaving && !NTOffline.busy")
                for asset in ('/ui-shell.js', '/ui-shell.css', '/workspace.css'):
                    check(cdp.evaluate(f'caches.match({json.dumps(asset)}).then(Boolean)'), f'Offline shell missing {asset}')
                for font in ('/fonts/literata-vietnamese.woff2', '/fonts/literata-latin.woff2', '/fonts/bevietnampro-400-vietnamese.woff2'):
                    check(cdp.evaluate(f'caches.match({json.dumps(font)}).then(Boolean)'), f'Offline font missing {font}')
                cdp.offline(True)
                cdp.reload()
                cdp.wait("NTOffline.offline && document.querySelectorAll('.nt-book-card').length === 4")
                cdp.wait("document.querySelector('.nt-uploaded-cover img')?.naturalWidth > 0")
                check(cdp.evaluate(f'caches.match("/api/series/{sid}/images/{cover_name}").then(Boolean)'), 'Uploaded cover is missing offline')
                check(cdp.evaluate('readingWorkspace() && !canManage()'), 'Offline browser exposed Translate')
                cdp.evaluate("switchWorkspace('translate')")
                check(cdp.evaluate('readingWorkspace() && !canManage()'), 'Offline workspace guard failed')
                cdp.wait("document.querySelector('.nt-header-logo')?.naturalWidth > 0")
                cdp.evaluate(f'openSeries({json.dumps(sid)})')
                cdp.wait("document.querySelectorAll('.reader-chapter-row').length === 4")
                cdp.evaluate("openChapter('0001')")
                cdp.wait("document.querySelector('.reading')")
                check(cdp.evaluate('document.querySelector(".reading").textContent.includes(' + json.dumps(edited) + ')'), 'Saved translation missing offline')
                check(cdp.evaluate('document.fonts.ready.then(() => document.fonts.check(\'18px "Literata"\'))'), 'Reading font unavailable offline')
                screenshot(cdp, 'offline-reader')
                print('PASS: remembered workspace, phone/offline enforcement, local UI bundle and fonts, cold offline reader', flush=True)
                print('PASS: desktop/mobile/dark/landscape/large text screenshots have no page horizontal overflow', flush=True)
                # A malformed model response must remain retryable without stopping a whole review job.
                cdp.offline(False)
                review_sid=http(origin+'/api/series',{'title':'Review response recovery','provider':'mock','use_summary':False,'context_mode':'prompt'})['id']
                review_url=origin+'/api/series/'+review_sid
                http(review_url+'/glossary',[{'source':'Olga','target':'Olga','kind':'name','locked':True}])
                http(review_url+'/chapters',{'number':1,'text':'FORMAT_BAD_REVIEW Olga arrived.'})
                http(review_url+'/chapters/0001/paragraphs/1',{'vi':'Cô đã đến.'},'PATCH')
                http(review_url+'/chapters',{'number':2,'text':'Olga arrived.\n\nOlga nodded.'})
                http(review_url+'/chapters/0002/paragraphs/1',{'vi':'Olga đã đến.'},'PATCH')
                http(review_url+'/chapters/0002/paragraphs/2',{'vi':'Cô gật đầu.'},'PATCH')
                navigate(cdp,origin+'/?workspace=translate')
                cdp.evaluate(f'openSeries({json.dumps(review_sid)},"warnings")')
                cdp.wait('S.contextCandidates?.length === 2')
                cdp.evaluate('repairReviewedTerms()')
                cdp.wait('S.job?.repair_only && !jobActive() && S.contextCandidates?.length === 1')
                check(cdp.evaluate("S.job.status === 'done' && S.job.chapters_done === 2 && S.job.context_failed === 1 && S.job.context_reviewed === 1 && !S.job.errors.length"),'Malformed review stopped the job or was counted as a successful review')
                check(cdp.evaluate("document.querySelector('#warning-review').textContent.includes('1 đoạn chưa kiểm tra được') && document.querySelector('#context-candidates').textContent.includes('sau 2 lần')"),'Review failure is not clearly explained and retained for retry')
                check(http(review_url+'/chapters/0001')['paragraphs'][0]['vi']=='Cô đã đến.','Malformed response changed production-like prose')
                check(http(review_url+'/chapters/0002')['context_reviews']['2']['verdict']=='ok','Other chapter was not reviewed')
                viewport(cdp,1440,1100)
                cdp.evaluate("document.querySelector('#context-candidates details').open=true")
                screenshot(cdp,'context-review-invalid-response')
                print('PASS: invalid AI response retries once, remains visible for retry and preserves text; the next chapter completes normally',flush=True)
            except Exception:
                if cdp:
                    try:
                        screenshot(cdp, 'failure')
                        print('UI state:', cdp.evaluate("({workspace:S.workspace,readerOnly:S.readerOnly,view:S.view,tab:S.tab,chapter:S.chapter?.id,toast:document.querySelector('#toast')?.textContent})"), flush=True)
                    except Exception:
                        pass
                print('Server log tail:', (folder / 'server.log').read_text(errors='replace')[-3500:], flush=True)
                raise
            finally:
                if cdp:
                    cdp.sock.close()
                if browser:
                    subprocess.run(['taskkill','/PID',str(browser.pid),'/T','/F'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    browser.wait(timeout=10)
                if server:
                    server.terminate()
                    server.wait(timeout=10)


if __name__ == '__main__':
    main()
