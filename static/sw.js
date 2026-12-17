'use strict';
// Bump this version whenever the app shell changes. Story packs are managed separately.
const SHELL = 'nt-shell-v1';
const ASSETS = ['/', '/index.html', '/app.js', '/offline.js', '/style.css', '/manifest.webmanifest',
  '/ui-shell.js', '/ui-shell.css', '/workspace.css', '/notebook.js', '/volumes.js', '/reader-tools.js', '/reader-tools.css', '/translation-review.js', '/lettering.js', '/fonts/PatrickHand-Regular.ttf', '/fonts/Bangers-Regular.ttf',
  '/manga.js', '/manga.css', '/mangadex.js', '/manga-files.js', '/fonts/ComicNeue-Regular.ttf',
  '/icons/icon.svg', '/icons/icon-192.png', '/icons/icon-512.png', '/icons/apple-touch-icon.png',
  '/icons/pixel-cat.png', '/icons/pixel-cat-64.png', '/icons/pixel-cat-192.png',
  '/icons/pixel-cat-512.png', '/icons/pixel-cat-apple-touch.png',
  ...['literata-vietnamese', 'literata-latin', 'literata-latin-ext',
    'lora-400-700-vietnamese', 'lora-400-700-latin', 'lora-400-700-latin-ext',
    'bevietnampro-400-vietnamese', 'bevietnampro-400-latin', 'bevietnampro-400-latin-ext',
    'bevietnampro-500-vietnamese', 'bevietnampro-500-latin', 'bevietnampro-500-latin-ext',
    'bevietnampro-600-vietnamese', 'bevietnampro-600-latin', 'bevietnampro-600-latin-ext'].map(n => `/fonts/${n}.woff2`)];
self.addEventListener('install', event => {
  // Bản giao diện mới (server tự đổi SHELL theo nội dung file) thay ngay bản cũ. Trang đang mở vẫn chạy
  // code đã nạp; lần mở / tải lại sau dùng bản mới. Không tự tải lại trang nên không mất chỗ đang đọc / sửa.
  // cache:'reload' bỏ qua bộ nhớ đệm HTTP: không bao giờ ghép app.js cũ với manga.js mới trong cùng một bản cài.
  event.waitUntil(caches.open(SHELL).then(cache => cache.addAll(ASSETS.map(url => new Request(url, { cache: 'reload' })))).then(() => self.skipWaiting()));
});
self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    for (const key of await caches.keys()) if (key.startsWith('nt-shell-') && key !== SHELL) await caches.delete(key);
    await self.clients.claim();
  })());
});
self.addEventListener('fetch', event => {
  const req = event.request, url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== self.location.origin) return;
  // APIs use the page's explicit downloaded snapshot; never cache errors or write requests.
  if (url.pathname.startsWith('/api/') && !/^\/api\/series\/[^/]+\/images\//.test(url.pathname)) return;
  event.respondWith((async () => {
    const shell = await caches.open(SHELL);
    // Only app documents use the offline shell. Download links must reach their real response.
    if (req.mode === 'navigate' && ['/', '/index.html'].includes(url.pathname)) return (await shell.match('/')) || fetch(req);
    if (ASSETS.includes(url.pathname)) return (await shell.match(url.pathname)) || fetch(req);
    if (/^\/api\/series\/[^/]+\/images\//.test(url.pathname)) {
      // Images have content-derived immutable names, so an existing local copy is always correct.
      const local = await caches.match(req);
      if (local) return local;
    }
    return fetch(req);
  })());
});
