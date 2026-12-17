'use strict';
const $ = selector => document.querySelector(selector);
const clock = new Worker('timer-worker.js'), waiting = new Map();
let timerId = 0;
clock.onmessage = event => { waiting.get(event.data)?.(); waiting.delete(event.data); };
const pause = ms => new Promise(resolve => { const id = ++timerId; waiting.set(id, resolve); clock.postMessage({id, ms}); });
const MAX_IMAGES = 48 * 1024 * 1024;
let running = false, sourceTab = null, origin = '', active = null;
function status(text) { $('#status').textContent = text; }
function log(text) { $('#log').textContent = `${new Date().toLocaleTimeString()} · ${text}\n${$('#log').textContent}`.slice(0, 12000); }
function appOrigin(input) {
  const url = new URL(input);
  if (url.protocol !== 'https:' || !['127.0.0.1', 'localhost'].includes(url.hostname) || url.username || url.password) {
    throw new Error('Dùng địa chỉ HTTPS trên chính máy tính này: https://127.0.0.1:8000');
  }
  return url.origin;
}
async function api(path, body, job, timeoutMs = 15000) {
  const controller = new AbortController(), timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const headers = { 'X-Novel-Importer': '1' };
    if (job) headers['X-Import-Token'] = job.token;
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    const response = await fetch(origin + path, { method: body === undefined ? 'GET' : 'POST', headers,
      body: body === undefined ? undefined : JSON.stringify(body), signal: controller.signal, cache: 'no-store' });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = Array.isArray(data.detail) ? data.detail.map(d => d.msg).join('; ') : data.detail;
      throw new Error(detail ? String(detail) : `HTTP ${response.status}`);
    }
    return data;
  } finally { clearTimeout(timer); }
}
async function postMessage(job, message) {
  try { await api(`/api/web-import/bridge/${job.id}/status`, { message }, job); } catch { /* job may have been cancelled */ }
}
async function sourceAlive() {
  if (sourceTab == null) return null;
  try { return await chrome.tabs.get(sourceTab); } catch { sourceTab = null; return null; }
}
async function openSource(url) {
  if (await sourceAlive()) {
    // Đánh dấu trang cũ: tab vẫn báo "complete" một lúc trước khi trang mới bắt đầu tải,
    // nếu không đánh dấu thì có thể đọc nhầm chương cũ và gửi nó như chương mới.
    try { await chrome.scripting.executeScript({target: {tabId: sourceTab}, func: () => { globalThis.__NovelImporterStale = true; }}); } catch { /* trang lỗi/không có quyền: không sao */ }
    try { await chrome.tabs.update(sourceTab, { url, autoDiscardable: false }); return; } catch { sourceTab = null; }
  }
  const tab = await chrome.tabs.create({ url, active: false });
  sourceTab = tab.id;
  try { await chrome.tabs.update(sourceTab, { autoDiscardable: false }); } catch { /* Chrome cũ */ }
}
async function extractOnce(job) {
  await chrome.scripting.executeScript({target: {tabId: sourceTab}, files: ['vendor/Readability.js', 'manga-profiles.js', 'extractor.js']});
  const result = await chrome.scripting.executeScript({target: {tabId: sourceTab},
    func: options => globalThis.NovelImporter.extractPage(options), args: [job.options || {}]});
  return result[0]?.result || null;
}
async function waitForPage(job) {
  const deadline = Date.now() + 570000;
  let prompted = false, previous = null;
  while (running && Date.now() < deadline) {
    const pending = await api('/api/web-import/bridge');
    if (!pending || pending.id !== job.id || pending.url !== job.url) return null;
    let tab = await sourceAlive();
    if (!tab) {
      // tab truyện bị đóng giữa chừng: mở lại đúng chương đang cần
      log('Tab truyện đã bị đóng, mở lại.'); await openSource(job.url); await pause(1500); continue;
    }
    if (tab.discarded || tab.status === 'unloaded') { await chrome.tabs.reload(sourceTab); await pause(1500); continue; }
    if (tab.status === 'complete') {
      let page = null;
      try { page = await extractOnce(job); }
      catch (e) {
        // trang lỗi mạng (chrome-error://) hoặc chưa cho phép website: chờ rồi thử lại, không hủy cả lượt
        if (!prompted) { prompted = true; const message = `Chưa đọc được tab truyện (${e.message}). Kiểm tra trang hoặc mạng; tiện ích sẽ tự thử lại.`; status(message); log(message); await postMessage(job, message); }
      }
      if (page?.error) throw new Error(page.error);
      if(page?.profile_progress){
        status(page.profile_progress.message);await postMessage(job,page.profile_progress.message);await pause(250);continue;
      }
      if (page && !page.stale) {
        // trang tải nội dung bằng JavaScript: chờ đến khi độ dài nội dung ổn định để không lấy nửa chương
        if (previous && previous.textLength === page.textLength && previous.imageUrls.length === page.imageUrls.length) return page;
        previous = page; await pause(900); continue;
      }
      if (!page && previous) return previous;
      if (!page && !prompted) {
        prompted = true;
        const message = 'Chưa đọc được nội dung. Kiểm tra tab truyện; nếu trang yêu cầu xác minh, hãy tự xử lý tại đó. Có thể chọn vùng nội dung trong phần tùy chỉnh của app.';
        status(message); log(message); await postMessage(job, message);
        await chrome.tabs.update(sourceTab, { active: true });
      }
    }
    await pause(prompted ? 2000 : 700);
  }
  if (running) throw new Error('Đợi trang truyện quá lâu. Kiểm tra trang trong Chrome rồi nhập lại từ chương đang dừng.');
  return null;
}
function normalizeImageUrl(value) {
  const u = new URL(value), h=u.hostname.toLowerCase();
  if (!['http:', 'https:'].includes(u.protocol) || u.username || u.password || u.port
      || !h.includes('.') || /(?:^|\.)(?:localhost|local|internal|lan)$/.test(h)
      || /^(?:0|10|127|169\.254|192\.168)\./.test(h) || /^172\.(?:1[6-9]|2\d|3[01])\./.test(h)) {
    throw new Error('Địa chỉ ảnh không phải HTTP/HTTPS công khai.');
  }
  if (h.endsWith('.wordpress.com')) u.protocol = 'https:';
  u.hash = '';
  return u.href;
}
async function imageFromResponse(response, url) {
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  if (Number(response.headers.get('Content-Length')) > 10 * 1024 * 1024) throw new Error('Ảnh lớn hơn 10 MB.');
  const blob = await response.blob();
  if (!blob.size || blob.size > 10 * 1024 * 1024 || !/^image\/(?:jpeg|png|webp|gif|avif|bmp)(?:;|$)/i.test(blob.type)) {
    throw new Error('Ảnh trống, sai định dạng hoặc lớn hơn 10 MB.');
  }
  const data = await new Promise((resolve, reject) => {
    const reader = new FileReader(); reader.onload = () => resolve(reader.result); reader.onerror = reject; reader.readAsDataURL(blob);
  });
  return { url, mime: blob.type, data: data.slice(data.indexOf(',') + 1) };
}
async function loadImage(value, job) {
  const url = normalizeImageUrl(value), reasons=[];
  // Use the source page's normal browser session/referrer first. No cookies are read or exported.
  try {
    const results = await chrome.scripting.executeScript({target:{tabId:sourceTab},
      func: address => globalThis.NovelImporter.captureImage(address), args:[url]});
    const image=results[0]?.result;
    if (image?.data) return image;
    reasons.push(image?.error || 'Tab truyện chưa tải được ảnh.');
  } catch(e) { reasons.push(e.message); }
  if (!new URL(url).pathname.startsWith('/__novel_importer_inline__/')) {
    const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 12000);
    try { return await imageFromResponse(await fetch(url,{credentials:'include',signal:controller.signal}),url); }
    catch(e) { reasons.push(e.message); }
    finally { clearTimeout(timer); }
    // HTTP 403/404 also reach the server fallback instead of aborting the chapter immediately.
    if(!job.browser_only_images&&!['mangafire.to','atsu.moe'].includes(new URL(job.url).hostname.replace(/^www\./,''))){
      try { return await api(`/api/web-import/bridge/${job.id}/image`, {url}, job, 45000); }
      catch(e) { reasons.push(e.message); }
    }
  }
  throw new Error(`Không tải được ảnh ${new URL(url).hostname}: ${reasons.join(' / ')}`);
}
async function processJob(job) {
  active = job;
  status(`Đang mở ${job.url}`); await postMessage(job, 'Chrome đang mở chương truyện…');
  await openSource(job.url);
  const page = await waitForPage(job);
  if (!page || !running) return;
  job.browser_only_images=!!page.browser_only_images;
  const images=[], image_errors={}; let total=0, cursor=0;
  if (page.imageUrls.length) await postMessage(job,job.options?.content_type==='manga'
    ? `Đang tải ${page.imageUrls.length} trang manga.${job.options.translate?` Ước tính ${page.imageUrls.length} lượt OCR + khoảng ${page.imageUrls.length} lượt dịch, chưa gồm retry/các bước phụ.`:' Chỉ tải ảnh, chưa gọi AI.'}`
    : `Đang tải ${page.imageUrls.length} ảnh minh họa của chương…`);
  async function worker() {
    while (running && cursor<page.imageUrls.length) {
      const url=page.imageUrls[cursor++];
      try {
        const image=await loadImage(url,job);
        if (total+image.data.length>MAX_IMAGES) throw new Error('Tổng ảnh chương lớn hơn 36 MB.');
        total+=image.data.length; images.push(image);
        if(job.options?.content_type==='manga')await pause(250);
      } catch(e) { image_errors[url]=e.message; }
    }
  }
  await Promise.all(Array.from({length:job.options?.content_type==='manga'?1:Math.min(3,page.imageUrls.length)},worker));
  if (!running) return;
  if (Object.keys(image_errors).length && !job.options?.continue_on_image_error) throw new Error(Object.values(image_errors)[0]);
  if(page.next_action&&!Object.keys(image_errors).length){
    const moved=await chrome.scripting.executeScript({target:{tabId:sourceTab},func:()=>globalThis.NovelMangaProfiles?.advance()});
    if(moved[0]?.result){
      const deadline=Date.now()+15000;let next='';
      while(running&&Date.now()<deadline){await pause(300);const tab=await sourceAlive();if(tab?.url&&tab.url!==page.url){next=tab.url;break;}}
      if(next)page.next_url=next;else page.warnings.push('Chưa xác định được URL chương tiếp từ nút trong trang. Chương hiện tại vẫn được giữ; nhập tiếp bằng link chương sau.');
    }
  }
  for (const warning of [...(page.warnings || []), ...Object.values(image_errors)]) log(warning);
  await api(`/api/web-import/bridge/${job.id}/page`, {url:page.url, requested_url:job.url, title:page.title, titles:page.titles || [],
    html:page.html, next_url:page.next_url, series_url:page.series_url, series_title:page.series_title, images, image_errors},job,60000);
  status(`Đã gửi ${page.title}. App đang lưu/dịch; giữ tab kết nối mở.`);
  log(`Đã gửi ${page.title} · ${images.length} ảnh${Object.keys(image_errors).length ? ' · '+Object.keys(image_errors).length+' ảnh chờ tải lại' : ''}`);
  await pause(1500);
}
async function connect() {
  if (running) return;
  try {
    // Must run directly from this button's user gesture. Consent persists across sessions.
    const granted=await chrome.permissions.request({origins:['http://*/*','https://*/*']});
    if (!granted) { status('Cần cho phép truy cập website để đọc link truyện và ảnh bạn chọn.'); return; }
    origin = appOrigin($('#app-url').value);
  } catch (e) { status(e.message); return; }
  localStorage.setItem('app-origin', origin);
  running = true; $('#connect').disabled = true; $('#disconnect').disabled = false; $('#app-url').disabled = true;
  status('Đã kết nối. Trong app, chọn bộ truyện → Nhập truyện từ link → Bắt đầu.');
  while (running) {
    active = null;
    try {
      const job = await api('/api/web-import/bridge');
      if (job) await processJob(job);
    } catch (e) {
      const message = e.name === 'AbortError' ? 'Mất kết nối hoặc tải quá lâu. Kiểm tra server và trang truyện.' : e.message;
      status(message); log(message);
      if (active) {
        try { await api(`/api/web-import/bridge/${active.id}/fail`, { message }, active); } catch { /* keep saved chapters */ }
      }
    }
    await pause(2000);
  }
  $('#connect').disabled = false; $('#disconnect').disabled = true; $('#app-url').disabled = false;
  status('Đã ngắt tiện ích. Muốn dừng tác vụ đang chờ, bấm Hủy trong app.');
}
$('#connect').addEventListener('click', connect);
$('#disconnect').addEventListener('click', () => { running = false; });
$('#app-url').value = localStorage.getItem('app-origin') || 'https://127.0.0.1:8000';
