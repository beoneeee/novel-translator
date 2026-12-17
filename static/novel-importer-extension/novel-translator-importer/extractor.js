'use strict';
(() => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const ARROWS = '[←→«»<>‹›►▶◀◄❯❮〉〈⟩⟨»«\\s|·:-]*';
  const NEXT_WORDS = 'next(?:\\s*(?:chapter|chap|ch\\.?|episode|ep\\.?|part))?|chương\\s*(?:tiếp|sau|kế)(?:\\s+theo)?|tiếp\\s*theo|chương\\s*mới|下一[章话話節节回页頁]|次の?(?:話|章|エピソード|ページ)?|次へ|다음\\s*(?:화|장|편)?|siguiente(?:\\s*capítulo)?|capítulo\\s*siguiente|suivant|weiter|selanjutnya|berikutnya';
  const PREV_WORDS = 'prev(?:ious)?(?:\\s*(?:chapter|chap|ch\\.?|episode|ep\\.?|part))?|chương\\s*(?:trước|cũ)|上一[章话話節节回页頁]|前の?(?:話|章|エピソード|ページ)?|前へ|이전\\s*(?:화|장|편)?|anterior|précédent|zurück|sebelumnya';
  const NEXT_RE = new RegExp(`^${ARROWS}(?:${NEXT_WORDS})${ARROWS}$`, 'i');
  const PREV_RE = new RegExp(`^${ARROWS}(?:${PREV_WORDS})${ARROWS}$`, 'i');
  const nextText = s => NEXT_RE.test(clean(s));
  const prevText = s => PREV_RE.test(clean(s));
  const SPONSOR = /patreon|gravatar|emoji|smilies|pixel|tracking|ko-?fi|buymeacoffee|paypal|discord\.(?:gg|com)|wp-includes\/images/i;
  const noise = 'script,style,noscript,iframe,form,button,aside,footer,header,nav,template,select,textarea,#comments,.comments,.comment-list,.sharedaddy,#jp-relatedposts,.jetpack-likes-widget-wrapper,.adsbygoogle,.entry-meta,.social-share,.advertisement,.ad-container,[data-nt-hidden]';
  const address = value => { if (!value) return ''; try { const u = new URL(value, document.baseURI); return ['http:', 'https:'].includes(u.protocol) ? u.href : ''; } catch { return ''; } };
  const sameDoc = href => { try { const u = new URL(href, location.href), here = new URL(location.href); u.hash = here.hash = ''; return u.href.replace(/\/$/, '') === here.href.replace(/\/$/, ''); } catch { return false; } };
  function query(selector) {
    if (!selector) return null;
    try { return document.querySelector(selector); } catch { throw new Error('CSS selector không hợp lệ: ' + selector); }
  }
  // Nhãn của một liên kết: chữ hiển thị, hoặc aria-label / title / alt của icon khi nút chỉ có mũi tên
  const linkLabel = a => clean(a.textContent) || clean(a.getAttribute('aria-label')) || clean(a.getAttribute('title')) || clean(a.querySelector('img')?.alt);
  function chooseNext(options, content) {
    if (options.next_selector) {
      const node = query(options.next_selector);
      return address(node?.href || node?.closest?.('a')?.href || node?.querySelector?.('a[href]')?.href || '');
    }
    const reigokai = /(^|\.)reigokaitranslations\.com$/i.test(location.hostname);
    const candidates = [...document.querySelectorAll('a[href]')].filter(a => !a.closest('aside,footer,#comments,.comments,.comment-list')
      && a.getAttribute('aria-disabled') !== 'true' && !a.classList.contains('disabled') && address(a.href) && !sameDoc(a.href));
    const ranked = candidates.map(a => {
      const label = linkLabel(a), hint = `${a.id} ${a.className} ${a.getAttribute('rel') || ''}`;
      if (prevText(label) || /\bprev/i.test(hint)) return {a, score: 0};
      let score = nextText(label) ? 100 : 0;
      if (!reigokai && a.rel?.split(/\s+/).includes('next')) score += 80;
      // nút icon (#next_chap, .next-chapter, .btn-next): chỉ tính khi tên rõ là chương tiếp, tránh "next post" của blog
      if (!score && /(?:^|[\s_-])next[_-]?(?:chap|chapter|ch|episode)\b|\bbtn-next\b|\bnext_chap\b|\bchapter-next\b/i.test(hint)) score = 85;
      if (content?.contains(a)) score += 10;
      return {a, score};
    }).filter(x => x.score >= 80).sort((a, b) => b.score - a.score);
    if (ranked.length) return address(ranked[0].a.href);
    const rel = document.querySelector('link[rel="next"]')?.href;
    return reigokai || !rel || sameDoc(rel) ? '' : address(rel);
  }
  function chooseSeries() {
    const links = [...document.querySelectorAll('a[href]')].filter(a => !a.closest('#comments,.comments,footer') && !sameDoc(a.href));
    const toc = links.find(a => /^(?:table of contents|contents|toc|index|mục lục|danh sách chương|目录|目錄|目次|목차)$/i.test(clean(a.textContent)));
    if (toc) return {series_url: address(toc.href), series_title: ''};
    // breadcrumb: mục cuối thường là chính chương đang đọc, nên bỏ liên kết trỏ về trang hiện tại
    const crumbs = [...document.querySelectorAll('.breadcrumb a[href], .breadcrumbs a[href], [itemtype*="BreadcrumbList"] a[href], nav[aria-label*="readcrumb"] a[href]')]
      .filter(a => !sameDoc(a.href));
    const book = crumbs.reverse().find(a => !/^(?:home|trang chủ|novels?|books?|truyện|首页|首頁|ホーム|홈)$/i.test(clean(a.textContent))
      && !/^(?:chapter|chương|第|제)\s*\d/i.test(clean(a.textContent)));
    return book ? {series_url: address(book.href), series_title: ''} : {series_url: '', series_title: ''};
  }
  const PLACEHOLDER = /^data:image\/(?:gif|svg|png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAAB)|(?:placeholder|loading|lazy[_-]?load|blank|spacer|transparent)[\w-]*\.(?:gif|png|svg|jpe?g|webp)/i;
  function realSource(img) {
    for (const name of ['data-original', 'data-lazy-src', 'data-src', 'data-url', 'data-echo', 'data-cfsrc', 'data-actualsrc', 'data-original-src']) {
      const value = img.getAttribute(name);
      if (value && !PLACEHOLDER.test(value)) return value;
    }
    const srcset = img.getAttribute('data-srcset') || img.getAttribute('data-lazy-srcset') || img.getAttribute('srcset');
    const live = img.currentSrc || img.getAttribute('src') || '';
    if (live && !PLACEHOLDER.test(live)) return live;
    if (srcset) {
      const best = srcset.split(',').map(s => s.trim().split(/\s+/)[0]).filter(Boolean).at(-1);
      if (best && !PLACEHOLDER.test(best)) return best;
    }
    // ảnh lazy-load kiểu <img placeholder><noscript><img src=thật></noscript>
    const fallback = img.nextElementSibling?.tagName === 'NOSCRIPT' ? img.nextElementSibling.textContent.match(/src=["']([^"']+)/i)?.[1] : '';
    return fallback || '';
  }
  // icon, nút ủng hộ, ảnh đệm: nhỏ hơn 40px theo kích thước thật hoặc thuộc tính width/height
  function tiny(img) {
    const w = img.naturalWidth || +img.getAttribute('width') || 0, h = img.naturalHeight || +img.getAttribute('height') || 0;
    return (w && w < 40) || (h && h < 40);
  }
  function fixImages(original, clone) {
    const images = [...original.querySelectorAll('img')];
    const inline = new Map();
    [...clone.querySelectorAll('img')].forEach((image, index) => {
      const source = images[index];
      let src = source ? realSource(source) : '';
      if (source && (tiny(source) || SPONSOR.test(`${src} ${source.alt || ''} ${source.closest('a')?.href || ''}`))) src = '';
      if (/^(?:data:image\/|blob:)/i.test(src)) {
        const marker = new URL('/__novel_importer_inline__/' + index, location.origin).href;
        inline.set(marker, {src, index}); src = marker;
      } else src = address(src);
      if (src) image.setAttribute('src', src); else image.remove();
      for (const name of ['srcset', 'sizes', 'data-src', 'data-original', 'data-lazy-src', 'data-srcset', 'data-lazy-srcset', 'data-orig-file', 'loading']) image.removeAttribute(name);
    });
    return inline;
  }
  // chữ ẩn chống sao chép (display:none chèn giữa câu) không được lẫn vào bản gốc
  function markHidden(root) {
    const all = root.querySelectorAll('body *');
    if (all.length > 40000) return;
    for (const el of all) {
      if (el.tagName === 'IMG' || el.hasAttribute('data-nt-hidden')) continue;
      const style = getComputedStyle(el);
      const hidden = style.display === 'none' || style.visibility === 'hidden' || (style.fontSize === '0px' && clean(el.textContent));
      // khối ẩn có ảnh (spoiler ảnh minh họa) vẫn giữ
      if (hidden && !el.closest('[data-nt-hidden]') && !el.getElementsByTagName('img').length) el.setAttribute('data-nt-hidden', '');
    }
  }
  function extract(options) {
    if (globalThis.__NovelImporterStale) return {stale: true};
    // Verification pages can contain long explanatory text; never import that as a chapter.
    if (document.querySelector('#challenge-running,#challenge-form,#cf-challenge-running,.cf-turnstile,#px-captcha,.g-recaptcha')
        || /^(?:just a moment|attention required|checking your browser|verify you are human|access denied)/i.test(document.title)) return null;
    const mangaPage=globalThis.NovelMangaProfiles?.snapshot(options);
    if(mangaPage)return mangaPage;
    let content = options.content_selector ? query(options.content_selector) : null;
    if (options.content_selector && !content) throw new Error('Không tìm thấy vùng nội dung theo CSS selector đã nhập.');
    const titleNode = options.title_selector ? query(options.title_selector)
      : ['.entry-title', '.chapter-title', '.chr-title', '.chapter-name', '.title-chapter', 'article h1', 'main h1', 'h1'].map(s => document.querySelector(s)).find(n => clean(n?.textContent));
    const ogTitle = clean(document.querySelector('meta[property="og:title"]')?.content);
    let title = clean(titleNode?.textContent || ogTitle || document.title);
    if (!content && !options.content_selector) {
      for (const selector of ['.entry-content', '#chapter-content', '#chapterContent', '.chapter-content', '.reading-content', '#chr-content', '.chapter-c', '.chapter-body', '.novel-content', '#content.chapter', '.chapter__content', '.text-left', '[itemprop="articleBody"]']) {
        const candidate = document.querySelector(selector);
        if (candidate && (clean(candidate.textContent).length >= 80 || candidate.querySelector('img'))) { content = candidate; break; }
      }
    }
    if (!content && options.content_type === 'manga' && !options.content_selector) {
      // Image readers often have no prose for Readability to score. Restrict this
      // fallback to manga jobs; explicit selectors still take priority.
      content = ['.reading-content', '.reader-area', '#readerarea', '.chapter-images', '.pages', 'article', 'main']
        .map(s => document.querySelector(s)).find(n => n && [...n.querySelectorAll('img')]
          .some(i => (i.naturalWidth || +i.getAttribute('width')) >= 200 && (i.naturalHeight || +i.getAttribute('height')) >= 200));
    }
    markHidden(document);
    const cloneDoc = document.cloneNode(true);
    const inline = fixImages(document.documentElement, cloneDoc.documentElement);
    globalThis.__NovelInlineImages = inline;
    const next_url = chooseNext(options, content || document.querySelector('article,.entry-content'));
    let clone;
    if (content) {
      const route = [];
      let current = content;
      while (current && current !== document.documentElement) {
        route.unshift([...current.parentElement.children].indexOf(current)); current = current.parentElement;
      }
      clone = route.reduce((node, index) => node?.children[index], cloneDoc.documentElement);
    } else {
      cloneDoc.querySelectorAll(noise).forEach(n => n.remove());
      const article = typeof Readability !== 'undefined' ? new Readability(cloneDoc, {charThreshold: 80, keepClasses: true, maxElemsToParse: 30000}).parse() : null;
      if (article?.content) {
        clone = document.createElement('div'); clone.innerHTML = article.content;
        if (!title) title = clean(article.title);
      }
    }
    if (!clone || !title) return null;
    clone.querySelectorAll(noise).forEach(n => n.remove());
    clone.querySelectorAll('a').forEach(a => {
      if (nextText(linkLabel(a)) || prevText(linkLabel(a)) || a.rel?.split(/\s+/).some(x => ['next', 'prev'].includes(x))) {
        const parent = a.parentElement; a.remove();
        if (parent && /^[|·l←→«»<>‹›\s-]*$/.test(parent.textContent) && !parent.querySelector('img')) parent.remove();
      }
    });
    // Keep the established Reigokai support/footer boundary without applying it to arbitrary prose.
    const walker = document.createTreeWalker(clone, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    const images = [];
    let node;
    while ((node = walker.nextNode())) {
      if (node.nodeType === Node.TEXT_NODE && /(^|\.)reigokaitranslations\.com$/i.test(location.hostname)
          && /^\s*(support my translations|share this:|like this:)/i.test(node.textContent)) {
        const range = document.createRange();
        range.setStartBefore(node.parentElement === clone ? node : node.parentElement);
        range.setEnd(clone, clone.childNodes.length); range.deleteContents(); break;
      }
      if (node.nodeType === Node.ELEMENT_NODE && node.tagName === 'IMG') {
        const src = node.getAttribute('src');
        if (src && !SPONSOR.test(src + ' ' + (node.getAttribute('alt') || ''))) images.push(src);
        else node.removeAttribute('src');
      }
    }
    // chương chỉ có ảnh minh họa (trang màu đầu tập) vẫn hợp lệ; trang trống/đang tải thì chưa
    const textLength = clean(clone.textContent).length;
    if (textLength < 80 && !images.length) return null;
    const warnings = [];
    if (!next_url) warnings.push('Không tìm thấy chương tiếp; nếu chưa hết truyện, điền CSS selector nút chương tiếp.');
    const titles = [...new Set([clean(document.title), ogTitle].filter(t => t && t !== title))];
    return {url: location.href, title, titles, html: clone.innerHTML, next_url, imageUrls: [...new Set(images)], textLength, ...chooseSeries(), warnings};
  }
  function extractPage(options = {}) {
    // lỗi (selector sai…) trả về dạng dữ liệu: lỗi ném trong trang không tới được tiện ích
    try { return extract(options); } catch (error) { return {error: error.message || String(error)}; }
  }
  async function captureImage(url) {
    const inline = globalThis.__NovelInlineImages?.get(url);
    const actual = inline?.src || url;
    try {
      const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 12000);
      try {
        const profile=globalThis.NovelMangaProfiles?.current();
        let response;
        try{response=await fetch(actual,{credentials:'include',signal:controller.signal});}
        catch(error){if(!profile)throw error;response=await fetch(actual,{credentials:'omit',signal:controller.signal});}
        if(!response.ok&&profile)response=await fetch(actual,{credentials:'omit',referrerPolicy:'no-referrer',signal:controller.signal});
        if (!response.ok) throw new Error('HTTP ' + response.status);
        const blob = await response.blob();
        if (!blob.size || blob.size > 10 * 1024 * 1024 || !/^image\/(?:jpeg|png|webp|gif|avif|bmp)(?:;|$)/i.test(blob.type)) throw new Error('Ảnh không hợp lệ hoặc lớn hơn 10 MB.');
        const data = await new Promise((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(reader.result); reader.onerror = reject; reader.readAsDataURL(blob); });
        return {url, mime: blob.type.split(';')[0], data: data.slice(data.indexOf(',') + 1)};
      } finally { clearTimeout(timer); }
    } catch (error) {
      try {
        const image = inline ? document.images[inline.index] : [...document.images].find(i => [i.currentSrc, i.src, realSource(i)].some(s => s && new URL(s, location.href).href === url));
        if (!image?.complete || !image.naturalWidth || image.naturalWidth * image.naturalHeight > 32000000 || /\.gif(?:\?|$)/i.test(actual)) throw error;
        const canvas = document.createElement('canvas'); canvas.width = image.naturalWidth; canvas.height = image.naturalHeight;
        canvas.getContext('2d').drawImage(image, 0, 0);
        const data = canvas.toDataURL('image/png').split(',')[1];
        if (data.length > 14 * 1024 * 1024) throw error;
        return {url, mime: 'image/png', data};
      } catch { return {error: error.message || 'Không đọc được ảnh trong tab truyện.'}; }
    }
  }
  globalThis.NovelImporter = {extractPage, captureImage};
})();
