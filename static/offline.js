'use strict';

// Only explicit, fully downloaded packs are offered offline. A failed update keeps the last pack.
window.NTOffline = (() => {
  const INDEX = 'nt.packs.v1', READ = 'nt.reading.v1';
  const parse = (key, fallback = {}) => { try { return JSON.parse(localStorage.getItem(key)) || fallback; } catch { return fallback; } };
  const index = () => parse(INDEX);
  const reading = () => parse(READ);
  const json = data => new Response(JSON.stringify(data), { headers: { 'content-type': 'application/json' } });
  const base = id => `/api/series/${encodeURIComponent(id)}`;
  const emit = () => window.dispatchEvent(new Event('nt-offline-change'));
  let offline = false, busy = false, syncing = null, registration = null, starting = null, resync=false;
  const enabled = () => window.isSecureContext && 'serviceWorker' in navigator && 'caches' in window;

  async function network(path, opts = {}, ms = 7000) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), ms);
    try {
      const response = await fetch(path, { ...opts, signal: controller.signal, cache: 'no-store' });
      // Keep the timeout active until the body finishes, including over a weak Wi-Fi connection.
      const body = await response.arrayBuffer();
      return new Response([204, 205, 304].includes(response.status) ? null : body,
        { status: response.status, statusText: response.statusText, headers: response.headers });
    }
    finally { clearTimeout(timer); }
  }
  async function downloadResponse(path, label) {
    for (let attempt = 0; attempt < 3; attempt++) {
      try {
        const response = await network(path, {}, 45000);
        if (response.ok) return response;
        if (![408, 429, 500, 502, 503, 504].includes(response.status) || attempt === 2) {
          throw new Error(`${label}: HTTP ${response.status}.`);
        }
      } catch (error) {
        if (error.name !== 'TypeError' && error.name !== 'AbortError') throw error;
        if (attempt === 2) throw new Error(`${label}: kết nối bị ngắt hoặc quá thời gian. Giữ app mở, kiểm tra Wi-Fi và máy tính rồi thử lại.`);
      }
      await new Promise(resolve => setTimeout(resolve, (attempt + 1) * 750));
    }
  }
  async function getJson(path) {
    const r = await downloadResponse(path, 'Không tải được dữ liệu truyện');
    if (!r.ok) throw new Error(`Không tải được dữ liệu (HTTP ${r.status})`);
    return r.json();
  }
  async function init() {
    if (!enabled()) return;
    if (starting) return starting;
    starting = (async () => {
      // trang đang chạy bản giao diện cũ trong bộ nhớ offline: khi bản mới cài xong và tiếp quản thì báo cho app
      const hadController = !!navigator.serviceWorker.controller;
      navigator.serviceWorker.addEventListener('controllerchange', () => {
        if (hadController) window.dispatchEvent(new Event('nt-shell-updated'));
      });
      registration = await navigator.serviceWorker.register('/sw.js', { updateViaCache: 'none' });
      if (registration.active) return;
      const worker = registration.installing || registration.waiting;
      if (!worker) throw new Error('Chưa cài được phần đọc offline.');
      await new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error('Cài phần đọc offline quá lâu. Hãy tải lại trang.')), 20000);
        const check = () => {
          if (worker.state === 'activated' || worker.state === 'redundant') {
            clearTimeout(timer); worker.removeEventListener('statechange', check);
            if (worker.state === 'activated') resolve(); else reject(new Error('Chưa tải đủ giao diện đọc offline.'));
          }
        };
        worker.addEventListener('statechange', check); check();
      });
    })().catch(e => { starting = null; throw e; });
    return starting;
  }
  function setOffline(value) { if (offline !== value) { offline = value; emit(); } }
  function mergePatch(a = {}, b = {}) {
    const out = { ...a, ...b };
    if (a.pos || b.pos) out.pos = { ...a.pos, ...b.pos };
    if (a.offsets || b.offsets) out.offsets = { ...a.offsets, ...b.offsets };
    if (a.pos_at || b.pos_at) out.pos_at = { ...a.pos_at, ...b.pos_at };
    if(a.annotations||b.annotations)out.annotations=mergeAnnotations(a.annotations,b.annotations);
    return out;
  }
  function mergeAnnotations(a={},b={}) {
    const out={...a};for(const [id,item] of Object.entries(b)){const old=out[id];if(!old||item.updated_at>old.updated_at||item.updated_at===old.updated_at&&(!old.deleted||item.deleted))out[id]=item;}return out;
  }
  function mergeReading(state = {}, patch = {}) {
    return { bookmark: null, last: null, pos: {}, ...state, ...patch,
      pos: { ...state.pos, ...patch.pos }, offsets: { ...state.offsets, ...patch.offsets }, pos_at: { ...state.pos_at, ...patch.pos_at }, annotations:mergeAnnotations(state.annotations,patch.annotations) };
  }
  // Small outbox is stored synchronously: closing the PWA immediately after a bookmark cannot lose it.
  function queueReading(id, patch) {
    if(syncing)resync=true;
    const all = reading(), old = all[id] || {}, at = Date.now();
    const timed = { ...patch };
    if ('bookmark' in patch) timed.bookmark_at = at;
    if ('library' in patch) timed.library_at = at;
    if(patch.annotations)timed.annotations=Object.fromEntries(Object.entries(patch.annotations).map(([id,item])=>[id,{...item,updated_at:item.updated_at||at}]));
    if (patch.pos) timed.pos_at = Object.fromEntries(Object.keys(patch.pos).map(cid => [cid, at]));
    all[id] = { state: mergeReading(old.state, timed), patch: mergePatch(old.patch, timed), revision: (old.revision || 0) + 1 };
    localStorage.setItem(READ, JSON.stringify(all));
  }
  function rememberReading(id, state) {
    const all = reading(), old = all[id] || {};
    all[id] = { ...old, state: mergeReading(state, old.patch) };
    localStorage.setItem(READ, JSON.stringify(all));
    return all[id].state;
  }
  async function flushReading() {
    if (syncing) return syncing;
    syncing = (async () => {
      for (const [id, entry] of Object.entries(reading())) {
        if (!entry.patch || !Object.keys(entry.patch).length) continue;
        let r;
        try {
          r = await network(`${base(id)}/reading`, { method: 'PATCH', headers: { 'content-type': 'application/json' }, body: JSON.stringify(entry.patch) });
        } catch { setOffline(true); return; }
        if (!r.ok) continue; // including a deleted series: keep local progress, never discard silently
        const state = await r.json(), all = reading(), current = all[id];
        if (!current) continue;
        if (current.revision === entry.revision) all[id] = { ...current, state, patch: {} };
        else all[id] = { ...current, state: mergeReading(state, current.patch) };
        localStorage.setItem(READ, JSON.stringify(all));
      }
    })().finally(() => { syncing = null;if(resync&&!offline){resync=false;queueMicrotask(()=>flushReading().catch(()=>{}));} });
    return syncing;
  }
  async function fallback(path) {
    const packs = index();
    if (path === '/api/meta') return json({ reader_only: true, languages: { en: 'English', ja: 'Japanese', zh: 'Chinese', ko: 'Korean' }, providers: [], default_chunk_chars: {}, kinds: [] });
    if (path === '/api/series') return json(Object.values(packs).map(p => p.series));
    if (path === '/api/reading') return json(Object.fromEntries(Object.entries(reading()).map(([id, e]) => [id, e.state])));
    const match = /^\/api\/series\/([^/]+)(.*)$/.exec(path);
    if (!match) return null;
    const id = decodeURIComponent(match[1]), tail = match[2];
    if (tail === '/reading') return json(reading()[id]?.state || { bookmark: null, last: null, pos: {} });
    const pack = packs[id];
    if (!pack) return null;
    if (tail === '/job') return json(null);
    if (tail==='/new-terms') return json([]);
    const cache = await caches.open(pack.cache);
    if (['/glossary','/characters'].includes(tail)) return (await cache.match(path)) || json([]);
    return (await cache.match(path)) || null;
  }
  async function request(path, opts = {}) {
    const method = opts.method || 'GET';
    if (method !== 'GET') return fetch(path, opts);
    const reference=/^\/api\/series\/[^/]+\/(?:glossary|characters)$/.test(path);
    // Management scans may examine an entire story; they are never offline chapters.
    const management = /^\/api\/desk\//.test(path) || /^\/api\/series\/[^/]+\/(?:warnings|corrections|graph|new-terms|glossary|characters|translation-quality|translation-memory)(?:\/|$)/.test(path.split('?')[0]);
    if (management && !reference) {
      try { return await network(path, opts, 120000); }
      catch (error) {
        throw new Error(error.name === 'AbortError'
          ? 'Máy chủ kiểm tra dữ liệu quá lâu. Hãy đợi tác vụ đang chạy hoàn tất rồi thử lại.'
          : 'Không kết nối được server để quản lý bản dịch. Kiểm tra server rồi thử lại.');
      }
    }
    if (offline && path !== '/api/meta') {
      const local = await fallback(path);
      if (local) return local;
    }
    let r;
    try { r = await network(path); }
    catch { /* unreachable server, even when navigator.onLine reports Wi-Fi */ }
    if (r && r.status < 500) {
      if (path === '/api/meta') setOffline(false);
      if (r.ok && (path === '/api/reading' || /^\/api\/series\/[^/]+\/reading$/.test(path))) {
        const data = await r.json();
        if (path === '/api/reading') return json(Object.fromEntries(Object.entries(data).map(([id, state]) => [id, rememberReading(id, state)])));
        return json(rememberReading(decodeURIComponent(path.split('/')[3]), data));
      }
      return r;
    }
    const local = await fallback(path);
    if (local) { setOffline(true); return local; }
    if(reference)return json([]); // Older packs or missing reading metadata quietly omit explanations.
    if (r) return r;
    throw new Error('Không kết nối được máy tính. Chương này chưa được tải về thiết bị.');
  }
  function signature(meta) { return meta.revision || `${meta.updated_at}:${meta.translated}:${meta.total}:${meta.title_vi}`; }
  async function download(id, onProgress = () => {}, { completedOnly = false } = {}) {
    if (!enabled()) throw new Error('Đọc offline cần HTTPS được điện thoại tin cậy. Xem hướng dẫn PWA trong README.');
    if (busy) throw new Error('Đang tải truyện, hãy đợi hoàn tất.');
    busy = true; emit();
    let cacheName, stage = 'khởi tạo phần đọc offline';
    try {
      await init();
      stage = 'tải danh sách chương';
      const [series, allMetas] = await Promise.all([getJson(base(id)), getJson(`${base(id)}/chapters`)]);
      const old = index()[id], oldMetas = new Map((old?.metas || []).map(m => [m.id, m]));
      stage='tải dữ liệu tra cứu';
      const [glossary,characters]=series.content_type==='manga'?[[],[]]:await Promise.all([getJson(`${base(id)}/glossary`),getJson(`${base(id)}/characters`)]);
      const previous = old && await caches.open(old.cache);
      const oldReferences=previous?await Promise.all(['/glossary','/characters'].map(async tail=>{const r=await previous.match(base(id)+tail);return r?r.json():null;})):[];
      const sameReferences=JSON.stringify(oldReferences)===JSON.stringify([glossary,characters]);
      const preserved = new Set();
      const metas = completedOnly ? allMetas.flatMap(m => {
        if (m.status === 'done') return [m];
        const saved = oldMetas.get(m.id);
        if (saved?.status === 'done') { preserved.add(m.id); return [saved]; }
        return [];
      }) : allMetas;
      if (old && sameReferences && await caches.has(old.cache) && old.metas.length === metas.length && metas.every(m => oldMetas.has(m.id) && signature(m) === signature(oldMetas.get(m.id)))
          && Object.keys(series).every(k => JSON.stringify(series[k]) === JSON.stringify(old.series[k]))) {
        rememberReading(id, await getJson(`${base(id)}/reading`));
        const packs = index(); packs[id].at = Date.now(); localStorage.setItem(INDEX, JSON.stringify(packs));
        setOffline(false);
        return { changed: 0, total: metas.length };
      }
      cacheName = `nt-pack-${id}-${Date.now()}-${Math.random().toString(36).slice(2)}`;
      const cache = await caches.open(cacheName), imageNames = new Set();
      if (series.cover) imageNames.add(series.cover);
      for(const volume of series.volumes||[])if(volume.cover)imageNames.add(volume.cover);
      let done = 0, changed = 0, next = 0;
      onProgress(0, metas.length, 'chương');
      // Limited concurrency; wait for every writer before deleting a failed staging cache.
      const worker = async () => {
        while (next < metas.length) {
          const m = metas[next++], path = `${base(id)}/chapters/${encodeURIComponent(m.id)}`;
          let response = oldMetas.has(m.id) && signature(oldMetas.get(m.id)) === signature(m) && previous && await previous.match(path);
          if (!response) {
            if (preserved.has(m.id)) throw new Error(`Chưa có bản hoàn chỉnh của chương ${m.number} trong bộ nhớ.`);
            response = await downloadResponse(path, `Không tải được chương ${m.number}`);
            if (!response.ok) throw new Error(`Không tải được chương ${m.number} (HTTP ${response.status})`);
            changed++;
          }
          const chapter = await response.clone().json();
          for (const p of chapter.paragraphs) if (p.img) imageNames.add(p.img);
          for (const page of chapter.pages || []) imageNames.add(page.image);
          try { await cache.put(path, response); }
          catch (e) { if (e.name === 'QuotaExceededError') throw e; throw new Error(`Không lưu được chương ${m.number} vào bộ nhớ trình duyệt (${e.name}).`); }
          onProgress(++done, metas.length, 'chương');
        }
      };
      stage = 'tải và lưu chương';
      const results = await Promise.allSettled([worker(), worker()]);
      const failed = results.find(r => r.status === 'rejected');
      if (failed) throw failed.reason;
      done = 0;
      stage = 'tải và lưu ảnh minh họa';
      for (const name of imageNames) {
        const path = `${base(id)}/images/${encodeURIComponent(name)}`;
        let response = previous && await previous.match(path);
        if (!response) response = await downloadResponse(path, `Không tải được ảnh ${name}`);
        if (!response.ok) throw new Error('Chưa tải đủ ảnh minh họa. Hãy thử cập nhật lại.');
        await cache.put(path, response);
        onProgress(++done, imageNames.size, 'ảnh');
      }
      stage = 'kiểm tra và hoàn tất bản tải';
      const latest = await getJson(`${base(id)}/chapters`);
      const latestById = new Map(latest.map(m => [m.id, m]));
      const changedDuringDownload = completedOnly
        ? metas.some(m => !preserved.has(m.id) && (!latestById.has(m.id) || signature(m) !== signature(latestById.get(m.id))))
        : latest.length !== metas.length || latest.some((m, i) => m.id !== metas[i].id || signature(m) !== signature(metas[i]));
      if (changedDuringDownload) {
        throw new Error('Truyện vừa thay đổi trong lúc tải. Bản offline cũ vẫn được giữ, bấm Cập nhật để thử lại.');
      }
      await cache.put(base(id), json(series));
      await cache.put(`${base(id)}/chapters`, json(metas));
      await cache.put(`${base(id)}/glossary`,json(glossary));
      await cache.put(`${base(id)}/characters`,json(characters));
      const state = await getJson(`${base(id)}/reading`);
      rememberReading(id, state);
      const packs = index();
      packs[id] = { cache: cacheName, series: { ...series, chapter_count: metas.length, translated_count: metas.filter(m => m.status === 'done').length }, metas, images: imageNames.size, at: Date.now() };
      localStorage.setItem(INDEX, JSON.stringify(packs)); // commit only after all chapters and images succeed
      cacheName = null;
      if (old) await caches.delete(old.cache).catch(() => {});
      if (navigator.storage?.persist) await navigator.storage.persist().catch(() => false);
      setOffline(false);
      return { changed, total: metas.length };
    } catch (e) {
      if (cacheName) await caches.delete(cacheName).catch(() => {});
      if (e.name === 'QuotaExceededError') throw new Error('Thiết bị không đủ dung lượng. Giải phóng bộ nhớ rồi thử lại; bản tải cũ vẫn được giữ.');
      throw new Error(`Không thể tải offline — ${stage}: ${e.message || e.name}. Bản tải cũ vẫn được giữ.`);
    } finally { busy = false; emit(); }
  }
  async function remove(id) {
    if (busy) throw new Error('Đợi tải truyện hoàn tất trước khi xóa bản offline.');
    const packs = index(), pack = packs[id];
    delete packs[id]; localStorage.setItem(INDEX, JSON.stringify(packs));
    if (pack) await caches.delete(pack.cache);
    emit();
  }
  async function reconnect() {
    try {
      const r = await network('/api/meta', {}, 3500);
      if (!r.ok) return false;
      setOffline(false);
      await flushReading();
      return true;
    } catch { setOffline(true); return false; }
  }
  function pendingSync() {
    return Object.values(reading()).filter(v=>v.patch&&Object.keys(v.patch).length).length;
  }
  return { init, request, download, remove, index, enabled, queueReading, flushReading, reconnect, pendingSync,
    get offline() { return offline; }, get busy() { return busy; } };
})();
