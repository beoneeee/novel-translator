"""Real Chromium smoke test, isolated data/profile; run manually with .venv Python.

Uses the Chrome DevTools Protocol and Python's standard library, no extra packages.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http(url, body=None, method=None):
    req = Request(url, data=json.dumps(body).encode() if body is not None else None,
                  headers={"Content-Type": "application/json"}, method=method)
    with urlopen(req, timeout=10) as r:
        return json.load(r)


class CDP:
    def __init__(self, url):
        from urllib.parse import urlsplit
        u = urlsplit(url)
        self.sock = socket.create_connection((u.hostname, u.port), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET {u.path} HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        header = b""
        while not header.endswith(b"\r\n\r\n"):
            header += self.sock.recv(1)
        assert b" 101 " in header.split(b"\r\n", 1)[0], header
        self.serial = 0

    def read(self, size):
        data = b""
        while len(data) < size:
            part = self.sock.recv(size - len(data))
            if not part:
                raise RuntimeError("Chrome closed the debugger")
            data += part
        return data

    def call(self, method, params=None):
        self.serial += 1
        payload = json.dumps({"id": self.serial, "method": method, "params": params or {}}).encode()
        mask = os.urandom(4)
        length = len(payload)
        header = bytes([0x81, 0x80 | length]) if length < 126 else bytes([0x81, 0x80 | 126]) + struct.pack("!H", length)
        self.sock.sendall(header + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))
        while True:
            first, second = self.read(2)
            length = second & 127
            if length == 126:
                length = struct.unpack("!H", self.read(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self.read(8))[0]
            data = self.read(length)
            if first & 15 != 1:
                continue
            result = json.loads(data)
            if result.get("id") == self.serial:
                if "error" in result:
                    raise RuntimeError(result["error"])
                return result.get("result", {})

    def evaluate(self, expression):
        result = self.call("Runtime.evaluate", {"expression": expression, "awaitPromise": True, "returnByValue": True})
        if "exceptionDetails" in result:
            raise RuntimeError(result["exceptionDetails"])
        return result.get("result", {}).get("value")

    def wait(self, expression, seconds=30):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                if self.evaluate(f"Boolean({expression})"):
                    return
            except RuntimeError:
                pass
            time.sleep(0.15)
        raise AssertionError(f"Browser condition timed out: {expression}")

    def offline(self, value):
        self.call("Network.emulateNetworkConditions", {"offline": value, "latency": 0,
                  "downloadThroughput": -1, "uploadThroughput": -1})

    def reload(self):
        self.evaluate("window.__pwaTestOldDocument = true")
        self.call("Page.reload")
        self.wait("!window.__pwaTestOldDocument && document.readyState === 'complete'")


def main():
    chrome = next((p for p in [shutil.which("chrome"),
                  r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                  r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"] if p and Path(p).exists()), None)
    if not chrome:
        raise SystemExit("Chrome or Edge is required for this optional smoke test")
    with tempfile.TemporaryDirectory(prefix="nt-pwa-") as tmp:
        directory = Path(tmp)
        server_port, debug_port = port(), port()
        origin = f"http://127.0.0.1:{server_port}"
        env = {**os.environ, "NT_DATA_DIR": str(directory / "data"), "NT_SKIP_DOTENV": "1"}
        with (directory / "server.log").open("w") as log, (directory / "chrome.log").open("w") as chrome_log:
            server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(server_port)], cwd=ROOT, env=env, stdout=log, stderr=log)
            browser = None
            try:
                for _ in range(100):
                    try:
                        http(origin + "/api/meta")
                        break
                    except OSError:
                        time.sleep(0.1)
                sid = http(origin + "/api/series", {"title": "PWA browser test", "provider": "mock"})["id"]
                series_url = origin + "/api/series/" + sid
                http(series_url + "/chapters", {"text": "Offline first chapter.", "title": "Chapter one", "translated": True})
                image = (ROOT / "static/icons/icon-192.png").read_bytes()
                image_name = hashlib.sha1(image).hexdigest()[:20] + ".png"
                book = directory / "data/series" / sid
                (book / "images").mkdir()
                (book / "images" / image_name).write_bytes(image)
                chapter_path = book / "chapters/0001.json"
                chapter = json.loads(chapter_path.read_text(encoding="utf-8"))
                chapter['paragraphs'][0]['src'] = 'Eir appeared.'
                chapter["paragraphs"].append({"src": "", "img": image_name})
                chapter_path.write_text(json.dumps(chapter), encoding="utf-8")
                browser = subprocess.Popen([chrome, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                    f"--user-data-dir={directory / 'profile'}", f"--remote-debugging-port={debug_port}", origin], stdout=chrome_log, stderr=chrome_log)
                debugger = f"http://127.0.0.1:{debug_port}/json/list"
                for _ in range(100):
                    try:
                        if browser.poll() is not None:
                            raise RuntimeError('Chrome could not start: ' + (directory / 'chrome.log').read_text(errors='replace'))
                        tabs = http(debugger)
                        tab = next(t for t in tabs if t.get("type") == "page")
                        break
                    except (OSError, StopIteration):
                        time.sleep(0.1)
                cdp = CDP(tab["webSocketDebuggerUrl"])
                cdp.call("Network.enable")
                cdp.wait("typeof S !== 'undefined' && S.meta && navigator.serviceWorker.controller")
                downloads = directory / 'downloads'
                downloads.mkdir()
                cdp.call('Browser.setDownloadBehavior', {'behavior':'allow','downloadPath':str(downloads)})
                # Direct links from chat/address bar are navigation requests, not <a download> fetches.
                cdp.call('Page.navigate', {'url': origin + '/novel-importer-extension.zip'})
                downloaded = downloads / 'novel-importer-extension.zip'
                for _ in range(100):
                    if downloaded.is_file(): break
                    time.sleep(.1)
                assert downloaded.is_file() and downloaded.read_bytes().startswith(b'PK\x03\x04'), 'Service worker replaced ZIP navigation with the app shell'
                print('PASS: direct ZIP link downloads the actual archive under service worker control')
                assert cdp.evaluate("!pwaForPhone() && pwaInfoHtml() === '' && pwaPackHtml() === ''")
                cdp.wait(f"NTOffline.index()[{json.dumps(sid)}] && !desktopSaving && !NTOffline.busy && !pwaConnecting")
                assert cdp.evaluate(f"NTOffline.index()[{json.dumps(sid)}].metas.length") == 1
                cdp.evaluate(f"NTOffline.remove({json.dumps(sid)})")
                # A brief Wi-Fi failure must retry without discarding the whole download.
                cdp.evaluate("window.savedFetch = window.fetch; window.downloadAttempts = 0; window.fetch = (url, options) => String(url).endsWith('/chapters/0001') && ++window.downloadAttempts === 1 ? Promise.reject(new TypeError('temporary Wi-Fi drop')) : savedFetch(url, options)")
                assert cdp.evaluate(f"NTOffline.download({json.dumps(sid)})")["changed"] == 1
                assert cdp.evaluate("window.downloadAttempts") == 2
                cdp.evaluate("window.fetch = window.savedFetch")
                assert cdp.evaluate(f"NTOffline.download({json.dumps(sid)})")["changed"] == 0
                cdp.evaluate(f"openSeries({json.dumps(sid)})")
                cdp.wait("!desktopSaving && !NTOffline.busy && !pwaConnecting")
                assert cdp.evaluate("!document.querySelector('.pwa-pack')")
                cdp.evaluate("window.savedDownload = NTOffline.download; window.desktopDownloads = 0; NTOffline.download = async () => { desktopDownloads++; return {changed: 0, total: 1}; }; pwaLastUpdate = 0")
                cdp.evaluate("pwaDownload()")
                cdp.evaluate("pwaReconnect()")
                assert cdp.evaluate("desktopDownloads === 1")
                cdp.evaluate("NTOffline.download = window.savedDownload")
                print('PASS: desktop automatically saves story packs with no offline controls')
                cdp.evaluate("openChapter('0001')")
                http(series_url + '/glossary', [{'source': 'Eir', 'target': 'Eir', 'kind':'name', 'locked': True}])
                assert cdp.evaluate("document.querySelector('#warnbox').textContent === ''")
                cdp.evaluate("window.warningFetch = window.fetch; window.fetch = async (path, opts) => { if(String(path).includes('/warnings')) await new Promise(resolve => setTimeout(resolve, 8000)); return window.warningFetch(path, opts); }")
                cdp.evaluate('openWarningReview()')
                cdp.wait("S.warningReview?.length === 0 && S.contextCandidates?.length === 1 && document.querySelector('#context-candidates')")
                assert cdp.evaluate("!NTOffline.offline && !document.querySelector('#warning-review').textContent.includes('Không kết nối')")
                cdp.evaluate("window.fetch = window.warningFetch")
                assert cdp.evaluate("S.tab === 'warnings' && !document.querySelector('#g-src')")
                assert cdp.evaluate("document.querySelector('#context-candidates').textContent.includes('chưa phải lỗi') && !document.querySelector('.tabs [data-tab=warnings] .tab-badge')")
                cdp.evaluate("document.querySelector('#warning-search').value='not-a-real-warning'; document.querySelector('#warning-search').dispatchEvent(new Event('input'))")
                assert cdp.evaluate("!document.querySelector('#warning-list .warning-chapter')")
                cdp.evaluate("document.querySelector('#warning-search').value='Eir'; document.querySelector('#warning-search').dispatchEvent(new Event('input'))")
                assert cdp.evaluate("document.querySelector('#context-candidates') && S.contextCandidates.length === 1")
                cdp.evaluate("editWarningParagraph('0001', 1)")
                cdp.wait("S.chapter?.id === '0001' && S.chMode === 'edit' && document.querySelector('#r-1 textarea')")
                http(series_url + '/chapters/0001/paragraphs/1', {'vi': 'Eir arrived.'}, 'PATCH')
                cdp.evaluate('openWarningReview()')
                cdp.wait("S.warningReview?.length === 0 && document.querySelector('#warning-review').textContent.includes('Không còn cảnh báo')")
                http(series_url + '/chapters/0001/paragraphs/1', {'vi': 'Offline first chapter.'}, 'PATCH')
                print("PASS: literal miss is an unreviewed context candidate, not an error; manual correction resolves candidate")
                # A pending proposal never applies until the user selects, previews, and approves it.
                (book / 'term-corrections.json').write_text(json.dumps([{
                    'id': 'test-rule', 'source': 'Eir', 'target': 'Eir', 'variant': 'Offline', 'status': 'pending',
                    'examples': [{'cid': '0001', 'paragraph': 1, 'src': 'Eir appeared.',
                                  'before': 'Offline first chapter.', 'after': 'Eir first chapter.'}]
                }]), encoding='utf-8')
                cdp.evaluate('refreshCurrent().then(() => { renderMain(); renderJobBar(); })')
                cdp.wait("document.querySelector('.correction-select')")
                assert cdp.evaluate("selectedCorrectionIds().length") == 0
                cdp.evaluate("document.querySelector('.correction-select').click()")
                assert cdp.evaluate("!S.correctionPreviewIds && !document.querySelector('.correction-apply').disabled && document.querySelector('.correction-apply').textContent.includes('(1)')")
                assert http(series_url + '/chapters/0001')['paragraphs'][0]['vi'] == 'Offline first chapter.'
                cdp.evaluate("document.querySelector('#correction-rules').scrollIntoView({block: 'start'})")
                shot = cdp.call('Page.captureScreenshot', {'format': 'png'})
                output = ROOT / '.pytest_cache/term-corrections-check.png'
                output.parent.mkdir(exist_ok=True)
                output.write_bytes(base64.b64decode(shot['data']))
                cdp.evaluate("document.querySelector('.correction-apply').click()")
                cdp.wait("S.termCorrections?.[0]?.status === 'approved'")
                assert cdp.evaluate("!document.querySelector('.correction-select')")
                assert http(series_url + '/chapters/0001')['paragraphs'][0]['vi'] == 'Eir first chapter.'
                assert http(series_url + '/glossary')[0]['variants'] == ['Offline']
                http(series_url + '/chapters/0001/paragraphs/1', {'vi': 'Offline first chapter.'}, 'PATCH')
                cdp.evaluate("document.querySelector('#apply-remembered-rules').closest('details').open=true; document.querySelector('#apply-remembered-rules').click()")
                cdp.wait("!S.applyingRules && S.ruleApplyResult?.paragraphs === 1 && S.ruleApplyResult?.warnings_remaining === 0")
                assert http(series_url + '/chapters/0001')['paragraphs'][0]['vi'] == 'Eir first chapter.'
                assert cdp.evaluate("!document.querySelector('.tabs [data-tab=warnings] .tab-badge') && document.querySelector('.correction-result').textContent.includes('Đã sửa và lưu')")
                cdp.evaluate("document.querySelector('#apply-remembered-rules').click()")
                cdp.wait("!S.applyingRules && S.ruleApplyResult?.paragraphs === 0")
                assert cdp.evaluate("document.querySelector('.correction-result').textContent.includes('Không có chỗ nào còn khớp')")
                print('PASS: slow warning scan stays online; full apply persists changes, updates badge and explains a repeated no-op')
                cdp.evaluate("forgetCorrectionRule('test-rule')")
                cdp.wait("S.termCorrections?.[0]?.status === 'rejected'")
                assert http(series_url + '/glossary')[0]['variants'] == []
                http(series_url + '/chapters/0001/paragraphs/1', {'vi': 'Offline first chapter.'}, 'PATCH')
                print('PASS: select and directly apply proposal without preview; approved item leaves pending list')
                chapter = json.loads(chapter_path.read_text(encoding='utf-8'))
                chapter['paragraphs'][0]['src'] = 'Eir appeared. (Eir)'
                chapter['paragraphs'][0]['vi'] = 'Offline first chapter. (Renato)'
                chapter_path.write_text(json.dumps(chapter),encoding='utf-8')
                cdp.evaluate("refreshCurrent().then(() => { renderMain(); renderJobBar(); })")
                cdp.wait("S.contextCandidates?.length === 1")
                cdp.evaluate("repairReviewedTerms('0001')")
                cdp.wait("S.job?.repair_only && !jobActive() && S.warningReview?.length === 0 && S.contextCandidates?.length === 0 && !desktopSaving && !NTOffline.busy")
                assert cdp.evaluate("S.job.term_issues_fixed === 1 && S.job.term_issues_remaining === 0")
                assert cdp.evaluate("!document.querySelector('#warning-review button[onclick=\"repairReviewedTerms()\"]') && document.querySelector('#warning-review').textContent.includes('sửa 1 lỗi')")
                assert http(series_url + '/chapters/0001')['paragraphs'][0]['vi'] == 'Offline first chapter. (Eir)'
                chapter = json.loads(chapter_path.read_text(encoding='utf-8'))
                chapter['paragraphs'][0]['src'] = 'Eir appeared.'
                chapter_path.write_text(json.dumps(chapter),encoding='utf-8')
                http(series_url + '/chapters/0001/paragraphs/1', {'vi': 'Offline first chapter.'}, 'PATCH')
                print('PASS: contextual speaker correction changes only the erroneous tag and reports a real fix')
                cdp.evaluate(f"desktopOfflineSync([{json.dumps(sid)}])")
                cdp.wait("!desktopSaving && !NTOffline.busy")
                cdp.offline(True)
                cdp.reload()
                cdp.wait("typeof S !== 'undefined' && S.meta && NTOffline.offline && S.series.length === 1 && document.querySelector('.home')")
                assert cdp.evaluate("!pwaForPhone()")
                cdp.evaluate(f"openSeries({json.dumps(sid)})")
                assert cdp.evaluate("!document.querySelector('.pwa-pack')")
                cdp.evaluate("openChapter('0001')")
                cdp.wait("document.querySelector('.reading img')?.naturalWidth > 0")
                assert cdp.evaluate("document.querySelector('.reading').textContent.includes('Offline first chapter.')")
                print('PASS: desktop cold offline launch, chapter and illustration after automatic save')
                cdp.offline(True)
                cdp.call('Network.setUserAgentOverride', {'userAgent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1'})
                cdp.reload()
                cdp.wait("typeof S !== 'undefined' && S.meta && NTOffline.offline && S.series.length === 1 && document.querySelector('.home')")
                cdp.evaluate(f"openSeries({json.dumps(sid)})")
                assert cdp.evaluate("S.chapters.length === 1 && S.readerOnly")
                assert cdp.evaluate("pwaForPhone() && !!document.querySelector('.pwa-pack')")
                cdp.evaluate("openChapter('0001')")
                cdp.wait("document.querySelector('.reading img')?.naturalWidth > 0")
                assert cdp.evaluate("document.querySelector('.reading').textContent.includes('Offline first chapter.')")
                cdp.evaluate("setBm(1)")
                cdp.reload()
                cdp.wait("typeof S !== 'undefined' && S.meta && NTOffline.offline && S.series.length === 1 && document.querySelector('.home')")
                assert cdp.evaluate(f"S.reading[{json.dumps(sid)}].bookmark.para") == 1
                print("PASS: cold offline launch, chapter, image, and durable bookmark")
                cdp.evaluate("pwaLastUpdate = Date.now()")
                cdp.offline(False)
                assert cdp.evaluate("NTOffline.reconnect()")
                cdp.wait("!NTOffline.busy && !pwaConnecting")
                state = http(series_url + "/reading")
                assert state["bookmark"] == {"cid": "0001", "para": 1}
                http(series_url + "/chapters/0001/paragraphs/1", {"vi": "Updated chapter."}, "PATCH")
                http(series_url + "/chapters", {"text": "Brand new chapter.", "translated": True})
                assert cdp.evaluate(f"NTOffline.download({json.dumps(sid)})")["changed"] == 2
                pack = cdp.evaluate(f"NTOffline.index()[{json.dumps(sid)}].cache")
                # Simulate a dropped download. Previous committed pack must survive.
                http(series_url + "/chapters", {"text": "Third chapter.", "translated": True})
                cdp.evaluate("window.savedFetch = window.fetch; window.fetch = (url, options) => String(url).includes('/chapters/0003') ? Promise.reject(new TypeError('dropped')) : savedFetch(url, options)")
                assert cdp.evaluate(f"NTOffline.download({json.dumps(sid)}).then(() => false, () => true)")
                assert cdp.evaluate(f"NTOffline.index()[{json.dumps(sid)}].cache") == pack
                cdp.evaluate("window.fetch = window.savedFetch")
                cdp.offline(True)
                cdp.reload()
                cdp.wait("typeof S !== 'undefined' && S.meta && NTOffline.offline && S.series.length === 1 && document.querySelector('.home')")
                cdp.evaluate(f"openSeries({json.dumps(sid)})")
                assert cdp.evaluate("S.chapters.length") == 2
                cdp.evaluate("openChapter('0001')")
                assert cdp.evaluate("document.querySelector('.reading').textContent.includes('Updated chapter.')")
                cdp.evaluate("openChapter('0002')")
                assert cdp.evaluate("document.querySelector('.reading').textContent.includes('Brand new chapter.')")
                print("PASS: reconnect/sync, changed/new chapters, and failed update rollback")
                cdp.call("Emulation.setDeviceMetricsOverride", {"width": 390, "height": 844, "deviceScaleFactor": 1, "mobile": True})
                cdp.call("Page.captureScreenshot", {"format": "png"})
                shot = cdp.call("Page.captureScreenshot", {"format": "png"})
                output = ROOT / ".pytest_cache/pwa-mobile-check.png"
                output.parent.mkdir(exist_ok=True)
                output.write_bytes(base64.b64decode(shot["data"]))
                print("Screenshot:", output)
                cdp.evaluate(f"NTOffline.remove({json.dumps(sid)})")
                assert cdp.evaluate("Object.keys(NTOffline.index()).length") == 0
                assert len(http(series_url + "/chapters")) == 3
                print("PASS: removing a local download preserves the server's chapters")
                cdp.call('Network.setUserAgentOverride', {'userAgent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/140.0.0.0 Safari/537.36'})
                cdp.offline(False)
                cdp.evaluate('pwaLastUpdate = Date.now(); pwaReconnect()')
                cdp.wait('!pwaConnecting && !desktopSaving && !NTOffline.busy')
                third_path = book / 'chapters/0003.json'
                third = json.loads(third_path.read_text(encoding='utf-8'))
                third['status'] = 'partial'
                third['paragraphs'][0].update(src='Third chapter source.', vi=None)
                third_path.write_text(json.dumps(third), encoding='utf-8')
                cdp.evaluate(f'desktopOfflineSync([{json.dumps(sid)}])')
                cdp.wait('!desktopSaving && !NTOffline.busy')
                assert cdp.evaluate(f'NTOffline.index()[{json.dumps(sid)}].metas.length') == 2
                cdp.evaluate("switchWorkspace('translate')")
                cdp.evaluate("doTranslate(['0003']);void 0")
                cdp.wait("!!document.querySelector('.tq-start')")
                cdp.evaluate("document.querySelector('.tq-start').click()")
                cdp.wait(f"!jobActive() && !desktopSaving && !NTOffline.busy && NTOffline.index()[{json.dumps(sid)}].metas.length === 3")
                assert cdp.evaluate(f"NTOffline.index()[{json.dumps(sid)}].metas.find(m => m.id === '0003').status") == 'done'
                print('PASS: finished chapters save during a batch; newly translated chapter automatically joins offline pack')
                cdp.evaluate(f"openSeries({json.dumps(sid)},'warnings')")
                cdp.wait("!!document.querySelector('.tq-scan button')")
                cdp.evaluate("document.querySelector('.tq-scan button').click()")
                cdp.wait("!!document.querySelector('.tq-all')")
                cdp.evaluate("document.querySelector('.tq-all').click()")
                cdp.evaluate("TranslationReview.open('0003')")
                cdp.wait("!!document.querySelector('.tq-dialog[open] article')")
                assert cdp.evaluate("document.querySelector('.tq-dialog').scrollWidth<=document.querySelector('.tq-dialog').clientWidth+2")
                cdp.evaluate("document.querySelector('.tq-dialog [data-act=close]').click()")
                original=http(series_url+'/chapters/0003')
                # Imported Vietnamese data retains edited=True. Preview including that row, then cancel.
                assert original['paragraphs'][0]['edited']
                cdp.evaluate("doTranslate(['0003'],true,false);void 0")
                cdp.wait("!!document.querySelector('.tq-cancel')")
                assert cdp.evaluate("!document.querySelector('.tq-polish').checked")
                cdp.evaluate("document.querySelector('.tq-cancel').click()")
                cdp.wait("!document.querySelector('.tq-plan')")
                assert http(series_url+'/chapters/0003')==original
                print('PASS: mobile novel quality scan, comparison and cancelled estimate')
                cdp.sock.close()
            finally:
                if browser:
                    subprocess.run(["taskkill", "/PID", str(browser.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    browser.wait(timeout=10)
                server.terminate()
                server.wait(timeout=10)


if __name__ == "__main__":
    main()
