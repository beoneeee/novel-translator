'use strict';

// ---------- tiện ích ----------
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const LANG = { en: 'Anh', ja: 'Nhật', zh: 'Trung', ko: 'Hàn' };
const STATUS = { new: 'Chưa dịch', translating: 'Đang dịch', partial: 'Dịch dở', done: 'Xong', error: 'Lỗi' };
const KIND = { name: 'Tên người', place: 'Địa danh', title: 'Chức danh', skill: 'Kỹ năng', item: 'Vật phẩm', org: 'Tổ chức', race: 'Chủng tộc', other: 'Khác' };

const S = {
  workspace: 'read',
  section: 'novel', libraryQuery: '', libraryFilter: 'all', libraryLayout:'grid',
  meta: null, series: [], cur: null, view: 'home', tab: 'chapters',
  glossary: [], chars: [], chapters: [], chapter: null,
  job: null, poll: null, lastDone: -1, suggestions: null, preview: null, glossFilter: '',
  chMode: 'read', // 'read' = chỉ bản dịch, 'edit' = song ngữ để sửa; Sửa chỉ có hiệu lực tới khi rời chương / tải lại trang
  learn: null, learnIn: { vi: '', src: '', cid: '', mode: null, picks: '' }, learnBusy: false,
};

async function api(path, opts = {}) {
  const o = { headers: {}, ...opts };
  if (o.json !== undefined) {
    o.method = o.method || 'POST';
    o.headers['content-type'] = 'application/json';
    o.body = JSON.stringify(o.json);
    delete o.json;
  }
  const r = await NTOffline.request('/api' + path, o);
  if (!r.ok) {
    let d = r.statusText;
    try { const j = await r.json(); d = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail); } catch { /* giữ statusText */ }
    throw new Error(d);
  }
  return (r.headers.get('content-type') || '').includes('json') ? r.json() : r.text();
}

let toastTimer;
function toast(msg, err = false) {
  const t = $('#toast');
  t.textContent = msg; t.className = err ? 'err' : ''; t.hidden = false;
  t.setAttribute('role', err ? 'alert' : 'status');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, err ? 7000 : 3500);
}
const guard = (fn) => async (...a) => { try { return await fn(...a); } catch (e) { toast(e.message || String(e), true); } };
const autosize = (el) => { el.style.height = 'auto'; el.style.height = Math.max(34, el.scrollHeight + 2) + 'px'; };
const sid = () => encodeURIComponent(S.cur.id);
const jobActive = () => S.job && ['queued', 'running'].includes(S.job.status);
const readingWorkspace = () => S.readerOnly || S.workspace === 'read';
const canManage = () => !S.readerOnly && S.workspace === 'translate';
const seriesKind = (book) => book?.content_type === 'manga' ? 'manga' : 'novel';
const sectionName = (kind=S.section) => kind === 'manga' ? 'Manga' : 'Light Novel';
const sectionSeries = () => S.series.filter(book => seriesKind(book) === S.section);
function rememberSection() {
  try { localStorage.setItem('nt.section',S.section); } catch {}
  const url=new URL(location.href);url.searchParams.set('section',S.section);history.replaceState(history.state,'',url);
}
const setSection=guard(async(kind,query='')=>{
  kind=kind==='manga'?'manga':'novel';
  if(!(await confirmLeave()))return false;
  if(S.pendingSave)await S.pendingSave;
  if(S.chapter&&S.chMode==='read')saveLast(topVisibleIdx());
  hideToc();if(S.section!==kind||S.view==='new')S.pendingImport=null;S.section=kind;S.libraryQuery=query;S.libraryFilter='all';
  if(S.view==='new'||S.cur&&seriesKind(S.cur)!==kind){stopPolling();S.cur=null;S.chapter=null;S.view='home';S.settingsDirty=false;}
  const url=new URL(location.href);if(!S.cur)url.searchParams.delete('series');history.replaceState(history.state,'',url);
  rememberSection();render();toTop();return true;
});
function rememberWorkspace() {
  try { localStorage.setItem('nt.workspace', S.workspace); } catch {}
  const url = new URL(location.href); url.searchParams.set('workspace', S.workspace);
  history.replaceState(history.state, '', url);
}
const switchWorkspace = guard(async (mode) => {
  if (!['read', 'translate'].includes(mode)) return false;
  if (mode === 'translate' && S.readerOnly) { toast('Kết nối server trên máy tính để mở khu vực dịch.'); return false; }
  if (!(await confirmLeave())) return false;
  if (S.pendingSave) await S.pendingSave;
  if (S.chapter && S.chMode === 'read') saveLast(topVisibleIdx());
  hideToc();
  S.workspace = mode; S.chapter = null; S.chMode = 'read'; S.tab = 'chapters'; S.chDel = false;
  if (S.view === 'new') S.view = 'home';
  rememberWorkspace();
  if (S.cur) await refreshCurrent();
  render(); toTop();
  return true;
});
// Menu "Đọc truyện ▾" / "Dịch truyện ▾" trên header: chọn không gian và khu Light Novel / Manga cùng lúc.
const openWorkspaceSection=guard(async(mode,kind)=>{
  if(S.workspace!==mode&&await switchWorkspace(mode)!==true)return;
  if(await setSection(kind)!==true)return;
  await goHome();
});
const openTranslationSection=kind=>openWorkspaceSection('translate',kind);
const openReadingSection=kind=>openWorkspaceSection('read',kind);

// ---------- khởi động ----------
localStorage.removeItem('nt.chMode');   // dữ liệu cũ: trước đây chế độ Sửa được nhớ qua lần tải lại
async function init() {
  applyPrefs();
  try { await NTOffline.init(); } catch (e) { console.warn('Không khởi tạo được chế độ offline:', e); }
  S.meta = await api('/meta');
  S.serverReaderOnly = !!S.meta.reader_only;
  S.readerOnly = S.serverReaderOnly || NTOffline.offline;
  try { S.workspace = new URL(location.href).searchParams.get('workspace') || localStorage.getItem('nt.workspace') || 'read'; } catch {}
  if (!['read','translate'].includes(S.workspace) || S.readerOnly) S.workspace = 'read';
  try { const value=new URL(location.href).searchParams.get('section') ?? localStorage.getItem('nt.section');S.section=value==='manga'?'manga':'novel'; } catch {S.section='novel';}
  rememberSection();
  try{S.libraryLayout=localStorage.getItem('nt.library.layout')==='list'?'list':'grid';}catch{}
  document.body.classList.toggle('reader-only', S.readerOnly);
  if (S.readerOnly) S.chMode = 'read';
  await loadSeries();
  await loadReading();
  render();
  const direct=new URL(location.href).searchParams.get('series');
  if(direct&&S.series.some(book=>book.id===direct)){const book=S.series.find(b=>b.id===direct),tab=seriesKind(book)==='novel'?new URL(location.href).searchParams.get('tab'):null;await openSeries(direct,['info','cover','settings','chapters','volumes'].includes(tab)?tab:'chapters');}
  pwaReconnect();
}
async function loadSeries() { S.series = (await api('/series')).map(book=>({...book,content_type:seriesKind(book)})); }

async function refreshCurrent() {
  if (!S.cur) return;
  const id = sid();
  warningReviewRevision++;
  S.warningReview = null;
  S.contextCandidates = null;
  [S.cur, S.glossary, S.chars, S.chapters, S.newTerms, S.termCorrections] = await Promise.all([
    api(`/series/${id}`), api(`/series/${id}/glossary`).catch(e=>{if(!readingWorkspace())throw e;return [];}),
    api(`/series/${id}/characters`).catch(e=>{if(!readingWorkspace())throw e;return [];}), api(`/series/${id}/chapters`),
    readingWorkspace() ? Promise.resolve([]) : api(`/series/${id}/new-terms`),
    readingWorkspace() ? Promise.resolve([]) : api(`/series/${id}/corrections`),
  ]);
}

const openSeries = guard(async (id, tab = 'chapters') => {
  if (!(await confirmLeave())) return;
  stopPolling(); S.chMode = 'read';
  S.cur = { id }; S.chapter = null; S.view = 'series'; S.tab = tab === 'graph' ? 'characters' : tab; S.job = null; S.suggestions = null; S.preview = null;
  S.learn = null; S.learnIn = { vi: '', src: '', cid: '', mode: null, picks: '' }; S.graph = null; S.charOv = null; S.arcsEdit = null; S.arcDraft = null; S.arcRef = ''; S.arcUrl = ''; S.charEdit = null; S.charMerge = null; S.charQ = ''; S.charTier = ''; S.kgSel = null; S.kgPos = null; S.kgFilter = ''; S.kgKind = ''; S.warningFilter = ''; S.ruleApplyResult = null; S.epub = null; S.chSel = new Set(); S.chLast = null; S.chDel = false; S.chFilter = ''; S.chQuery = ''; S.addOpen = null; S.addTab = null; S.repOpen = false; S.glossAdd = undefined; S.settingsDirty = false;
  // tải song song mọi thứ cần cho trang bộ truyện (trước đây trạng thái tác vụ phải chờ các lệnh kia xong)
  const [, , j] = await Promise.all([refreshCurrent(), loadReading(id), api(`/series/${encodeURIComponent(id)}/job`)]);
  if (j) { S.job = j; startPolling(); }
  if(S.cur.content_type!=='manga'&&S.tab==='cover')S.tab='info';
  S.readerSeriesTab='toc';S.readerReverse=false;
  const kind=seriesKind(S.cur);if(S.section!==kind){S.libraryQuery='';S.libraryFilter='all';}S.section=kind;rememberSection();
  const url=new URL(location.href);if(url.searchParams.has('series')){url.searchParams.set('series',id);history.replaceState(history.state,'',url);}
  render(); toTop();
  desktopOfflineSync([id]);
  if(window.MangaFiles)MangaFiles.onOpen();
});

// Về đầu trang khi chuyển sang màn khác (mục lục, tab, bộ truyện): màn hình rộng thì #main tự cuộn,
// màn hình hẹp thì cả trang cuộn → đặt lại cả hai
function toTop() { const m = $('#main'); if (m) m.scrollTop = 0; window.scrollTo(0, 0); }

// ---------- render ----------
function render() { renderSide(); renderMain(); renderJobBar(); }

// Logo: quyển sách mở. Có mặt ở thanh bên, thanh đầu chế độ Sửa và thanh dọc chế độ Đọc; bấm vào là về trang chủ.
const BOOK_MARK = '<svg class="logo" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 6.6C10.1 5 7.4 4.4 3.5 4.7v13.1c3.9-.3 6.6.3 8.5 1.9 1.9-1.6 4.6-2.2 8.5-1.9V4.7c-3.9-.3-6.6.3-8.5 1.9z"/><path d="M12 6.6v13.1"/></svg>';
const LOGO = '<img class="logo pixel-logo" src="/icons/pixel-cat.png" width="38" height="28" alt="">';
const brandHtml = (cls = '') => `<a class="brand ${cls}" href="/" onclick="goHome();return false" title="Về trang chủ">${LOGO}<span>Novel Translator</span></a>`;
async function goHome() {
  if (!(await confirmLeave())) return;
  if(S.chapter&&S.chMode==='read')saveLast(topVisibleIdx());
  stopPolling(); hideToc(); S.chMode = 'read';
  S.view = 'home'; S.cur = null; S.chapter = null; S.chDel = false; S.epub = null;
  const url=new URL(location.href);url.searchParams.delete('series');history.replaceState(history.state,'',url);
  render(); toTop();
  loadReading().then(() => { if (S.view === 'home') renderMain(); });
}

function renderSide() {
  if (window.NTUI) {
    NTUI.renderShell({ workspace: readingWorkspace() ? 'read' : 'translate', readerOnly: S.readerOnly,
      section:S.section,onSection:setSection,
      offline: NTOffline.offline, series: S.series, activeId: S.cur && S.cur.id,
      stats:readerStats(),onGoal:setReadingGoal,
      onWorkspace: switchWorkspace, onTranslate: openTranslationSection, onRead: openReadingSection, onHome: goHome, onSeries: openSeries, onNew: showNew, onPrefs: togglePrefs });
    return;
  }
  $('#side').innerHTML = `
    <div class="side-head"><h1 class="side-brand">${brandHtml()}</h1>${prefsBtn(false)}</div>
    ${S.readerOnly ? '' : '<button class="primary wide" onclick="showNew()">+ Bộ truyện mới</button>'}
    <nav aria-label="Chọn khu truyện"><button onclick="setSection('novel')" aria-pressed="${S.section==='novel'}">Light Novel</button><button onclick="setSection('manga')" aria-pressed="${S.section==='manga'}">Manga</button></nav>
    <ul class="series-list">${sectionSeries().map((s) => `
      <li class="${S.cur && S.cur.id === s.id ? 'active' : ''}" onclick="openSeries('${esc(s.id)}')">
        <b>${esc(s.title)}</b>
        <small>${LANG[s.source_lang]} → Việt · ${s.translated_count}/${s.chapter_count} chương</small>
      </li>`).join('') || '<li class="empty">Chưa có bộ truyện nào</li>'}
    </ul>`;
}

// ---------- chuyển cảnh trượt giữa các màn ----------
// Đi sâu vào (thư viện → bộ truyện → chương) thì màn mới trượt từ phải, quay ra thì từ trái,
// cùng cấp (đổi bộ truyện, đổi khu Đọc/Dịch) thì nhô nhẹ lên. Chỉ transform + opacity, không giữ
// hai màn cùng lúc nên nhẹ cả trên điện thoại; bỏ qua khi máy bật giảm chuyển động.
let navKey = null, navDepth = 0;
const EASE = 'cubic-bezier(.22,.8,.24,1)';
function slideIn(els, dir, distance = 44) {
  if (reduceMotion()) return;
  const from = dir === 'swap' ? 'translateY(10px)' : `translateX(${dir === 'back' ? -distance : distance}px)`;
  for (const el of els) el.animate?.([{ opacity: 0, transform: from }, { opacity: 1, transform: 'none' }], { duration: 220, easing: EASE });
}
function renderMain() {
  renderMainView();
  window.NTDesk?.mount();
  const depth = S.chapter ? 2 : (S.cur && S.view === 'series') || S.view === 'new' || S.view === 'trash' ? 1 : 0;
  // trong một chương: chuyển chương do openChapter tự trượt theo hướng chương trước/sau
  const key = S.chapter ? `chapter:${S.cur?.id}` : `${S.view}:${S.cur?.id || ''}:${readingWorkspace()}`;
  const prevKey = navKey, prevDepth = navDepth;
  navKey = key; navDepth = depth;
  if (prevKey === null || prevKey === key || depth === 2 || document.documentElement.dataset.coverTransition) return;
  slideIn([...$('#main').children].filter((el) => getComputedStyle(el).position !== 'fixed'),
    depth > prevDepth ? 'fwd' : depth < prevDepth ? 'back' : 'swap');
}
function renderMainView() {
  closeTermPopover(false);
  window.NTNotebook?.cleanup();
  const m = $('#main');
  if (S.view === 'new' || S.view === 'trash' || (S.cur && S.view !== 'home')) window.NTUI?.unmountLibrary();
  document.body.classList.toggle('workspace-read', readingWorkspace());
  document.body.classList.toggle('workspace-translate', !readingWorkspace());
  document.body.classList.toggle('chapter-open', !!S.chapter);
  if (!S.chapter || S.chMode !== 'read') document.body.classList.remove('chrome-hidden','desk-focus');
  if(S.chapter?.kind==='manga')document.body.classList.remove('desk-focus');
  document.title = S.chapter && S.cur ? `${chLabel(S.chapter)} · ${S.cur.title} · Novel Translator`
    : S.cur && S.view === 'series' ? `${S.cur.title} · Novel Translator` : 'Novel Translator';
  if (S.view !== 'series') $('#app').classList.remove('focus');
  if (S.readerOnly && S.view === 'new') S.view = 'home';
  if (S.readerOnly) { S.chMode = 'read'; S.tab = 'chapters'; }
  if (S.view === 'new') { m.innerHTML = newSeriesHtml(); syncModels('n', true); return; }
  if (S.view === 'trash') { if (!canManage()) S.view = 'home'; else { m.innerHTML = trashHtml(); return; } }
  if (!S.cur || S.view === 'home') {
    if (!$('#library-root', m)) m.innerHTML = '<div class="home"><div id="library-root"></div></div>';
    if (window.NTUI) NTUI.renderLibrary({ workspace: readingWorkspace() ? 'read' : 'translate', series: S.series,
      section:S.section,onSection:setSection,query:S.libraryQuery,filter:S.libraryFilter,
      onQuery:(query)=>{S.libraryQuery=query;renderMain();},onFilter:(filter)=>{S.libraryFilter=filter;renderMain();},
      onImport:openSectionImport,
      reading: S.reading, offline: NTOffline.offline, packs: NTOffline.index(),
      layout:S.libraryLayout,onLayout:setLibraryLayout,onLibrary:setLibraryState,
      onSeries: openSeries, onResume: async (id, cid) => { await switchWorkspace('read'); await openSeries(id); if (cid) await openChapter(cid); }, onNew: showNew });
    else m.innerHTML = homeHtml();
    trashStrip();
    return;
  }
  $('#app').classList.toggle('focus', !!S.chapter && S.view === 'series');
  if (S.chapter) {
    if (readingWorkspace()) S.chMode = 'read';
    m.innerHTML = readerHtml();
    $$('#rows textarea').forEach(autosize);
    syncBar();
    if (S.chMode === 'read') { paintBookmark(); updatePct();window.NTNotebook?.paint(); }
    renderWarnings();
    return;
  }
  if (readingWorkspace()) { m.innerHTML = readerSeriesHtml(); requestAnimationFrame(()=>scrollReaderCurrent());return; }
  const tabGroups = studioGroups();
  const group = tabGroups.find(([, , list]) => list.some(([k]) => k === S.tab)) || tabGroups[0];
  const doneN = S.chapters.filter((c) => c.status === 'done').length, totalN = S.chapters.length;
  m.innerHTML = `
    <div class="studio-context"><button class="link" onclick="goHome()">${ic('left')} Xưởng dịch</button><span>Quản lý bộ truyện · <kbd>Ctrl</kbd>+<kbd>K</kbd> tìm nhanh</span></div>
    <header class="top"><h2>${esc(S.cur.title)}</h2>
      <span class="muted">${S.readerOnly ? `${S.chapters.length} chương` : `${LANG[S.cur.source_lang]} → Việt · ${esc(S.cur.provider)}${S.cur.model ? ' / ' + esc(S.cur.model) : ''}`}</span>
      ${totalN && !S.readerOnly ? `<span class="series-progress" title="${doneN}/${totalN} chương đã dịch xong">
        <span class="series-progress-bar"><i style="transform:scaleX(${doneN / totalN})"></i></span><small>${doneN}/${totalN} chương xong</small></span>` : ''}</header>
    ${S.readerOnly ? '' : `<nav class="tabs studio-nav" aria-label="Mục quản lý bộ truyện">
      <div class="studio-groups" role="group" aria-label="Nhóm">${tabGroups.map(([g, label, list, badge]) => `<button data-group="${g}" class="studio-group ${group[0] === g ? 'active' : ''}" ${group[0] === g ? 'aria-current="true"' : ''}
        onclick="setTab('${(S.lastTab?.[g] && list.some(([k]) => k === S.lastTab[g])) ? S.lastTab[g] : list[0][0]}')">${label}${badge ? ` <span class="tab-badge">${badge}</span>` : ''}</button>`).join('')}</div>
      ${group[2].length > 1 ? `<div class="studio-subtabs" role="group" aria-label="${esc(group[1])}">${group[2].map(([k, l]) => `<button data-tab="${k}" class="${S.tab === k ? 'active' : ''}" ${S.tab === k ? 'aria-current="page"' : ''} onclick="setTab('${k}')">${l}</button>`).join('')}</div>` : ''}</nav>`}
    <div id="jobbar" class="jobbar" hidden></div>
    <section class="${S.cur.content_type!=='manga'?'novel-studio':''}">${{ chapters: chaptersHtml,volumes:()=>NTVolumes.html(), warnings: warningsHtml, info:storyInfoHtml, settings: settingsHtml, characters: charactersHtml, glossary: glossaryHtml, learn: learnHtml, cover: coverHtml }[S.tab]()}</section>`;
  observeNovelSaveBar();
  if (S.tab === 'settings') { syncModels('s', false); syncFallback(false); }
  learnAfterRender();
  // màn hẹp: thanh tab cuộn ngang tới tab đang mở (chỉ cuộn thanh tab, không cuộn trang)
  const bar = $('#main .tabs'), act = bar && $('button.active', bar);
  if (act && bar.scrollWidth > bar.clientWidth) {
    bar.scrollLeft += act.getBoundingClientRect().left - bar.getBoundingClientRect().left - (bar.clientWidth - act.offsetWidth) / 2;
  }
}

let novelSaveObserver;
function observeNovelSaveBar(){
  novelSaveObserver?.disconnect();const root=$('.novel-studio'),bar=root&&$('.save-bar',root);if(!bar)return;
  novelSaveObserver=new ResizeObserver(()=>root.style.setProperty('--save-bar-height',bar.getBoundingClientRect().height+'px'));novelSaveObserver.observe(bar);
}

// cài đặt bộ truyện đang sửa dở mà chưa bấm Lưu: hỏi trước khi rời tab / bộ truyện
function settingsLeaveOk() {
  if (!(S.settingsDirty && ['settings','info'].includes(S.tab) && $('#settings-form'))) return true;
  if (!confirm('Cài đặt bộ truyện có thay đổi chưa lưu. Bỏ các thay đổi này?')) return false;
  S.settingsDirty = false; return true;
}
// 3 nhóm thay cho 9 tab: Chương / Chất lượng / Thiết lập. Khóa tab cũ (S.tab) giữ nguyên.
function studioGroups() {
  const ntN = ntPending().length, warnN = S.chapters.reduce((n, c) => n + (c.warnings || 0), 0);
  return [
    ['content', 'Chương', [['chapters', 'Danh sách chương'], ['volumes', 'Chia tập']], 0],
    ['quality', 'Chất lượng', [['glossary', `Thuật ngữ${ntN ? ` <span class="tab-badge" title="${ntN} từ mới chờ duyệt">${ntN}</span>` : ''}`], ['warnings', warningTabLabel()], ['characters', 'Nhân vật']], ntN + warnN],
    ['setup', 'Thiết lập', S.cur.content_type === 'manga'
      ? [['settings', 'Cách dịch & Model'], ['learn', 'Học từ bản dịch mẫu'], ['cover', 'Ảnh bìa']]
      : [['info', 'Thông tin truyện'], ['settings', 'Văn phong & Prompt'], ['learn', 'Học từ bản dịch mẫu']], 0],
  ];
}

// Dải "Việc cần làm": chỉ hiện việc đang chờ, bấm là tới đúng chỗ.
function studioTodoHtml() {
  if (!canManage()) return '';
  const ntN = ntPending().length, warnCh = S.chapters.filter((c) => c.warnings).length;
  const ocr = S.cur.content_type === 'manga' ? S.chapters.filter((c) => c.ocr_pending) : [];
  const items = [];
  if (ocr.length) items.push(`<button class="todo-item" onclick="Manga.ocr('${ocr[0].id}',${ocr[0].pages})" ${jobActive() ? 'disabled' : ''}><b>${ocr.length}</b> chương chưa đọc chữ<span>Đọc chữ ${esc(chLabel(ocr[0]))} →</span></button>`);
  if (ntN) items.push(`<button class="todo-item" onclick="setTab('glossary')"><b>${ntN}</b> thuật ngữ mới chờ duyệt<span>Duyệt →</span></button>`);
  if (warnCh) items.push(`<button class="todo-item" onclick="setTab('warnings')"><b>${warnCh}</b> chương có cảnh báo<span>Xem →</span></button>`);
  return items.length ? `<div class="studio-todo" role="region" aria-label="Việc cần làm"><small>Việc cần làm</small>${items.join('')}</div>` : '';
}

// Menu ⋯ của một dòng chương: nổi (position:fixed) nên không bị khung bảng cắt mất.
function chRowMenuItems(c) {
  const manga = c.kind === 'manga' || S.cur.content_type === 'manga', busy = jobActive() ? 'disabled' : '';
  const items = [];
  if (manga) {
    const what = c.vi_only ? 'chữ Việt (OCR)' : 'chữ (OCR)';
    items.push(`<button ${busy} onclick="closeRowMenu();Manga.ocr('${c.id}',${c.pages},${c.ocr_pending ? 'false' : 'true'})">${c.ocr_pending ? 'Đọc ' + what : 'Đọc lại ' + what}</button>`);
    if (!c.vi_only) items.push(`<button class="mg-reposition" ${busy} onclick="closeRowMenu();Manga.ocr('${c.id}',${c.pages},true,undefined,true)">Đọc lại vị trí khung</button>`);
    if (c.total && !c.ocr_pending) items.push(`<button class="mg-missing" ${busy} onclick="closeRowMenu();Manga.ocr('${c.id}',${c.pages},true,undefined,false,true)">Tìm chữ bị sót <small>(mỗi trang 1 lượt AI)</small></button>`);
    if (!c.vi_only && c.total) items.push(`<button class="mg-fit" ${busy} onclick="closeRowMenu();Manga.fitBoxes('${c.id}')">Căn khung theo bóng thoại <small>(không tốn AI)</small></button>`);
  }
  if (!c.vi_only) {
    if(c.status!=='done' && !c.ocr_pending)items.push(`<button ${busy} onclick="closeRowMenu();doTranslate(['${c.id}'])">Ước tính & biên tập AI</button>`);
    if (c.translated || c.status==='partial') items.push(`<button ${busy} onclick="closeRowMenu();TranslationReview.open('${c.id}')">Đối chiếu bản dịch</button>`);
    items.push(`<button ${busy} onclick="closeRowMenu();doTranslate(['${c.id}'], true)">Dịch lại hết</button>`);
  }
  items.push(`<hr><button class="danger ch-delete" ${busy} onclick="closeRowMenu();chDeleteOne('${c.id}')" aria-label="Xóa ${esc(chLabel(c))}">${ic('trash')} Xóa chương</button>`);
  return items.join('');
}
function chRowMenu(btn, id) {
  const open = $('.row-menu'), again = open && open.dataset.for === id;
  closeRowMenu(); if (again) return;
  const c = S.chapters.find((x) => x.id === id); if (!c || !canManage()) return;
  const m = document.createElement('div');
  m.className = 'row-menu menu-pop'; m.setAttribute('role', 'menu'); m.dataset.for = id; m.innerHTML = chRowMenuItems(c);
  // nút ngoài màn hình (mở bằng bàn phím/lệnh): đưa vào tầm nhìn trước rồi mới đặt menu cạnh nó
  const vr = btn.getBoundingClientRect(); if (vr.top < 0 || vr.bottom > innerHeight) btn.scrollIntoView({ block: 'center', behavior: 'instant' });
  document.body.append(m); btn.setAttribute('aria-expanded', 'true'); m._btn = btn; m._at = performance.now();
  const r = btn.getBoundingClientRect(), h = m.offsetHeight, w = m.offsetWidth;
  m.style.left = Math.max(8, Math.min(innerWidth - w - 8, r.right - w)) + 'px';
  m.style.top = (r.bottom + 6 + h > innerHeight - 8 ? Math.max(8, r.top - 6 - h) : r.bottom + 6) + 'px';
  m.querySelector('button:not(:disabled)')?.focus({ preventScroll: true });
}
function closeRowMenu() { const m = $('.row-menu'); if (!m) return; m._btn?.setAttribute('aria-expanded', 'false'); m.remove(); }
document.addEventListener('click', (e) => { const m = $('.row-menu'); if (m && !m.contains(e.target) && !e.target.closest?.('.row-more')) closeRowMenu(); }, true);
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && $('.row-menu')) { const b = $('.row-menu')._btn; closeRowMenu(); b?.focus(); } });
addEventListener('resize', closeRowMenu);
addEventListener('scroll', (e) => { const m = $('.row-menu'); if (m && performance.now() - m._at > 250 && !e.target.closest?.('.row-menu')) closeRowMenu(); }, true);
const rowMoreButton = (c) => canManage() ? `<button class="small ghost row-more" aria-haspopup="menu" aria-expanded="false" title="Thao tác khác"
  aria-label="Thao tác khác cho ${esc(chLabel(c))}" onclick="chRowMenu(this,'${c.id}')">${ic('more')}</button>` : '';

function setTab(t) {
  if (!canManage()) return;
  closeRowMenu?.();
  if(S.cur.content_type!=='manga'&&t==='cover')t='info';
  if(t!==S.tab&&S.tab==='volumes'&&window.NTVolumes&&!NTVolumes.leaveOk())return;
  if (t !== S.tab && !settingsLeaveOk()) return;
  const order = ['chapters','volumes', 'warnings', 'glossary', 'characters', 'info','settings', 'learn', 'cover'];
  const from = order.indexOf(S.tab);
  S.tab = t === 'graph' ? 'characters' : t; if (S.tab === 'warnings') S.warningReview = null;
  const g = studioGroups().find(([, , list]) => list.some(([k]) => k === S.tab)); if (g) (S.lastTab ||= {})[g[0]] = S.tab;
  renderMain(); renderJobBar(); toTop();
  // tab bên phải trượt vào từ phải, tab bên trái từ trái
  const pane = $('#main > section'), to = order.indexOf(S.tab);
  if (pane && from !== to) slideIn([pane], to > from ? 'fwd' : 'back', 28);
}

function homeHtml() {
  const has = S.series.length > 0, resume = resumeHtml();
  // điện thoại (chỉ đọc): vào thẳng phần đọc tiếp, bỏ phần giới thiệu tính năng dịch
  if (S.readerOnly) {
    return `<div class="home">${pwaInfoHtml()}${resume || `<section class="home-continue"><h2>${has ? 'Đọc tiếp' : 'Chưa có truyện'}</h2>
      <p class="muted">${has ? 'Chưa có chương nào đọc dở. Chọn một bộ truyện để bắt đầu đọc.'
        : 'Thêm và dịch truyện trên máy tính, truyện sẽ hiện ở đây để đọc.'}</p></section>`}</div>`;
  }
  return `<div class="home">${pwaInfoHtml()}
    <section class="home-hero" aria-labelledby="home-h">
      <h1 id="home-h" class="home-title">Dịch truyện, đọc như sách.</h1>
      <p class="home-lede">Novel Translator dịch light novel và web novel từ tiếng Anh, Nhật, Trung, Hàn sang tiếng Việt bằng mô hình AI bạn chọn,
        giữ đúng tên gọi, cách xưng hô và giọng văn của từng bộ, rồi để bạn đọc ngay trên trang.</p>
      <dl class="home-features">
        <div><dt>Hồ sơ riêng mỗi bộ</dt><dd>Văn phong, thuật ngữ, nhân vật và model dịch của bộ nào theo bộ nấy, không lẫn vào nhau.</dd></div>
        <div><dt>Dịch theo mạch truyện</dt><dd>Đồ thị truyện ghi nhớ tên, quan hệ và cách xưng hô từ các chương đã dịch để chương sau liền mạch.</dd></div>
        <div><dt>Nhập EPUB và TXT</dt><dd>Tự tách chương, giữ ảnh minh họa đúng chỗ, nhận cả bản dịch tiếng Việt có sẵn.</dd></div>
        <div><dt>Đọc như sách</dt><dd>Trang chữ dịu mắt, chỉnh font và cỡ chữ, đánh dấu chỗ đọc dở, sửa bản dịch khi cần.</dd></div>
      </dl>
      ${has ? '' : `<div class="home-cta"><button class="primary" onclick="showNew()">+ Tạo bộ truyện đầu tiên</button>
        <span class="hint inline">Chưa có API key? Chọn provider “Mock” để thử mà không tốn tiền.</span></div>`}
    </section>
    ${resume || (has ? `<section class="home-continue"><h2>Đọc tiếp</h2>
      <p class="muted">Chưa có chương nào đọc dở. Chọn một bộ truyện ở thanh bên để bắt đầu đọc hoặc dịch.</p></section>`
      : `<section class="home-continue"><h2>Bắt đầu</h2><ol class="home-steps">
        <li><b>Tạo bộ truyện</b>, chọn ngôn ngữ gốc và model dịch.</li>
        <li><b>Thêm chương</b>: dán văn bản, nhập file .txt hoặc .epub.</li>
        <li><b>Dịch</b>, rồi đọc ở chế độ Đọc như một cuốn sách.</li></ol></section>`)}
  </div>`;
}

// ---------- bộ truyện mới ----------
async function showNew() {
  if (S.readerOnly || !(await confirmLeave())) return;
  if (S.pendingSave) await S.pendingSave;
  S.workspace = 'translate'; rememberWorkspace();
  stopPolling(); S.view = 'new'; S.cur = null; S.chapter = null; render(); toTop();
}

function providerOptions(sel) {
  return S.meta.providers.map((p) =>
    `<option value="${esc(p.id)}" ${p.id === sel ? 'selected' : ''}>${esc(p.label)}${p.configured ? '' : ' — chưa có key'}</option>`).join('');
}

function newSeriesHtml() {
  const def = S.meta.providers.find((p) => p.configured && p.id !== 'mock' && p.id !== 'ollama') || S.meta.providers.find((p) => p.id === 'mock');
  return `<div class="card" style="max-width:640px"><h2>Bộ truyện mới</h2>
    <p id="n-section">Loại: <strong>${sectionName()}</strong></p><button class="link" onclick="newInSection('${S.section==='manga'?'novel':'manga'}')">Tạo ở khu ${sectionName(S.section==='manga'?'novel':'manga')}</button>
    ${S.section==='manga'?'<div id="n-manga"><label>Hướng đọc</label><select id="n-direction"><option value="rtl">Phải sang trái</option><option value="ltr">Trái sang phải</option><option value="vertical">Cuộn dọc / webtoon</option></select><label>Model OCR riêng (Gemini để trống: gemini-flash-latest)</label><input id="n-ocr"><p class="hint">OCR cần model định vị tốt hơn Flash Lite. Bộ manga mới mặc định gửi kèm ảnh khi dịch để nhận người nói; tăng token ảnh.</p></div>':''}
    <label>Tên bộ truyện</label><input id="n-title" placeholder="Ví dụ: Đấu Phá Thương Khung">
    <div class="grid2">
      <div><label>Ngôn ngữ gốc</label><select id="n-lang">${Object.entries(S.meta.languages).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('')}</select></div>
      <div><label>Thể loại <small>(không bắt buộc)</small></label><input id="n-genre" placeholder="tiên hiệp, isekai, ngôn tình..."></div>
      <div><label>Provider</label><select id="n-provider" onchange="syncModels('n', true)">${providerOptions(def && def.id)}</select></div>
      <div><label>Model</label><input id="n-model" list="n-models" placeholder="tên model"><datalist id="n-models"></datalist></div>
    </div>
    <div class="row-flex" style="margin-top:14px"><button class="primary" onclick="createSeries()">Tạo</button>
      <button class="ghost" onclick="cancelNew()">Hủy</button></div></div>`;
}
function syncModels(prefix, reset = false) {
  const p = S.meta.providers.find((x) => x.id === $(`#${prefix}-provider`).value);
  const models = p ? p.suggested_models : [];
  $(`#${prefix}-models`).innerHTML = models.map((m) => `<option value="${esc(m)}">`).join('');
  const inp = $(`#${prefix}-model`);
  if (reset || !inp.value) inp.value = models[0] || '';
}
// model dự phòng: gợi ý tên model theo provider đã chọn; "Không dùng" thì khóa ô tên model
function syncFallback(reset = false) {
  const sel = $('#s-fb-provider'), inp = $('#s-fb-model'); if (!sel || !inp) return;
  const p = S.meta.providers.find((x) => x.id === sel.value), models = p ? p.suggested_models : [];
  $('#s-fb-models').innerHTML = models.map((m) => `<option value="${esc(m)}">`).join('');
  inp.disabled = !sel.value;
  if (!sel.value) inp.value = '';
  else if (reset || !inp.value) inp.value = models[0] || '';
}
function cancelNew() { S.view = S.cur ? 'series' : 'home'; render(); }
const newInSection=guard(async(kind)=>{S.pendingImport=null;if(await setSection(kind)!==false)await showNew();});

const openSectionImport=guard(async(tool)=>{
  if(!canManage())return;
  const allowed=S.section==='manga'?['files','folder','mangadex','web']:['epub','web','paste'];
  if(!allowed.includes(tool))return;
  const books=sectionSeries();
  if(!books.length){S.pendingImport={section:S.section,tool};await showNew();return;}
  if(books.length===1){await chooseImportTool(books[0].id,tool);return;}
  let dialog=$('#section-import-dialog');
  if(!dialog){document.body.insertAdjacentHTML('beforeend','<dialog id="section-import-dialog" class="leave-dlg" aria-labelledby="section-import-title"></dialog>');dialog=$('#section-import-dialog');}
  dialog.innerHTML=`<h2 id="section-import-title">Chọn bộ ${sectionName()} để nhập chương</h2><div class="section-import-books">${books.map(book=>`<button onclick="chooseImportTool('${book.id}','${tool}')">${esc(book.title)}</button>`).join('')}</div><button onclick="document.querySelector('#section-import-dialog').close()">Hủy</button>`;
  dialog.showModal();
});
const chooseImportTool=guard(async(id,tool)=>{
  $('#section-import-dialog')?.close();await openSeries(id);
  if(S.cur?.id!==id||S.view!=='series')return;
  S.tab='chapters';
  S.addOpen=true;
  if(seriesKind(S.cur)==='novel')S.addTab=tool==='epub'?'epub':tool==='paste'?'paste':'web';
  else S.addTab=['files','folder','mangadex','web'].includes(tool)?tool:'files';
  render();
  const selector=seriesKind(S.cur)==='manga'?(tool==='mangadex'?'.md-import':tool==='folder'?'#mf-folder':tool==='files'?'#mg-files':'#wi-url'):'#add-panel';
  const target=$(selector)||$('.manga-import')||$('#add-panel');
  if(tool==='folder'&&target?.closest('details'))target.closest('details').open=true;
  target?.scrollIntoView({block:'start',behavior:'instant'});if(target?.matches('input,textarea'))target.focus({preventScroll:true});
});

const createSeries = guard(async () => {
  const body = {
    content_type: S.section, title: $('#n-title').value.trim(), source_lang: $('#n-lang').value, genre: $('#n-genre').value.trim(),
    provider: $('#n-provider').value, model: $('#n-model').value.trim(),
    ...(S.section==='manga'?{reading_direction:$('#n-direction').value,ocr_model:$('#n-ocr').value.trim()}:{}),
  };
  if (!body.title) throw new Error('Cần nhập tên bộ truyện');
  const s = await api('/series', { json: body });
  await loadSeries();
  await openSeries(s.id, s.content_type==='manga'?'chapters':'settings');
  if(S.pendingImport?.section===S.section){const tool=S.pendingImport.tool;S.pendingImport=null;await chooseImportTool(s.id,tool);}
  toast('Đã tạo bộ truyện. Điền văn phong và bối cảnh ở tab này để dịch sát hơn.');
});

// ---------- tên hiển thị của chương (giống chapter_label phía server) ----------
// Tiêu đề thật nếu nó đã tự gọi tên (Chương 01: …, Mở đầu: …) hoặc là phần ngoài lề (số thập phân 25.1…);
// còn lại ghép "Chương N: tiêu đề".
const LABEL_PREFIX_RE = /^\s*(chương|chuong|chapter|chap\.?|ch\.|hồi|tập|quyển|phần|mở đầu|lời|ngoại|truyện|phụ lục|vĩ thanh|prologue|epilogue|interlude|side ?story|afterword|extra|第|제|序章|終章|プロローグ|エピローグ)/i;
function chLabel(c) {
  if (!c) return '';
  const t = (c.title_vi || c.title_src || '').trim();
  if (t && (LABEL_PREFIX_RE.test(t) || !Number.isInteger(+c.number))) return t;
  return t ? `Chương ${c.number}: ${t}` : `Chương ${c.number}`;
}
const labelOf = (cid) => { const c = S.chapters.find((x) => x.id === cid); return c ? chLabel(c) : `chương ${cid}`; };

// ---------- tab chương ----------
function seriesCoverPath(book) {
  return `/api/series/${encodeURIComponent(book.id)}/images/${encodeURIComponent(book.cover)}`;
}
function coverHtml() {
  return `<section class="card cover-settings" aria-labelledby="cover-settings-title">
    <h3 id="cover-settings-title">Ảnh bìa truyện</h3>
    <div class="row-flex"><div class="cover-dialog-preview" aria-hidden="true">${S.cur.cover ? `<img src="${seriesCoverPath(S.cur)}" alt="">` : BOOK_MARK}</div>
      <div><p>Chọn ảnh riêng để dễ nhận diện truyện trong thư viện.</p>
        <p class="hint">JPG, PNG, WebP hoặc GIF, tối đa 5 MB.</p>
        <button class="primary" id="cover-change" onclick="showCoverDialog('${S.cur.id}')">${S.cur.cover ? 'Đổi ảnh bìa' : 'Chọn ảnh bìa'}</button></div></div>
  </section>`;
}
function showCoverDialog(id) {
  if (!canManage()) return;
  const book = S.series.find(b => b.id === id) || (S.cur?.id === id ? S.cur : null);
  if (!book) return;
  let dialog = $('#cover-dialog');
  if (!dialog) {
    document.body.insertAdjacentHTML('beforeend', '<dialog id="cover-dialog" aria-labelledby="cover-title"></dialog>');
    dialog = $('#cover-dialog');
    dialog.addEventListener('cancel', e => { if (S.coverEditor?.busy) e.preventDefault(); });
    dialog.addEventListener('close', () => {
      if (S.coverEditor?.url) URL.revokeObjectURL(S.coverEditor.url);
      S.coverEditor = null;
    });
  }
  if (dialog.open) return;
  S.coverEditor = { id, file: null, url: '', busy: false };
  dialog.innerHTML = `<div class="cover-dialog-head"><div><h2 id="cover-title">Ảnh bìa truyện</h2><p>${esc(book.title)}</p></div>
    <button class="ghost icon" aria-label="Đóng" onclick="closeCoverDialog()">${ic('close')}</button></div>
    <div class="cover-dialog-preview">${book.cover ? `<img id="cover-preview" src="${seriesCoverPath(book)}" alt="Xem trước ảnh bìa">` : `<img id="cover-preview" hidden alt="Xem trước ảnh bìa"><span id="cover-placeholder">${BOOK_MARK}</span>`}</div>
    <label for="cover-file">Chọn ảnh từ máy tính</label><input id="cover-file" type="file" accept="image/jpeg,image/png,image/webp,image/gif" onchange="previewCover(this)">
    <p class="hint">JPG, PNG, WebP hoặc GIF, tối đa 5 MB. Ảnh dọc sẽ hiển thị đẹp nhất trên tủ sách.</p>
    <p id="cover-error" class="warn" role="alert"></p>
    <div class="row-flex cover-dialog-actions"><button class="primary" id="cover-save" disabled onclick="saveCover()">Lưu ảnh bìa</button>
      ${book.cover ? '<button class="ghost" onclick="saveCover(true)">Dùng bìa mặc định</button>' : ''}<button class="ghost" onclick="closeCoverDialog()">Hủy</button></div>`;
  dialog.showModal();
}
function closeCoverDialog() { if (!S.coverEditor?.busy) $('#cover-dialog')?.close(); }
async function previewCover(input) {
  const editor = S.coverEditor, file = input.files?.[0];
  if (!editor || !file) return;
  editor.file = file; $('#cover-save').disabled = true; $('#cover-error').textContent = '';
  let url;
  try {
    if (file.size > 5 * 1024 * 1024) throw new Error('Ảnh lớn hơn 5 MB. Chọn ảnh nhỏ hơn rồi thử lại.');
    if (file.type && !['image/jpeg','image/png','image/webp','image/gif'].includes(file.type)) throw new Error('Chọn ảnh JPG, PNG, WebP hoặc GIF.');
    url = URL.createObjectURL(file);
    const image = new Image(); image.src = url; await image.decode();
    if (S.coverEditor !== editor || editor.file !== file) { URL.revokeObjectURL(url); return; }
    if (editor.url) URL.revokeObjectURL(editor.url);
    editor.url = url;
    const preview = $('#cover-preview'); preview.src = url; preview.hidden = false;
    const placeholder = $('#cover-placeholder'); if (placeholder) placeholder.hidden = true;
    $('#cover-save').disabled = false;
  } catch (e) {
    if (url) URL.revokeObjectURL(url);
    if (S.coverEditor === editor && editor.file === file) {
      editor.file = null;
      $('#cover-error').textContent = e.message && e.name !== 'EncodingError' ? e.message : 'Không đọc được ảnh. Hãy chọn ảnh khác.';
    }
  }
}
async function saveCover(remove = false) {
  const editor = S.coverEditor;
  if (!editor || editor.busy || (!remove && !editor.file)) return;
  editor.busy = true;
  $$('#cover-dialog button, #cover-file').forEach(el => { el.disabled = true; });
  try {
    let updated;
    if (remove) updated = await api(`/series/${encodeURIComponent(editor.id)}/cover`, { method: 'DELETE' });
    else {
      const form = new FormData(); form.append('file', editor.file);
      updated = await api(`/series/${encodeURIComponent(editor.id)}/cover`, { method: 'POST', body: form });
    }
    await loadSeries();
    if (S.cur?.id === editor.id) S.cur.cover = updated.cover;
    editor.busy = false; closeCoverDialog();
    renderSide();
    if (S.cur?.id === editor.id && !S.chapter && S.tab === 'cover') { renderMain(); renderJobBar(); }
    if(S.cur?.id===editor.id&&!S.chapter&&S.tab==='info'&&$('.cover-settings'))$('.cover-settings').outerHTML=coverHtml();
    await desktopOfflineSync([editor.id]);
    toast(remove ? 'Đã dùng lại bìa mặc định.' : 'Đã lưu ảnh bìa.');
  } catch (e) {
    if (S.coverEditor === editor) $('#cover-error').textContent = e instanceof TypeError ? 'Chưa kết nối được server. Bật server rồi thử lưu lại.' : e.message;
  } finally {
    if (S.coverEditor === editor) {
      editor.busy = false;
      $$('#cover-dialog button, #cover-file').forEach(el => { el.disabled = false; });
      $('#cover-save').disabled = !editor.file;
    }
  }
}
function readerSeriesHtml() {
  const done = S.chapters.filter(c => c.status === 'done').length;
  const last = readLast(S.cur.id), first = S.chapters.find(c => c.translated > 0 || c.status === 'done');
  const resume = S.chapters.find(c => c.id === last?.cid) || first;
  const pct = S.chapters.length ? Math.round(done / S.chapters.length * 100) : 0;
  const about=S.cur.description||'',hasAbout=!!about.trim()||!!S.cur.genre||!!S.chars.length;
  const cover=S.cur.cover?seriesCoverPath(S.cur):'',kind=sectionName(seriesKind(S.cur));
  const transition='nt-cover-'+Array.from(S.cur.id).map(c=>c.codePointAt(0).toString(16)).join('-');
  return `<section class="reader-series ${S.cur.content_type!=='manga'?'novel-detail':''}" data-pane="${S.readerSeriesTab||'toc'}">
    <button class="link workspace-back" onclick="goHome()">${ic('left')} Thư viện truyện</button>
    <div class="reader-detail-layout"><div class="reader-detail-main">
    <header class="reader-series-head reader-hero ${cover?'has-backdrop':'hero-fallback'}">
      ${cover?`<img class="reader-hero-backdrop" src="${cover}" alt="" aria-hidden="true" fetchpriority="high">`:''}<div class="reader-hero-shade" aria-hidden="true"></div>
      <div class="reader-book-mark ${cover?'has-cover':''}" style="view-transition-name:${transition}" aria-hidden="true">${cover?`<img src="${cover}" alt="" fetchpriority="high" decoding="async">`:`${BOOK_MARK}<span>${kind}</span>`}</div>
      <div class="reader-hero-copy"><p class="reader-kind">${kind} · ${esc(LANG[S.cur.source_lang]||S.cur.source_lang)} → Việt</p><h1>${esc(S.cur.title)}</h1>
        <p class="reader-hero-stats">${S.chapters.length} chương · ${done} đã dịch${last&&resume?.id===last.cid?`<br>Đang đọc chương ${esc(resume.number)}`:''}</p>
        <div class="reader-progress" role="progressbar" aria-label="Chương đã dịch" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}"><i style="width:${pct}%"></i></div>
        <div class="reader-hero-actions"><button class="primary reader-resume" ${resume ? `onclick="openChapter('${resume.id}')"` : 'disabled'}>${ic('bookmarked')}<span>${last && resume?.id === last.cid ? `Đọc tiếp · Chương ${resume.number}` : 'Bắt đầu đọc'}</span></button>
        <button class="ghost icon reader-toc-shortcut" aria-label="Tới mục lục" onclick="setReaderSeriesTab('toc');document.querySelector('#reader-toc').focus({preventScroll:true})">${ic('list')}</button>${S.cur.content_type!=='manga'?`<button class="ghost reader-notebook" aria-label="Sổ tay" title="Sổ tay" onclick="NTNotebook.open()">${ic('notebook')}<span>Sổ tay</span></button>`:''}</div>
      </div></header>
    <nav class="reader-detail-tabs" ${!hasAbout&&S.cur.content_type!=='manga'?'hidden':''} aria-label="Thông tin truyện"><button data-reader-tab="toc" aria-pressed="${S.readerSeriesTab!=='about'}" aria-controls="reader-toc" onclick="setReaderSeriesTab('toc')">Mục lục</button>${hasAbout?`<button data-reader-tab="about" aria-pressed="${S.readerSeriesTab==='about'}" aria-controls="reader-about" onclick="setReaderSeriesTab('about')">Giới thiệu</button>`:''}</nav>
    ${hasAbout?`<section id="reader-about" class="reader-about" aria-label="Giới thiệu" tabindex="-1"><h2>Giới thiệu</h2>${about?`<p class="reader-description">${esc(about)}</p>`:''}${S.cur.genre?`<p class="reader-genre">${esc(S.cur.genre)}</p>`:''}${S.chars.length?`<h3>Nhân vật</h3><div class="reader-character-cards">${S.chars.slice(0,8).map(c=>`<article><strong>${esc(c.name_vi||c.name_src)}</strong>${c.faction?`<small>${esc(c.faction)}</small>`:''}</article>`).join('')}</div>`:''}</section>`:''}
    ${!about.trim()&&S.cur.content_type!=='manga'?readerBookOverviewHtml():''}
    ${pwaPackHtml()}
    </div><section class="reader-toc-panel" id="reader-toc" aria-labelledby="reader-toc-title" tabindex="-1">
    <div class="reader-list-heading"><h2 id="reader-toc-title">Mục lục <span class="muted">${S.chapters.length}</span></h2>
      <label class="reader-chapter-search">${ic('list')}<span class="sr">Tìm chương</span><input type="search" placeholder="Tìm số chương hoặc tiêu đề…" oninput="filterReaderChapters(this.value)"></label></div>
    <div class="reader-toc-actions"><button class="ghost small" onclick="scrollReaderCurrent(true)">Tới chương đang đọc</button><button class="ghost small reader-reverse" aria-pressed="${!!S.readerReverse}" onclick="reverseReaderChapters()">Đảo thứ tự</button></div>
    <div class="reader-chapter-list">${readerChapterRows()}</div>
    <p class="muted" id="reader-no-results" hidden>Không tìm thấy chương phù hợp.</p></section></div></section>`;
}
function readerBookOverviewHtml(){
  const current=S.chapters.findIndex(c=>c.id===readLast(S.cur.id)?.cid),count=rd().library?.status==='done'?S.chapters.length:Math.max(0,current),notes=Object.values(rd().annotations||{}).filter(n=>!n.deleted).length;
  return `<aside class="reader-book-overview" aria-label="Tổng quan đọc"><h2>Góc đọc của bạn</h2><dl><div><dt>Đã đọc</dt><dd>${count} / ${S.chapters.length} chương</dd></div><div><dt>Sổ tay</dt><dd>${notes} mục</dd></div>${S.cur.volumes?.length?`<div><dt>Chia tập</dt><dd>${S.cur.volumes.length} tập</dd></div>`:''}</dl>${!S.readerOnly&&!NTOffline.offline?'<button class="link reader-add-description" onclick="openStoryDescription()">Thêm giới thiệu</button>':''}</aside>`;
}
const openStoryDescription=guard(async()=>{if(!S.cur||S.cur.content_type==='manga'||S.readerOnly||NTOffline.offline)return;const id=sid();if(await switchWorkspace('translate')===false)return;await openSeries(id,'info');const field=$('#s-description');field?.scrollIntoView({block:'center'});field?.focus({preventScroll:true});});
function readerChapterRows() {
  const current=readLast(S.cur.id)?.cid,index=S.chapters.findIndex(c=>c.id===current),bookmarked=rd().bookmark?.cid;
  const positions=new Map(S.chapters.map((c,i)=>[c.id,i]));
  const rows=new Map(S.chapters.map(c=>{
      const readable = c.translated > 0 || c.status === 'done';
      const active=c.id===current,read=index>=0&&positions.get(c.id)<index;
      return [c.id,`<button class="reader-chapter-row${active?' is-current':''}${read?' is-read':''}" data-chapter-id="${c.id}" data-search="${esc((c.number+' '+chLabel(c)).toLocaleLowerCase('vi'))}" ${active?'aria-current="page"':''} ${readable?`onclick="openChapter('${c.id}')"`:'disabled'}>
        <span class="chapter-index">${c.number}</span><span class="chapter-name">${esc(chLabel(c))}</span>
        <span class="chapter-state">${bookmarked===c.id?`<i aria-label="Có đánh dấu">${ic('bookmarked')}</i>`:''}${active?'<i class="current-dot" aria-hidden="true"></i><span>Đang đọc</span>':c.status==='done'?'':readable?'Đang dịch':'Chưa dịch'}</span></button>`];
  }));
  if(S.cur.volumes?.length&&window.NTVolumes){let groups=NTVolumes.groups();if(S.readerReverse)groups=[...groups.filter(g=>!g.unassigned).reverse(),...groups.filter(g=>g.unassigned)];return groups.map(group=>`<details class="reader-volume" data-volume-group="${esc(group.id)}" ${group.chapters.includes(current)?'open':''}>${NTVolumes.summary(group,current)}${(S.readerReverse?[...group.chapters].reverse():group.chapters).map(id=>rows.get(id)||'').join('')}</details>`).join('');}
  return (S.readerReverse?[...rows.values()].reverse():[...rows.values()]).join('')||'<p class="muted">Chưa có chương để đọc. Thêm và dịch chương trong khu vực Dịch truyện.</p>';
}
function setReaderSeriesTab(tab) {
  S.readerSeriesTab=tab;const root=$('.reader-series');if(!root)return;root.dataset.pane=tab;
  $$('[data-reader-tab]',root).forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.readerTab===tab)));
  const pane=$(tab==='about'?'#reader-about':'#reader-toc');if(innerWidth>=1200)pane?.scrollIntoView({block:'nearest',behavior:'instant'});
  if(tab==='toc')requestAnimationFrame(()=>scrollReaderCurrent());
}
function scrollReaderCurrent(clearSearch=false) {
  const list=$('.reader-chapter-list');if(!list)return;
  if(clearSearch){const input=$('.reader-chapter-search input');if(input)input.value='';filterReaderChapters('');setReaderSeriesTab('toc');}
  const row=$('.reader-chapter-row.is-current',list);if(!row||row.hidden)return;
  let group=row.closest('details');while(group){group.open=true;group=group.parentElement?.closest('details');}
  if(S.cur.content_type==='manga'){list.scrollTop+=row.getBoundingClientRect().top-list.getBoundingClientRect().top-list.clientHeight/2+row.clientHeight/2;return;}
  const desired=list.scrollTop+row.getBoundingClientRect().top-list.getBoundingClientRect().top-list.clientHeight/3;
  const rows=$$('.reader-chapter-row',list).filter(item=>!item.hidden&&item.getClientRects().length);
  const edge=rows.map(item=>list.scrollTop+item.getBoundingClientRect().top-list.getBoundingClientRect().top-list.clientTop).filter(top=>top<=desired+.5).at(-1);
  list.scrollTop=Math.max(0,edge??desired);
}
function reverseReaderChapters() {
  S.readerReverse=!S.readerReverse;$('.reader-chapter-list').innerHTML=readerChapterRows();$('.reader-reverse').setAttribute('aria-pressed',String(S.readerReverse));
  filterReaderChapters($('.reader-chapter-search input').value);scrollReaderCurrent();
}
function filterReaderChapters(value) {
  const needle = value.trim().toLocaleLowerCase('vi');
  const rows = $$('.reader-chapter-row');
  for (const row of rows) row.hidden = !row.dataset.search.includes(needle);
  $$('.reader-chapter-list .reader-volume').forEach(group=>{const found=[...group.querySelectorAll('.reader-chapter-row')].some(row=>!row.hidden);group.hidden=!!needle&&!found;if(needle&&found)group.open=true;});
  const empty = $('#reader-no-results'); if (empty) empty.hidden = rows.some(row => !row.hidden);
}
function chaptersHtml() {
  if (S.cur?.content_type === "manga" && window.Manga) return Manga.chaptersHtml();
  if (S.readerOnly) return `${pwaPackHtml()}${chFilterHtml()}<div id="chtable">${chapterTableHtml()}</div>`;
  const busy = jobActive();
  const pending = S.chapters.filter((c) => c.status !== 'done').length;
  // khung Thêm chương: tự mở khi bộ chưa có chương, đang xem trước EPUB hoặc có lượt nhập từ link
  const webJob = S.job?.kind === 'web_import';
  if (S.epub) S.addTab = 'epub';
  const addOpen = S.addOpen ?? (!S.chapters.length || !!S.epub || webJob);
  const tab = S.addTab || 'web';
  const pane = (k) => `class="add-pane" data-pane="${k}" role="tabpanel" aria-labelledby="add-tab-${k}" ${tab === k ? '' : 'hidden'}`;
  const repOpen = S.repOpen || !!S.rep;
  return `${pwaPackHtml()}
    <div class="ch-actions">
      <button class="${addOpen ? 'on' : ''}" aria-expanded="${addOpen}" aria-controls="add-panel" onclick="toggleAddPanel()">${ic('plus')}Thêm chương</button>
      ${pending ? `<button class="primary" ${busy ? 'disabled' : ''} onclick="doTranslate([])">Dịch ${pending} chương còn lại</button>` : '<span class="all-done">✓ Đã dịch xong mọi chương</span>'}
      <span class="spacer"></span>
      <details class="menu"><summary class="btn ghost">Xuất file ${ic('down')}</summary>
        <div class="menu-pop">
          <a class="menu-link" href="/api/series/${sid()}/export" download>Xuất .txt (bản Việt)</a>
          <a class="menu-link" href="/api/series/${sid()}/export?mode=bilingual" download>Xuất song ngữ</a>
        </div></details>
      <details class="menu"><summary class="btn ghost" aria-label="Thao tác khác" title="Thao tác khác">${ic('more')}</summary>
        <div class="menu-pop">
          <button onclick="menuDo(() => toggleRepPanel(true))">Tìm &amp; thay thế trong bản dịch…</button>
          <hr>
          <button class="danger" ${busy || !S.chapters.length ? 'disabled' : ''} onclick="menuDo(() => chDelMode(true))">Xóa nhiều chương…</button>
        </div></details>
    </div>
    ${studioTodoHtml()}
    <section id="add-panel" class="card add-panel" aria-label="Thêm chương" ${addOpen ? '' : 'hidden'}>
      <header class="panel-head"><h3>Thêm chương</h3>
        <button class="ghost icon" aria-label="Đóng khung thêm chương" onclick="toggleAddPanel(false)">${ic('close')}</button></header>
      <div class="add-tabs" role="tablist" aria-label="Cách thêm chương">${[['web', 'Từ link web'], ['paste', 'Dán văn bản'], ['epub', 'File EPUB'], ['txt', 'File .txt']]
        .map(([k, l]) => `<button id="add-tab-${k}" role="tab" aria-selected="${tab === k}" class="${tab === k ? 'on' : ''}" onclick="setAddTab('${k}')">${l}</button>`).join('')}</div>
      <div ${pane('web')}>${webImportHtml()}</div>
      <div ${pane('paste')}>
      <div class="grid3"><div><label>Số chương <small>(trống = tự đánh số)</small></label><input id="c-num" type="number" min="0" step="0.01"></div>
        <div style="grid-column: span 2"><label>Tiêu đề <small>(không bắt buộc)</small></label><input id="c-title"></div></div>
      <fieldset class="kind"><legend>Nội dung là</legend>
        <label class="check"><input type="radio" name="c-kind" value="src" checked onchange="kindHint('c')"> Bản gốc, cần dịch</label>
        <label class="check"><input type="radio" name="c-kind" value="vi" onchange="kindHint('c')"> Bản dịch tiếng Việt có sẵn, giữ nguyên</label>
        <p class="hint" id="c-kind-hint" hidden>Giữ nguyên từng chữ, không gửi đi dịch. Chương ở trạng thái “Xong”, đọc được ngay và làm ngữ cảnh cho các chương dịch sau. Số chương đã tồn tại thì bỏ qua, không ghi đè.</p></fieldset>
      <label>Nội dung <small>mỗi dòng là một đoạn</small></label><textarea id="c-text" rows="8"></textarea>
      <label class="check"><input type="checkbox" id="c-split"> Văn bản có nhiều chương, tự tách theo dòng “第X章 / Chapter X / 제X화 / Chương X”</label>
      <label class="check"><input type="checkbox" id="c-first"> Dòng đầu là tiêu đề chương</label>
      <button class="primary" onclick="addChapter()">Thêm</button></div>
      <div ${pane('epub')}>
      <p class="hint">Đọc thẳng file .epub, không cần chuyển sang .txt. Ảnh minh họa được giữ đúng vị trí trong chương (tranh màu đầu tập đặt ở đầu chương đầu tiên). Xem trước các phần trong sách, bỏ chọn bìa, mục lục…, chỉnh số chương rồi mới nhập.</p>
      <fieldset class="kind"><legend>Nội dung là</legend>
        <label class="check"><input type="radio" name="e-kind" value="src" ${S.epub && S.epub.vi ? '' : 'checked'} onchange="kindHint('e'); if (S.epub) S.epub.vi = isVi('e')"> Bản gốc, cần dịch</label>
        <label class="check"><input type="radio" name="e-kind" value="vi" ${S.epub && S.epub.vi ? 'checked' : ''} onchange="kindHint('e'); if (S.epub) S.epub.vi = isVi('e')"> Bản dịch tiếng Việt có sẵn, giữ nguyên</label>
        <p class="hint" id="e-kind-hint" ${S.epub && S.epub.vi ? '' : 'hidden'}>Giữ nguyên từng chữ, không gửi đi dịch. Chương ở trạng thái “Xong”, đọc được ngay và làm ngữ cảnh cho các chương dịch sau. Số chương đã tồn tại thì bỏ qua, không ghi đè.</p></fieldset>
      <div class="row-flex"><input type="file" id="e-file" accept=".epub,application/epub+zip" onchange="epubPreview()">
        ${S.epub ? `<span class="muted">${esc(S.epub.name)}</span>` : ''}</div>
      <div id="epub-preview">${epubPreviewHtml()}</div></div>
      <div ${pane('txt')}>
      <p class="hint">Tự nhận diện UTF-8 / GBK / Shift-JIS / EUC-KR. Số chương lấy từ tên file (ví dụ ch12.txt). Chọn nhiều file cùng lúc được.</p>
      <fieldset class="kind"><legend>Nội dung là</legend>
        <label class="check"><input type="radio" name="f-kind" value="src" checked onchange="kindHint('f')"> Bản gốc, cần dịch</label>
        <label class="check"><input type="radio" name="f-kind" value="vi" onchange="kindHint('f')"> Bản dịch tiếng Việt có sẵn, giữ nguyên</label>
        <p class="hint" id="f-kind-hint" hidden>Giữ nguyên từng chữ, không gửi đi dịch. Chương ở trạng thái “Xong”, đọc được ngay và làm ngữ cảnh cho các chương dịch sau. Số chương đã tồn tại thì bỏ qua, không ghi đè.</p></fieldset>
      <input type="file" id="f-files" accept=".txt,text/plain" multiple>
      <label class="check"><input type="checkbox" id="f-split"> Mỗi file chứa nhiều chương, tự tách theo tiêu đề</label>
      <label class="check"><input type="checkbox" id="f-first"> Dòng đầu mỗi file là tiêu đề chương</label>
      <button class="primary" onclick="importFiles()">Nhập</button></div>
    </section>
    <section id="rep-panel" class="card rep-panel" aria-labelledby="rep-t" ${repOpen ? '' : 'hidden'}>
      <header class="panel-head"><h3 id="rep-t">Tìm &amp; thay thế trong bản dịch</h3>
        <button class="ghost icon" aria-label="Đóng tìm và thay thế" onclick="toggleRepPanel(false)">${ic('close')}</button></header>
      <p class="hint">Sửa một lỗi dịch lặp lại ở nhiều chương cùng lúc, ví dụ “Hộ Vệnh” → “Hộ Vệ”, “elf” → “Elf”. Bấm Xem trước để biết sẽ đổi những đâu rồi mới thay. Đoạn bị thay được đánh dấu là sửa tay nên “Dịch lại từ đầu” không ghi đè.</p>
      <div class="grid3"><div><label for="r-find">Tìm</label><input id="r-find" value="${esc(S.rep ? S.rep.find : '')}" oninput="S.rep = null; repRedraw()"></div>
        <div><label for="r-to">Thay bằng</label><input id="r-to" value="${esc(S.rep ? S.rep.replace : '')}" oninput="S.rep = null; repRedraw()"></div>
        <div class="rep-opts"><label class="check"><input type="checkbox" id="r-case" ${!S.rep || S.rep.match_case ? 'checked' : ''} onchange="S.rep = null; repRedraw()"> Phân biệt hoa / thường</label>
          <label class="check"><input type="checkbox" id="r-word" ${!S.rep || S.rep.whole_word ? 'checked' : ''} onchange="S.rep = null; repRedraw()"> Chỉ khớp nguyên từ</label></div></div>
      <div id="rep-out">${repOutHtml()}</div></section>
    ${chFilterHtml()}<div id="chtable">${chapterTableHtml()}</div>`;
}
// mở / đóng khung bằng thuộc tính hidden, không vẽ lại → giữ nguyên chữ đang gõ trong các ô
function toggleAddPanel(open) {
  const el = $('#add-panel'); if (!el) return;
  open = open ?? el.hidden;
  S.addOpen = open; el.hidden = !open;
  const b = $('.ch-actions [aria-controls="add-panel"]');
  if (b) { b.setAttribute('aria-expanded', String(open)); b.classList.toggle('on', open); }
  if (open) { el.scrollIntoView({ block: 'nearest', behavior: reduceMotion() ? 'auto' : 'smooth' }); $(`#add-tab-${S.addTab || (S.cur?.content_type === 'manga' ? 'files' : 'web')}`)?.focus({ preventScroll: true }); }
}
function setAddTab(k) {
  S.addTab = k;
  $$('#add-panel .add-tabs [role=tab]').forEach((b) => {
    const on = b.id === `add-tab-${k}`; b.classList.toggle('on', on); b.setAttribute('aria-selected', String(on));
    if (on && document.activeElement && document.activeElement.closest?.('.add-tabs')) b.focus({ preventScroll: true });
  });
  $$('#add-panel .add-pane').forEach((p) => { p.hidden = p.dataset.pane !== k; });
  $$('#add-panel [data-panes]').forEach((p) => { p.hidden = !p.dataset.panes.split(' ').includes(k); });
}
function toggleRepPanel(open) {
  const el = $('#rep-panel'); if (!el) return;
  S.repOpen = open; el.hidden = !open;
  if (open) { el.scrollIntoView({ block: 'nearest', behavior: reduceMotion() ? 'auto' : 'smooth' }); $('#r-find', el)?.focus({ preventScroll: true }); }
  else S.rep = null;
}

// ---------- lọc nhanh bảng chương theo trạng thái / tên (chỉ ẩn hàng, không đổi dữ liệu) ----------
S.chFilter = ''; S.chQuery = '';
const CH_FILTERS = [['', 'Tất cả'], ['todo', 'Chưa xong'], ['done', 'Đã dịch'], ['warn', 'Có cảnh báo']];
const foldVi = (t) => String(t || '').normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/đ/g, 'd').replace(/Đ/g, 'D').toLowerCase();
function chMatch(c) {
  const f = S.chFilter;
  if (f === 'todo' && c.status === 'done') return false;
  if (f === 'done' && c.status !== 'done') return false;
  if (f === 'warn' && !c.warnings) return false;
  const q = foldVi(S.chQuery).trim();
  return !q || foldVi(`${c.number} ${chLabel(c)} ${c.title_src || ''}`).includes(q);
}
function chFilterHtml() {
  if (S.chapters.length < 2) return '';
  const count = (f) => S.chapters.filter((c) => (f === 'todo' ? c.status !== 'done' : f === 'done' ? c.status === 'done' : f === 'warn' ? !!c.warnings : true)).length;
  return `<div class="ch-filter" role="search">
    <span class="seg" role="group" aria-label="Lọc chương">${CH_FILTERS.map(([k, l]) => `<button class="${S.chFilter === k ? 'on' : ''}" aria-pressed="${S.chFilter === k}"
      onclick="setChFilter('${k}')">${l} <small>${count(k)}</small></button>`).join('')}</span>
    <input type="search" class="ch-search" placeholder="Tìm số / tên chương…" aria-label="Tìm chương" value="${esc(S.chQuery)}" oninput="chSearch(this.value)">
  </div>`;
}
function setChFilter(k) {
  S.chFilter = k;
  $$('.ch-filter .seg button').forEach((b, i) => { const on = CH_FILTERS[i][0] === k; b.classList.toggle('on', on); b.setAttribute('aria-pressed', String(on)); });
  redrawChTable();
}
let chSearchTimer;
function chSearch(v) { S.chQuery = v; clearTimeout(chSearchTimer); chSearchTimer = setTimeout(redrawChTable, 120); }
function chClearFilter() { S.chQuery = ''; const i = $('.ch-search'); if (i) i.value = ''; setChFilter(''); }

function chapterTableHtml() {
  const busy = jobActive(), sel = S.chSel, del = S.chDel;
  const shown = S.chapters.filter(chMatch);
  const all = shown.length > 0 && shown.every((c) => sel.has(c.id));
  const rows = S.chapters.map((c, k) => {
    if (!chMatch(c)) return '';
    const bm = getBm(c.id);
    return `<tr class="${del && sel.has(c.id) ? 'sel' : ''}${bm != null ? ' bm-row' : ''}">
    ${del ? `<td class="pick"><input type="checkbox" ${sel.has(c.id) ? 'checked' : ''} aria-label="Chọn ${esc(chLabel(c))} để xóa"
      onclick="chPick(event, ${k})"></td>` : ''}
    <td class="num-cell">${c.number}</td>
    <td class="title"><a href="#" onclick="openChapter('${c.id}');return false">${esc(chLabel(c))}</a>
      ${c.title_vi && c.title_src ? `<small>${esc(c.title_src)}</small>` : ''}
      ${c.vi_only ? '<small class="vi-note">Bản Việt có sẵn, không dịch</small>' : ''}
      ${bm != null ? `<button class="bm-chip" onclick="openChapter('${c.id}')" title="Mở chương, về đúng chỗ đã đánh dấu">
        ${ic('bookmarked')}<span>Đang đọc dở · ${bmWhere(bm)}</span><b>Đọc tiếp</b></button>` : ''}</td>
    <td><span class="badge ${c.status}">${STATUS[c.status]}</span></td>
    <td>${c.translated}/${c.total}</td>
    <td>${c.warnings ? `<button class="link warn" onclick="openWarningReview()" title="Xem trong tab Cảnh báo" aria-label="Xem ${c.warnings} cảnh báo của chương ${c.number}">⚠ ${c.warnings}</button>` : ''}</td>
    <td class="acts">${del || !canManage() ? '' : `${c.vi_only || c.status === 'done' ? '' : `
      <button class="small primary-soft" ${busy ? 'disabled' : ''} onclick="doTranslate(['${c.id}'])">${c.translated ? 'Dịch tiếp' : 'Dịch'}</button>`}${rowMoreButton(c)}`}</td></tr>`;
  }).join('');
  return S.chapters.length
    ? `${S.readerOnly ? '' : chBulkBar()}<div class="studio-table-wrap"><table class="ch-table${del ? ' del-mode' : ''}"><thead><tr>${del ? `<th class="pick"><input type="checkbox" ${all ? 'checked' : ''}
        aria-label="Chọn tất cả chương để xóa" onclick="chPickAll(this.checked)"></th>` : ''}<th>#</th><th>Tiêu đề</th><th>Trạng thái</th><th>Đoạn</th><th></th><th></th></tr></thead><tbody>${rows || `<tr><td colspan="7" class="muted ch-empty">Không có chương nào khớp bộ lọc. <button class="link" onclick="chClearFilter()">Bỏ lọc</button></td></tr>`}</tbody></table></div>`
    : '<p class="muted">Chưa có chương nào.</p>';
}

// ---------- chế độ xóa chương: bật lên mới hiện ô chọn; Shift + bấm để chọn cả dải ----------
S.chSel = new Set(); S.chLast = null; S.chDel = false;
function chBulkBar() {
  const busy = jobActive();
  if (!S.chDel) return '';   // nút "Xóa chương…" nằm trong menu ⋯ trên thanh công cụ
  const n = S.chSel.size;
  return `<div class="ch-bulk" role="region" aria-label="Xóa chương">
    <span>${n ? `Đã chọn <b>${n}</b> chương để xóa` : 'Tích các chương cần xóa, giữ Shift khi tích để chọn cả một dải'}</span>
    <button class="small danger-solid" ${busy || !n ? 'disabled' : ''} onclick="chBulkDelete()">Xóa ${n || ''} chương</button>
    <button class="small ghost" onclick="chDelMode(false)">Xong</button></div>`;
}
function chDelMode(on) { S.chDel = on; S.chSel = new Set(); S.chLast = null; redrawChTable(); }
const redrawChTable = () => { const t = $('#chtable'); if (t) t.innerHTML = chapterTableHtml(); };
function chPick(ev, k) {
  const id = S.chapters[k].id, on = ev.target.checked;
  if (ev.shiftKey && S.chLast != null) {
    const [a, b] = [Math.min(S.chLast, k), Math.max(S.chLast, k)];
    for (let i = a; i <= b; i++) { if (!chMatch(S.chapters[i])) continue; if (on) S.chSel.add(S.chapters[i].id); else S.chSel.delete(S.chapters[i].id); }
  } else if (on) S.chSel.add(id); else S.chSel.delete(id);
  S.chLast = k;
  redrawChTable();
}
function chPickAll(on) { S.chSel = new Set(on ? S.chapters.filter(chMatch).map((c) => c.id) : []); S.chLast = null; redrawChTable(); }
// Xóa một chương (mục "Xóa chương" trong menu ⋯ của dòng), chỉ ở chế độ Dịch.
async function chDeleteOne(id) {
  if (!canManage() || jobActive()) return;
  S.chSel = new Set([id]); S.chLast = null;
  try { await chBulkDelete(); } finally { if (!S.chDel) S.chSel = new Set(); }
}
const chBulkDelete = guard(async () => {
  const ids = S.chapters.filter((c) => S.chSel.has(c.id)).map((c) => c.id);
  if (!ids.length) return;
  const names = ids.slice(0, 3).map(labelOf).join(', ') + (ids.length > 3 ? `… và ${ids.length - 3} chương khác` : '');
  if (!confirm(`Xóa ${ids.length} chương: ${names}?\n\nKhông hoàn tác được.`)) return;
  const r = await api(`/series/${sid()}/chapters/delete`, { json: { ids } });
  // bỏ đánh dấu (bookmark) của các chương đã xóa
  const b = rd().bookmark;
  if (b && r.deleted.includes(b.cid)) { rd().bookmark = null; pushReading(S.cur.id, { bookmark: null }, true); }
  S.chSel = new Set(); S.chLast = null; S.chDel = false;
  toast(`Đã xóa ${r.deleted.length} chương`);
  await afterChaptersChanged();
});

const isVi = (pre) => ($(`input[name="${pre}-kind"]:checked`) || {}).value === 'vi';
function kindHint(pre) { $(`#${pre}-kind-hint`).hidden = !isVi(pre); }

// ---------- tìm & thay thế trong bản dịch của cả bộ ----------
S.rep = null;   // kết quả xem trước: { find, replace, match_case, whole_word, total, chapters }
const repBody = () => ({ find: $('#r-find').value, replace: $('#r-to').value, match_case: $('#r-case').checked, whole_word: $('#r-word').checked });
function repOutHtml() {
  const r = S.rep;
  const btn = `<button class="ghost" onclick="repPreview()">Xem trước</button>`;
  if (!r) return `<div class="row-flex">${btn}</div>`;
  if (!r.total) return `<div class="row-flex">${btn}<span class="muted">Không thấy “${esc(r.find)}” trong bản dịch.</span></div>`;
  return `<div class="row-flex">${btn}
      <button class="primary" ${jobActive() ? 'disabled title="Đang có tác vụ dịch chạy"' : ''} onclick="repApply()">Thay ${r.total} chỗ trong ${r.chapters.length} chương</button></div>
    <ul class="rep-list">${r.chapters.map((c) => `<li><b>${esc(c.label)}</b> <span class="muted">${c.count} chỗ</span>
      <div class="rep-sample">${repMark(c.sample, r)}</div></li>`).join('')}</ul>`;
}
function repMark(text, r) {
  const e = r.find.trim().replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const rx = new RegExp(r.whole_word ? `(?<![\\p{L}\\p{N}_])${e}(?![\\p{L}\\p{N}_])` : e, 'u' + (r.match_case ? '' : 'i'));
  const m = rx.exec(text);
  return m ? `${esc(text.slice(0, m.index))}<mark>${esc(m[0])}</mark>${esc(text.slice(m.index + m[0].length))}` : esc(text);
}
function repRedraw() { const o = $('#rep-out'); if (o) o.innerHTML = repOutHtml(); }
const repPreview = guard(async () => {
  const body = repBody();
  if (!body.find.trim()) { toast('Nhập chữ cần tìm', true); return; }
  S.rep = { ...body, ...(await api(`/series/${sid()}/replace`, { json: body })) };
  repRedraw();
});
const repApply = guard(async () => {
  if (!S.rep) return;
  const { find, replace, match_case, whole_word } = S.rep;
  const r = await api(`/series/${sid()}/replace`, { json: { find, replace, match_case, whole_word, apply: true } });
  S.rep = null;
  toast(`Đã thay ${r.total} chỗ trong ${r.chapters.length} chương`);
  await refreshCurrent(); renderMain();
});

const addChapter = guard(async () => {
  const num = $('#c-num').value;
  const r = await api(`/series/${sid()}/chapters`, { json: {
    number: num === '' ? null : +num, title: $('#c-title').value, text: $('#c-text').value,
    split: $('#c-split').checked, first_line_is_title: $('#c-first').checked, translated: isVi('c') } });
  toast(`Đã thêm ${r.created.length} chương${isVi('c') ? ' bản Việt có sẵn' : ''}`);
  await afterChaptersChanged();
});

// ---------- nhập EPUB: xem trước → chọn phần → đánh số → nhập ----------
S.epub = null;
const nextChapterNumber = () => (S.chapters.length ? Math.floor(Math.max(...S.chapters.map((c) => c.number))) + 1 : 1);

const epubPreview = guard(async () => {
  const f = $('#e-file').files[0]; if (!f) return;
  const fd = new FormData(); fd.append('file', f);
  $('#epub-preview').innerHTML = '<p class="muted">Đang đọc EPUB…</p>';
  try {
    const r = await api(`/series/${sid()}/epub/preview`, { method: 'POST', body: fd });
    S.epub = { file: f, name: f.name, vi: isVi('e'), start: nextChapterNumber(), manual: false,
      sections: r.sections.map((s) => ({ ...s, sel: s.suggested, num: null })) };
    epubAutoNumber();
  } catch (e) { $('#epub-preview').innerHTML = ''; throw e; }
  $('#epub-preview').innerHTML = epubPreviewHtml();
});

// Đánh số: nếu tiêu đề các phần đã chọn đều có số chương tăng dần và chưa có trong bộ → dùng số đó;
// còn lại (ví dụ light novel mỗi tập lại bắt đầu từ Chapter 1) → đánh liên tiếp từ chương kế tiếp của bộ
// - Phần lớn phần đã chọn có số chương trong tiêu đề, tăng dần → dùng số đó. Phần không có số (giới thiệu nhân vật,
//   lời bạt…) được bỏ chọn kèm ghi chú để người dùng tự quyết; số đã có trong bộ thì bỏ qua, không ghi đè.
// - Còn lại, hoặc mọi số trong tiêu đề đều đã có trong bộ (light novel mỗi tập lại bắt đầu từ Chapter 1)
//   → đánh liên tiếp từ chương kế tiếp của bộ.
// `keep`: phần người dùng vừa tích lại, không tự bỏ chọn nó dù thiếu số.
function epubAutoNumber(forceSeq = false) {
  const e = S.epub, sel = e.sections.filter((s) => s.sel), have = new Set(S.chapters.map((c) => c.number));
  const numbered = sel.filter((s) => s.number != null), nums = numbered.map((s) => s.number);
  const byTitle = !forceSeq && numbered.length > 0 && numbered.length >= Math.ceil(sel.length * 0.6)
    && nums.every((n, i) => i === 0 || n > nums[i - 1]) && !nums.every((n) => have.has(n));
  e.dropped = [];
  if (byTitle) {
    // Chương có số trong tiêu đề giữ số đó; phần không có số (giới thiệu, lời bạt, truyện ngắn…) nhận số thập phân
    // ngay sau chương đứng trước nó (25.1, 25.2…; trước chương đầu: 0.1, 0.2…) để giữ đúng thứ tự trong sách.
    // "Mở đầu" đứng ngay trước chương đầu tiên, không có phần ngoài lề nào trước nó → số nguyên (thường là 0).
    const used = new Set([...have, ...nums]);
    let base = Math.max(0, numbered[0].number - 1), run = [];
    const flush = () => {
      const step = run.length <= 9 ? 0.1 : 0.01;
      run.forEach((s, k) => {
        const n = Math.round((base + step * (k + 1)) * 100) / 100;
        if (run.length > 99 || n >= base + 1) { s.sel = false; s.num = null; e.dropped.push(s.title || `Phần ${s.index + 1}`); return; }
        s.num = n; used.add(n);
      });
      run = [];
    };
    sel.forEach((s) => {
      if (s.number != null) { flush(); s.num = s.number; base = s.number; return; }
      const firstNum = numbered[0].number;
      if (!run.length && base === Math.max(0, firstNum - 1) && s.index < numbered[0].index && PROLOGUE_RE.test(s.title)
          && firstNum - 1 >= 0 && !used.has(firstNum - 1)) {
        s.num = firstNum - 1; used.add(s.num); base = s.num; return;
      }
      run.push(s);
    });
    flush();
  } else {
    let n = e.start;
    sel.forEach((s) => { s.num = n++; });
  }
  e.mode = byTitle ? 'title' : 'seq';
}
const PROLOGUE_RE = /^\s*(mở đầu|lời mở đầu|khúc dạo đầu|prologue|序章|プロローグ|프롤로그)/i;
const EP_KIND = { chapter: ['Chương', ''], short: ['Ít chữ', 'Trang phân hồi/tập, lời nhắn… thường không cần dịch'],
  images: ['Chỉ có ảnh', 'Manga hoặc trang tranh: không có chữ để dịch, nhập vào sẽ chỉ để xem ảnh'],
  front: ['Phần phụ', 'Bìa, mục lục, bản quyền…'] };
function epubPreviewHtml() {
  const e = S.epub; if (!e) return '';
  const have = new Set(S.chapters.map((c) => c.number));
  const sel = e.sections.filter((s) => s.sel);
  const dup = sel.filter((s) => have.has(s.num)).length;
  const rows = e.sections.map((s, k) => `<tr class="${s.sel ? '' : 'off'}">
    <td><input type="checkbox" ${s.sel ? 'checked' : ''} aria-label="Nhập phần ${k + 1}" onchange="epubToggle(${k}, this.checked)"></td>
    <td><input class="ep-num" type="number" min="0" step="0.01" value="${s.sel && s.num != null ? s.num : ''}" ${s.sel ? '' : 'disabled'}
      placeholder="${s.sel ? 'số?' : ''}" onchange="epubSetNum(${k}, this.value)"></td>
    <td><input class="ep-title" value="${esc(s.title)}" placeholder="(không tiêu đề)" onchange="S.epub.sections[${k}].title = this.value"></td>
    <td><span class="ep-kind ep-${s.kind}" title="${EP_KIND[s.kind][1]}">${EP_KIND[s.kind][0]}</span></td>
    <td class="num-cell">${s.paragraphs || ''}</td><td class="num-cell">${s.images || ''}</td>
    <td class="ep-prev">${esc(s.preview)}${s.sel && s.num == null ? '<small class="warn">Điền số chương để nhập phần này</small>'
      : s.sel && have.has(s.num) ? `<small class="warn">Chương ${s.num} đã có, sẽ bỏ qua</small>` : ''}</td></tr>`).join('');
  const kinds = e.sections.reduce((m, s) => ((m[s.kind] = (m[s.kind] || 0) + 1), m), {});
  return `<div class="ep-bar">
      <span><b>${e.sections.length}</b> phần trong sách · đã chọn <b>${sel.length}</b>${sel.some((s) => s.images) ? ` · giữ ${sel.reduce((n, s) => n + (s.images || 0), 0)} ảnh minh họa đúng vị trí` : ''}
        ${sel.length ? `· ${e.mode === 'title' ? 'đánh số theo tiêu đề chương' : `đánh số liên tiếp từ ${e.start}`}` : ''}</span>
      <span class="spacer"></span>
      <label class="ep-start">Đánh số liên tiếp từ <input type="number" min="0" id="ep-start" value="${e.start}"></label>
      <button class="small" onclick="epubRenumber()">Áp dụng</button>
      <button class="small ghost" onclick="epubSuggested()" title="Chỉ chọn các chương truyện chữ">Theo gợi ý</button>
      <button class="small ghost" onclick="epubSelectAll(true)">Chọn tất cả</button>
      <button class="small ghost" onclick="epubSelectAll(false)">Bỏ chọn tất cả</button></div>
    <p class="hint ep-sum">Nhận diện: ${kinds.chapter || 0} chương truyện chữ (đã chọn sẵn)${kinds.images ? ` · ${kinds.images} phần chỉ có ảnh như manga (không chọn, không có chữ để dịch)` : ''}${kinds.short ? ` · ${kinds.short} phần ít chữ như trang phân hồi` : ''}${kinds.front ? ` · ${kinds.front} phần phụ` : ''}. Tranh minh họa nằm trong chương được giữ đúng chỗ.</p>
    ${e.mode === 'title' ? '<p class="hint ep-sum">Phần không có số chương (giới thiệu, lời bạt, truyện ngắn…) được đánh số thập phân sau chương đứng trước nó, ví dụ 25.1, 25.2, để giữ đúng thứ tự trong sách. Số chỉ dùng để sắp xếp; tên hiển thị luôn là tiêu đề thật.</p>' : ''}
    ${e.dropped && e.dropped.length ? `<p class="hint ep-sum">Đã bỏ chọn ${e.dropped.length} phần vì quá nhiều phần ngoài lề liền nhau: ${esc(e.dropped.slice(0, 4).join(', '))}${e.dropped.length > 4 ? '…' : ''}. Tích lại và điền số nếu muốn nhập.</p>` : ''}
    <div class="table-scroll ep-table"><table><thead><tr><th></th><th>Chương</th><th>Tiêu đề</th><th>Loại</th><th>Đoạn</th><th>Ảnh</th><th>Mở đầu</th></tr></thead>
      <tbody>${rows}</tbody></table></div>
    <div class="row-flex ep-go"><button class="primary" ${sel.length ? '' : 'disabled'} onclick="epubImport()">Nhập ${sel.length} chương${e.vi ? ' bản Việt có sẵn' : ''}</button>
      ${dup ? `<span class="warn">${dup} chương trùng số sẽ bị bỏ qua</span>` : ''}
      <button class="ghost" onclick="S.epub = null; $('#e-file').value = ''; $('#epub-preview').innerHTML = ''">Hủy</button></div>`;
}
const epubRedraw = () => { $('#epub-preview').innerHTML = epubPreviewHtml(); };
function epubToggle(k, on) {
  const s = S.epub.sections[k]; s.sel = on;
  if (!S.epub.manual) epubAutoNumber(S.epub.mode === 'seq');
  else if (on && s.num == null) s.num = s.number;
  epubRedraw();
}
function epubSuggested() { S.epub.sections.forEach((s) => { s.sel = s.suggested; }); S.epub.manual = false; epubAutoNumber(); epubRedraw(); }
function epubSelectAll(on) { S.epub.sections.forEach((s) => { s.sel = on; }); S.epub.manual = false; epubAutoNumber(); epubRedraw(); }
function epubSetNum(k, v) {
  S.epub.sections[k].num = v === '' ? null : Math.round(parseFloat(String(v).replace(',', '.')) * 100) / 100;
  S.epub.manual = true; epubRedraw();
}
function epubRenumber() { S.epub.start = +$('#ep-start').value || 0; S.epub.manual = false; epubAutoNumber(true); epubRedraw(); }

const epubImport = guard(async () => {
  const e = S.epub, sel = e.sections.filter((s) => s.sel);
  if (sel.some((s) => s.num == null || s.num < 0)) throw new Error('Phần nào được chọn cũng cần số chương');
  const nums = sel.map((s) => s.num);
  if (new Set(nums).size !== nums.length) throw new Error('Có hai phần cùng số chương, hãy sửa lại');
  const fd = new FormData();
  fd.append('file', e.file);
  fd.append('items', JSON.stringify(sel.map((s) => ({ index: s.index, number: s.num, title: s.title }))));
  fd.append('translated', isVi('e'));
  const r = await api(`/series/${sid()}/epub/import`, { method: 'POST', body: fd });
  toast(`Đã nhập ${r.created.length} chương từ EPUB${isVi('e') ? ' (bản Việt có sẵn)' : ''}` + (r.skipped.length ? `, bỏ qua: ${r.skipped.join('; ')}` : ''), r.skipped.length > 0);
  S.epub = null;
  await afterChaptersChanged();
});

const importFiles = guard(async () => {
  const files = $('#f-files').files;
  if (!files.length) throw new Error('Chưa chọn file');
  const fd = new FormData();
  [...files].forEach((f) => fd.append('files', f));
  fd.append('split', $('#f-split').checked);
  fd.append('first_line_is_title', $('#f-first').checked);
  fd.append('translated', isVi('f'));
  const r = await api(`/series/${sid()}/chapters/import`, { method: 'POST', body: fd });
  toast(`Đã nhập ${r.created.length} chương${isVi('f') ? ' bản Việt có sẵn' : ''}` + (r.skipped.length ? `, bỏ qua: ${r.skipped.join('; ')}` : ''), r.skipped.length > 0);
  await afterChaptersChanged();
});

async function afterChaptersChanged() {
  S.chapters = await api(`/series/${sid()}/chapters`);
  S.chSel = new Set([...S.chSel].filter((id) => S.chapters.some((c) => c.id === id)));
  await loadSeries();
  render();
}

// ---------- dịch & theo dõi tiến độ ----------
const doTranslate = guard(async (ids, force = false, keepEdited = true) => {
  if (!canManage()) throw new Error('Chuyển sang khu vực Dịch truyện để dịch hoặc sửa chương.');
  const series=sid();
  const plan=await TranslationReview.plan(ids,force,keepEdited);
  if(!plan || S.cur?.id!==series || !canManage() || jobActive())return;
  ids=plan.ids;
  const polish=plan.polish;
  S.job = await api(`/series/${series}/translate`, { json: { chapter_ids: ids, force, keep_edited: keepEdited, polish } });
  startPolling();
  render();
});

function startPolling() { stopPolling(); S.poll = setInterval(tick, 1200); }
function stopPolling() { if (S.poll) clearInterval(S.poll); S.poll = null; }

async function tick() {
  if (!S.job) return stopPolling();
  try {
    const before = S.job.current;
    const beforeDone = S.job.chapters_done;
    const j = await api('/jobs/' + S.job.id);
    S.job = j;
    if (j.chapters_done !== beforeDone || !jobActive()) desktopOfflineSync([j.series_id]);
    renderJobBar();
    if (S.chapter && (j.current === S.chapter.id || before === S.chapter.id)) await reloadChapter();
    if (!jobActive()) {
      stopPolling();
      S.graph = null; S.kgPos = null; S.charOv = null;
      await refreshCurrent(); await loadSeries();
      if (S.chapter) await reloadChapter(); else renderMain();
      renderSide(); renderJobBar();
      finishToast(j);
    } else if (!S.chapter && S.tab === 'chapters' && j.chapters_done !== S.lastDone) {
      S.lastDone = j.chapters_done;
      S.chapters = await api(`/series/${sid()}/chapters`);
      const t = $('#chtable'); if (t) t.innerHTML = chapterTableHtml();
    }
  } catch (e) { stopPolling(); toast(e.message, true); }
}

function finishToast(j) {
  if (j.kind === 'manga_spelling') {toast(j.message||j.errors.join(' | ')||'Đã dừng kiểm tra chính tả.',j.status==='error');return;}
  if (j.kind === 'mangadex_import' || j.kind === 'manga_files_import') { toast(`${j.message} ${j.errors.join(' | ')} ${j.warnings.join(' ')}`,j.status==='error');return; }
  if (j.kind === 'manga_import') { toast(j.status==='done'?`Đã nhập ${j.chapters_done} chương manga.`:j.status==='cancelled'?'Đã hủy nhập ảnh.':j.errors.join(' | '),j.status==='error');return; }
  if (j.kind === 'manga_ocr') {
    toast(`${j.message ? j.message + ' ' : ''}${j.status === 'done' ? 'Đã đọc chữ' : j.status === 'cancelled' ? 'Đã dừng OCR' : 'OCR có lỗi'}: ${j.chunk_done}/${j.chunk_total} trang · ${j.calls} lượt gọi · ${j.input_tokens} token vào, ${j.output_tokens} token ra.${j.errors.length ? ' '+j.errors.join(' | ') : ''} ${j.warnings.slice(0,3).join(' ')}`,j.status==='error');return;
  }
  if (j.kind === 'web_import') {
    const result = `Đã nhập ${j.created_ids.length} chương mới, bỏ qua ${j.skipped_ids.length} chương đã có.`;
    if (j.status === 'done') toast(result + (j.warnings.length ? ' ' + j.warnings.join(' ') : ''));
    else if (j.status === 'cancelled') toast('Đã hủy. ' + result);
    else toast(result + ' Lỗi: ' + j.errors.join(' | '), true);
    return;
  }
  const tok = `${j.calls} lượt gọi, ${j.input_tokens.toLocaleString()} token vào (cache ${j.cached_tokens.toLocaleString()}), ${j.output_tokens.toLocaleString()} token ra`;
  if (j.kind === 'graph') {
    if (j.status === 'done') toast(`Đã cập nhật đồ thị truyện. ${tok}.`);
    else if (j.status === 'cancelled') toast('Đã dừng quét. Phần đã quét được giữ lại.');
    else toast(`Quét đồ thị lỗi: ${j.errors.join(' | ') || 'không rõ'}`, true);
    return;
  }
  const nt = (j.new_terms ? ` Có ${j.new_terms} từ mới xuất hiện lần đầu, xem ở tab Thuật ngữ.` : '')
    + (j.characters ? ` Thêm ${j.characters} nhân vật mới vào tab Nhân vật.` : '')
    + ((j.notes || []).length ? ` Lưu ý: ${j.notes.join('; ')}.` : '');
  if (j.status === 'done' && j.propose_only) toast(`Đã quét đề xuất quy tắc. Vào Cảnh báo để xem và duyệt; chưa thay đổi bản dịch.${j.context_failed ? ` Có ${j.context_failed} đoạn chưa kiểm tra được do kết quả AI không hợp lệ.` : ''} ${tok}.`, !!j.context_failed);
  else if (j.status === 'done' && j.repair_only) toast(`Đã đọc ngữ cảnh ${j.context_reviewed || 0} đoạn: giữ ${j.context_kept || 0} đoạn đúng, sửa ${j.term_issues_fixed || 0} lỗi; ${j.context_uncertain || 0} đoạn chưa đủ cơ sở kết luận.${j.context_failed ? ` Có ${j.context_failed} đoạn chưa kiểm tra được do kết quả AI không hợp lệ; bản dịch được giữ nguyên, xem lý do trong danh sách.` : ''} ${tok}.`, !!j.context_failed);
  else if (j.status === 'done') toast(`Dịch xong. ${tok}.${nt}${j.polish?' Xem gợi ý lượt hai trong Đối chiếu bản dịch.':''}`, false);
  else if (j.status === 'cancelled') toast('Đã hủy. Phần đã dịch được giữ lại.');
  else toast(`${j.repair_only || j.propose_only ? 'Kiểm tra ngữ cảnh chưa hoàn tất' : 'Dịch lỗi'}: ${j.errors.join(' | ') || 'không rõ'}`, true);
}

function renderJobBar() {
  const el = $('#jobbar'); if (!el) return;
  if (readingWorkspace()) { el.hidden = true; el.innerHTML = ''; return; }
  const j = S.job;
  if (!jobActive()) { el.hidden = true; el.innerHTML = ''; return; }
  const frac = j.chapters_total ? (j.chapters_done + (j.chunk_total ? j.chunk_done / j.chunk_total : 0)) / j.chapters_total : 0;
  el.hidden = false;
  if(j.wait_message){el.innerHTML=`<span role="status">${esc(j.wait_message)} · ${j.chunk_done}/${j.chunk_total} phần</span><button onclick="cancelJob()">Hủy</button>`;return;}
  if(j.kind==='manga_spelling'){el.innerHTML=`<span>${esc(j.message||'Đang đọc lại chính tả manga')} · ${j.chunk_done}/${j.chunk_total} trang</span><button onclick="cancelJob()">Hủy</button>`;return;}
  if (j.kind === 'mangadex_import') { el.innerHTML=`<span>MangaDex: ${j.chapters_done}/${j.chapters_total} chương · ${esc(j.message)} ${j.chunk_done}/${j.chunk_total} trang</span><progress max="${j.chunk_total||1}" value="${j.chunk_done}"></progress><button onclick="cancelJob()">Hủy MangaDex</button>`;return; }
  if (j.kind === 'manga_files_import') { el.innerHTML=`<span>Nhập file: ${j.chapters_done}/${j.chapters_total} chương · ${esc(j.message)}</span><progress max="${j.chapters_total||1}" value="${j.chapters_done}"></progress><button onclick="cancelJob()">Hủy nhập</button>`;return; }
  if (j.kind === 'manga_import') { el.innerHTML='<span>Đang kiểm tra và nhập ảnh manga…</span><button onclick="cancelJob()">Hủy nhập</button>';return; }
  if (j.kind === 'manga_ocr') {
    el.innerHTML = `<span>Đọc chữ manga: ${j.chunk_done}/${j.chunk_total} trang</span><progress max="${j.chunk_total || 1}" value="${j.chunk_done}"></progress><button onclick="cancelJob()">Hủy OCR</button>`; return;
  }
  if (j.kind === 'web_import') {
    el.innerHTML = `<div class="web-job"><b>Nhập từ link: ${j.chapters_done}/${j.chapters_total} chương</b>
      <span>${esc(j.message || 'Đang nhập…')}</span>
      <small>${j.created_ids.length} chương mới · bỏ qua ${j.skipped_ids.length} chương đã có${j.phase === 'translating' && j.chunk_total ? ` · dịch phần ${j.chunk_done}/${j.chunk_total}` : ''}</small>
      ${j.current_url ? `<a href="${esc(j.current_url)}" target="_blank" rel="noopener">Mở chương đang xử lý</a>` : ''}</div>
      <progress max="1" value="${(j.chapters_total ? (j.chapters_done + (j.phase === 'translating' && j.chunk_total ? j.chunk_done / j.chunk_total : 0)) / j.chapters_total : 0).toFixed(3)}"></progress><button class="small danger" onclick="cancelJob()">Hủy tác vụ</button>`;
    return;
  }
  if (j.kind === 'graph') {
    const f = j.chunk_total ? j.chunk_done / j.chunk_total : 0;
    el.innerHTML = `<span>Đang quét đồ thị truyện${j.current ? ` · tới <b>${esc(labelOf(j.current))}</b>` : ''}${j.chunk_total ? ` · lượt ${Math.min(j.chunk_done + 1, j.chunk_total)}/${j.chunk_total}` : ''}</span>
      <progress max="1" value="${f.toFixed(3)}"></progress>
      <button class="small danger" onclick="cancelJob()">Dừng</button>`;
    return;
  }
  el.innerHTML = `<span>${j.propose_only ? 'Đang đề xuất quy tắc' : j.repair_only ? 'Đang đọc ngữ cảnh và kiểm tra bản dịch' : 'Đang dịch'} <b>${j.current ? esc(labelOf(j.current)) : '…'}</b> · ${j.chapters_done}/${j.chapters_total} chương${j.chunk_total ? ` · phần ${j.chunk_done}/${j.chunk_total}` : ''}</span>
    <progress max="1" value="${frac.toFixed(3)}"></progress>
    <button class="small danger" onclick="cancelJob()">Hủy</button>
    ${(j.notes || []).length ? `<small class="job-note">${esc(j.notes[j.notes.length - 1])}</small>` : ''}`;
}
const cancelJob = guard(async () => { await api(`/jobs/${S.job.id}/cancel`, { method: 'POST' }); toast('Đang dừng tác vụ. Các phần đã lưu vẫn được giữ.'); });

// ---------- nhập tự động theo liên kết chương tiếp bằng Chrome ----------
function webImportForm() {
  if (!S.webImport || S.webImport.sid !== S.cur.id) {
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem(`nt.web-import.${S.cur.id}`) || '{}'); } catch { /* defaults */ }
    S.webImport = { sid: S.cur.id, url: '', count: 10, translate: false,
      content_selector: '', title_selector: '', next_selector: '', start_number: null, continue_on_image_error: true, numbering: 'auto', ...saved };
  }
  return S.webImport;
}
function saveWebImportForm() {
  const f = webImportForm();
  f.url = $('#wi-url').value; f.count = +$('#wi-count').value; f.translate = $('#wi-translate').checked;
  for (const key of ['content_selector','title_selector','next_selector']) f[key] = $(`#wi-${key}`).value.trim();
  f.start_number = $('#wi-start-number').value === '' ? null : +$('#wi-start-number').value;
  f.continue_on_image_error = $('#wi-allow-missing').checked;
  f.numbering = $('#wi-numbering')?.value === 'sequential' ? 'sequential' : 'auto';
  const hint = $('#wi-number-hint'); if (hint) hint.innerHTML = webNumberHint(f);
  const seq = f.numbering === 'sequential', start = $('#wi-start-number'), startLabel = $('label[for="wi-start-number"]');
  if (start) start.placeholder = seq ? 'Bắt buộc' : 'Để trống: tự lấy';
  if (startLabel) startLabel.textContent = 'Số chương bắt đầu' + (seq ? '' : ' (nếu trang không ghi số)');
  localStorage.setItem(`nt.web-import.${S.cur.id}`, JSON.stringify(f));
  try {
    localStorage.setItem(`nt.import-site.${new URL(f.url).origin}`, JSON.stringify(Object.fromEntries(
      ['content_selector','title_selector','next_selector'].map(k => [k,f[k]]))));
  } catch { /* URL may still be incomplete */ }
}
function webImportUrlChanged() {
  const f = webImportForm();
  let oldOrigin='', newOrigin='';
  try { oldOrigin=new URL(f.url).origin; } catch { /* first URL */ }
  try { newOrigin=new URL($('#wi-url').value).origin; } catch { /* validation on submit */ }
  if (newOrigin && newOrigin !== oldOrigin) {
    let profile={};
    try { profile=JSON.parse(localStorage.getItem(`nt.import-site.${newOrigin}`) || '{}'); } catch { /* defaults */ }
    for (const key of ['content_selector','title_selector','next_selector']) $(`#wi-${key}`).value=profile[key] || '';
  }
  saveWebImportForm();
}
function webNumberHint(f) {
  return f.numbering === 'sequential'
    ? `Chương đầu tiên là <b>${f.start_number ?? '…'}</b>, các trang sau lần lượt +1, bỏ qua số ghi trên trang. Dùng khi truyện đánh số lại theo từng tập hoặc tiêu đề ghi sai số.`
    : 'Lấy số từ tiêu đề chương (Chapter 12, Chương 12, 第十二章, 제12화…), không dựa vào link. Phần chia nhỏ như “Chapter 12 Part 2” thành 12.2. Ô số bắt đầu chỉ dùng khi trang không ghi số.';
}
function webImportHtml() {
  const f = webImportForm(), j = S.job?.kind === 'web_import' ? S.job : null;
  const result = j && !jobActive() ? `<div class="web-result" role="status">
    <b>${j.status === 'done' ? 'Lượt nhập đã hoàn tất' : j.status === 'cancelled' ? 'Đã dừng nhập' : 'Lượt nhập đã dừng vì lỗi'}</b>
    <p>${j.created_ids.length} chương mới · ${j.skipped_ids.length} chương đã có, giữ nguyên.</p>
    ${j.errors.map(e => `<p class="warn">${esc(e)}</p>`).join('')}${j.warnings.map(w => `<p class="hint">${esc(w)}</p>`).join('')}
    ${(j.status === 'done' ? j.next_url : j.current_url) ? '<button class="small" onclick="webResume()">Điền link để tiếp tục nhập</button>' : ''}
    ${j.created_ids.length ? '<p class="hint">Các chương vừa nhập nằm trong danh sách bên dưới. Nếu dịch bị dừng, dùng “Dịch tất cả chương chưa xong” để tiếp tục.</p>' : ''}</div>` : '';
  // nằm trong tab "Từ link web" của khung Thêm chương nên luôn mở (tiêu đề ẩn bằng CSS)
  return `<details class="card web-import" open><summary>Nhập truyện từ link</summary>
    <p class="hint">Dán link chương đầu từ website truyện, chọn số chương liên tiếp. Chrome nhận diện nội dung, ảnh minh họa và liên kết chương tiếp; số chương lấy từ tiêu đề, không phụ thuộc cách đặt tên link.</p>
    <details class="web-setup"><summary>Cài tiện ích Chrome một lần</summary>
      <ol><li><a href="/api/web-import/extension.zip" download>Tải tiện ích Novel Translator Importer</a> rồi giải nén.</li>
        <li>Mở <code>chrome://extensions</code>, bật <b>Developer mode</b>, chọn <b>Load unpacked</b> và chọn thư mục vừa giải nén có tệp <code>manifest.json</code>.</li>
        <li>Bấm biểu tượng tiện ích → <b>Kết nối</b> với <code>https://127.0.0.1:8000</code>, cho phép truy cập website. Giữ tab kết nối mở rồi bấm Bắt đầu bên dưới.</li></ol>
      <p class="hint">Đã cài bản cũ: tải bản 2.1.0, giải nén đè vào thư mục tiện ích, bấm nút tải lại trong chrome://extensions rồi đóng tab kết nối cũ, mở lại. Tiện ích đọc tab truyện được chọn và gửi nội dung về app. Nếu website yêu cầu xác minh, bạn tự xử lý trong tab đó.</p></details>
    <label for="wi-url">Link chương bắt đầu</label><input id="wi-url" type="url" value="${esc(f.url)}" placeholder="https://website-truyen.com/bo-truyen/chuong-1" onchange="webImportUrlChanged()">
    <label for="wi-count">Số chương liên tiếp (1–200)</label><input id="wi-count" type="number" min="1" max="200" value="${f.count}" onchange="saveWebImportForm()">
    <div class="wi-numbering">
      <div><label for="wi-numbering">Cách đánh số chương</label><select id="wi-numbering" onchange="saveWebImportForm()">
        <option value="auto" ${f.numbering !== 'sequential' ? 'selected' : ''}>Theo tiêu đề trên trang (khuyên dùng)</option>
        <option value="sequential" ${f.numbering === 'sequential' ? 'selected' : ''}>Đánh số liên tục từ số bắt đầu</option></select></div>
      <div><label for="wi-start-number">Số chương bắt đầu${f.numbering === 'sequential' ? '' : ' (nếu trang không ghi số)'}</label><input id="wi-start-number" type="number" min="0" max="999999" step="0.01" value="${f.start_number ?? ''}" placeholder="${f.numbering === 'sequential' ? 'Bắt buộc' : 'Để trống: tự lấy'}" onchange="saveWebImportForm()"></div>
    </div>
    <p class="hint" id="wi-number-hint">${webNumberHint(f)}</p>
    <label class="check"><input id="wi-translate" type="checkbox" ${f.translate ? 'checked' : ''} onchange="saveWebImportForm()"> Tự dịch chương mới ngay sau khi nhập (dùng model và API của bộ truyện)</label>
    <label class="check"><input id="wi-allow-missing" type="checkbox" ${f.continue_on_image_error ? 'checked' : ''} onchange="saveWebImportForm()"> Tiếp tục nhập và dịch nếu có ảnh chưa tải được</label>
    <p class="hint">Ảnh lỗi được giữ chỗ và ghi trong kết quả nhập. Nhập lại cùng link để tải bổ sung ảnh, giữ nguyên phần chữ đã dịch. Bỏ chọn nếu muốn dừng khi thiếu ảnh.</p>
    <details class="web-setup" ${j && /selector|vùng nội dung|chương tiếp/i.test(j.errors.join(' ')) ? 'open' : ''}><summary>Tùy chỉnh cho website có bố cục đặc biệt</summary>
      <p class="hint">Thường có thể để trống. Nếu nhận diện sai, nhập CSS selector cho vùng chữ, tiêu đề hoặc nút chương tiếp. App ghi nhớ các lựa chọn này theo website trên trình duyệt này.</p>
      <label for="wi-content_selector">Vùng nội dung chương</label><input id="wi-content_selector" value="${esc(f.content_selector)}" placeholder="#chapter-content hoặc .entry-content" onchange="saveWebImportForm()">
      <label for="wi-title_selector">Tiêu đề chương</label><input id="wi-title_selector" value="${esc(f.title_selector)}" placeholder="h1" onchange="saveWebImportForm()">
      <label for="wi-next_selector">Liên kết chương tiếp</label><input id="wi-next_selector" value="${esc(f.next_selector)}" placeholder="a[rel=next] hoặc #next_chap" onchange="saveWebImportForm()">
    </details>
    <p class="hint">Chương đã có được giữ nguyên và vẫn tính trong số chương yêu cầu. Chương thập phân cũng được lấy theo liên kết chương tiếp. Khi không còn liên kết tiếp, lượt nhập tự kết thúc.</p>
    <button class="primary" ${jobActive() ? 'disabled' : ''} onclick="startWebImport()">Bắt đầu nhập${f.translate ? ' và dịch' : ''}</button>${result}</details>`;
}
const startWebImport = guard(async () => {
  saveWebImportForm();
  const f = webImportForm();
  if (!f.url.trim()) throw new Error('Cần nhập link chương bắt đầu');
  if (!Number.isInteger(f.count) || f.count < 1 || f.count > 200) throw new Error('Số chương phải từ 1 đến 200');
  if (f.numbering === 'sequential' && f.start_number == null) { $('#wi-start-number')?.focus(); throw new Error('Chế độ đánh số liên tục cần số chương bắt đầu'); }
  S.job = await api(`/series/${sid()}/web-import`, { json: { url: f.url.trim(), count: f.count, translate: f.translate,
    content_selector:f.content_selector, title_selector:f.title_selector, next_selector:f.next_selector,
    start_number:f.start_number, continue_on_image_error:f.continue_on_image_error, numbering:f.numbering || 'auto' } });
  S.lastDone = -1; startPolling(); render();
  toast('Đã tạo tác vụ. Mở tiện ích Chrome và bấm Kết nối, giữ tab kết nối mở trong lúc nhập.');
});
function webResume() {
  const j = S.job, f = webImportForm();
  f.url = (j.status === 'done' ? j.next_url : j.current_url) || f.url;
  if (j.status !== 'done') f.count = Math.max(1, j.requested_count - j.chapters_done);
  // đánh số liên tục: lượt sau tiếp nối số sau chương cuối đã nhập/bỏ qua
  const seen = [...j.created_ids, ...j.skipped_ids].map(Number);
  if (f.numbering === 'sequential' && seen.length) f.start_number = Math.floor(Math.max(...seen)) + 1;
  localStorage.setItem(`nt.web-import.${S.cur.id}`, JSON.stringify(f));
  S.addOpen = true; S.addTab = 'web';
  renderMain(); renderJobBar(); $('#wi-url').focus();
}

// ---------- trình đọc / chỉnh sửa chương ----------
const ICON = {
  trash: '<path d="M2.5 4h11M6 4V2.5h4V4m-6 0 .7 9.5h6.6L12 4M6.8 6.5v5m2.4-5v5"/>',
  home: '<path d="m2 7 6-5 6 5v6.5H9.5V9h-3v4.5H2z"/>',
  left: '<path d="M10 3.5 5.5 8l4.5 4.5"/>',
  right: '<path d="M6 3.5 10.5 8 6 12.5"/>',
  down: '<path d="M3.5 6 8 10.5 12.5 6"/>',
  up: '<path d="M3.5 10 8 5.5l4.5 4.5"/>',
  more: '<circle cx="3.5" cy="8" r=".9"/><circle cx="8" cy="8" r=".9"/><circle cx="12.5" cy="8" r=".9"/>',
  sliders: '<path d="M2.5 4.5h6m3 0h2M2.5 11.5h2m3 0h6"/><circle class="knob" cx="10" cy="4.5" r="1.6"/><circle class="knob" cx="6" cy="11.5" r="1.6"/>',
  close: '<path d="m4 4 8 8m0-8-8 8"/>',
  plus: '<path d="M8 3v10M3 8h10"/>',
  list: '<path d="M5.5 4h8M5.5 8h8M5.5 12h8"/><circle cx="2.7" cy="4" r=".9"/><circle cx="2.7" cy="8" r=".9"/><circle cx="2.7" cy="12" r=".9"/>',
  bookmark: '<path d="M4.5 2.5h7v11L8 10.8l-3.5 2.7z"/>',
  bookmarked: '<path class="fill" d="M4.5 2.5h7v11L8 10.8l-3.5 2.7z"/>',
  pen: '<path d="M10.5 3.5 12.5 5.5 6 12H4v-2z"/><path d="m9.5 4.5 2 2"/>',
  notebook: '<rect x="3" y="2" width="10" height="12" rx="1.5"/><path d="M6 2v12M8 6h3M8 9h3M1.5 5H4M1.5 9H4"/>',
  check: '<path d="m3.5 8.5 3 3 6-7"/>',
};
const ic = (n) => `<svg class="ic" viewBox="0 0 16 16" aria-hidden="true">${ICON[n]}</svg>`;

// ---------- cài đặt hiển thị (áp dụng cho cả app, lưu trong trình duyệt) ----------
const FONTS = {
  literata: { label: 'Literata', note: 'Có chân, dịu mắt khi đọc lâu', css: '"Literata", "Noto Serif", Georgia, serif' },
  lora: { label: 'Lora', note: 'Có chân, nét mềm như sách in', css: '"Lora", "Noto Serif", Georgia, serif' },
  bevietnam: { label: 'Be Vietnam Pro', note: 'Không chân, gọn và rõ', css: '"Be Vietnam Pro", -apple-system, "Segoe UI", sans-serif' },
};
// Theme màu đặc (không dùng blur / kính để máy yếu và điện thoại vẫn cuộn mượt).
// [khóa, tên, nền trang, chữ, màu nhấn] — 3 màu cuối chỉ dùng vẽ ô xem trước trong bảng Hiển thị.
const THEME_GROUPS = [
  ['Nền sáng', [['system', 'Theo máy'], ['light', 'Sáng', '#fffef9', '#22352d', '#2c6955'], ['paper', 'Giấy', '#fbf5ea', '#33291f', '#7d4e24'],
    ['sepia', 'Sepia', '#f4ecd8', '#4a3a2a', '#9a5b26'], ['sakura', 'Anh đào', '#fffbfc', '#3a2a30', '#b4466b'], ['sky', 'Trời xanh', '#fdfeff', '#1e2a38', '#2f62a8']]],
  ['Nền tối', [['dark', 'Tối', '#1b221d', '#e8eee9', '#85c8ad'], ['oled', 'Đen OLED', '#000000', '#d9d9d4', '#7cc4a9'], ['coffee', 'Cà phê', '#221c18', '#eee3d6', '#e0a96d'],
    ['ocean', 'Biển đêm', '#131d2c', '#e3e9f2', '#7fb2f0'], ['forest', 'Rừng đêm', '#172019', '#e4ecdf', '#9ccf7f'], ['dusk', 'Tím đêm', '#1e1926', '#ece6f3', '#c4a3f0']]],
];
const THEMES = THEME_GROUPS.flatMap(([, list]) => list);
const READ_WIDTH = { narrow: 30, mid: 34, wide: 40 }; // số lần cỡ chữ đọc (~65–90 ký tự), không phụ thuộc bề rộng chữ số 0 của từng font
const UI_SIZE = { sm: 13.5, md: 14.5, lg: 16 };
const READ_LH = { tight: 1.6, airy: 1.95, wide: 2.15 }; // 'auto' = giãn dòng mặc định của trang đọc
const PREF_DEFAULT = { theme: 'system', font: 'literata', size: 18, width: 'mid', ui: 'md', lh: 'auto', align: 'left', paragraph: 'normal', terms: true, spoilerSafe: true };

function loadPrefs() {
  let p = JSON.parse(localStorage.getItem('nt.prefs') || 'null');
  if (!p) { // chuyển từ cài đặt cũ của nút Aa
    const old = JSON.parse(localStorage.getItem('nt.read') || '{}');
    p = { size: old.size, width: old.width, font: old.font === 'sans' ? 'bevietnam' : undefined };
  }
  const out = { ...PREF_DEFAULT };
  for (const k of Object.keys(out)) if (p[k] !== undefined && p[k] !== null) out[k] = p[k];
  if (!FONTS[out.font]) out.font = PREF_DEFAULT.font;
  if (!THEMES.some(([k]) => k === out.theme)) out.theme = PREF_DEFAULT.theme;
  if (out.lh !== 'auto' && !READ_LH[out.lh]) out.lh = 'auto';
  if (!['left', 'justify'].includes(out.align)) out.align = 'left';
  out.terms = out.terms !== false;
  return out;
}
S.prefs = loadPrefs();

function applyPrefs() {
  const r = document.documentElement, p = S.prefs;
  if (p.theme === 'system') delete r.dataset.theme; else r.dataset.theme = p.theme;
  r.style.setProperty('--read-font', FONTS[p.font].css);
  r.style.setProperty('--read-size', p.size + 'px');
  r.style.setProperty('--measure-n', READ_WIDTH[p.width] || READ_WIDTH.mid);
  r.style.setProperty('--ui-size', (UI_SIZE[p.ui] || UI_SIZE.md) + 'px');
  if (READ_LH[p.lh]) { r.dataset.lh = p.lh; r.style.setProperty('--read-lh', READ_LH[p.lh]); }
  else { delete r.dataset.lh; r.style.removeProperty('--read-lh'); }
  if (p.align === 'justify') r.dataset.align = 'justify'; else delete r.dataset.align;
  r.dataset.paragraph=p.paragraph;
  syncThemeColor();
}
// Thanh trạng thái điện thoại / thanh tiêu đề PWA lấy màu nền của theme đang dùng
function syncThemeColor() {
  const m = document.querySelector('meta[name="theme-color"]');
  const bg = getComputedStyle(document.documentElement).getPropertyValue('--bg').trim();
  if (m && bg) m.setAttribute('content', bg);
}
matchMedia('(prefers-color-scheme: dark)').addEventListener?.('change', syncThemeColor);
function setPref(key, val, redraw = true) {
  if (key === 'size') val = Math.min(26, Math.max(14, +val));
  // đổi giãn dòng / cỡ chữ / độ rộng làm chữ chảy lại: giữ đúng đoạn đang đọc trên màn hình
  const anchor = ['size', 'lh', 'width', 'font', 'align','paragraph'].includes(key) && S.chapter && S.chMode === 'read' ? firstVisibleIdx() : null;
  S.prefs[key] = val;
  localStorage.setItem('nt.prefs', JSON.stringify(S.prefs));
  applyPrefs();   // đổi ngay, không hiệu ứng chụp màn hình (tốn bộ nhớ trên điện thoại)
  if(key==='terms' && S.chapter && S.chapter.kind!=='manga' && S.chMode==='read') {
    const at=firstVisibleIdx();closeTermPopover(false);$('#rows').innerHTML=readHtml();window.NTDesk?.mountNovel();paintBookmark();window.NTNotebook?.paint();if(!NTDesk.paged())scrollToPara(at,{focus:false,flash:false,instant:true});
  }
  if (redraw) renderPrefs(key);
  else if (key === 'size') { const o = $('#pref-size-out'); if (o) o.textContent = val + 'px'; }
  if(window.NTDesk?.paged())NTDesk.reflow();
  else if (anchor > 0) scrollToPara(anchor, { focus: false, flash: false, instant: true });
}
function resetPrefs() { S.prefs = { ...PREF_DEFAULT }; setPref('theme', 'system');setPref('terms',true,false); }

function prefsHtml() {
  const p = S.prefs;
  const pressed = (on) => `aria-pressed="${on}"`;
  const seg = (key, opts) => `<span class="seg">${opts.map(([v, l]) => `<button class="${p[key] === v ? 'on' : ''}" ${pressed(p[key] === v)} data-k="${key}" onclick="setPref('${key}', '${v}')">${l}</button>`).join('')}</span>`;
  return `<header class="prefs-head"><h3 id="prefs-t">Hiển thị</h3>
      <button class="ghost icon" aria-label="Đóng" onclick="togglePrefs(false)">${ic('close')}</button></header>
    <section><h4>Giao diện</h4>
      ${THEME_GROUPS.map(([g, list]) => `<div class="theme-group"><small class="theme-group-l">${g}</small>
      <div class="theme-grid">${list.map(([k, l, bg, ink, acc]) => `<button ${pressed(p.theme === k)} data-k="theme" class="theme-opt${p.theme === k ? ' on' : ''}" onclick="setPref('theme', '${k}')">
        <span class="sw sw-${k}" aria-hidden="true"${bg ? ` style="background:${bg};color:${ink}"` : ''}>${k === 'system' ? '<i>A</i><i>a</i>' : `<i>Aa</i><b style="background:${acc}"></b>`}</span>${l}</button>`).join('')}</div></div>`).join('')}</section>
    <section><h4>Font chữ đọc <small>trang đọc chương và cột bản dịch</small></h4>
      <div class="font-list">${Object.entries(FONTS).map(([k, f]) => `<button ${pressed(p.font === k)} data-k="font" class="font-opt${p.font === k ? ' on' : ''}" onclick="setPref('font', '${k}')">
        <span class="font-sample" style="font-family:${esc(f.css)}">Trời đã sáng, Renato vẫn chưa ngủ.</span>
        <small><b>${f.label}</b> · ${f.note}</small></button>`).join('')}</div></section>
    <section><h4><label for="pref-size">Cỡ chữ đọc</label> <output id="pref-size-out">${p.size}px</output></h4>
      <div class="size-row"><span class="size-a small" aria-hidden="true">A</span>
        <input id="pref-size" type="range" min="14" max="26" step="1" value="${p.size}" oninput="setPref('size', this.value, false)">
        <span class="size-a big" aria-hidden="true">A</span></div></section>
    <section><h4>Độ rộng dòng</h4>${seg('width', [['narrow', 'Hẹp'], ['mid', 'Vừa'], ['wide', 'Rộng']])}</section>
    <section><h4>Giãn dòng</h4>${seg('lh', [['tight', 'Gọn'], ['auto', 'Vừa'], ['airy', 'Thoáng'], ['wide', 'Rất thoáng']])}</section>
    <section><h4>Kiểu đoạn</h4>${seg('paragraph', [['normal', 'Mặc định'], ['book', 'Thụt dòng'], ['loose', 'Cách rộng']])}</section>
    <section><h4>Canh lề đoạn văn</h4>${seg('align', [['left', 'Canh trái'], ['justify', 'Canh đều']])}</section>
    <section><h4>Cỡ chữ giao diện <small>nút, bảng, danh sách</small></h4>${seg('ui', [['sm', 'Nhỏ'], ['md', 'Vừa'], ['lg', 'Lớn']])}</section>
    ${S.cur?.content_type==='manga'?'':`<section><label class="check reader-term-pref"><input id="pref-terms" type="checkbox" ${p.terms?'checked':''} onchange="setPref('terms',this.checked)"> Gạch chân tên & thuật ngữ</label><label class="check reader-term-pref"><input id="pref-spoiler" type="checkbox" ${p.spoilerSafe?'checked':''} onchange="setPref('spoilerSafe',this.checked)"> Chống spoiler: chỉ hiện thông tin nhân vật tới chương đang đọc</label></section>`}
    <section><h4>Cấu hình đọc trên máy này</h4><div class="desk-profiles">
      <select aria-label="Cấu hình đọc" id="desk-profile"><option value="day">Ban ngày</option><option value="night">Ban đêm</option><option value="phone">Điện thoại</option></select>
      <button class="ghost small" onclick="NTDesk.profile(true)">Lưu</button><button class="small" onclick="NTDesk.profile(false)">Áp dụng</button>
    </div></section>
    <footer><button class="ghost small" onclick="resetPrefs()">Về mặc định</button></footer>`;
}
function renderPrefs(focusKey) {
  const el = $('#prefs'); if (!el || el.hidden) return;
  el.innerHTML = prefsHtml();
  // giữ tiêu điểm bàn phím trên nhóm vừa chọn sau khi vẽ lại
  const on = focusKey && ($(`[data-k="${focusKey}"].on`, el) || $(`#pref-${focusKey}`, el) || $('.seg .on', el));
  if (on) on.focus({ preventScroll: true });
}
let prefsReturn = null;
function togglePrefs(force) {
  const el = $('#prefs'), open = typeof force === 'boolean' ? force : el.hidden;
  if (open === !el.hidden) return;
  if (open) {
    prefsReturn = document.activeElement;
    el.hidden = false; el.innerHTML = prefsHtml();
    ($('.theme-opt.on', el) || el).focus({ preventScroll: true });
  } else {
    el.hidden = true;
    if (prefsReturn && prefsReturn.isConnected) prefsReturn.focus({ preventScroll: true });
  }
  $$('.prefs-btn').forEach((b) => b.setAttribute('aria-expanded', String(open)));
}
document.addEventListener('click', (e) => {
  const el = $('#prefs');
  if (!el || el.hidden || !e.target.isConnected) return;
  if (el.contains(e.target) || e.target.closest('.prefs-btn')) return;
  togglePrefs(false);
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && !$('#prefs').hidden) { e.stopImmediatePropagation(); togglePrefs(false); }
}, true);
const prefsBtn = (label = true) => `<button class="ghost prefs-btn${label ? '' : ' icon'}" aria-haspopup="dialog" aria-expanded="false"
  aria-controls="prefs" title="Giao diện, font, cỡ chữ" onclick="togglePrefs()">${ic('sliders')}${label ? '<span>Hiển thị</span>' : '<span class="sr">Cài đặt hiển thị</span>'}</button>`;


S.confirmRedo = false;

const openChapter = guard(async (cid) => {
  if (!(await confirmLeave())) return;
  const [ch] = await Promise.all([takeChapter(cid), loadReading(S.cur.id)]);  // tiến độ mới nhất từ máy khác
  // hướng chuyển chương: trang mới trượt vào từ bên phải khi sang chương sau, từ bên trái khi lùi
  const from = S.chapter ? S.chapters.findIndex((x) => x.id === S.chapter.id) : -1;
  const to = S.chapters.findIndex((x) => x.id === cid);
  const dir = from < 0 || to < 0 || from === to ? 'open' : to > from ? 'next' : 'prev';
  S.chapter = ch;
  S.suggestions = null; S.preview = null; S.confirmRedo = false; S.flagAt = null;
  renderMain(); renderJobBar();
  document.body.classList.remove('chrome-hidden'); readScrollY = 0;
  const page = $('.reading') || $('#rows');
  if (page && !reduceMotion()) { page.classList.add(`enter-${dir}`); page.addEventListener('animationend', () => page.classList.remove(`enter-${dir}`), { once: true }); }
  const bm = getBm(), saved = getPos();
  if (window.NTDesk?.paged()) {
    $('.desk-reading')?.scrollIntoView({block:'start',behavior:'instant'});
  } else if (S.chMode === 'read' && bm != null && $(`#p-${bm}`)) {
    scrollToPara(bm, { focus: false, flash: false, instant: true });
    toast(`Về chỗ bạn đánh dấu: ${bmWhere(bm)}`);
  } else if (ch.kind!=='manga' && S.chMode==='read' && saved>0 && NTDesk.resumeScroll(saved,rd().offsets?.[ch.id])) {
    updatePct();
  } else if (saved > 1 && saved < S.chapter.paragraphs.length - 1 && $(`#p-${saved}`)) {
    scrollToPara(saved, { focus: false, flash: false, instant: true });
    toast(`Tiếp tục từ đoạn ${saved}, chỗ bạn dừng lần trước`);
  } else {
    scroller().scrollTop = 0; window.scrollTo(0, 0);
  }
  saveLast();
  if(ch.kind!=='manga')beginNovelReadingSession();
  // đọc trong lúc rảnh: tải sẵn chương sau để bấm "Chương sau" mở ngay
  if (readingWorkspace()) (window.requestIdleCallback || setTimeout)(() => S.chapter?.id === cid && prefetchChapter(neighbors().next?.id), { timeout: 2500 });
});
// Chương tải sẵn (chỉ khu Đọc, nơi không sửa bản dịch): giữ tối đa 2 phút và chỉ dùng một lần
const chPrefetch = new Map();
function prefetchChapter(cid) {
  if (!cid || !S.cur || !readingWorkspace()) return;
  const key = `${sid()}/${cid}`;
  for (const [k, v] of chPrefetch) if (Date.now() - v.at > 120000) chPrefetch.delete(k);
  if (chPrefetch.has(key)) return;
  const p = api(`/series/${sid()}/chapters/${cid}`);
  const imageSid=sid();
  p.then(ch=>{for(const page of (ch.pages||[]).slice(0,2)){const image=new Image();image.src=`/api/series/${imageSid}/images/${encodeURIComponent(page.image)}`;}}).catch(()=>{});
  p.catch(() => chPrefetch.delete(key));
  chPrefetch.set(key, { at: Date.now(), p });
}
function takeChapter(cid) {
  const key = `${sid()}/${cid}`, hit = chPrefetch.get(key);
  chPrefetch.delete(key);
  const fresh = () => api(`/series/${sid()}/chapters/${cid}`);
  return hit && readingWorkspace() && Date.now() - hit.at < 120000 ? hit.p.catch(fresh) : fresh();
}
// ---------- mục lục dạng ngăn trượt (trang đọc): chỉ tên chương, bấm Lùi / vuốt lùi để đóng ----------
let tocReturn = null;
function tocHtml() {
  const b = rd().bookmark;
  const current=S.chapter?.id,index=S.chapters.findIndex(c=>c.id===current);
  const rows=new Map(S.chapters.map((c,k)=>{const cur=c.id===current,read=index>=0&&k<index;return [c.id,`<li data-search="${esc((c.number+' '+chLabel(c)).toLocaleLowerCase('vi'))}"><a href="#" class="${cur?'cur is-current':''}${read?' is-read':''}" ${cur?'aria-current="page"':''} onclick="tocGo('${c.id}');return false"><span>${esc(chLabel(c))}</span>${cur?'<i class="current-dot" aria-hidden="true"></i><small>Đang đọc</small>':''}${b&&b.cid===c.id?`<i title="Có đánh dấu">${ic('bookmarked')}</i>`:''}</a></li>`];}));
  const list=S.cur.volumes?.length&&window.NTVolumes?NTVolumes.groups().map(group=>`<li class="toc-volume"><details class="reader-volume" ${group.chapters.includes(current)?'open':''}>${NTVolumes.summary(group,current)}<ol>${group.chapters.map(id=>rows.get(id)||'').join('')}</ol></details></li>`).join(''):[...rows.values()].join('');
  return `<div class="toc-head"><div><h3 id="toc-t">Mục lục</h3><small>${esc(S.cur.title)} · ${S.chapters.length} chương</small></div>
      <button class="ghost icon toc-x" onclick="toggleToc(false)" aria-label="Đóng mục lục">${ic('close')}</button></div>
    <label class="toc-search"><span class="sr">Tìm chương trong mục lục</span><input type="search" placeholder="Tìm chương…" oninput="filterToc(this.value)"></label>
    <ol class="toc-list">${list}</ol>
    <p id="toc-no-results" class="muted" role="status" hidden>Không tìm thấy chương.</p>
    <div class="toc-foot"><button class="ghost small" onclick="tocFull()">Trang danh sách chương</button></div>`;
}
function filterToc(value) {
  const query=value.trim().toLocaleLowerCase('vi'),items=$$('#toc .toc-list li[data-search]');
  items.forEach(item=>item.hidden=!item.dataset.search.includes(query));
  $$('#toc .toc-volume').forEach(group=>{const found=[...group.querySelectorAll('li[data-search]')].some(item=>!item.hidden);group.hidden=!!query&&!found;if(query&&found)group.querySelector('details').open=true;});
  $('#toc-no-results').hidden=items.some(item=>!item.hidden);
}
function toggleToc(open) {
  let el = $('#toc');
  if (!el) {
    document.body.insertAdjacentHTML('beforeend', '<div id="toc-scrim" class="toc-scrim" onclick="toggleToc(false)" hidden></div>'
      + '<section id="toc" class="toc" role="dialog" aria-modal="true" aria-labelledby="toc-t" tabindex="-1" hidden></section>');
    el = $('#toc');
  }
  const isOpen = !el.hidden;
  open = open ?? !isOpen;
  if (open === isOpen) return;
  if (open) {
    if (!S.chapter) return;
    closeTermPopover(false);
    tocReturn = document.activeElement;
    el.innerHTML = tocHtml(); el.hidden = false; $('#toc-scrim').hidden = false;
    document.documentElement.classList.add('toc-open');
    const cur = $('.toc-list .cur', el);
    let group=cur?.closest('details');while(group){group.open=true;group=group.parentElement?.closest('details');}
    if (cur) { cur.scrollIntoView({ block: 'center' }); cur.focus({ preventScroll: true }); } else el.focus();
    history.pushState({ toc: 1 }, '');   // nút Lùi của trình duyệt / vuốt lùi trên iPhone sẽ đóng mục lục
  } else if (history.state && history.state.toc) {
    history.back();                      // popstate bên dưới sẽ ẩn ngăn
  } else hideToc();
}
function hideToc() {
  const el = $('#toc'); if (!el || el.hidden) return;
  el.hidden = true; $('#toc-scrim').hidden = true;
  document.documentElement.classList.remove('toc-open');
  if (tocReturn && tocReturn.isConnected) tocReturn.focus({ preventScroll: true });
}
window.addEventListener('popstate', hideToc);
document.addEventListener('keydown', (e) => {
  const el = $('#toc');
  if(el&&!el.hidden){if(e.key==='Escape'){e.preventDefault();e.stopImmediatePropagation();toggleToc(false);}else trapReaderFocus(e,el);}
}, true);
function tocGo(cid) { toggleToc(false); if (!S.chapter || cid !== S.chapter.id) openChapter(cid); }
function tocFull() { toggleToc(false); closeChapter(); }

async function closeChapter() {
  if (!(await confirmLeave())) return;
  hideToc(); S.chMode = 'read';
  S.chapter = null; S.confirmRedo = false;
  refreshCurrent().then(() => { renderMain(); renderJobBar(); toTop(); });
}

// Màn rộng thì #main tự cuộn, màn hẹp thì cả trang cuộn
const scroller = () => { const m = $('#main'); return m.scrollHeight > m.clientHeight + 1 ? m : document.scrollingElement; };
const neighbors = () => {
  const i = S.chapters.findIndex((x) => x.id === S.chapter.id);
  return { prev: S.chapters[i - 1], next: S.chapters[i + 1] };
};
const editedCount = (c) => c.paragraphs.filter((p) => p.edited && p.vi).length + (c.title_edited && c.title_vi ? 1 : 0);

// Đoạn có cảnh báo: backend ghi "Đoạn N: …" (N đếm từ 1, khớp data-i)
function warnedIdx(c) {
  const s = new Set();
  for (const w of c.warnings) { const m = /^Đoạn (\d+):/.exec(w); if (m) s.add(+m[1]); }
  return s;
}
// Hàng đợi soát: đoạn chưa dịch hoặc có cảnh báo, theo thứ tự
function flaggedIdx(c) {
  const warned = warnedIdx(c), out = [];
  if (c.title_src && !c.title_vi) out.push(0);
  c.paragraphs.forEach((p, k) => { if (!p.img && (!p.vi || warned.has(k + 1))) out.push(k + 1); });
  return out;
}

function readerHtml() {
  if (S.chapter?.kind === "manga" && window.Manga) return Manga.readerHtml();
  if (S.chMode === 'read') return readModeHtml();
  const c = S.chapter, busy = jobActive(), read = S.chMode === 'read';
  const { prev, next } = neighbors();
  const done = textParas(c).filter((p) => p.vi).length;
  const missing = textParas(c).length - done + (c.title_src && !c.title_vi ? 1 : 0);
  const flags = flaggedIdx(c).length;
  const navBtn = (ch, dir) => ch
    ? `<button class="ghost nav-${dir}" onclick="openChapter('${ch.id}')" title="${esc(chLabel(ch))} (${dir === 'prev' ? '←' : '→'})">${dir === 'prev' ? ic('left') : ''}${dir === 'prev' ? 'Trước' : 'Sau'}${dir === 'next' ? ic('right') : ''}</button>`
    : '';
  return `
    <div class="reader-bar">
    <header class="top reader-top">
      ${brandHtml('brand-mini')}
      <button class="ghost" onclick="closeChapter()">${ic('left')}Danh sách chương</button>
      <h2 class="reader-title" title="${esc(chLabel(c))}">${esc(chLabel(c))}</h2>
      <span id="chbadge" class="badge ${c.status}">${STATUS[c.status]}</span>
      <span id="chcount" class="muted count">${done}/${textParas(c).length} đoạn đã dịch</span>
      <span class="spacer"></span>
      <span class="chnav">${navBtn(prev, 'prev')}${navBtn(next, 'next')}</span>
    </header>
    <div class="toolbar">
      <span class="seg" role="group" aria-label="Chế độ xem">
        <button class="${read ? 'on' : ''}" aria-pressed="${read}" onclick="setChMode('read')">Đọc</button>
        <button class="${read ? '' : 'on'}" aria-pressed="${!read}" onclick="setChMode('edit')" title="Bản gốc và bản dịch cạnh nhau, sửa từng đoạn">Sửa</button>
      </span>
      ${missing ? `<button class="primary" ${busy ? 'disabled' : ''} onclick="doTranslate(['${c.id}'])">${done ? `Dịch tiếp ${missing} đoạn còn thiếu` : 'Dịch chương này'}</button>` : ''}
      <span class="spacer"></span>
      <span id="dirtybar" class="dirtybar" role="status" hidden></span>
      ${!read && flags ? `<span class="flagnav" title="Đoạn chưa dịch hoặc có cảnh báo (Alt+↑ / Alt+↓)">
        <span class="muted">${flags} đoạn cần xem</span>
        <button class="ghost icon" aria-label="Đoạn cần xem trước" onclick="jumpFlag(-1)">${ic('up')}</button>
        <button class="ghost icon" aria-label="Đoạn cần xem tiếp" onclick="jumpFlag(1)">${ic('down')}</button></span>` : ''}
      ${prefsBtn()}
      ${viOnly(c) ? '' : `<button class="ghost" ${busy ? 'disabled' : ''} onclick="askRedo()">Dịch lại từ đầu</button>`}
      <details class="menu">
        <summary class="btn ghost" aria-label="Thao tác khác">${ic('more')}<span>Thêm</span></summary>
        <div class="menu-pop">
          <button onclick="menuDo(suggestTerms)">Gợi ý thuật ngữ mới</button>
          <button onclick="menuDo(previewPrompt)">Xem prompt sẽ gửi</button>
          <hr>
          <button onclick="menuDo(copyChapter)">Sao chép bản dịch</button>
          <button onclick="menuDo(openWarningReview)">Cảnh báo bản dịch</button><button onclick="menuDo(downloadChapter)">Tải về .txt</button>
          <hr>
          <button onclick="menuDo(toggleKeys)">Phím tắt</button>
        </div>
      </details>
    </div>
    </div>
    <div id="jobbar" class="jobbar" role="status" aria-live="polite" hidden></div>
    <div id="confirm"></div><div id="keys"></div>
    <div id="errbox"></div><div id="warnbox"></div><div id="ntbox"></div>
    <div id="suggest"></div><div id="preview"></div>
    ${read ? '' : `<details class="card"><summary>Tóm tắt chương <span class="hint inline">dùng làm ngữ cảnh cho chương sau, sửa được</span></summary>
      <textarea id="summary" rows="3" onblur="saveSummary()">${esc(c.summary)}</textarea></details>`}
    ${viOnly(c) ? '<p class="hint vi-only-note">Chương này là bản dịch tiếng Việt nhập sẵn, không có bản gốc: sửa trực tiếp từng đoạn, không bao giờ bị dịch lại.</p>' : ''}
    <div id="rows" class="${read ? 'read-wrap' : `rows${viOnly(c) ? ' vi-only' : ''}`}">${read ? readHtml() : rowsHtml()}</div>`;
}

function menuDo(fn) { $$('details.menu[open]').forEach((d) => { d.open = false; }); fn(); }
document.addEventListener('click', (e) => {
  if (!e.target.isConnected) return;
  $$('details.menu[open]').forEach((d) => { if (!d.contains(e.target)) d.open = false; });
});

// Đổi Đọc ↔ Sửa mà vẫn ở đúng đoạn đang xem
async function setChMode(m) {
  if (!canManage() && m !== 'read') return;
  const at = S.chapter && S.chMode !== m ? topVisibleIdx() : 0;
  if (m === 'read' && !(await confirmLeave())) return;
  await S.pendingSave; // chờ lưu xong đoạn vừa sửa, tránh vẽ lại bằng dữ liệu cũ
  S.chMode = m;
  renderMain(); renderJobBar();
  if (at > 0) scrollToPara(at, { focus: false, flash: false, instant: true });
}
function topVisibleIdx() {
  if(window.NTDesk?.paged())return NTDesk.visible();
  if (S.chapter?.kind === 'manga') return Manga.position();
  const sel = S.chMode === 'read' ? '.reading [data-i]' : '#rows .row[data-i]';
  let at = 0;
  const edge = barBottom() + 40;
  for (const el of $$(sel)) { if (el.getBoundingClientRect().top > edge) break; at = +el.dataset.i; }
  return at;
}

// Chế độ đọc: mỗi đoạn gốc là một đoạn dịch, giữ đúng thứ tự và cách chia đoạn của văn bản đầu vào
const imgUrl = (name) => `/api/series/${sid()}/images/${encodeURIComponent(name)}`;
const textParas = (c) => c.paragraphs.filter((p) => !p.img);
// A single escaped-text matcher is shared by every paragraph. The seen set is per chapter render.
let readerTermCache=null;
function readerTerms() {
  if(readerTermCache?.glossary===S.glossary && readerTermCache?.chars===S.chars)return readerTermCache;
  const names=new Map(),entries=new Map();
  const add=(name,key,item)=>{if(typeof name!=='string'||!name.trim()||name.includes('\n'))return;const escaped=esc(name.trim());if(!names.has(escaped)){names.set(escaped,key);entries.set(key,item);}};
  for(const c of S.chars){const key='c-'+c.id;for(const name of [c.name_vi,...(c.aliases||[])])add(name,key,{type:'character',...c});}
  for(const g of S.glossary)if(g.locked&&g.target)add(g.target,'g-'+g.id,{type:'glossary',...g});
  const alternatives=[...names.keys()].sort((a,b)=>b.length-a.length).map(name=>name.replace(/[.*+?^${}()|[\]\\]/g,'\\$&'));
  const regex=alternatives.length?new RegExp(`(?<![\\p{L}\\p{N}\\p{M}_])(?:${alternatives.join('|')})(?![\\p{L}\\p{N}\\p{M}_])`,'gu'):null;
  return readerTermCache={glossary:S.glossary,chars:S.chars,names,entries,regex};
}
function readerTermFormatter() {
  if(!S.prefs.terms || S.cur?.content_type==='manga' || S.chMode!=='read')return esc;
  const {regex,names}=readerTerms(),seen=new Set();
  if(!regex)return esc;
  return text=>{
    const escaped=esc(text),entities=[...escaped.matchAll(/&(?:amp|lt|gt|quot|#39);/g)];
    return escaped.replace(regex,(name,offset)=>{
      if(seen.has(name)||entities.some(e=>(offset>e.index&&offset<e.index+e[0].length)||(offset+name.length>e.index&&offset+name.length<e.index+e[0].length)))return name;
      seen.add(name);
      return `<button type="button" class="term-link" data-term-id="${esc(names.get(name))}" aria-haspopup="dialog" aria-expanded="false">${name}</button>`;
    });
  };
}
let termReturn=null;
function closeTermPopover(restore=true) {
  const pop=$('#term-popover');if(!pop)return;
  pop.remove();if(termReturn?.isConnected){termReturn.setAttribute('aria-expanded','false');if(restore)termReturn.focus({preventScroll:true});}termReturn=null;
}
// Mô tả nhân vật không vượt quá chương đang đọc: note mới nhất có ch ≤ chương hiện tại.
// Mô tả người dùng tự sửa (locked) được coi là do chính họ viết nên hiện nguyên.
function characterDescriptionFor(item,chapter){
  if(!S.prefs.spoilerSafe||item.locked)return {text:item.description};
  const at=Number(chapter);if(!Number.isFinite(at))return {text:item.description};
  const notes=(item.notes||[]).filter(n=>n&&String(n.text||'').trim()&&Number(n.ch)<=at).sort((a,b)=>Number(a.ch)-Number(b.ch));
  if(item.notes?.length)return notes.length?{text:notes.at(-1).text}:{hidden:true};
  if(item.first_ch==null||Number(item.first_ch)<=at)return {text:item.description};
  return {hidden:true};
}
function openTermPopover(button) {
  if(!S.chapter||S.chapter.kind==='manga'||S.chMode!=='read')return;
  const item=readerTerms().entries.get(button.dataset.termId);if(!item)return;
  closeTermPopover(false);termReturn=button;button.setAttribute('aria-expanded','true');
  const field=(label,value)=>value?`<div><dt>${label}</dt><dd>${esc(value)}</dd></div>`:'';
  const char=item.type==='character';
  const about=char?characterDescriptionFor(item,S.chapter.number):null;
  const body=char?field('Tên gốc',item.name_src)+field('Giới tính',item.gender)+field('Phe phái',item.faction)+(about.hidden?'<div><dt>Mô tả</dt><dd class="muted spoiler-hidden">Chưa có thông tin đến chương này.</dd></div>':field('Mô tả',about.text))+field('Xưng hô',item.address)+field('Xuất hiện',item.first_ch!=null?`Từ chương ${item.first_ch}`:'')
    :field('Nguyên gốc',item.source)+field('Loại',KIND[item.kind]||item.kind)+field('Ghi chú',item.note);
  document.body.insertAdjacentHTML('beforeend',`<aside id="term-popover" class="term-popover" role="dialog" aria-labelledby="term-popover-title" tabindex="-1"><header><h3 id="term-popover-title">${esc(char?item.name_vi||item.name_src:item.target)}</h3><button class="ghost icon" onclick="closeTermPopover()" aria-label="Đóng giải thích">${ic('close')}</button></header><dl>${body||'<p class="muted">Chưa có mô tả.</p>'}</dl></aside>`);
  const pop=$('#term-popover'),r=button.getBoundingClientRect();
  if(innerWidth>760){const box=pop.getBoundingClientRect();pop.style.left=Math.max(12,Math.min(r.left,innerWidth-box.width-12))+'px';pop.style.top=Math.max(12,r.bottom+box.height+10<innerHeight?r.bottom+8:r.top-box.height-8)+'px';}
  $('button',pop).focus({preventScroll:true});
}
function trapReaderFocus(event,panel) {
  if(event.key!=='Tab')return;
  const focusable=[...panel.querySelectorAll('button:not(:disabled),a[href],input:not(:disabled),[tabindex="0"]')].filter(el=>!el.closest('[hidden]')&&el.getClientRects().length);
  const first=focusable[0],last=focusable.at(-1);
  if(!first){event.preventDefault();panel.focus();return;}
  if(event.shiftKey&&(document.activeElement===first||!panel.contains(document.activeElement))){event.preventDefault();last.focus();}
  else if(!event.shiftKey&&(document.activeElement===last||!panel.contains(document.activeElement))){event.preventDefault();first.focus();}
}
document.addEventListener('click',event=>{
  const button=event.target.closest?.('.term-link');
  if(button&&getSelection()&&!getSelection().isCollapsed)return;
  if(button&&(event.target.closest('mark[data-note-id]')||button.querySelector('mark[data-note-id]')))return;
  if(button){if(termReturn===button)closeTermPopover();else openTermPopover(button);return;}
  if($('#term-popover')&&!event.target.closest?.('#term-popover'))closeTermPopover();
});
document.addEventListener('keydown',event=>{const pop=$('#term-popover');if(!pop)return;if(event.key==='Escape'){event.preventDefault();event.stopImmediatePropagation();closeTermPopover();}else trapReaderFocus(event,pop);},true);
window.addEventListener('resize',()=>closeTermPopover(false));

function paraHtml(p, k, format=esc) {
  if (p.img) {
    return `<figure class="illus" id="p-${k}" data-i="${k}"><a href="${imgUrl(p.img)}" target="_blank" rel="noopener" title="Mở ảnh cỡ gốc">
      <img src="${imgUrl(p.img)}" alt="Tranh minh họa" loading="lazy" decoding="async"></a></figure>`;
  }
  return p.vi
    ? `<p id="p-${k}" data-i="${k}">${format(p.vi)}</p>`
    : `<p id="p-${k}" data-i="${k}" class="untrans" lang="${S.cur.source_lang}" title="Đoạn ${k} chưa dịch, đang hiện bản gốc">${esc(p.src)}</p>`;
}
function titleHtml(c) {
  const t = c.title_vi || c.title_src;
  return t ? `<h3 id="p-0" data-i="0"${c.title_vi ? '' : ` class="untrans-title" lang="${S.cur.source_lang}"`}>${esc(t)}</h3>` : '';
}
function readHtml() {
  const c = S.chapter, { prev, next } = neighbors();
  const format=readerTermFormatter();
  const none = !textParas(c).some((p) => p.vi);
  return `<article class="reading">
      ${none ? '<p class="hint note">Chương này chưa dịch nên đang hiện bản gốc. Bấm “Dịch chương này” ở trên để bắt đầu.</p>' : ''}
      ${titleHtml(c)}${c.paragraphs.map((p, k) => paraHtml(p, k + 1,format)).join('')}
    </article>
    <nav class="read-nav" aria-label="Chuyển chương">
      ${prev ? `<button class="ghost nav-lbl" onclick="openChapter('${prev.id}')" title="${esc(chLabel(prev))}">${ic('left')}<span>${esc(chLabel(prev))}</span></button>` : '<span></span>'}
      ${next ? `<button class="ghost nav-lbl" onclick="openChapter('${next.id}')" title="${esc(chLabel(next))}"><span>${esc(chLabel(next))}</span>${ic('right')}</button>` : '<span></span>'}
    </nav>`;
}

function chapterText() {
  const c = S.chapter, title = c.title_vi || c.title_src;
  return [...(title ? [title] : []), ...c.paragraphs.map((p) => (p.img ? '[Tranh minh họa]' : p.vi || p.src))].join('\n\n') + '\n';
}
const copyChapter = guard(async () => { await navigator.clipboard.writeText(chapterText()); toast('Đã sao chép bản dịch'); });
function downloadChapter() {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([chapterText()], { type: 'text/plain;charset=utf-8' }));
  a.download = `${S.chapter.id}.txt`;
  a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

function rowClass(c, i, warned) {
  const vi = i === 0 ? c.title_vi : c.paragraphs[i - 1].vi;
  const edited = i === 0 ? c.title_edited : c.paragraphs[i - 1].edited;
  return [i === 0 ? 'title-row' : '', !vi ? 'is-missing' : '', warned.has(i) ? 'is-warn' : '', edited && vi ? 'is-edited' : ''].join(' ');
}
function rowsHtml() {
  const c = S.chapter, warned = warnedIdx(c), lang = S.cur.source_lang, only = viOnly(c);
  const row = (i, src, vi) => `<div class="row ${rowClass(c, i, warned)}" id="r-${i}" data-i="${i}">
    <span class="num" aria-hidden="true">${i === 0 ? 'Tên' : i}<span class="state"></span></span>
    ${src ? `<div class="src" lang="${lang}">${esc(src)}</div>` : only ? '' : '<div class="src no-src">Không có bản gốc</div>'}
    <div class="vi-cell"><textarea data-i="${i}" rows="1" aria-label="${i === 0 ? 'Bản dịch tiêu đề' : `Bản dịch đoạn ${i}`}" placeholder="Chưa dịch"
      oninput="markDirty(this)" onkeydown="rowKey(event, this)">${esc(vi || '')}</textarea>
      <div class="row-acts"><button class="small primary" onclick="saveRow(${i})" title="Lưu đoạn này (Ctrl+Enter)">Lưu</button>
        <button class="small ghost" onclick="revertRow(${i})" title="Bỏ thay đổi, trả về bản đã lưu">Hủy</button></div>
      <span class="saved-tag" role="status">${ic('check')}Đã lưu</span></div></div>`;
  const imgRow = (i, p) => `<div class="row img-row" id="r-${i}" data-i="${i}">
    <span class="num" aria-hidden="true">${i}</span>
    <figure class="illus-thumb"><a href="${imgUrl(p.img)}" target="_blank" rel="noopener" title="Mở ảnh cỡ gốc">
      <img src="${imgUrl(p.img)}" alt="Tranh minh họa" loading="lazy" decoding="async"></a><figcaption>Tranh minh họa</figcaption></figure></div>`;
  return (c.title_src ? row(0, c.title_src, c.title_vi) : '') + c.paragraphs.map((p, k) => (p.img ? imgRow(k + 1, p) : row(k + 1, p.src, p.vi))).join('');
}

// ---------- sửa đoạn: gõ xong bấm Lưu (hoặc Ctrl+Enter); chưa lưu thì hiện rõ "chưa lưu" ----------
const savedVi = (i) => (i === 0 ? S.chapter.title_vi : S.chapter.paragraphs[i - 1].vi) || '';
function markDirty(el) {
  autosize(el);
  const row = el.closest('.row'), dirty = el.value.trim() !== savedVi(+el.dataset.i);
  row.classList.toggle('is-dirty', dirty);
  if (dirty) row.classList.remove('is-saved');
  paintDirty();
}
const dirtyRows = () => $$('#rows .row.is-dirty textarea');
function paintDirty() {
  const n = dirtyRows().length, box = $('#dirtybar');
  if (!box) return;
  box.hidden = !n;
  box.innerHTML = n ? `<span><b>${n}</b> đoạn đã sửa, chưa lưu</span>
    <button class="small primary" onclick="saveAll()" title="Lưu mọi đoạn đã sửa (Ctrl+S)">Lưu tất cả</button>` : '';
}
async function saveRow(i) {
  const t = $(`#r-${i} textarea`); if (!t) return;
  await saveParagraph(t);
}
function revertRow(i) {
  const t = $(`#r-${i} textarea`); if (!t) return;
  t.value = savedVi(i); markDirty(t); t.focus();
}
// lưu mọi đoạn chưa lưu (bấm "Lưu tất cả", Ctrl+S, hoặc trước khi rời chương / đổi chế độ để không mất chữ)
async function saveAll(quiet = false) {
  const list = dirtyRows(); if (!list.length) return true;
  let ok = 0;
  for (const t of list) { if (await saveParagraph(t) !== false) ok++; }
  const left = dirtyRows().length;
  if (!quiet || left) toast(left ? `Còn ${left} đoạn chưa lưu được` : `Đã lưu ${ok} đoạn`, !!left);
  return !left;
}
// trả về true nếu được phép rời đi (đã lưu, chọn không lưu, hoặc không có gì chưa lưu)
function confirmLeave() {
  if(window.NTVolumes&&!NTVolumes.leaveOk())return Promise.resolve(false);
  if (!S.chapter && !settingsLeaveOk()) return Promise.resolve(false);
  const n = S.chapter ? dirtyRows().length : 0;
  if (!n) return Promise.resolve(true);
  let dlg = $('#leave-dlg');
  if (!dlg) {
    document.body.insertAdjacentHTML('beforeend', '<dialog id="leave-dlg" class="leave-dlg" aria-labelledby="leave-t"></dialog>');
    dlg = $('#leave-dlg');
  }
  dlg.innerHTML = `<h3 id="leave-t">Còn ${n} đoạn đã sửa nhưng chưa lưu</h3>
    <p>Bạn có muốn lưu trước khi rời đi không? Chọn “Không lưu” thì các chỗ vừa sửa sẽ bị bỏ.</p>
    <div class="row-flex leave-acts"><button class="primary" value="save">Lưu rồi đi tiếp</button>
      <button class="ghost danger" value="discard">Không lưu</button>
      <button class="ghost" value="stay">Ở lại sửa tiếp</button></div>`;
  return new Promise((resolve) => {
    const done = async (v) => {
      dlg.close();
      if (v === 'save') resolve(await saveAll(true));
      else if (v === 'discard') { dirtyRows().forEach((t) => t.closest('.row').classList.remove('is-dirty')); paintDirty(); resolve(true); }
      else resolve(false);
    };
    $$('button', dlg).forEach((b) => { b.onclick = () => done(b.value); });
    dlg.oncancel = (e) => { e.preventDefault(); done('stay'); };   // phím Esc = ở lại
    dlg.showModal();
    $('button.primary', dlg).focus();
  });
}
window.addEventListener('beforeunload', (e) => {
  if ((S.chapter && dirtyRows().length) || (S.settingsDirty && ['settings','info'].includes(S.tab) && $('#settings-form'))) { e.preventDefault(); e.returnValue = ''; }
});
document.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && (e.key === 's' || e.key === 'S') && S.chapter && S.chMode === 'edit') { e.preventDefault(); saveAll(); }
});
function rowKey(e, el) {
  if (e.key === 'Escape') { e.preventDefault(); el.blur(); }
  else if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
    e.preventDefault();
    let nextRow = el.closest('.row').nextElementSibling;
    while (nextRow && !$('textarea', nextRow)) nextRow = nextRow.nextElementSibling;
    saveParagraph(el);
    if (nextRow) { const t = $('textarea', nextRow); t.focus(); t.setSelectionRange(t.value.length, t.value.length); }
  }
}

const reduceMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
function scrollToPara(i, { focus = true, flash = true, instant = false } = {}) {
  const el = S.chMode === 'read' ? ($(`#p-${i}`) || $('.reading h3')) : $(`#r-${i}`);
  if (!el) return;
  if(window.NTDesk?.seek(i,true)){
    if(flash){el.classList.remove('flash');void el.offsetWidth;el.classList.add('flash');}
    return;
  }
  el.scrollIntoView({ block: instant ? 'start' : 'center', behavior: instant || reduceMotion() ? 'auto' : 'smooth' });
  if (flash) { el.classList.remove('flash'); void el.offsetWidth; el.classList.add('flash'); }
  if (focus && S.chMode !== 'read') { const t = $('textarea', el); if (t) t.focus({ preventScroll: true }); }
}
// Chế độ Đọc chỉ để đọc: muốn sửa một đoạn (từ cảnh báo, Alt+↓, phím E) thì chuyển sang chế độ Sửa đúng đoạn đó
async function gotoPara(i) {
  if (!canManage()) { scrollToPara(i); return; }
  if (S.chMode === 'read') {
    S.chMode = 'edit';
    renderMain(); renderJobBar();
    scrollToPara(i, { instant: true });
    return;
  }
  scrollToPara(i);
}
function jumpFlag(dir) {
  const list = flaggedIdx(S.chapter); if (!list.length) return toast('Không còn đoạn nào cần xem');
  const a = document.activeElement;
  const cur = a && a.tagName === 'TEXTAREA' && a.dataset.i ? +a.dataset.i : (S.flagAt ?? (dir > 0 ? -1 : Infinity));
  const target = dir > 0 ? (list.find((i) => i > cur) ?? list[0]) : ([...list].reverse().find((i) => i < cur) ?? list[list.length - 1]);
  S.flagAt = target;
  if (S.chMode === 'read') gotoPara(target); else scrollToPara(target);
}

// ---------- chế độ Đọc: thanh dọc bên phải ----------
function readModeHtml() {
  const c = S.chapter, busy = jobActive(), { prev, next } = neighbors();
  const done = textParas(c).filter((p) => p.vi).length;
  const missing = textParas(c).length - done + (c.title_src && !c.title_vi ? 1 : 0);
  const arrow = (ch, dir) => `<button class="rail-btn rail-arrow" ${ch ? `onclick="openChapter('${ch.id}')"` : 'disabled'}
      aria-label="${dir === 'prev' ? 'Chương trước' : 'Chương sau'}${ch ? `: ${esc(chLabel(ch))}` : ''}"
      title="${ch ? `${esc(chLabel(ch))} (${dir === 'prev' ? '←' : '→'})` : (dir === 'prev' ? 'Đây là chương đầu' : 'Đây là chương mới nhất')}">${ic(dir === 'prev' ? 'left' : 'right')}</button>`;
  return `
    <div id="read-progress" class="read-progress" aria-hidden="true"></div>
    <div class="read-layout">
      <div class="read-main">
        <div id="jobbar" class="jobbar" role="status" aria-live="polite" hidden></div>
        <div id="confirm"></div><div id="keys"></div>
        <div id="errbox"></div><div id="warnbox"></div><div id="ntbox"></div>
        <div id="suggest"></div><div id="preview"></div>
        <div class="read-mobile-info"><span>Chương ${c.number}</span><button class="ghost small" onclick="NTNotebook.open()">Sổ tay</button><span id="mobile-readpct">0%</span></div>
        ${missing && done && canManage() ? `<p class="read-missing">Còn ${missing} đoạn chưa dịch, đang hiện bản gốc.
          <button class="small" ${busy ? 'disabled' : ''} onclick="doTranslate(['${c.id}'])">Dịch tiếp</button></p>` : ''}
        ${window.NTDesk?.novelTools()||""}<div id="rows" class="read-wrap">${readHtml()}</div>
      </div>
      <nav class="rail" aria-label="Điều hướng chương">
        <a class="rail-btn rail-home" href="/" onclick="goHome();return false" title="Về trang chủ" aria-label="Về trang chủ">${ic('home')}<span>Trang chủ</span></a>
        <button class="rail-btn" onclick="toggleToc()" aria-controls="toc" title="Mở mục lục chương">${ic('list')}<span>Mục lục</span></button>
        <button class="rail-btn mobile-chapter-nav" ${prev ? `onclick="openChapter('${prev.id}')"` : 'disabled'} aria-label="Chương trước">${ic('left')}<span>Trước</span></button>
        <button class="rail-btn mobile-chapter-nav" ${next ? `onclick="openChapter('${next.id}')"` : 'disabled'} aria-label="Chương sau">${ic('right')}<span>Sau</span></button>
        <div class="rail-ch">
          <div class="rail-arrows">${arrow(prev, 'prev')}${arrow(next, 'next')}</div>
          <span class="rail-num" title="${esc(chLabel(c))}">${Number.isInteger(+c.number) ? `Chương <b>${c.number}</b>` : '<b class="rail-extra">Ngoại lề</b>'}</span>
          <span class="rail-pct" id="readpct" title="Đã đọc tới đâu trong chương">0%</span>
        </div>
        <button class="rail-btn" id="bmbtn" onclick="toggleBookmark()">${ic('bookmark')}<span>Đánh dấu</span></button>
        <button class="rail-btn rail-notebook" onclick="NTNotebook.open()" aria-haspopup="dialog">${ic('notebook')}<span>Sổ tay</span></button>
        ${canManage() ? `<button class="rail-btn" onclick="gotoPara(firstVisibleIdx())" title="Chuyển sang chế độ Sửa tại đoạn đang đọc (E)">${ic('pen')}<span>Sửa</span></button>` : ''}
        <button class="rail-btn prefs-btn" aria-haspopup="dialog" aria-expanded="false" aria-controls="prefs"
          onclick="togglePrefs()" title="Giao diện, font, cỡ chữ">${ic('sliders')}<span>Hiển thị</span></button>
        <details class="menu rail-menu">
          <summary class="rail-btn" title="Thao tác khác">${ic('more')}<span>Thêm</span></summary>
          <div class="menu-pop">
            ${!canManage() ? '' : `${missing ? `<button ${busy ? 'disabled' : ''} onclick="menuDo(() => doTranslate(['${c.id}']))">${done ? `Dịch tiếp ${missing} đoạn còn thiếu` : 'Dịch chương này'}</button>` : ''}
            ${viOnly(c) ? '' : `<button ${busy ? 'disabled' : ''} onclick="menuDo(askRedo)">Dịch lại từ đầu…</button>`}
            <hr>
            <button onclick="menuDo(suggestTerms)">Gợi ý thuật ngữ mới</button>
            <button onclick="menuDo(previewPrompt)">Xem prompt sẽ gửi</button>
            <hr>`}
            <button onclick="menuDo(copyChapter)">Sao chép bản dịch</button>
            ${canManage() ? '<button onclick="menuDo(openWarningReview)">Cảnh báo bản dịch</button>' : ''}<button onclick="menuDo(downloadChapter)">Tải về .txt</button>
            <hr>
            <button onclick="menuDo(toggleKeys)">Phím tắt</button>
          </div>
        </details>
      </nav>
    </div>`;
}

const viOnly = (c) => textParas(c).length > 0 && textParas(c).every((p) => !p.src);

// đoạn đầu tiên còn nằm trọn trên màn hình = đoạn đang đọc
function firstVisibleIdx() {
  if(window.NTDesk?.paged())return NTDesk.visible();
  if (S.chapter?.kind === 'manga') return Manga.position();
  const edge = barBottom();
  const first = $$('.reading [data-i]').find((el) => el.getBoundingClientRect().top >= edge);
  return first ? +first.dataset.i : (S.chapter.title_src ? 0 : 1);
}
function updatePct() {
  if(window.NTDesk?.paged())return;
  const el = $('#readpct'); if (!el || !S.chapter) return;
  const s = scroller(), top = s === document.scrollingElement ? window.scrollY : s.scrollTop;
  const max = (s === document.scrollingElement ? document.documentElement.scrollHeight - innerHeight : s.scrollHeight - s.clientHeight);
  const value = `${max > 0 ? Math.min(100, Math.round((top / max) * 100)) : 100}%`;
  el.textContent = value;
  window.NTDesk?.remaining(parseInt(value,10));
  const mobile = $('#mobile-readpct'); if (mobile) mobile.textContent = value;
  onReadScroll();
}

// Thanh tiến độ mảnh trên đỉnh + tự ẩn thanh dưới (điện thoại) khi cuộn xuống đọc, hiện lại khi cuộn lên.
// Gom vào 1 khung hình (requestAnimationFrame), chỉ đổi transform → không làm trang tính lại bố cục.
let readScrollY = 0, readScrollRaf = 0;
function onReadScroll() {
  if (readScrollRaf) return;
  readScrollRaf = requestAnimationFrame(() => {
    readScrollRaf = 0;
    if(window.NTDesk?.paged())return;
    if (!S.chapter || S.chMode !== 'read') return;
    const s = scroller(), doc = s === document.scrollingElement;
    const top = doc ? window.scrollY : s.scrollTop;
    const max = doc ? document.documentElement.scrollHeight - innerHeight : s.scrollHeight - s.clientHeight;
    const bar = $('#read-progress');
    if (bar) bar.style.transform = `scaleX(${max > 0 ? Math.min(1, Math.max(0, top / max)) : 1})`;
    if(S.chapter.kind==='manga'){if(max>0&&top/max>=.9)recordReadingActivity(0,true);}else trackNovelReadingScroll(top,max);
    const dy = top - readScrollY;
    if (Math.abs(dy) < 8) return;
    readScrollY = top;
    const nearEdge = top < 120 || top > max - 60;
    document.body.classList.toggle('chrome-hidden', dy > 0 && !nearEdge && !$('details.menu[open]'));
  });
}
document.addEventListener('scroll', onReadScroll, { passive: true, capture: true });
// chạm vào trang chữ khi thanh dưới đang ẩn → hiện lại (không chặn chọn chữ)
document.addEventListener('click', (e) => {
  if (document.body.classList.contains('chrome-hidden') && e.target.closest && e.target.closest('.reading')
    && !String(getSelection() || '')) document.body.classList.remove('chrome-hidden');
});

// ---------- tiến độ đọc: lưu trên server (data/series/<bộ>/reading.json) để điện thoại và máy tính đồng bộ ----------
S.reading = {};
const rd = (id = S.cur && S.cur.id) => (S.reading[id] ||= { bookmark: null, last: null, pos: {} });
async function loadReading(id) {
  try {
    const empty = () => ({ bookmark: null, last: null, pos: {} });
    if (id) S.reading[id] = (await api(`/series/${encodeURIComponent(id)}/reading`)) || empty();
    else { S.reading = (await api('/reading')) || {}; await migrateLocalReading(); }
  } catch { /* mất kết nối: dùng bản đang có */ }
  if(S.chapter)window.NTNotebook?.paint();
}
// gom thay đổi rồi gửi; đánh dấu gửi ngay, vị trí cuộn gửi sau 1,5 giây
const pushQ = {};
function sendReading(id, keepalive = false) {
  const q = pushQ[id]; if (!q || !Object.keys(q.patch).length) return;
  const body = q.patch; q.patch = {}; clearTimeout(q.t);
  // Already persisted by pushReading. Failed requests remain in the durable outbox.
  NTOffline.flushReading().catch(() => {});
}
function pushReading(id, patch, now = false) {
  try { NTOffline.queueReading(id, patch); }
  catch { toast('Không lưu được tiến độ trên thiết bị. Kiểm tra dung lượng hoặc chế độ riêng tư.', true); }
  const q = (pushQ[id] ||= { patch: {}, t: null });
  if (patch.pos) q.patch.pos = { ...(q.patch.pos || {}), ...patch.pos };
  if ('bookmark' in patch) q.patch.bookmark = patch.bookmark;
  if (patch.last) q.patch.last = patch.last;
  if(patch.library)q.patch.library=patch.library;
  if(patch.annotations)q.patch.annotations={...q.patch.annotations,...patch.annotations};
  clearTimeout(q.t);
  if (now) sendReading(id); else q.t = setTimeout(() => sendReading(id), 1500);
}
window.addEventListener('pagehide', () => Object.keys(pushQ).forEach((id) => sendReading(id, true)));
// quay lại tab (vừa đọc trên máy khác): lấy tiến độ mới nhất
document.addEventListener('visibilitychange', async () => {
  if (document.visibilityState === 'hidden') { Object.keys(pushQ).forEach((id) => sendReading(id, true)); return; }
  if (S.view === 'home') { await loadReading(); if (S.view === 'home') renderMain(); }
  else if (S.cur) { await loadReading(S.cur.id); if (S.chapter) paintBookmark(); else if (S.tab === 'chapters') redrawChTable(); }
});
// dữ liệu cũ còn trong trình duyệt (trước khi đồng bộ): đẩy lên server một lần cho bộ nào server chưa có gì
async function migrateLocalReading() {
  for (const x of S.series) {
    const r = rd(x.id);
    if (r.bookmark || r.last || Object.keys(r.pos || {}).length) continue;
    let bms = {}, last = null; const pos = {};
    try { bms = JSON.parse(localStorage.getItem(`nt.bm.${x.id}`) || '{}'); } catch { /* bỏ qua */ }
    try {
      last = JSON.parse(localStorage.getItem(`nt.last.${x.id}`) || 'null');
      const old = JSON.parse(localStorage.getItem('nt.last') || 'null');
      if (!last && old && old.sid === x.id) last = old;
    } catch { /* bỏ qua */ }
    const pre = `nt.pos.${x.id}.`;
    for (let k = 0; k < localStorage.length; k++) {
      const key = localStorage.key(k);
      if (key && key.startsWith(pre)) pos[key.slice(pre.length)] = +localStorage.getItem(key) || 0;
    }
    const ids = Object.keys(bms);
    const keep = last && ids.includes(last.cid) ? last.cid : ids[ids.length - 1];
    const patch = {};
    if (keep != null) patch.bookmark = { cid: keep, para: +bms[keep] };
    if (last) patch.last = last;
    if (Object.keys(pos).length) patch.pos = pos;
    if (!Object.keys(patch).length) continue;
    try { S.reading[x.id] = await api(`/series/${encodeURIComponent(x.id)}/reading`, { method: 'PATCH', json: patch }); } catch { /* thử lại lần sau */ }
  }
}
// Mỗi bộ truyện chỉ một chỗ đánh dấu: đặt dấu mới thì dấu cũ (ở chương khác) tự bỏ.
function bmAll() { const b = rd().bookmark; return b ? { [b.cid]: b.para } : {}; }
function getBm(cid = S.chapter && S.chapter.id) { const v = bmAll()[cid]; return v == null ? null : +v; }
function setBm(i) {
  rd().bookmark = i == null ? null : { cid: S.chapter.id, para: i };
  pushReading(S.cur.id, { bookmark: rd().bookmark }, true);
}
const getPos = () => +(rd().pos[S.chapter.id] || 0);
function setPos(at,offset=0) {
  const state=rd(),cid=S.chapter.id;
  state.pos[cid]=at;
  (state.offsets||={})[cid]=offset;
  pushReading(S.cur.id,{pos:{[cid]:at},offsets:{[cid]:offset}});
}
// "đoạn 0" là dòng tiêu đề → gọi là đầu chương
const bmWhere = (i) => (i > 0 ? `đoạn ${i}` : 'đầu chương');
function toggleBookmark() {
  if (!S.chapter || S.chMode !== 'read') return;
  const cur = getBm(), at = firstVisibleIdx(), had = Object.keys(bmAll()).some((id) => id !== S.chapter.id);
  if (cur === at) { setBm(null); toast('Đã bỏ đánh dấu'); }
  else { setBm(at); toast(`Đã đánh dấu ${bmWhere(at)}${had ? ', bỏ dấu cũ ở chương khác' : ''}. Lần sau mở sẽ về đúng chỗ này.`); }
  paintBookmark(); saveLast(at);
  const btn = $('#bmbtn');
  if (btn && !reduceMotion()) { btn.classList.remove('pop'); void btn.offsetWidth; btn.classList.add('pop'); }
}
function paintBookmark() {
  $$('.reading .bm').forEach((e) => { e.classList.remove('bm'); e.removeAttribute('title'); });
  const b = getBm(), btn = $('#bmbtn');
  const el = b != null && $(`#p-${b}`);
  if (el) { el.classList.add('bm'); el.title = 'Chỗ bạn đánh dấu'; }
  if (btn) {
    btn.classList.toggle('on', b != null);
    btn.setAttribute('aria-pressed', String(b != null));
    btn.innerHTML = `${ic(b != null ? 'bookmarked' : 'bookmark')}<span>${b != null ? (b > 0 ? `Đoạn ${b}` : 'Đầu chương') : 'Đánh dấu'}</span>`;
    btn.title = b != null ? `Đã đánh dấu ${bmWhere(b)}. Bấm để dời tới đoạn đang đọc, bấm lại để bỏ (B)` : 'Đánh dấu đoạn đang đọc; dấu cũ ở chương khác sẽ tự bỏ (B)';
  }
}

// ---------- ghi chú "lần trước dừng ở đâu" cho lần mở web sau ----------
// Ghi chú "lần trước dừng ở đâu" của từng bộ (lưu trên server cùng tiến độ đọc)
const readLast = (id) => rd(id).last;
function saveLast(at) {
  if (!S.chapter || !S.cur) return;
  if (at == null) at = S.chapter.kind==='manga'?Manga.position():window.NTDesk?.paged()?NTDesk.visible():getPos();
  const series = S.series.find((x) => x.id === S.cur.id);
  const scroll=scroller(),doc=scroll===document.scrollingElement,maximum=scroll.scrollHeight-(doc?innerHeight:scroll.clientHeight);
  const progress=window.NTDesk?.paged()?NTDesk.percent():S.chapter.kind==='manga'?Math.min(100,Math.round(Manga.endPage(Number(at))/Math.max(1,S.chapter.pages.length)*100)):maximum>0?Math.min(100,Math.max(0,Math.round((doc?window.scrollY:scroll.scrollTop)/maximum*100))):100;
  const last = {
    sid: S.cur.id, series: (series && series.title) || S.cur.title || '', cid: S.chapter.id, number: S.chapter.number, label: chLabel(S.chapter),
    title: S.chapter.title_vi || S.chapter.title_src || '', para: at, total: S.chapter.kind==='manga'?S.chapter.pages.length:S.chapter.paragraphs.length, progress, at: Date.now(),
  };
  rd().last = last;
  pushReading(S.cur.id, { last });
  if(S.chapter.kind==='manga'&&at>=S.chapter.pages.length-1)recordReadingActivity(0,true);
}
function setLibraryLayout(value){S.libraryLayout=value==='list'?'list':'grid';try{localStorage.setItem('nt.library.layout',S.libraryLayout);}catch{}renderMain();}
function setLibraryState(id,patch){const value={favorite:false,status:'none',...rd(id).library,...patch};rd(id).library=value;pushReading(id,{library:value},true);renderMain();}
function activityData(){try{const data=JSON.parse(localStorage.getItem('nt.activity.v1'));return {days:{},goal:7,...data};}catch{return {days:{},goal:7};}}
function localDay(date=new Date()){return `${date.getFullYear()}-${String(date.getMonth()+1).padStart(2,'0')}-${String(date.getDate()).padStart(2,'0')}`;}
function setReadingGoal(value){const data=activityData();data.goal=Math.min(1000,Math.max(1,Math.round(Number(value)||7)));try{localStorage.setItem('nt.activity.v1',JSON.stringify(data));}catch{}renderSide();}
function recordReadingActivity(seconds=0,completed=false){
  if(!S.cur||!S.chapter||S.chMode!=='read'||document.visibilityState==='hidden')return;
  const data=activityData(),day=(data.days[localDay()]||={seconds:0,chapters:{}});day.seconds+=seconds;if(completed)day.chapters[S.cur.id+'/'+S.chapter.id]=true;
  try{localStorage.setItem('nt.activity.v1',JSON.stringify(data));}catch{}
}
function readerStats(){
  const data=activityData(),now=new Date(),monday=new Date(now);monday.setDate(now.getDate()-(now.getDay()+6)%7);const start=localDay(monday),unique=new Set();let seconds=0;
  for(const [key,day] of Object.entries(data.days)){if(key>=start&&key<=localDay()){seconds+=Number(day.seconds)||0;Object.keys(day.chapters||{}).forEach(id=>unique.add(id));}}
  let streak=0,cursor=new Date(now);if(!data.days[localDay(cursor)])cursor.setDate(cursor.getDate()-1);
  while(data.days[localDay(cursor)]&&(data.days[localDay(cursor)].seconds>0||Object.keys(data.days[localDay(cursor)].chapters||{}).length)){streak++;cursor.setDate(cursor.getDate()-1);}
  return {chapters:unique.size,goal:data.goal,streak,minutes:Math.round(seconds/60)};
}
let readerInteractionAt=Date.now();
let novelReadingSession=null;
function beginNovelReadingSession(){
  const session={key:S.cur.id+'/'+S.chapter.id,ready:false,top:0,distance:0,seconds:0,intentAt:0,tick:performance.now()};novelReadingSession=session;
  requestAnimationFrame(()=>requestAnimationFrame(()=>{if(novelReadingSession!==session)return;const s=scroller();session.top=s===document.scrollingElement?window.scrollY:s.scrollTop;session.ready=true;}));
}
function novelReadingIntent(event){
  if(!event.isTrusted||!novelReadingSession||!S.chapter||S.chapter.kind==='manga'||event.target.closest?.('input,textarea,select,dialog,#toc,#prefs'))return;
  if(event.type==='keydown'&&!['ArrowDown','ArrowUp','PageDown','PageUp','End','Home',' '].includes(event.key))return;
  novelReadingSession.intentAt=performance.now();
}
for(const name of ['wheel','touchmove','pointerdown','keydown'])document.addEventListener(name,novelReadingIntent,{passive:true,capture:true});
setInterval(()=>{const session=novelReadingSession;if(!session)return;const now=performance.now(),elapsed=Math.min(2,(now-session.tick)/1000);session.tick=now;if(session.ready&&S.chapter?.kind!=='manga'&&S.chapter&&S.chMode==='read'&&session.key===S.cur?.id+'/'+S.chapter.id&&document.visibilityState!=='hidden')session.seconds+=elapsed;},1000);
function trackNovelReadingScroll(top,max){
  const session=novelReadingSession;if(!session?.ready||session.key!==S.cur.id+'/'+S.chapter.id||document.visibilityState==='hidden')return;
  const delta=top-session.top;session.top=top;
  if(performance.now()-session.intentAt>3000||!session.intentAt)return;
  session.distance+=Math.abs(delta);const s=scroller(),height=s===document.scrollingElement?innerHeight:s.clientHeight;
  if(delta>0&&max>0&&top>=max-4&&(session.distance>=height||session.seconds>=15))recordReadingActivity(0,true);
}
for(const name of ['pointerdown','keydown','scroll'])document.addEventListener(name,()=>readerInteractionAt=Date.now(),{passive:true,capture:true});
setInterval(()=>{if(S.chapter&&S.chMode==='read'&&Date.now()-readerInteractionAt<90000&&document.visibilityState!=='hidden'){const s=scroller(),height=s===document.scrollingElement?innerHeight:s.clientHeight;if(S.chapter.kind==='manga')recordReadingActivity(15,s.scrollHeight-height<=1);else recordReadingActivity(15,s.scrollHeight-height<=1&&novelReadingSession?.seconds>=15);}},15000);
function timeAgo(t) {
  const m = Math.round((Date.now() - t) / 60000);
  if (m < 1) return 'vừa xong';
  if (m < 60) return `${m} phút trước`;
  const h = Math.round(m / 60); if (h < 24) return `${h} giờ trước`;
  const d = Math.round(h / 24); return d < 30 ? `${d} ngày trước` : new Date(t).toLocaleDateString('vi-VN');
}
// Trang chủ: mỗi bộ đang đọc dở một dòng, bộ đọc gần nhất lên đầu
function resumeHtml() {
  const rows = sectionSeries().map((x) => readLast(x.id)).filter(Boolean).sort((p, q) => q.at - p.at).slice(0, 8);
  if (!rows.length) return '';
  return `<section class="home-continue resume" aria-labelledby="resume-h"><h2 id="resume-h">Đọc tiếp</h2>
    <ul class="resume-list">${rows.map((l) => {
      const b = rd(l.sid).bookmark, bm = b && b.cid === l.cid ? b.para : null;
      const at = bm != null ? bm : l.para || 0;
      const where = bm != null ? `đánh dấu ở ${bmWhere(bm)}` : (l.para > 1 ? `đoạn ${l.para}/${l.total}` : 'đầu chương');
      const name = (S.series.find((x) => x.id === l.sid) || {}).title || l.series;
      const pct = l.total ? Math.min(100, Math.round((at / l.total) * 100)) : 0;
      return `<li><button class="resume-row" onclick="resumeLast('${esc(l.sid)}')" aria-label="Đọc tiếp ${esc(name)}: ${esc(l.label || `Chương ${l.number}`)}">
          <span class="resume-text"><span class="resume-series">${esc(name)}</span>
            <b>${esc(l.label || `Chương ${l.number}`)}</b>
            <span class="resume-bar" aria-hidden="true"><i style="width:${pct}%"></i></span>
            <small>${bm != null ? ic('bookmarked') : ''}${where} · ${timeAgo(l.at)}</small></span>
          <span class="resume-go">Đọc tiếp${ic('right')}</span></button></li>`;
    }).join('')}</ul></section>`;
}
const resumeLast = guard(async (id) => {
  const l = readLast(id); if (!l) return;
  if (await switchWorkspace('read') === false) return;
  S.chMode = 'read';
  await openSeries(l.sid);
  if (S.chapters.some((x) => x.id === l.cid)) await openChapter(l.cid);
  else toast('Chương này không còn nữa', true);
});

// Lỗi từ nhà cung cấp: nói rõ chuyện gì và nên làm gì, giữ nguyên văn để tra cứu
function explainError(msg) {
  const m = msg.toLowerCase();
  if (/429|rate.?limit|quota|resource.?exhausted|too many/.test(m)) return 'Nhà cung cấp đang giới hạn tốc độ hoặc đã hết hạn mức. Đợi khoảng một phút rồi bấm “Dịch tiếp”; nếu vẫn lỗi, kiểm tra hạn mức tài khoản.';
  if (/401|403|api.?key|unauthori[sz]ed|permission|forbidden/.test(m)) return 'API key bị từ chối. Kiểm tra key trong file .env, khởi động lại server rồi bấm “Dịch tiếp”.';
  if (/timeout|timed out|connect|network|unreachable|refused/.test(m)) return 'Không kết nối được tới nhà cung cấp. Kiểm tra mạng (hoặc Ollama/server local) rồi bấm “Dịch tiếp”.';
  if (/model|not found|404/.test(m)) return 'Không tìm thấy model. Kiểm tra tên model trong tab “Văn phong & Prompt”.';
  if (/safety|blocked|content/.test(m)) return 'Mô hình từ chối nội dung đoạn này. Thử model khác, hoặc tự dịch các đoạn còn thiếu ở chế độ Sửa.';
  return 'Các đoạn đã dịch được vẫn được giữ. Bấm “Dịch tiếp” để làm nốt phần còn thiếu.';
}

function renderWarnings() {
  const c = S.chapter; if (!c) return;
  const nb = $('#ntbox'); if (nb) nb.innerHTML = '';
  const w = $('#warnbox'), e = $('#errbox'), b = $('#chbadge'), n = $('#chcount');
  if (!canManage()) { if (e) e.innerHTML = ''; if (w) w.innerHTML = ''; return; }
  if (b) { b.className = 'badge ' + c.status; b.textContent = STATUS[c.status]; }
  if (n) n.textContent = `${textParas(c).filter((p) => p.vi).length}/${textParas(c).length} đoạn đã dịch`;
  if (e) e.innerHTML = c.error ? `<div class="errbox" role="alert">
      <p><b>Lần dịch trước bị lỗi.</b> ${explainError(c.error)}</p>
      <div class="row-flex">${jobActive() ? '' : `<button class="small" onclick="doTranslate(['${c.id}'])">Dịch tiếp</button>`}
        <details><summary>Chi tiết lỗi</summary><pre>${esc(c.error)}</pre></details></div></div>` : '';
  if (!w) return;
  if (!c.warnings.length) { w.innerHTML = ''; return; }
  w.innerHTML = ''; // Cảnh báo được xử lý tập trung trong tab Cảnh báo.

}

// Cập nhật tại chỗ (không vẽ lại) để không mất con trỏ khi đang gõ, hay vùng chữ đang bôi đen khi đang đọc
async function reloadChapter() {
  const fresh = await api(`/series/${sid()}/chapters/${S.chapter.id}`);
  S.chapter = fresh;
  if (fresh.kind === 'manga') { renderMain(); return; }
  if (S.chMode === 'read') {
    const art = $('.reading');
    if (!art) { $('#rows').innerHTML = readHtml(); renderWarnings(); return; }
    const format=readerTermFormatter();let changed=false;
    fresh.paragraphs.forEach((p, k) => {
      const el = $(`#p-${k + 1}`); if (!el || p.img) return;
      const want = p.vi || p.src;
      const marked=p.vi?format(p.vi):esc(p.src);
      const content=el.querySelector('mark[data-note-id]')&&window.NTNotebook?NTNotebook.cleanHTML(el):el.innerHTML;
      if (el.textContent !== want || el.classList.contains('untrans') !== !p.vi || content!==marked) {
        changed=true;closeTermPopover(false);el.outerHTML=paraHtml(p,k+1,()=>marked);
      }
    });
    const h = $('h3#p-0', art);
    if (h && h.textContent !== (fresh.title_vi || fresh.title_src)) h.outerHTML = titleHtml(fresh);
    const note = $('.note', art); if (note && textParas(fresh).some((p) => p.vi)) note.remove();
    paintBookmark();window.NTNotebook?.paint(changed);renderWarnings(); return;
  }
  const warned = warnedIdx(fresh);
  $$('#rows textarea').forEach((t) => {
    const i = +t.dataset.i, row = t.closest('.row');
    if (document.activeElement !== t) {
      const v = (i === 0 ? fresh.title_vi : (fresh.paragraphs[i - 1] || {}).vi) || '';
      if (t.value !== v) { t.value = v; autosize(t); }
    }
    const keep = ['is-dirty', 'is-saved', 'flash'].filter((k) => row.classList.contains(k));
    row.className = `row ${rowClass(fresh, i, warned)} ${keep.join(' ')}`;
  });
  const s = $('#summary'); if (s && document.activeElement !== s) s.value = fresh.summary;
  renderWarnings();
}

// Trả về true nếu có lưu, false nếu không đổi gì; lỗi thì ném ra kèm số đoạn
async function persistParagraph(i, v) {
  const cur = (i === 0 ? S.chapter.title_vi : S.chapter.paragraphs[i - 1].vi) || '';
  if (cur === v) return false;
  try {
    S.chapter = await api(`/series/${sid()}/chapters/${S.chapter.id}/paragraphs/${i}`, { method: 'PATCH', json: { vi: v } });
    desktopOfflineSync([S.cur.id]);
  } catch (e) { throw new Error(`Chưa lưu được đoạn ${i}: ${e.message}`); }
  return true;
}

const saveParagraph = guard(async (el) => {
  const i = +el.dataset.i, row = el.closest('.row');
  let saved;
  const pr = persistParagraph(i, el.value.trim()); S.pendingSave = pr.catch(() => {});
  try { saved = await pr; } catch (e) { row.classList.add('is-dirty'); paintDirty(); throw e; }
  if (!saved) { row.classList.remove('is-dirty'); paintDirty(); return; }
  row.className = `row ${rowClass(S.chapter, i, warnedIdx(S.chapter))} is-saved`;
  paintDirty(); renderWarnings();
});

const saveSummary = guard(async () => {
  const v = $('#summary').value.trim();
  if (v === S.chapter.summary) return;
  S.chapter = await api(`/series/${sid()}/chapters/${S.chapter.id}`, { method: 'PATCH', json: { summary: v } });
  toast('Đã lưu tóm tắt');
});

// Dịch lại từ đầu: xác nhận ngay trên trang, nói rõ bao nhiêu đoạn sửa tay sẽ được giữ
function askRedo() {
  const c = S.chapter, n = editedCount(c), box = $('#confirm');
  if (S.confirmRedo) { S.confirmRedo = false; box.innerHTML = ''; return; }
  S.confirmRedo = true;
  box.innerHTML = `<div class="card confirm" role="alertdialog" aria-labelledby="redo-t">
    <p id="redo-t"><b>Dịch lại “${esc(chLabel(c))}” từ đầu?</b> Chỉ thay bản hiện tại khi dịch đủ. Có thể khôi phục bản trước trong Đối chiếu bản dịch.</p>
    ${n ? `<label class="check"><input type="checkbox" id="keep-edited" checked> Giữ nguyên ${n} đoạn bạn đã sửa tay</label>`
      : '<p class="hint">Chương này chưa có đoạn nào sửa tay.</p>'}
    <div class="row-flex"><button class="danger-solid" onclick="confirmRedo()">Dịch lại</button>
      <button class="ghost" onclick="askRedo()">Thôi</button></div></div>`;
  $('.danger-solid', box).focus();
}
function confirmRedo() {
  const k = $('#keep-edited');
  S.confirmRedo = false; $('#confirm').innerHTML = '';
  doTranslate([S.chapter.id], true, k ? k.checked : true);
}

function toggleKeys() {
  const box = $('#keys');
  if (box.innerHTML) { box.innerHTML = ''; return; }
  box.innerHTML = `<div class="card keys"><b>Phím tắt</b>
    <dl><dt><kbd>←</kbd> <kbd>→</kbd></dt><dd>Chương trước / sau</dd>
      <dt><kbd>Alt</kbd>+<kbd>↓</kbd> <kbd>Alt</kbd>+<kbd>↑</kbd></dt><dd>Tới đoạn cần xem tiếp / trước (chưa dịch hoặc có cảnh báo)</dd>
      <dt><kbd>E</kbd></dt><dd>Chuyển sang chế độ Sửa, mở đúng đoạn đang đọc</dd>
      <dt><kbd>B</kbd></dt><dd>Đánh dấu / bỏ đánh dấu đoạn đang đọc (chế độ Đọc)</dd>
      <dt><kbd>Ctrl</kbd>+<kbd>Enter</kbd></dt><dd>Lưu đoạn đang sửa và sang đoạn kế</dd>
      <dt><kbd>Esc</kbd></dt><dd>Lưu và thoát ô đang sửa</dd>
      <dt><kbd>?</kbd></dt><dd>Hiện / ẩn bảng này</dd></dl>
    <button class="ghost small" onclick="toggleKeys()">Đóng</button></div>`;
}

document.addEventListener('keydown', (e) => {
  if (!S.chapter || S.view !== 'series' || $('.tq-dialog[open]')) return;
  if (S.chapter.kind === 'manga') return;
  if($('#term-popover') || ($('#toc')&&!$('#toc').hidden))return;
  if(window.NTNotebook?.isOpen())return;
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) || e.target.isContentEditable;
  if (e.altKey && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) { e.preventDefault(); jumpFlag(e.key === 'ArrowDown' ? 1 : -1); return; }
  if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
  const { prev, next } = neighbors();
  if (e.key === 'ArrowLeft' && prev) { e.preventDefault(); openChapter(prev.id); }
  else if (e.key === 'ArrowRight' && next) { e.preventDefault(); openChapter(next.id); }
  else if (e.key === '?') { e.preventDefault(); toggleKeys(); }
  else if ((e.key === 'b' || e.key === 'B') && S.chMode === 'read') { e.preventDefault(); toggleBookmark(); }
  else if ((e.key === 'e' || e.key === 'E') && S.chMode === 'read' && canManage()) {
    e.preventDefault();
    // đoạn đầu tiên còn nằm trọn trong màn hình = đoạn đang đọc
    const edge = barBottom();
    const first = $$('.reading [data-i]').find((el) => el.getBoundingClientRect().top >= edge);
    gotoPara(first ? +first.dataset.i : (S.chapter.title_src ? 0 : 1));
  }
  else if (e.key === 'Escape') { $$('details.menu[open]').forEach((d) => { d.open = false; }); }
});

// Nhớ đoạn đang đọc để lần sau mở lại đúng chỗ
let posTimer;
function trackReadPos() {
  if (!S.chapter || S.chMode !== 'read') return;
  clearTimeout(posTimer);
  posTimer = setTimeout(() => {
    if (!S.chapter) return;
    if(window.NTDesk?.paged())return;
    if (S.chapter.kind === 'manga') { Manga.trackPosition(); return; }
    const ps = $$('.reading p[data-i]'); let at = 0;
    const edge = Math.max(barBottom(),scroller()===document.scrollingElement?0:scroller().getBoundingClientRect().top) + 2;
    for (const p of ps) { if (p.getBoundingClientRect().top > edge) break; at = +p.dataset.i; }
    const p=at&&document.getElementById('p-'+at);
    setPos(at,p?NTDesk.firstOffset(p,edge,'bottom'):0);
    updatePct(); saveLast(at);
  }, 250);
}
document.addEventListener('scroll', trackReadPos, { passive: true, capture: true });

// Thanh đầu trang chương bám theo khi cuộn: đo chiều cao để các đoạn không bị nó che khi nhảy tới
function barBottom() { const b = $('.reader-bar'); return b ? Math.max(0, b.getBoundingClientRect().bottom) : 0; }
function syncBar() {
  const b = $('.reader-bar');
  $('#main').style.setProperty('--bar-h', (b ? b.offsetHeight : 0) + 'px');
  if (!b) return;
  const s = scroller();
  b.classList.toggle('stuck', (s === document.scrollingElement ? window.scrollY : s.scrollTop) > 4);
}
document.addEventListener('scroll', syncBar, { passive: true, capture: true });
window.addEventListener('resize', syncBar);

const suggestTerms = guard(async () => {
  $('#suggest').innerHTML = '<div class="card">Đang quét thuật ngữ…</div>';
  try {
    const r = await api(`/series/${sid()}/chapters/${S.chapter.id}/suggest-terms`, { method: 'POST' });
    S.suggestions = r.suggestions;
    renderSuggestions();
  } catch (e) { $('#suggest').innerHTML = ''; throw e; }
});

function renderSuggestions() {
  const el = $('#suggest'), list = S.suggestions || [];
  if (!list.length) { el.innerHTML = '<div class="card">Không có thuật ngữ mới nào để gợi ý.</div>'; return; }
  el.innerHTML = `<div class="card"><b>Gợi ý thuật ngữ mới</b> <span class="hint inline">— sửa bản dịch nếu cần, bỏ chọn mục không muốn, rồi thêm vào glossary <u>trước khi dịch</u>.</span>
    <table><thead><tr><th></th><th>Gốc</th><th>Bản dịch</th><th>Loại</th><th>Ghi chú</th></tr></thead><tbody>
    ${list.map((s, k) => `<tr data-k="${k}"><td><input type="checkbox" checked></td><td>${esc(s.source)}</td>
      <td><input class="s-target" value="${esc(s.target)}"></td>
      <td><select class="s-kind">${Object.entries(KIND).map(([v, l]) => `<option value="${v}" ${v === s.kind ? 'selected' : ''}>${l}</option>`).join('')}</select></td>
      <td><input class="s-note" value="${esc(s.note)}"></td></tr>`).join('')}</tbody></table>
    <div class="row-flex" style="margin-top:10px"><button class="primary" onclick="acceptSuggestions()">Thêm mục đã chọn vào glossary</button>
      <button class="ghost" onclick="$('#suggest').innerHTML=''">Đóng</button></div></div>`;
}

const acceptSuggestions = guard(async () => {
  const entries = $$('#suggest tbody tr').filter((tr) => $('input[type=checkbox]', tr).checked).map((tr) => ({
    source: S.suggestions[+tr.dataset.k].source, target: $('.s-target', tr).value.trim(),
    kind: $('.s-kind', tr).value, note: $('.s-note', tr).value.trim(),
  }));
  if (!entries.length) throw new Error('Chưa chọn mục nào');
  S.glossary = await api(`/series/${sid()}/glossary`, { json: entries });
  $('#suggest').innerHTML = '';
  toast(`Đã thêm ${entries.length} thuật ngữ vào glossary`);
});

const previewPrompt = guard(async () => {
  const p = await api(`/series/${sid()}/chapters/${S.chapter.id}/prompt-preview`);
  $('#preview').innerHTML = `<div class="card"><b>Prompt gửi cho mô hình</b>
    <span class="hint inline"> — nhóm đoạn đầu tiên (${p.chunk_count} nhóm, tối đa ${p.chunk_chars} ký tự mỗi nhóm)</span>
    <label>System <small>(cố định cho cả bộ truyện)</small></label><pre>${esc(p.system)}</pre>
    <label>User <small>(thay đổi theo từng nhóm đoạn)</small></label><pre>${esc(p.user)}</pre>
    <button class="ghost" onclick="$('#preview').innerHTML=''">Đóng</button></div>`;
});

// ---------- tab Nhân vật (thay Knowledge graph) ----------
// Nhân vật mới + mô tả do AI thêm trong bước dò từ mới sau mỗi chương; số chương có mặt đếm trên máy.
S.charOv = null; S.charTier = ''; S.charGroup = 'tier'; S.charQ = ''; S.charEdit = null; S.charMerge = null;
S.arcsEdit = null; S.arcDraft = null; S.arcRef = ''; S.arcUrl = ''; S.arcBusy = '';
const TIER = { main: 'Chính', frequent: 'Thường xuất hiện', minor: 'Phụ' };

const loadChars = guard(async () => {
  const id = sid();
  // gợi ý trùng chỉ là phụ: lỗi thì vẫn hiện danh sách nhân vật
  [S.charOv, S.charDuplicates] = await Promise.all([api(`/series/${id}/characters/overview`), api(`/series/${id}/characters/duplicates`).catch(() => [])]);
  S.arcsEdit = S.charOv.arcs.map((a) => ({ ...a }));
  if (S.tab === 'characters' && !S.chapter) renderMain();
});
const dismissSuggested=guard(async(a,b)=>{await api(`/series/${sid()}/characters/duplicates/dismiss`,{json:{a,b}});await loadChars();toast('Đã ghi nhận: hai nhân vật khác nhau, sẽ không gợi ý lại.');});
const mergeSuggested=guard(async(keep,other)=>{
  const rows=S.charOv?.characters||[],name=id=>{const r=rows.find(x=>x.id===id);return r?(r.name_vi||r.name_src):'?';};
  if(!confirm(`Giữ “${name(keep)}” và gộp “${name(other)}” vào? Tên “${name(other)}” thành biệt danh; mô tả và lịch sử mô tả được giữ lại.`))return;
  await api(`/series/${sid()}/characters/merge`,{json:{keep,other}});await loadChars();toast('Đã gộp nhân vật');
});
const charRefresh = async () => { S.charOv = null; await loadChars(); };
const arcOf = (n) => (S.charOv.arcs || []).find((a) => n >= a.start && n <= a.end);

function charactersHtml() {
  const o = S.charOv;
  if (!o) { loadChars(); return '<p class="muted">Đang tải danh sách nhân vật…</p>'; }
  const rows = o.characters, q = S.charQ.trim().toLowerCase();
  const count = (t) => rows.filter((r) => r.tier === t).length;
  const list = rows.filter((r) => (!S.charTier || r.tier === S.charTier)
    && (!q || [r.name_vi, r.name_src, ...r.aliases, r.description, r.faction].some((x) => (x || '').toLowerCase().includes(q))))
    .sort((a, b) => b.count - a.count || (a.name_vi || a.name_src).localeCompare(b.name_vi || b.name_src, 'vi'));
  // nhóm: theo hạng, vùng đất / phe, arc (nhân vật có mặt ở nhiều arc thì hiện ở mỗi arc), chương xuất hiện đầu
  let groups;
  if (S.charGroup === 'faction') {
    const m = new Map(); list.forEach((r) => { const k = r.faction.trim() || 'Chưa rõ vùng đất / phe'; m.set(k, [...(m.get(k) || []), r]); });
    groups = [...m].sort((a, b) => (a[0].startsWith('Chưa rõ') ? 1 : 0) - (b[0].startsWith('Chưa rõ') ? 1 : 0) || b[1].length - a[1].length);
  } else if (S.charGroup === 'arc') {
    groups = (o.arcs || []).map((a) => [`${a.name} · chương ${a.start}–${a.end}`,
      list.map((r) => ({ ...r, arcCount: r.present.filter((n) => n >= a.start && n <= a.end).length })).filter((r) => r.arcCount).sort((x, y) => y.arcCount - x.arcCount)]);
    const none = list.filter((r) => !r.present.some((n) => arcOf(n)));
    if (none.length) groups.push(['Ngoài các arc đã khai báo', none]);
    if (!(o.arcs || []).length) groups = [['Chưa khai báo arc: thêm ở khung “Arc truyện” bên dưới', list]];
  } else if (S.charGroup === 'chapter') {
    const m = new Map();
    list.forEach((r) => { const f = r.first; const k = f == null ? 'Chưa thấy trong chương nào' : (arcOf(f) ? `Xuất hiện lần đầu ở arc ${arcOf(f).name}` : `Xuất hiện lần đầu: chương ${Math.floor((f - 1) / 50) * 50 + 1}–${Math.floor((f - 1) / 50) * 50 + 50}`); m.set(k, [...(m.get(k) || []), r]); });
    groups = [...m].sort((a, b) => (a[1][0].first ?? 1e9) - (b[1][0].first ?? 1e9));
    groups.forEach((g) => g[1].sort((x, y) => (x.first ?? 1e9) - (y.first ?? 1e9)));
  } else {
    groups = ['main', 'frequent', 'minor'].map((t) => [TIER[t], list.filter((r) => r.tier === t)]).filter((g) => g[1].length);
  }
  groups = groups.filter((g) => g[1].length);
  const busy = S.arcBusy;
  const duplicates=S.charDuplicates||[];
  return `
    ${duplicates.length?`<section class="card duplicate-suggestions"><h3>Có thể trùng (${duplicates.length})</h3>${duplicates.map(pair=>{const a=rows.find(x=>x.id===pair.keep),b=rows.find(x=>x.id===pair.other);if(!a||!b)return '';return `<article><div class="dup-names"><strong>${esc(a.name_vi||a.name_src)}</strong> <span aria-hidden="true">↔</span> <strong>${esc(b.name_vi||b.name_src)}</strong></div><p class="hint">${esc(pair.reason)} · ${a.count} và ${b.count} chương</p><div class="dup-actions"><button class="primary" onclick="mergeSuggested('${esc(pair.keep)}','${esc(pair.other)}')">Giữ “${esc(a.name_vi||a.name_src)}”</button><button onclick="mergeSuggested('${esc(pair.other)}','${esc(pair.keep)}')">Giữ “${esc(b.name_vi||b.name_src)}”</button><button class="ghost" onclick="dismissSuggested('${esc(pair.keep)}','${esc(pair.other)}')">Không phải cùng người</button></div></article>`}).join('')}</section>`:''}
    <section class="card chars-head"><div class="card-head"><div>
      <h3>Nhân vật <small class="muted">${rows.length} nhân vật · ${o.chapters} chương</small></h3>
      <p class="hint">${o.tracking
        ? `<b>Đang tự thêm:</b> khi dịch xong mỗi chương, nhân vật mới được thêm kèm mô tả ngắn (chung lượt gọi dò từ mới, không tốn thêm request). <button class="link plain" onclick="setTracking(false)">Tắt</button>`
        : `<b>Chưa tự thêm nhân vật khi dịch.</b> <button class="link plain" onclick="setTracking(true)">Bật tự thêm</button>`}
        Số chương có mặt được đếm trên máy theo tên gốc và biệt danh (chương chỉ có bản Việt thì đếm theo tên Việt).</p></div>
      <div class="row-flex">
        <button class="ghost" onclick="charsFromGlossary()" title="Tạo nhân vật từ các mục thuật ngữ loại Tên, không gọi AI">Tạo từ thuật ngữ (Tên)</button>
        <button class="ghost" ${count('main') ? '' : 'disabled'} onclick="describeChars()" title="1 lượt gọi AI: cập nhật giới tính, mô tả, vùng đất của các nhân vật chính theo các chương mới nhất. Nhân vật đã sửa tay được giữ nguyên">Cập nhật mô tả (AI)</button>
        <button class="primary" onclick="addChar()">+ Thêm nhân vật</button></div></div>
      <div class="chars-filters">
        <div class="seg" role="group" aria-label="Lọc theo hạng">${[['', `Tất cả ${rows.length}`], ...Object.entries(TIER).map(([k, l]) => [k, `${l} ${count(k)}`])].map(([k, l]) =>
          `<button class="${S.charTier === k ? 'on' : ''}" onclick="S.charTier='${k}';renderMain()">${l}</button>`).join('')}</div>
        <label>Nhóm theo <select onchange="S.charGroup=this.value;renderMain()">${[['tier', 'Hạng'], ['faction', 'Vùng đất / phe'], ['arc', 'Arc truyện'], ['chapter', 'Chương xuất hiện đầu']].map(([k, l]) =>
          `<option value="${k}" ${S.charGroup === k ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
        <input id="char-q" type="search" placeholder="Tìm tên, mô tả, vùng đất…" value="${esc(S.charQ)}" oninput="S.charQ=this.value;charFilterSoon()"></div></section>
    ${rows.length ? groups.map(([name, rs]) => `<section class="card chars-group"><h4>${esc(name)} <small class="muted">${rs.length}</small></h4>
      <div class="table-wrap"><table class="chars-table"><thead><tr><th>Tên</th><th>Giới tính</th><th>Mô tả</th><th>Vùng đất / phe</th><th class="num-cell">Xuất hiện</th><th></th></tr></thead>
      <tbody>${rs.map(charRowHtml).join('')}</tbody></table></div></section>`).join('') || '<p class="muted">Không có nhân vật khớp bộ lọc.</p>'
      : `<section class="card"><p class="muted">Chưa có nhân vật nào. ${o.tracking ? 'Nhân vật sẽ được thêm tự động khi dịch chương mới.' : ''} Có thể bấm <b>Tạo từ thuật ngữ (Tên)</b> để lấy các tên đã có trong bảng thuật ngữ.</p></section>`}
    ${arcsHtml(busy)}`;
}

function charRowHtml(r) {
  const nm = r.name_vi || r.name_src, al = r.aliases.filter(Boolean);
  if (S.charEdit === r.id) {
    const f = (k, l, v, w = '') => `<label class="${w}">${l}<input data-k="${k}" value="${esc(v)}"></label>`;
    return `<tr class="char-edit"><td colspan="6"><div class="char-form" id="cf-${esc(r.id)}" role="group" aria-label="Sửa ${esc(nm)}"><h4 class="char-form-title">Sửa ${esc(nm)}</h4>
      ${f('name_vi', 'Tên tiếng Việt', r.name_vi)}${f('name_src', 'Tên gốc', r.name_src)}${f('aliases', 'Biệt danh / cách gọi khác (phẩy)', al.join(', '), 'wide')}
      ${f('gender', 'Giới tính', r.gender)}${f('faction', 'Vùng đất / phe', r.faction)}${f('description', 'Mô tả ngắn', r.description, 'wide')}
      ${f('speech_style', 'Giọng nói', r.speech_style)}${f('address', 'Xưng hô', r.address, 'wide')}
      <div class="row-flex"><button class="primary" onclick="saveChar('${esc(r.id)}')">Lưu</button><button class="ghost" onclick="S.charEdit=null;renderMain()">Hủy</button>
      <span class="hint">Đã sửa tay thì AI không ghi đè mô tả.</span></div></div></td></tr>`;
  }
  const merge = S.charMerge === r.id ? `<div class="char-merge"><select id="cm-${esc(r.id)}">${S.charOv.characters.filter((x) => x.id !== r.id)
    .sort((a, b) => (a.name_vi || a.name_src).localeCompare(b.name_vi || b.name_src, 'vi'))
    .map((x) => `<option value="${esc(x.id)}">${esc(x.name_vi || x.name_src)}${x.name_vi && x.name_src !== x.name_vi ? ` (${esc(x.name_src)})` : ''}</option>`).join('')}</select>
    <button class="small primary" onclick="mergeChar('${esc(r.id)}')">Gộp vào nhân vật này</button><button class="small ghost" onclick="S.charMerge=null;renderMain()">Hủy</button></div>` : '';
  const n = r.arcCount != null ? `${r.arcCount}<small class="muted"> / ${r.count}</small>` : r.count;
  return `<tr><td><b>${esc(nm)}</b>${r.auto && !r.locked ? ' <span class="tag" title="AI tự thêm khi dịch, chưa sửa tay">AI</span>' : ''}
      ${r.name_vi && r.name_src !== r.name_vi ? `<div class="muted small">${esc(r.name_src)}</div>` : ''}${al.length ? `<div class="muted small">Còn gọi: ${esc(al.join(', '))}</div>` : ''}${merge}</td>
    <td class="char-gender" data-label="Giới tính">${esc(r.gender)}</td><td class="char-desc">${esc(r.description)}</td><td class="char-faction" data-label="Phe">${esc(r.faction)}</td>
    <td class="num-cell char-count" data-label="Xuất hiện" title="${r.present.length ? `Có mặt ở ${r.count} chương, từ chương ${r.first} đến ${r.last}` : 'Chưa thấy tên trong chương nào'}">${n}${r.present.length ? `<div class="muted small">${r.first}–${r.last}</div>` : ''}</td>
    <td class="char-act"><button class="small ghost" aria-label="Sửa ${esc(nm)}" onclick="S.charEdit='${esc(r.id)}';S.charMerge=null;renderMain()">Sửa</button>
      <button class="small ghost" onclick="S.charMerge='${esc(r.id)}';S.charEdit=null;renderMain()" title="Hai mục là cùng một người: gộp tên của mục kia vào biệt danh của mục này">Gộp</button>
      <button class="small ghost danger" onclick="delChar('${esc(r.id)}')">Xóa</button></td></tr>`;
}

let charFilterT = 0;
function charFilterSoon() {
  clearTimeout(charFilterT);
  charFilterT = setTimeout(() => { const pos = $('#char-q') ? $('#char-q').selectionStart : null; renderMain(); const el = $('#char-q'); if (el) { el.focus(); if (pos != null) el.setSelectionRange(pos, pos); } }, 200);
}

function arcsHtml(busy) {
  const a = S.arcsEdit || [], d = S.arcDraft;
  const q = encodeURIComponent(`${S.cur.title} light novel arc list wiki`);
  return `<section class="card arcs-card"><div class="card-head"><div><h3>Arc truyện <small class="muted">${a.length} arc</small></h3>
      <p class="hint">Dùng để xếp nhân vật theo arc. Nhập tay, để AI tự chia theo tiêu đề và tóm tắt chương, hoặc lấy thông tin từ wiki rồi để AI ghép vào số chương của bộ này.</p></div></div>
    <div class="table-wrap"><table class="arcs-table"><thead><tr><th>Tên arc</th><th>Từ chương</th><th>Đến chương</th><th>Tóm tắt</th><th></th></tr></thead><tbody>
    ${a.map((x, i) => `<tr><td><input value="${esc(x.name)}" oninput="S.arcsEdit[${i}].name=this.value"></td>
      <td><input type="number" step="any" class="num" value="${x.start}" oninput="S.arcsEdit[${i}].start=+this.value"></td>
      <td><input type="number" step="any" class="num" value="${x.end}" oninput="S.arcsEdit[${i}].end=+this.value"></td>
      <td><input value="${esc(x.summary || '')}" oninput="S.arcsEdit[${i}].summary=this.value"></td>
      <td><button class="small ghost danger" onclick="S.arcsEdit.splice(${i},1);renderMain()">Xóa</button></td></tr>`).join('') || '<tr><td colspan="5" class="muted">Chưa có arc nào.</td></tr>'}
    </tbody></table></div>
    <div class="row-flex"><button class="ghost" onclick="addArcRow()">+ Thêm arc</button><button class="primary" onclick="saveArcs()">Lưu danh sách arc</button></div>
    <details class="arc-ai" ${d || S.arcRef ? 'open' : ''}><summary>AI chia arc</summary>
      <p class="hint">Cách 1: AI tự đoán từ tiêu đề và tóm tắt các chương (1 lượt gọi). Cách 2: dán thông tin arc lấy trên mạng (wiki, trang giới thiệu) hoặc tải từ link,
        AI sẽ dùng tên arc trong đó và ghép với số chương của bộ này. Kết quả chỉ là đề xuất, chưa lưu.</p>
      <div class="row-flex"><input id="arc-url" type="url" placeholder="Link trang wiki / giới thiệu về các arc" value="${esc(S.arcUrl)}" oninput="S.arcUrl=this.value" style="flex:1;min-width:240px">
        <button class="ghost" ${busy ? 'disabled' : ''} onclick="fetchArcPage()">${busy === 'fetch' ? 'Đang tải…' : 'Tải nội dung'}</button>
        <a class="arc-google" href="https://www.google.com/search?q=${q}" target="_blank" rel="noopener">Tìm trên Google</a></div>
      <textarea id="arc-ref" rows="6" placeholder="Dán thông tin về các arc ở đây (không bắt buộc)" oninput="S.arcRef=this.value">${esc(S.arcRef)}</textarea>
      <div class="row-flex"><button class="primary" ${busy ? 'disabled' : ''} onclick="guessArcs()">${busy === 'guess' ? 'AI đang phân tích…' : S.arcRef.trim() ? 'Gửi AI phân tích thông tin trên' : 'AI tự chia arc'}</button>
        ${S.arcRef.trim() ? `<span class="hint">${S.arcRef.length.toLocaleString()} ký tự${S.arcRef.length > 30000 ? ' (chỉ gửi 30.000 ký tự đầu)' : ''}</span>` : ''}</div>
      ${d ? `<div class="arc-draft"><h4>Đề xuất của AI <small class="muted">${d.arcs.length} arc${d.used_reference ? ' · có dùng thông tin tham khảo' : ''}</small></h4>
        <table class="arcs-table"><tbody>${d.arcs.map((x) => `<tr><td><b>${esc(x.name)}</b></td><td class="num-cell">${x.start}–${x.end}</td><td>${esc(x.summary)}</td></tr>`).join('')}</tbody></table>
        <div class="row-flex"><button class="primary" onclick="useArcDraft()">Dùng đề xuất này</button><button class="ghost" onclick="S.arcDraft=null;renderMain()">Bỏ</button>
        <span class="hint">Thay danh sách arc ở trên (có thể sửa lại rồi bấm Lưu).</span></div></div>` : ''}
    </details></section>`;
}

const setTracking = guard(async (on) => {
  S.cur = await api(`/series/${sid()}`, { method: 'PUT', json: { ...S.cur, track_characters: on } });
  toast(on ? 'Đã bật tự thêm nhân vật khi dịch.' : 'Đã tắt tự thêm nhân vật.');
  await charRefresh();
});
const charsFromGlossary = guard(async () => {
  const r = await api(`/series/${sid()}/characters/from-glossary`, { method: 'POST' });
  toast(r.added ? `Đã tạo ${r.added} nhân vật từ thuật ngữ loại Tên.` : 'Không có tên mới nào trong bảng thuật ngữ.');
  await charRefresh();
});
const describeChars = guard(async () => {
  toast('AI đang cập nhật mô tả nhân vật chính…');
  const r = await api(`/series/${sid()}/characters/describe`, { json: { ids: [] } });
  toast(`Đã cập nhật ${r.updated} mục cho ${r.characters} nhân vật (${r.input_tokens.toLocaleString()} token vào, ${r.output_tokens.toLocaleString()} token ra).`);
  await charRefresh();
});
const addChar = guard(async () => {
  const name = prompt('Tên gốc của nhân vật (như trong bản gốc):');
  if (!name || !name.trim()) return;
  const c = await api(`/series/${sid()}/characters`, { json: { name_src: name.trim(), locked: true } });
  S.charEdit = c.id; await charRefresh();
});
const saveChar = guard(async (id) => {
  const box = $(`#cf-${id}`), cur = S.charOv.characters.find((x) => x.id === id);
  const v = {}; box.querySelectorAll('input[data-k]').forEach((el) => { v[el.dataset.k] = el.value.trim(); });
  if (!v.name_src) return toast('Cần tên gốc', true);
  const keep = ['id', 'name_src', 'name_vi', 'aliases', 'gender', 'description', 'speech_style', 'address', 'faction', 'auto', 'locked', 'first_ch'];
  const body = Object.fromEntries(keep.map((k) => [k, cur[k]]));
  Object.assign(body, v, { aliases: v.aliases.split(',').map((x) => x.trim()).filter(Boolean), locked: true, auto: false });
  await api(`/series/${sid()}/characters/${id}`, { method: 'PUT', json: body });
  S.charEdit = null; toast('Đã lưu nhân vật.'); await charRefresh();
});
const mergeChar = guard(async (keep) => {
  const other = $(`#cm-${keep}`).value, o = S.charOv.characters.find((x) => x.id === other);
  if (!confirm(`Gộp “${o.name_vi || o.name_src}” vào nhân vật này? Tên của mục kia thành biệt danh, mục kia bị xóa.`)) return;
  await api(`/series/${sid()}/characters/merge`, { json: { keep, other } });
  S.charMerge = null; toast('Đã gộp.'); await charRefresh();
});
const delChar = guard(async (id) => {
  const c = S.charOv.characters.find((x) => x.id === id);
  if (!confirm(`Xóa nhân vật “${c.name_vi || c.name_src}”?`)) return;
  await api(`/series/${sid()}/characters/${id}`, { method: 'DELETE' });
  await charRefresh();
});
function addArcRow() {
  const a = S.arcsEdit, last = a.length ? a[a.length - 1].end : 0, nums = S.chapters.map((c) => c.number);
  const start = nums.find((n) => n > last) ?? last + 1;
  a.push({ name: `Arc ${a.length + 1}`, start, end: Math.max(start, nums.length ? nums[nums.length - 1] : start), summary: '' });
  renderMain();
}
const saveArcs = guard(async () => {
  const arcs = S.arcsEdit.filter((a) => a.name.trim());
  for (const a of arcs) if (!(a.start <= a.end)) return toast(`Arc “${a.name}”: chương bắt đầu phải nhỏ hơn chương kết thúc`, true);
  await api(`/series/${sid()}/arcs`, { method: 'PUT', json: { arcs } });
  toast('Đã lưu danh sách arc.'); await charRefresh();
});
const fetchArcPage = guard(async () => {
  if (!S.arcUrl.trim()) return toast('Dán link trang cần lấy thông tin', true);
  S.arcBusy = 'fetch'; renderMain();
  try {
    const r = await api(`/series/${sid()}/arcs/fetch`, { json: { url: S.arcUrl.trim() } });
    S.arcRef = (r.title ? `# ${r.title}\n` : '') + r.text;
    toast(`Đã lấy ${r.text.length.toLocaleString()} ký tự${r.truncated ? ' (đã cắt bớt)' : ''}. Xem lại, xóa phần không liên quan rồi gửi AI.`);
  } finally { S.arcBusy = ''; renderMain(); }
});
const guessArcs = guard(async () => {
  S.arcBusy = 'guess'; renderMain();
  try {
    S.arcDraft = await api(`/series/${sid()}/arcs/guess`, { json: { reference: S.arcRef } });
    toast(`AI đề xuất ${S.arcDraft.arcs.length} arc (${S.arcDraft.input_tokens.toLocaleString()} token vào). Xem rồi bấm “Dùng đề xuất này”.`);
  } finally { S.arcBusy = ''; renderMain(); }
});
function useArcDraft() { S.arcsEdit = S.arcDraft.arcs.map((a) => ({ ...a })); S.arcDraft = null; renderMain(); toast('Đã đưa đề xuất vào danh sách. Bấm “Lưu danh sách arc” để lưu.'); }

// ---------- tab đồ thị truyện (knowledge graph): đã ẩn khỏi giao diện, giữ code + dữ liệu ----------
const GKIND = { person: 'Nhân vật', place: 'Địa danh', org: 'Tổ chức', item: 'Vật phẩm', skill: 'Kỹ năng', other: 'Khác' };
S.graph = null; S.kgSel = null; S.kgFilter = ''; S.kgPos = null;

const loadGraph = guard(async () => {
  S.graph = await api(`/series/${sid()}/graph`);
  S.kgPos = null;
  if (S.tab === 'graph' && !S.chapter) { renderMain(); renderJobBar(); }
});

function graphHtml() {
  const g = S.graph;
  if (!g) { loadGraph(); return '<p class="muted">Đang tải đồ thị…</p>'; }
  const busy = jobActive(), story = S.cur.context_mode === 'story';
  const scanned = new Set(g.built_through), todo = g.translated_ids.filter((id) => !scanned.has(id));
  const people = g.entities.filter((e) => e.kind === 'person').length;
  const empty = !g.built_through.length;
  return `
    <div class="card kg-head">
      <div class="kg-head-text">
        <h3>Knowledge graph <small class="muted">Đồ thị tri thức của truyện</small></h3>
        <p>${empty ? 'Chưa quét chương nào.' : `${g.entities.length} thực thể (${people} nhân vật) · ${g.relations.length} quan hệ · đã quét ${g.built_through.length}/${g.translated_ids.length} chương đã dịch`}</p>
        <p class="hint">Tên gọi, quan hệ, cách xưng hô theo từng cặp nhân vật và hồ sơ văn phong, rút từ chính các chương đã dịch (kể cả bản Việt nhập sẵn).
          ${S.cur.use_graph === false ? `<b>Đang tắt:</b> đồ thị không được đưa vào khi dịch, dữ liệu vẫn giữ nguyên. <button class="link plain" onclick="setUseGraph(true)">Bật lại</button>`
            : story ? 'Đang dùng khi dịch (chế độ <b>Theo mạch truyện</b>). <button class="link plain" onclick="setUseGraph(false)">Tắt đồ thị</button>' : `Chưa dùng khi dịch: bộ này đang dịch <b>theo prompt</b>. <button class="link plain" onclick="setContextMode('story')">Chuyển sang Theo mạch truyện</button>`}</p>
      </div>
      <div class="kg-head-acts">
        ${g.translated_ids.length ? `<button class="primary" ${busy || !todo.length ? 'disabled' : ''} onclick="buildGraph(false)">${empty ? `Quét ${todo.length} chương đã dịch` : todo.length ? `Quét thêm ${todo.length} chương` : 'Đã quét hết'}</button>` : '<span class="hint">Chưa có chương nào dịch xong để quét.</span>'}
        ${empty ? '' : `<button class="ghost" ${busy ? 'disabled' : ''} onclick="buildGraph(true)" title="Xóa phần máy tự học rồi quét lại toàn bộ; mục bạn đã sửa tay được giữ nguyên">Quét lại từ đầu</button>`}
      </div>
    </div>
    <div id="jobbar" class="jobbar" role="status" aria-live="polite" hidden></div>
    ${empty ? `<p class="hint kg-empty">Mỗi lượt gọi xử lý vài chương (khoảng ${Math.max(1, Math.ceil(g.translated_ids.length / 2))} lượt cho ${g.translated_ids.length} chương), cộng 1 lượt rút hồ sơ văn phong. Quét xong có thể sửa mọi mục bên dưới; mục đã sửa tay sẽ không bị lần quét sau ghi đè.</p>` : `
    <section class="card"><h3 class="kg-h">Sơ đồ quan hệ nhân vật</h3>
      <div class="kg-map">${kgSvg()}<aside class="kg-detail" id="kg-detail">${kgDetail()}</aside></div></section>
    <section class="card"><h3 class="kg-h">Hồ sơ văn phong ${g.style_locked ? '<small class="kg-lock">đã sửa tay</small>' : ''}</h3>
      <p class="hint">Rút từ các chương đã dịch; gửi kèm mỗi lượt dịch ở chế độ Theo mạch truyện. Sửa ở đây thì lần quét sau giữ nguyên, để trống để máy viết lại.</p>
      <textarea id="kg-style" rows="${Math.min(14, Math.max(4, (g.style.match(/\n/g) || []).length + 2))}">${esc(g.style)}</textarea>
      <div class="row-flex" style="margin-top:8px"><button onclick="saveGraphStyle()">Lưu hồ sơ văn phong</button></div></section>
    <section class="card"><h3 class="kg-h">Thực thể <small class="muted">${g.entities.length}</small></h3>
      <div class="row-flex kg-filters"><label>Tìm thực thể<input placeholder="Tên, biệt danh hoặc mô tả…" value="${esc(S.kgFilter)}" oninput="S.kgFilter=this.value;$('#kg-ents').innerHTML=kgEntRows()" class="kg-filter"></label>
        <label>Loại<select onchange="S.kgKind=this.value;$('#kg-ents').innerHTML=kgEntRows()"><option value="">Tất cả</option>${Object.entries(GKIND).map(([k,l]) => `<option value="${k}" ${S.kgKind === k ? 'selected' : ''}>${l}</option>`).join('')}</select></label></div>
      <div class="table-scroll"><table class="kg-table"><thead><tr><th>Tên Việt</th><th>Tên gốc</th><th>Còn gọi là</th><th>Loại</th><th>Mô tả</th><th>Chương</th><th></th></tr></thead>
      <tbody id="kg-ents">${kgEntRows()}</tbody></table></div>
      <details class="kg-add"><summary>Thêm thực thể</summary><div class="row-flex">
        <input id="kge-name" placeholder="Tên Việt"><input id="kge-src" placeholder="Tên gốc (cách nhau bằng dấu phẩy)">
        <select id="kge-kind">${Object.entries(GKIND).map(([k, l]) => `<option value="${k}">${l}</option>`).join('')}</select>
        <input id="kge-desc" placeholder="Mô tả ngắn"><button class="primary" onclick="addGraphEntity()">Thêm</button></div></details></section>
    <section class="card"><h3 class="kg-h">Quan hệ và xưng hô <small class="muted">${g.relations.length}</small></h3>
      <p class="hint">Mỗi cặp: A tự xưng gì khi nói với B, gọi B là gì (và ngược lại). Đây là phần mô hình dựa vào để giữ đúng cách xưng hô theo mạch truyện.</p>
      <div class="table-scroll"><table class="kg-table kg-rel"><thead><tr><th>Nhân vật A</th><th>Nhân vật B</th><th>Quan hệ</th><th>A xưng</th><th>A gọi B</th><th>B xưng</th><th>B gọi A</th><th>Từ ch.</th><th></th></tr></thead>
      <tbody>${kgRelRows()}</tbody></table></div>
      <details class="kg-add"><summary>Thêm quan hệ</summary><div class="row-flex">
        ${kgPersonSelect('kgr-a')}${kgPersonSelect('kgr-b')}<input id="kgr-kind" placeholder="Quan hệ, ví dụ: bạn đồng hành">
        <button class="primary" onclick="addGraphRelation()">Thêm</button></div></details></section>`}`;
}

const kgName = (id) => { const e = S.graph.entities.find((x) => x.id === id); return e ? e.name_vi : '?'; };
const chRange = (a, b) => (a == null ? '' : a === b || b == null ? `${a}` : `${a}–${b}`);
function kgPersonSelect(id) {
  const ps = S.graph.entities.filter((e) => e.kind === 'person').sort((a, b) => a.name_vi.localeCompare(b.name_vi, 'vi'));
  return `<select id="${id}"><option value="">Chọn nhân vật…</option>${ps.map((e) => `<option value="${esc(e.id)}">${esc(e.name_vi)}</option>`).join('')}</select>`;
}
function kgEntRows() {
  const f = S.kgFilter.toLowerCase();
  const list = S.graph.entities.filter((e) => (!S.kgKind || e.kind === S.kgKind) && (!f || [e.name_vi, ...e.names_src, ...e.aliases_vi, e.description].some((n) => n.toLowerCase().includes(f))))
    .sort((a, b) => b.mentions - a.mentions);
  if (!list.length) return '<tr><td colspan="7" class="muted">Không có mục nào.</td></tr>';
  return list.map((e) => `<tr data-id="${esc(e.id)}" class="${S.kgSel === e.id ? 'sel' : ''}">
    <td><input class="ke-name" value="${esc(e.name_vi)}" onchange="saveGraphEntity('${esc(e.id)}', this)"></td>
    <td><input class="ke-src" value="${esc(e.names_src.join(', '))}" onchange="saveGraphEntity('${esc(e.id)}', this)"></td>
    <td><input class="ke-alias" value="${esc(e.aliases_vi.join(', '))}" onchange="saveGraphEntity('${esc(e.id)}', this)"></td>
    <td><select class="ke-kind" onchange="saveGraphEntity('${esc(e.id)}', this)">${Object.entries(GKIND).map(([k, l]) => `<option value="${k}" ${k === e.kind ? 'selected' : ''}>${l}</option>`).join('')}</select></td>
    <td><input class="ke-desc" value="${esc(e.description)}" onchange="saveGraphEntity('${esc(e.id)}', this)"></td>
    <td class="num-cell">${chRange(e.first_ch, e.last_ch)}${e.locked ? '<small class="kg-lock" title="Đã sửa tay, lần quét sau không ghi đè">sửa tay</small>' : ''}</td>
    <td><button class="small ghost danger" onclick="delGraphEntity('${esc(e.id)}')">Xóa</button></td></tr>`).join('');
}
function kgRelRows() {
  const g = S.graph;
  if (!g.relations.length) return '<tr><td colspan="9" class="muted">Chưa có quan hệ nào.</td></tr>';
  const rel = [...g.relations].sort((a, b) => kgName(a.a).localeCompare(kgName(b.a), 'vi'));
  const cell = (r, k) => `<td><input class="kr-${k}" value="${esc(r[k])}" onchange="saveGraphRelation('${esc(r.id)}', this)"></td>`;
  return rel.map((r) => `<tr data-id="${esc(r.id)}" class="${S.kgSel && (r.a === S.kgSel || r.b === S.kgSel) ? 'sel' : ''}">
    <td><b>${esc(kgName(r.a))}</b></td><td><b>${esc(kgName(r.b))}</b></td>
    ${cell(r, 'kind')}${cell(r, 'a_self')}${cell(r, 'a_calls_b')}${cell(r, 'b_self')}${cell(r, 'b_calls_a')}
    <td class="num-cell" title="${esc(r.note)}">${r.since_ch ?? ''}${r.locked ? '<small class="kg-lock">sửa tay</small>' : ''}</td>
    <td><button class="small ghost danger" onclick="delGraphRelation('${esc(r.id)}')">Xóa</button></td></tr>`).join('');
}

// Sơ đồ: mô phỏng lực đơn giản, tính một lần rồi nhớ vị trí
const KG_W = 760, KG_H = 460;
function kgLayout(nodes, edges) {
  const n = nodes.length, pos = {};
  nodes.forEach((e, i) => {
    const a = (2 * Math.PI * i) / Math.max(1, n), r = 150 + (i % 3) * 30;
    pos[e.id] = { x: KG_W / 2 + r * Math.cos(a), y: KG_H / 2 + r * Math.sin(a) };
  });
  for (let it = 0; it < 320; it++) {
    const f = {}; nodes.forEach((e) => { f[e.id] = { x: 0, y: 0 }; });
    for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
      const p = pos[nodes[i].id], q = pos[nodes[j].id];
      let dx = p.x - q.x, dy = p.y - q.y, d2 = dx * dx + dy * dy || 1;
      const k = 9000 / d2, d = Math.sqrt(d2);
      f[nodes[i].id].x += (dx / d) * k; f[nodes[i].id].y += (dy / d) * k;
      f[nodes[j].id].x -= (dx / d) * k; f[nodes[j].id].y -= (dy / d) * k;
    }
    for (const r of edges) {
      const p = pos[r.a], q = pos[r.b]; if (!p || !q) continue;
      const dx = q.x - p.x, dy = q.y - p.y, d = Math.sqrt(dx * dx + dy * dy) || 1, k = (d - 120) * 0.04;
      f[r.a].x += (dx / d) * k; f[r.a].y += (dy / d) * k; f[r.b].x -= (dx / d) * k; f[r.b].y -= (dy / d) * k;
    }
    const t = 1 - it / 320;
    nodes.forEach((e) => {
      const p = pos[e.id], v = f[e.id];
      p.x += Math.max(-12, Math.min(12, v.x + (KG_W / 2 - p.x) * 0.01)) * t;
      p.y += Math.max(-12, Math.min(12, v.y + (KG_H / 2 - p.y) * 0.01)) * t;
    });
  }
  // co giãn cho vừa khung (chừa lề cho tên nhân vật)
  const xs = nodes.map((e) => pos[e.id].x), ys = nodes.map((e) => pos[e.id].y);
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  nodes.forEach((e) => {
    const p = pos[e.id];
    p.x = x1 > x0 ? 80 + ((p.x - x0) / (x1 - x0)) * (KG_W - 160) : KG_W / 2;
    p.y = y1 > y0 ? 40 + ((p.y - y0) / (y1 - y0)) * (KG_H - 90) : KG_H / 2;
  });
  return pos;
}
function kgSvg() {
  const g = S.graph;
  const nodes = g.entities.filter((e) => e.kind === 'person').sort((a, b) => b.mentions - a.mentions).slice(0, 40);
  if (!nodes.length) return '<p class="muted kg-nomap">Chưa có nhân vật nào.</p>';
  const ids = new Set(nodes.map((e) => e.id));
  const edges = g.relations.filter((r) => ids.has(r.a) && ids.has(r.b));
  if (!S.kgPos || nodes.some((e) => !S.kgPos[e.id])) S.kgPos = kgLayout(nodes, edges);
  const pos = S.kgPos, sel = S.kgSel, maxM = Math.max(...nodes.map((e) => e.mentions), 1);
  const near = new Set(sel ? edges.filter((r) => r.a === sel || r.b === sel).flatMap((r) => [r.a, r.b]) : []);
  const showLabels = edges.length <= 6;
  return `<svg class="kg-svg" viewBox="0 0 ${KG_W} ${KG_H}" role="img" aria-label="Sơ đồ quan hệ giữa ${nodes.length} nhân vật">
    ${edges.map((r) => {
      const p = pos[r.a], q = pos[r.b], on = sel && (r.a === sel || r.b === sel);
      const lab = (on || (!sel && showLabels)) && r.kind
        ? `<text class="kg-elabel" x="${((p.x + q.x) / 2).toFixed(1)}" y="${((p.y + q.y) / 2 - 4).toFixed(1)}">${esc(r.kind)}</text>` : '';
      return `<line class="kg-edge${on ? ' on' : sel ? ' dim' : ''}" x1="${p.x.toFixed(1)}" y1="${p.y.toFixed(1)}" x2="${q.x.toFixed(1)}" y2="${q.y.toFixed(1)}"/>${lab}`;
    }).join('')}
    ${nodes.map((e) => {
      const p = pos[e.id], r = 6 + 10 * Math.sqrt(e.mentions / maxM);
      const cls = e.id === sel ? ' sel' : sel && !near.has(e.id) ? ' dim' : '';
      return `<g class="kg-node${cls}" transform="translate(${p.x.toFixed(1)} ${p.y.toFixed(1)})" onclick="kgSelect('${esc(e.id)}')" tabindex="0"
        role="button" aria-label="${esc(e.name_vi)}" onkeydown="if(event.key==='Enter')kgSelect('${esc(e.id)}')">
        <circle r="${r.toFixed(1)}"/><text y="${(r + 14).toFixed(1)}">${esc(e.name_vi)}</text></g>`;
    }).join('')}
  </svg>`;
}
function kgDetail() {
  const g = S.graph, e = g.entities.find((x) => x.id === S.kgSel);
  if (!e) return '<p class="hint">Bấm vào một nhân vật để xem quan hệ và cách xưng hô của họ. Nút to là nhân vật xuất hiện nhiều.</p>';
  const rels = g.relations.filter((r) => r.a === e.id || r.b === e.id);
  return `<h4>${esc(e.name_vi)}</h4>
    ${e.names_src.length ? `<p class="kg-meta">Tên gốc: ${esc(e.names_src.join(', '))}</p>` : ''}
    ${e.aliases_vi.length ? `<p class="kg-meta">Còn gọi: ${esc(e.aliases_vi.join(', '))}</p>` : ''}
    ${e.description ? `<p>${esc(e.description)}</p>` : ''}
    <ul class="kg-rels">${rels.map((r) => {
      const me = r.a === e.id, other = kgName(me ? r.b : r.a);
      const self = me ? r.a_self : r.b_self, calls = me ? r.a_calls_b : r.b_calls_a;
      const oSelf = me ? r.b_self : r.a_self, oCalls = me ? r.b_calls_a : r.a_calls_b;
      return `<li><b>${esc(other)}</b>${r.kind ? ` · ${esc(r.kind)}` : ''}
        ${self || calls ? `<br><span class="muted">xưng</span> “${esc(self || '?')}”, <span class="muted">gọi</span> “${esc(calls || '?')}”` : ''}
        ${oSelf || oCalls ? `<br><span class="muted">được gọi</span> “${esc(oCalls || '?')}”, <span class="muted">${esc(other)} xưng</span> “${esc(oSelf || '?')}”` : ''}</li>`;
    }).join('') || '<li class="muted">Chưa có quan hệ nào.</li>'}</ul>`;
}
function kgSelect(id) {
  S.kgSel = S.kgSel === id ? null : id;
  const map = $('.kg-map'); if (map) map.innerHTML = `${kgSvg()}<aside class="kg-detail" id="kg-detail">${kgDetail()}</aside>`;
}

const listOf = (v) => v.split(',').map((x) => x.trim()).filter(Boolean);
const buildGraph = guard(async (rebuild) => {
  if (rebuild && !confirm('Quét lại toàn bộ? Phần máy tự học sẽ được dựng lại; các mục bạn đã sửa tay được giữ nguyên.')) return;
  const scanned = new Set(S.graph.built_through);
  const chapter_ids = S.graph.translated_ids.filter(id => rebuild || !scanned.has(id));
  S.job = await api(`/series/${sid()}/graph/build`, { json: { rebuild, chapter_ids } });
  startPolling(); renderJobBar();
});
const saveGraphEntity = guard(async (id, el) => {
  const tr = el.closest('tr');
  const e = await api(`/series/${sid()}/graph/entities/${id}`, { method: 'PATCH', json: {
    name_vi: $('.ke-name', tr).value.trim(), names_src: listOf($('.ke-src', tr).value), aliases_vi: listOf($('.ke-alias', tr).value),
    kind: $('.ke-kind', tr).value, description: $('.ke-desc', tr).value.trim() } });
  S.graph.entities = S.graph.entities.map((x) => (x.id === id ? e : x));
  tr.querySelector('.num-cell').innerHTML = `${chRange(e.first_ch, e.last_ch)}<small class="kg-lock">sửa tay</small>`;
  toast('Đã lưu, lần quét sau sẽ giữ nguyên mục này');
});
const saveGraphRelation = guard(async (id, el) => {
  const tr = el.closest('tr'), v = (k) => $(`.kr-${k}`, tr).value.trim();
  const r = await api(`/series/${sid()}/graph/relations/${id}`, { method: 'PATCH', json: {
    kind: v('kind'), a_self: v('a_self'), a_calls_b: v('a_calls_b'), b_self: v('b_self'), b_calls_a: v('b_calls_a') } });
  S.graph.relations = S.graph.relations.map((x) => (x.id === id ? r : x));
  tr.querySelector('.num-cell').innerHTML = `${r.since_ch ?? ''}<small class="kg-lock">sửa tay</small>`;
  toast('Đã lưu, lần quét sau sẽ giữ nguyên cách xưng hô này');
});
const delGraphEntity = guard(async (id) => {
  if (!confirm(`Xóa “${kgName(id)}” và mọi quan hệ của nó khỏi đồ thị?`)) return;
  await api(`/series/${sid()}/graph/entities/${id}`, { method: 'DELETE' });
  if (S.kgSel === id) S.kgSel = null;
  await loadGraph();
});
const delGraphRelation = guard(async (id) => {
  await api(`/series/${sid()}/graph/relations/${id}`, { method: 'DELETE' });
  await loadGraph();
});
const addGraphEntity = guard(async () => {
  const name = $('#kge-name').value.trim(); if (!name) throw new Error('Cần nhập tên Việt');
  await api(`/series/${sid()}/graph/entities`, { json: { name_vi: name, names_src: listOf($('#kge-src').value), kind: $('#kge-kind').value, description: $('#kge-desc').value.trim() } });
  await loadGraph();
});
const addGraphRelation = guard(async () => {
  const a = $('#kgr-a').value, b = $('#kgr-b').value;
  if (!a || !b) throw new Error('Chọn đủ hai nhân vật');
  await api(`/series/${sid()}/graph/relations`, { json: { a, b, kind: $('#kgr-kind').value.trim() } });
  await loadGraph();
});
const saveGraphStyle = guard(async () => {
  const r = await api(`/series/${sid()}/graph/style`, { method: 'PUT', json: { style: $('#kg-style').value } });
  Object.assign(S.graph, r);
  toast(r.style_locked ? 'Đã lưu hồ sơ văn phong' : 'Đã xóa, lần quét sau máy sẽ viết lại');
  renderMain(); renderJobBar();
});
// tắt đồ thị = không dùng khi dịch và không tự cập nhật (đỡ 1 lượt gọi/chương); dữ liệu đồ thị giữ nguyên
const setUseGraph = guard(async (on) => {
  S.cur = await api(`/series/${sid()}`, { method: 'PUT', json: { ...S.cur, use_graph: on, auto_graph: on } });
  toast(on ? 'Đã bật lại Knowledge graph khi dịch.' : 'Đã tắt Knowledge graph: không dùng khi dịch, không tự cập nhật. Dữ liệu vẫn giữ.');
  renderMain();
});
const setContextMode = guard(async (mode) => {
  S.cur = await api(`/series/${sid()}`, { method: 'PUT', json: { ...S.cur, context_mode: mode } });
  toast(mode === 'story' ? 'Đã chuyển sang dịch Theo mạch truyện' : 'Đã chuyển sang dịch Theo prompt');
  renderMain(); renderJobBar();
});

// ---------- từ mới xuất hiện lần đầu: chốt cách dịch ----------
S.newTerms = [];
const ntPending = () => (S.newTerms || []).filter((t) => t.status === 'pending');
function newTermsHtml(list, { inChapter = false, open = true } = {}) {
  const item = (t) => `<li class="nt-item">
      <div class="nt-head"><b class="nt-src" lang="${S.cur.source_lang}">${esc(t.source)}</b>
        <span class="nt-kind">${KIND[t.kind] || 'Khác'}</span>
        ${inChapter ? '' : `<small class="muted">lần đầu ở ${esc(labelOf(t.chapters[0] || ''))}</small>`}</div>
      ${t.note ? `<p class="nt-note">${esc(t.note)}</p>` : ''}
      <div class="nt-opts" role="group" aria-label="Chọn cách dịch cho ${esc(t.source)}">
        ${t.used ? `<button class="nt-opt nt-used" data-t="${esc(t.used)}" onclick="ntAccept('${t.id}', this.dataset.t)" title="Giữ cách đã dịch">${esc(t.used)}<small>đang dùng</small></button>` : ''}
        ${t.suggestions.map((x) => `<button class="nt-opt" data-t="${esc(x)}" onclick="ntAccept('${t.id}', this.dataset.t)">${esc(x)}</button>`).join('')}
        <span class="nt-custom"><input placeholder="Cách dịch khác…" aria-label="Cách dịch khác cho ${esc(t.source)}"
          onkeydown="if(event.key==='Enter'&&this.value.trim())ntAccept('${t.id}', this.value)">
          <button class="small" onclick="const i=this.previousElementSibling; if(i.value.trim()) ntAccept('${t.id}', i.value)">Dùng</button></span>
        <button class="small ghost nt-skip" onclick="ntDismiss('${t.id}')">Bỏ qua</button>
      </div></li>`;
  return `<details class="card nt-box" ${open ? 'open' : ''}>
    <summary><b>${list.length} từ mới xuất hiện lần đầu${inChapter ? ' trong chương này' : ''}</b>
      <span class="hint inline">chọn cách dịch để chốt vào thuật ngữ</span></summary>
    <p class="hint">Bấm một phương án để lưu cách gọi chuẩn cho các chương sau; nếu khác cách đang dùng,
      các chương đã dịch được sửa theo. Danh xưng, nghề nghiệp, địa danh, chiêu thức, chủng tộc được đề xuất ưu tiên từ Hán Việt.</p>
    <ul class="nt-list">${list.map(item).join('')}</ul></details>`;
}
async function ntRefresh() {
  S.newTerms = await api(`/series/${sid()}/new-terms`);
  S.glossary = await api(`/series/${sid()}/glossary`);
  if (S.chapter) { await reloadChapter(); renderMain(); renderJobBar(); }
  else { renderMain(); renderJobBar(); }
}
const ntAccept = guard(async (id, target) => {
  target = String(target || '').trim(); if (!target) return;
  const r = await api(`/series/${sid()}/new-terms/${id}/accept`, { json: { target, apply: true } });
  toast(`Đã chốt cách gọi “${r.term.source}” → “${target}”${r.replaced ? `, sửa ${r.replaced} chỗ trong các chương đã dịch` : ''}.`);
  await ntRefresh();
});
const ntDismiss = guard(async (id) => {
  await api(`/series/${sid()}/new-terms/${id}/dismiss`, { method: 'POST' });
  await ntRefresh();
});

// ---------- tab cài đặt ----------
function contextModeHtml(s) {
  const opt = (v, title, body) => `<label class="mode-opt${s.context_mode === v ? ' on' : ''}">
      <input type="radio" name="s-context_mode" value="${v}" ${s.context_mode === v ? 'checked' : ''} onchange="pickContextMode(this)">
      <span><b class="mode-title">${title}</b><small>${body}</small></span></label>`;
  return `<div class="card"><h3 style="margin-top:0">Cách dịch</h3>
    <div class="mode-grid">
      ${opt('story', 'Theo mạch truyện (khuyến nghị)', 'Theo sát các chương đã dịch trước: giới tính, mô tả, xưng hô của nhân vật có mặt lấy từ <a href="#" onclick="setTab(\'characters\');return false">danh sách Nhân vật</a>, kèm tóm tắt và đoạn trích chương liền trước. Thuật ngữ hướng dẫn cách gọi; đại từ và câu văn được chọn theo ngữ cảnh.')}
      ${opt('prompt', 'Theo prompt', 'Tự viết văn phong, bối cảnh, quy tắc xưng hô cho bộ truyện. Chọn mục này để hiện khung nhập prompt.')}
    </div>
    <label class="check"><input type="checkbox" id="s-detect_new_terms" ${s.detect_new_terms ? 'checked' : ''}> Báo từ mới xuất hiện lần đầu (nhân vật, danh xưng, nghề nghiệp, địa danh, chiêu thức, chủng tộc…) kèm 2–3 phương án dịch, ưu tiên Hán Việt (thêm 1 lượt gọi/chương)</label>
    <label class="check"><input type="checkbox" id="s-auto_repair_terms" ${s.auto_repair_terms !== false ? 'checked' : ''}> Sau khi dịch, dùng AI đọc ngữ cảnh các đoạn cần xem lại; giữ câu đúng và chỉ sửa lỗi có dẫn chứng (có dùng thêm API)</label>
    <label class="check"><input type="checkbox" id="s-track_characters" ${s.track_characters ? 'checked' : ''}> Tự thêm nhân vật mới kèm mô tả ngắn vào <a href="#" onclick="setTab('characters');return false">danh sách Nhân vật</a> khi dịch (chung lượt gọi báo từ mới, không thêm request)</label></div>`;
}
function pickContextMode(el) {
  $$('.mode-opt').forEach((x) => x.classList.toggle('on', x.contains(el)));
  const card = $('#prompt-card'); if (card) card.hidden = el.value !== 'prompt';
}

function storyInfoHtml(){
  const s=S.cur;S.settingsDirty=false;
  return `<div id="settings-form" class="story-info-form" oninput="settingsDirty(true)" onchange="settingsDirty(true)"><section class="card"><h3>Thông tin truyện</h3><label for="s-title">Tên bộ truyện</label><input id="s-title" value="${esc(s.title)}" maxlength="500"><label for="s-genre">Thể loại</label><input id="s-genre" value="${esc(s.genre||'')}"><label for="s-description">Giới thiệu truyện <small>Công khai cho người đọc; tách riêng khỏi chỉ dẫn dịch</small></label><textarea id="s-description" rows="7" maxlength="20000">${esc(s.description||'')}</textarea><button type="button" id="suggest-description" onclick="suggestDescription()">Gợi ý giới thiệu bằng AI</button><p class="hint">Tối đa 3 chương đầu, 1 lượt gọi (retry có thể thêm). Kiểm tra rồi Lưu thông tin mới áp dụng.</p></section><section class="card"><h3>Khu ${sectionName(seriesKind(s))}</h3><button id="change-series-type" onclick="changeSeriesType()" ${S.chapters.length||jobActive()?'disabled':''}>Chuyển sang khu Manga</button><p class="hint">Chỉ đổi khu khi bộ chưa có chương và không có tác vụ chạy.</p></section></div>${coverHtml()}<div class="save-bar" id="settings-save" role="region" aria-label="Lưu thông tin truyện"><span id="settings-state" class="save-state" role="status">Mọi thay đổi đã được lưu</span><button class="primary" onclick="saveStoryInfo()">Lưu thông tin</button></div>`;
}
const saveStoryInfo=guard(async()=>{
  if(!canManage()||S.cur.content_type==='manga'||S.tab!=='info')return;
  const title=$('#s-title').value.trim();if(!title)return toast('Nhập tên bộ truyện.',true);
  S.cur=await api(`/series/${sid()}`,{method:'PUT',json:{...S.cur,title,genre:$('#s-genre').value.trim(),description:$('#s-description').value}});S.settingsDirty=false;await loadSeries();render();desktopOfflineSync([sid()]);toast('Đã lưu thông tin truyện');
});
function settingsHtml() {
  const s = S.cur;
  S.settingsDirty = false;
  const area = (id, label, hint, ph, rows = 4) => `<label>${label}<small>${hint}</small></label>
    <textarea id="s-${id}" rows="${rows}" placeholder="${esc(ph)}">${esc(s[id])}</textarea>`;
  // 1 form duy nhất, 1 nút Lưu dính ở đáy; phần ít khi chỉnh gập vào "Nâng cao"
  const html=`<div id="settings-form" oninput="settingsDirty(true)" onchange="settingsDirty(true)"><div class="card"><h3>Khu ${sectionName(seriesKind(s))}</h3><button id="change-series-type" onclick="changeSeriesType()" ${S.chapters.length||jobActive()?'disabled':''}>Chuyển sang khu ${sectionName(seriesKind(s)==='manga'?'novel':'manga')}</button><p class="hint">${S.chapters.length?'Bộ đã có chương nên không thể đổi khu, để giữ đúng dữ liệu.':'Chỉ đổi khu khi bộ chưa có chương và không có tác vụ chạy.'}</p></div>${contextModeHtml(s)}<div class="card"><h3 style="margin-top:0">Thông tin & mô hình</h3>
    <div class="grid2">
      <div><label>Tên bộ truyện</label><input id="s-title" value="${esc(s.title)}"></div>
      <div><label>Thể loại</label><input id="s-genre" value="${esc(s.genre)}"></div>
      <div><label>Provider</label><select id="s-provider" onchange="syncModels('s', true)">${providerOptions(s.provider)}</select></div>
      <div><label>Model</label><input id="s-model" list="s-models" value="${esc(s.model)}"><datalist id="s-models"></datalist></div>
      <div><label>Ngôn ngữ gốc</label><select id="s-source_lang">${Object.entries(S.meta.languages).map(([k, v]) => `<option value="${k}" ${k === s.source_lang ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select></div>
    </div>
    <label for="s-description">Giới thiệu truyện <small>Hiển thị cho người đọc; không gửi làm chỉ dẫn dịch cho AI</small></label><textarea id="s-description" rows="5" maxlength="20000">${esc(s.description||'')}</textarea>
    <button type="button" id="suggest-description" onclick="suggestDescription()">Gợi ý giới thiệu bằng AI</button><p class="hint">Lấy bản dịch của tối đa 3 chương đầu, 1 lượt gọi. Bạn sửa và bấm Lưu cài đặt mới áp dụng.</p>
    <details class="advanced"${S.settingsAdv ? ' open' : ''} ontoggle="S.settingsAdv = this.open"><summary>Nâng cao <small>model dự phòng, temperature, cỡ nhóm đoạn, ngữ cảnh, tóm tắt</small></summary>
    <div class="grid2">
      <div><label>Model dự phòng <small>dùng khi mọi key của model chính hết hạn mức</small></label><select id="s-fb-provider" onchange="syncFallback(true)">
        <option value="" ${s.fallback_provider ? '' : 'selected'}>Không dùng</option>${providerOptions(s.fallback_provider)}</select></div>
      <div><label>Tên model dự phòng</label><input id="s-fb-model" list="s-fb-models" value="${esc(s.fallback_model || '')}" ${s.fallback_provider ? '' : 'disabled'}><datalist id="s-fb-models"></datalist></div>
      <div><label>Temperature <small>thấp = bám sát, cao = thoáng hơn</small></label><input id="s-temperature" type="number" step="0.1" min="0" max="2" value="${s.temperature}"></div>
      <div><label>Cỡ nhóm đoạn (ký tự) <small>trống = mặc định theo ngôn ngữ (${S.meta.default_chunk_chars[s.source_lang]})</small></label><input id="s-chunk_chars" type="number" min="200" step="100" value="${s.chunk_chars ?? ''}"></div>
      <div><label>Số chương trước đưa vào ngữ cảnh</label><input id="s-summary_window" type="number" min="0" max="10" value="${s.summary_window}"></div>
    </div>
    <label class="check"><input type="checkbox" id="s-use_summary" ${s.use_summary ? 'checked' : ''}> Tự tóm tắt mỗi chương sau khi dịch để làm ngữ cảnh cho chương kế tiếp (tốn thêm 1 lượt gọi/chương)</label>
    <p class="hint">Nhiều API key: ghi trong file .env, ví dụ <code>GEMINI_API_KEYS=key1,key2,key3</code>. Key đang dùng hết hạn mức thì app tự chuyển sang key kế tiếp; hết cả thì dùng model dự phòng ở trên.</p>
    </details></div>
    <div class="card" id="prompt-card" ${s.context_mode === 'prompt' ? '' : 'hidden'}><h3 style="margin-top:0">Prompt riêng của bộ truyện</h3>
    ${area('style_prompt', 'Văn phong', 'giọng văn, mức độ trang trọng, từ ngữ nên/không nên dùng', 'Ví dụ: Văn phong tiên hiệp cổ trang, trang trọng. Ưu tiên từ Hán Việt cho tu luyện, công pháp. Lời thoại nhân vật chính ngắn gọn, lạnh lùng.', 5)}
    ${area('context_notes', 'Bối cảnh / cốt truyện', 'thế giới, hệ thống sức mạnh, nhân vật chính, mốc truyện quan trọng', 'Ví dụ: Thế giới tu tiên với 9 cảnh giới. Nhân vật chính Tiêu Viêm là thiên tài sa sút, được Dược Lão chỉ dạy...', 6)}
    ${area('address_rules', 'Quy tắc xưng hô', 'cách các nhân vật gọi nhau, honorific -san/-kun/senpai, 오빠/형...', 'Ví dụ: Giữ nguyên -san, -kun, senpai. Tiêu Viêm tự xưng "ta", gọi trưởng lão là "ngài". Hai nữ chính gọi nhau là "tỷ"/"muội".', 4)}
    ${area('extra_rules', 'Quy tắc khác', 'bất cứ điều gì muốn mô hình luôn tuân theo', 'Ví dụ: Không dịch tên kỹ năng viết hoa, giữ nguyên tiếng Anh. Âm thanh tượng thanh dịch sang từ tượng thanh tiếng Việt. Không thêm chú thích của dịch giả.', 4)}
    </div></div>
    <div class="save-bar" id="settings-save" role="region" aria-label="Lưu cài đặt">
      <span id="settings-state" class="save-state" role="status">Mọi thay đổi đã được lưu</span>
      <button class="primary" onclick="saveSettings()">Lưu cài đặt</button></div>
    <details class="card danger-zone"><summary>Vùng nguy hiểm</summary>
      <p class="hint">Xóa bộ truyện cùng toàn bộ chương, thuật ngữ, nhân vật và đồ thị. Phải xác nhận 2 lần, nút xóa mở sau 5 giây;
        bộ truyện vào <button class="link" onclick="openTrash()">Thùng rác</button> và khôi phục được trong 30 ngày.</p>
      <button class="ghost danger" onclick="deleteSeries()">Xóa bộ truyện này…</button></details>`;
  if(s.content_type==='manga')return (window.Manga?Manga.settingsHtml():'')+html;
  const template=document.createElement('template');template.innerHTML=html;const form=template.content;
  form.querySelector('#settings-form>.card').remove();
  for(const id of ['s-title','s-genre'])form.querySelector('#'+id).parentElement.remove();
  form.querySelector('label[for=s-description]').remove();form.querySelector('#s-description').remove();
  const suggestion=form.querySelector('#suggest-description');suggestion.nextElementSibling.remove();suggestion.remove();
  form.querySelector('#s-provider').closest('.card').querySelector('h3').textContent='Mô hình dịch';
  return template.innerHTML;
}
function settingsDirty(on) {
  S.settingsDirty = on;
  const bar = $('#settings-save'), st = $('#settings-state'); if (!bar || !st) return;
  bar.classList.toggle('dirty', on);
  st.textContent = on ? 'Có thay đổi chưa lưu' : 'Mọi thay đổi đã được lưu';
}

const changeSeriesType=guard(async()=>{
  if(!canManage()||S.chapters.length||jobActive())return;
  if(!(await confirmLeave()))return;
  const target=seriesKind(S.cur)==='manga'?'novel':'manga';
  const id=sid();
  if(!confirm(`Chuyển bộ chưa có chương này sang khu ${sectionName(target)}?`))return;
  const cfg=await api(`/series/${id}`);cfg.content_type=target;
  const saved=await api(`/series/${id}`,{method:'PUT',json:cfg});await loadSeries();
  if(S.cur?.id===id){S.cur=saved;S.settingsDirty=false;S.section=target;S.libraryQuery='';S.libraryFilter='all';rememberSection();await refreshCurrent();render();}
  await desktopOfflineSync([id]);toast(`Đã chuyển sang khu ${sectionName(target)}.`);
});

const saveSettings = guard(async () => {
  const g = (k) => $('#s-' + k)?.value??S.cur[k];
  const body = {
    ...S.cur,
    title: g('title').trim(), genre: g('genre').trim(), source_lang: g('source_lang'),
    description:g('description'),
    provider: g('provider'), model: g('model').trim(), temperature: +g('temperature'),
    fallback_provider: g('fb-provider'), fallback_model: g('fb-provider') ? g('fb-model').trim() : '',
    chunk_chars: g('chunk_chars') === '' ? null : +g('chunk_chars'),
    summary_window: +g('summary_window'), use_summary: $('#s-use_summary').checked,
    context_mode: ($('input[name="s-context_mode"]:checked') || {}).value || 'story', track_characters: $('#s-track_characters').checked,
    detect_new_terms: $('#s-detect_new_terms').checked,
    auto_repair_terms: $('#s-auto_repair_terms').checked,
    style_prompt: g('style_prompt'), context_notes: g('context_notes'),
    address_rules: g('address_rules'), extra_rules: g('extra_rules'),
  };
  S.cur = await api(`/series/${sid()}`, { method: 'PUT', json: body });
  await loadSeries();
  render();
  toast('Đã lưu cài đặt');
});
const suggestDescription=guard(async()=>{
  if(!canManage()||!confirm('Gợi ý giới thiệu từ bản dịch tối đa 3 chương đầu: 1 lượt gọi AI (retry của provider có thể tính thêm). Chưa tự lưu. Tiếp tục?'))return;
  const id=sid(),button=$('#suggest-description');button.disabled=true;
  try{const result=await api(`/series/${id}/description-preview`,{json:{confirmed:true}});if(S.cur&&sid()===id&&$('#s-description')){$('#s-description').value=result.description;settingsDirty(true);toast('Đã điền gợi ý. Hãy kiểm tra rồi lưu.');}}
  finally{if(button.isConnected)button.disabled=false;}
});

// ---------- xác nhận nhiều lớp cho thao tác xóa: hỏi lần 1 → hỏi lần 2 → nút xóa chỉ bấm được sau vài giây ----------
// steps: [{ title, body (HTML đã escape), next, wait? }]; bước cuối có wait = số giây khóa nút. Esc / Hủy = không làm gì.
function dangerConfirm(steps) {
  return new Promise((resolve) => {
    let dlg = $('#danger-dlg');
    if (!dlg) {
      document.body.insertAdjacentHTML('beforeend', '<dialog id="danger-dlg" class="leave-dlg danger-dlg" aria-labelledby="danger-t" aria-describedby="danger-b"></dialog>');
      dlg = $('#danger-dlg');
    }
    let i = 0, timer = null;
    const finish = (v) => { clearInterval(timer); dlg.oncancel = null; if (dlg.open) dlg.close(); resolve(v); };
    const paint = () => {
      clearInterval(timer);
      const st = steps[i], last = i === steps.length - 1;
      let left = last ? (st.wait || 0) : 0;
      dlg.innerHTML = `<p class="danger-step">Bước ${i + 1}/${steps.length}</p>
        <h3 id="danger-t">${st.title}</h3><div id="danger-b" class="danger-body">${st.body}</div>
        <div class="row-flex leave-acts"><button class="ghost" value="cancel">Hủy</button>
          <button class="${last ? 'danger-solid' : 'danger-next'}" value="next" ${left ? 'disabled' : ''}>${st.next}${left ? ` (${left})` : ''}</button></div>`;
      const [cancel, next] = $$('button', dlg);
      cancel.onclick = () => finish(false);
      next.onclick = () => { if (next.disabled) return; if (last) finish(true); else { i += 1; paint(); } };
      cancel.focus();   // mặc định đứng ở nút Hủy: lỡ nhấn Enter cũng không xóa
      if (left) {
        timer = setInterval(() => {
          left -= 1;
          if (left > 0) next.textContent = `${st.next} (${left})`;
          else { clearInterval(timer); next.disabled = false; next.textContent = st.next; }
        }, 1000);
      }
    };
    dlg.oncancel = (e) => { e.preventDefault(); finish(false); };   // phím Esc
    paint();
    dlg.showModal();
  });
}

const deleteSeries = guard(async () => {
  if (jobActive()) throw new Error('Đang có tác vụ chạy cho bộ này. Dừng tác vụ trước khi xóa.');
  const s = S.cur, t = esc(s.title);
  const ok = await dangerConfirm([
    { title: `Xóa bộ truyện “${t}”?`, next: 'Tiếp tục',
      body: '<p>Bộ truyện sẽ biến mất khỏi thư viện, khu Đọc và khu Dịch.</p>' },
    { title: 'Bạn chắc chắn muốn xóa?', next: 'Vẫn muốn xóa',
      body: `<p>Sẽ xóa <b>${S.chapters.length} chương</b>, <b>${S.glossary.length} thuật ngữ</b>, nhân vật, đồ thị truyện, ảnh bìa và tiến độ đọc của “${t}”.</p>
        <p>Bộ truyện được chuyển vào <b>Thùng rác</b> và khôi phục được trong 30 ngày.</p>` },
    { title: 'Bước cuối: xác nhận xóa', next: 'Xóa bộ truyện', wait: 5,
      body: `<p>Đọc lại tên bộ truyện: <b>“${t}”</b>. Nút xóa sẽ mở sau 5 giây.</p>` },
  ]);
  if (!ok) return;
  const r = await api(`/series/${sid()}`, { method: 'DELETE' });
  S.settingsDirty = false;
  S.cur = null; S.view = 'home'; await loadSeries(); render(); toTop();
  showUndoDelete(r.trash_id, s.title);
});

// thanh "Khôi phục" ngay sau khi xóa (ẩn sau 30 giây; vẫn khôi phục được trong trang Thùng rác)
let undoTimer;
function showUndoDelete(tid, title) {
  $('#undo-bar')?.remove(); clearTimeout(undoTimer);
  document.body.insertAdjacentHTML('beforeend', `<div id="undo-bar" class="shell-update undo-bar" role="status">
    <span>Đã chuyển “${esc(title)}” vào Thùng rác.</span>
    <button class="primary small" onclick="restoreTrash('${esc(tid)}')">Khôi phục</button>
    <button class="ghost small" onclick="openTrash()">Thùng rác</button>
    <button class="ghost small icon" aria-label="Đóng" onclick="this.parentElement.remove()">${ic('close')}</button></div>`);
  undoTimer = setTimeout(() => $('#undo-bar')?.remove(), 30000);
}

const restoreTrash = guard(async (tid) => {
  const cfg = await api(`/trash/${encodeURIComponent(tid)}/restore`, { method: 'POST' });
  $('#undo-bar')?.remove();
  await loadSeries();
  toast(`Đã khôi phục “${cfg.title}”`);
  await openSeries(cfg.id);
});
const purgeTrash = guard(async (tid) => {
  const it = (S.trash || []).find((x) => x.id === tid); if (!it) return;
  const t = esc(it.title);
  const ok = await dangerConfirm([
    { title: `Xóa vĩnh viễn “${t}”?`, next: 'Tiếp tục', body: '<p>Sau bước này bộ truyện <b>không khôi phục được nữa</b>.</p>' },
    { title: 'Bước cuối: xóa vĩnh viễn', next: 'Xóa vĩnh viễn', wait: 5,
      body: `<p>${it.chapters} chương của “${t}” sẽ bị xóa hẳn khỏi máy. Nút xóa sẽ mở sau 5 giây.</p>` },
  ]);
  if (!ok) return;
  await api(`/trash/${encodeURIComponent(tid)}`, { method: 'DELETE' });
  S.trash = await api('/trash'); renderMain();
  toast('Đã xóa vĩnh viễn');
});
const openTrash = guard(async () => {
  if (!canManage()) { toast('Thùng rác chỉ mở được ở khu Dịch trên máy tính.'); return; }
  if (!(await confirmLeave())) return;
  stopPolling(); hideToc();
  S.trash = await api('/trash');
  S.view = 'trash'; S.cur = null; S.chapter = null;
  render(); toTop();
});
function trashHtml() {
  const list = S.trash || [];
  return `<div class="studio-context"><button class="link" onclick="goHome()">${ic('left')} Xưởng dịch</button><span>Thùng rác</span></div>
    <header class="top"><h2>Thùng rác</h2><span class="muted">Bộ truyện đã xóa được giữ 30 ngày, sau đó tự xóa hẳn.</span></header>
    ${list.length ? `<ul class="trash-list">${list.map((it) => `<li class="card trash-item">
      <div><b>${esc(it.title)}</b>
        <small>${it.chapters} chương · xóa ${timeAgo(Date.parse(it.deleted_at))} · còn ${it.days_left} ngày trước khi tự xóa hẳn</small></div>
      <span class="trash-acts"><button class="primary" onclick="restoreTrash('${esc(it.id)}')">Khôi phục</button>
        <button class="ghost danger" onclick="purgeTrash('${esc(it.id)}')">Xóa vĩnh viễn…</button></span></li>`).join('')}</ul>`
      : '<p class="muted">Thùng rác trống.</p>'}`;
}
// dòng nhắc thùng rác ở trang chủ khu Dịch (chỉ hiện khi có bộ đã xóa)
function trashStrip() {
  const home = $('#main .home');
  if (!home || !canManage()) { $('#trash-strip')?.remove(); return; }
  api('/trash').then((list) => {
    S.trash = list;
    let el = $('#trash-strip');
    if (!list.length || S.view !== 'home' || !canManage()) { el?.remove(); return; }
    if (!el) { home.insertAdjacentHTML('beforeend', '<div id="trash-strip" class="trash-strip"></div>'); el = $('#trash-strip'); }
    el.innerHTML = `<span>Thùng rác có <b>${list.length}</b> bộ truyện đã xóa trong 30 ngày qua.</span>
      <button class="link" onclick="openTrash()">Xem và khôi phục</button>`;
  }).catch(() => {});
}

// ---------- tab thuật ngữ ----------
S.warningReview = null;
S.contextCandidates = null;
let warningReviewLoading = null;
let warningReviewRevision = 0;
S.warningFilter = '';
function warningTabLabel() {
  const count = S.warningReview === null ? S.chapters.reduce((n,c) => n + (c.warnings || 0), 0)
    : S.warningReview.reduce((n,c) => n + c.warnings.length, 0);
  return `Cảnh báo${count ? ` <span class="tab-badge" title="${count} cảnh báo cần xem">${count}</span>` : ''}`;
}
function warningsHtml() {
  return `${TranslationReview.panel()}<div id="warning-review">${warningReviewHtml()}</div>${correctionRulesHtml()}`;
}
function warningRowsHtml() {
  const filter = S.warningFilter.trim().toLocaleLowerCase('vi-VN');
  const rows = (S.warningReview || []).filter(c => !filter || `${c.number} ${c.title} ${c.warnings.join(' ')}`.toLocaleLowerCase('vi-VN').includes(filter));
  return rows.map(c => {
    const fixable = c.warnings.some(w => w.includes(': lỗi theo ngữ cảnh — ')) || (S.contextCandidates || []).some(x => x.id === c.id);
    const notice = c.warnings.some(w => !w.includes(': lỗi theo ngữ cảnh — '));
    return `<details class="warning-chapter" ${filter ? 'open' : ''}><summary>Chương ${c.number} · ${c.warnings.length} cảnh báo · ${esc(c.title)}</summary>
      <div class="row-flex"><button class="small" ${jobActive() || !fixable ? 'disabled' : ''} onclick="repairReviewedTerms('${esc(c.id)}')">AI đọc lại ngữ cảnh chương này</button>
        <button class="small ghost" onclick="editWarningParagraph('${esc(c.id)}', 0)">Mở chương để sửa</button>
        ${notice ? `<button class="small ghost" onclick="dismissWarnings('${esc(c.id)}')" title="Bỏ các dòng thông báo (chưa kiểm tra được, đoạn trống…) của chương này. Lỗi theo ngữ cảnh đã xác nhận vẫn giữ">Bỏ qua thông báo</button>` : ''}</div>
      <ul>${c.warnings.map(w => {
        const m = /^Đoạn (\d+):\s*(.*)$/.exec(w);
        return `<li>${m ? `<button class="link" onclick="editWarningParagraph('${esc(c.id)}', ${+m[1]})">Đoạn ${m[1]}</button> ${esc(m[2])}` : esc(w)}</li>`;
      }).join('')}</ul></details>`;
  }).join('') || `<p>${S.warningReview?.length && filter ? 'Không có cảnh báo khớp với tìm kiếm.' : 'Không còn cảnh báo lỗi đã được xác nhận.'}</p>`;
}
function contextCandidatesHtml() {
  const list = S.contextCandidates || [];
  if (!list.length) return '';
  const total = list.reduce((n,c) => n+c.paragraphs.length,0), unsure = list.reduce((n,c) => n+c.uncertain,0);
  return `<section class="context-candidates" id="context-candidates"><h4>${total} đoạn cần đọc ngữ cảnh · ${list.length} chương</h4>
    <p class="hint">Đây chưa phải lỗi. Thiếu đúng chuỗi tên có thể do dùng đại từ, lược chủ ngữ hoặc diễn đạt tương đương. AI sẽ đọc đoạn trước/sau, chỉ sửa khi xác định được sai nghĩa hoặc nhầm người.${unsure ? ` Có ${unsure} đoạn chưa đủ cơ sở kết luận, bản dịch vẫn được giữ.` : ''}</p>
    <details><summary>Xem các chương cần đọc lại</summary>${list.map(c => `<div class="context-candidate"><b>Chương ${c.number} · ${esc(c.title)}</b><p class="hint">${c.paragraphs.length} đoạn: ${c.paragraphs.map(i => `<button class="link" onclick="editWarningParagraph('${esc(c.id)}',${i})">${i}</button>`).join(', ')}</p>${(c.notes || []).map(n => `<p class="hint">Đoạn ${n.paragraph}: ${esc(n.reason)}</p>`).join('')}<button class="small" ${jobActive() ? 'disabled' : ''} onclick="repairReviewedTerms('${esc(c.id)}')">AI kiểm tra các đoạn này</button></div>`).join('')}</details></section>`;
}
function warningReviewHtml() {
  if (S.warningReview === null || S.contextCandidates === null) {
    if (warningReviewLoading !== `${sid()}:${warningReviewRevision}`) loadWarningReview();
    return '<p class="hint" role="status">Đang kiểm tra cảnh báo các chương… Với bộ truyện dài, bước này có thể mất vài chục giây.</p>';
  }
  const rows = S.warningReview;
  const fixable = new Set([...rows.filter(c => c.warnings.some(w => w.includes(': lỗi theo ngữ cảnh — '))).map(c=>c.id),...(S.contextCandidates || []).map(c=>c.id)]);
  const count = rows.reduce((n, c) => n + c.warnings.length, 0);
  const result = S.job && S.job.series_id === S.cur.id && S.job.repair_only && S.job.status === 'done' && S.job.term_issues_before !== undefined ? S.job : null;
  return `<section class="card"><h3>Cảnh báo bản dịch (${count})</h3>
    ${result ? `<p role="status">Đã đọc ${result.context_reviewed || 0} đoạn: giữ nguyên ${result.context_kept || 0} đoạn đúng, sửa ${result.term_issues_fixed || 0} lỗi có dẫn chứng; ${result.context_uncertain || 0} đoạn chưa đủ cơ sở kết luận.</p>${result.context_failed ? `<p class="warn" role="status">${result.context_failed} đoạn chưa kiểm tra được vì AI trả kết quả không hợp lệ sau khi thử lại. Bản dịch được giữ nguyên; các đoạn này vẫn nằm trong danh sách để kiểm tra tiếp.</p>` : ''}` : ''}
    <p class="hint">Chỉ báo lỗi có kết luận từ việc đọc ngữ cảnh. Không ép lặp tên hoặc chèn thuật ngữ để đạt số đếm. Nút AI dùng API của bộ truyện; bấm số đoạn để sửa tay.</p>
    <div class="row-flex">${fixable.size ? `<button class="primary" ${jobActive() ? 'disabled' : ''} onclick="repairReviewedTerms()">AI đọc ngữ cảnh và sửa lỗi · ${fixable.size} chương</button>` : ''}
      <button class="ghost" onclick="reloadWarnings()" title="Đọc lại cảnh báo từ các chương (không gọi AI). Muốn AI đọc lại ngữ cảnh thì dùng nút AI ở trên hoặc trong từng chương">Làm mới danh sách</button></div>
    ${contextCandidatesHtml()}
    <label class="warning-search" for="warning-search">Tìm cảnh báo<input id="warning-search" placeholder="Số chương, tên chương hoặc thuật ngữ…" value="${esc(S.warningFilter)}" oninput="S.warningFilter=this.value;$('#warning-list').innerHTML=warningRowsHtml()"></label>
    <div id="warning-list">${warningRowsHtml()}</div></section>`;
}
const loadWarningReview = guard(async () => {
  if (!S.cur) return;
  const id = sid(), revision = warningReviewRevision, key = `${id}:${revision}`;
  if (warningReviewLoading === key) return;
  warningReviewLoading = key;
  try {
    const response = await api(`/series/${id}/warnings?include_candidates=true`);
    if (!S.cur || sid() !== id || warningReviewRevision !== revision) return;
    S.warningReview = response.chapters;
    S.contextCandidates = response.candidates;
    const panel = $('#warning-review'); if (panel) panel.innerHTML = warningReviewHtml();
    const tab = $('.tabs [data-tab="warnings"]'); if (tab) tab.innerHTML = warningTabLabel();
  } catch (e) {
    const panel = $('#warning-review');
    if (S.cur && sid() === id && warningReviewRevision === revision && panel) panel.innerHTML = `<p class="warn">${esc(e.message)}</p><button onclick="loadWarningReview()">Thử lại</button>`;
  } finally { if (warningReviewLoading === key) warningReviewLoading = null; }
});
const openWarningReview = guard(async () => {
  if (S.readerOnly) throw new Error('Khu vực sửa thuật ngữ chỉ dùng khi kết nối server trên máy tính.');
  if (!(await confirmLeave())) return;
  if (S.pendingSave) await S.pendingSave;
  S.workspace = 'translate'; rememberWorkspace();
  S.chapter = null; S.tab = 'warnings'; S.warningReview = null;
  await refreshCurrent();
  render(); toTop();
});
const editWarningParagraph = guard(async (cid, i) => {
  await openChapter(cid);
  if (S.chapter && S.chapter.id === cid) gotoPara(i || 1);
});
function reloadWarnings() { warningReviewRevision++; S.warningReview = null; S.contextCandidates = null; const p = $('#warning-review'); if (p) p.innerHTML = warningReviewHtml(); }
const dismissWarnings = guard(async (cid) => {
  const r = await api(`/series/${sid()}/chapters/${cid}/warnings/dismiss`, { method: 'POST' });
  toast(r.warnings.length ? `Đã bỏ các thông báo; còn ${r.warnings.length} lỗi theo ngữ cảnh cần sửa.` : 'Đã bỏ cảnh báo của chương này.');
  reloadWarnings();
});
const repairReviewedTerms = guard(async (cid = '', proposeOnly = false) => {
  const ids = cid ? [cid] : [...new Set([...(S.warningReview || []).filter(c => c.warnings.some(w => w.includes(': lỗi theo ngữ cảnh — '))).map(c => c.id),...(S.contextCandidates || []).map(c => c.id)])];
  if (!ids.length || jobActive() || S.applyingRules) return;
  S.ruleApplyResult = null;
  S.job = await api(`/series/${sid()}/translate`, { json: { chapter_ids: ids, repair_only: !proposeOnly, propose_only: proposeOnly } });
  startPolling(); render();
});
function correctionApplyResultHtml() {
  const r = S.ruleApplyResult;
  if (!r || r.series_id !== S.cur.id) return '';
  return `<div class="card correction-result" role="status" aria-live="polite">
    <h3>Kết quả áp dụng quy tắc</h3>
    <p>${r.paragraphs ? `Đã sửa và lưu <b>${r.paragraphs} đoạn trong ${r.chapters} chương</b>.` : '<b>Không có chỗ nào còn khớp để thay theo cách viết đã lưu.</b>'}
      Hiện có <b>${r.warnings_remaining} lỗi đã được xác nhận</b>. Những đoạn vừa thay đổi cần được kiểm tra lại theo ngữ cảnh.</p>
    ${r.warnings_remaining ? '<p class="hint">Các lỗi còn lại cần đọc lại ngữ cảnh. Nút bên dưới dùng AI để kiểm tra nghĩa và chỉ sửa lỗi có dẫn chứng.</p><button class="primary" onclick="repairReviewedTerms()" ' + (jobActive() ? 'disabled' : '') + '>AI đọc lại ngữ cảnh</button>' : ''}
    ${r.blocked_rules?.length ? `<p class="warn">${r.blocked_rules.length} quy tắc được bỏ qua để tránh đổi nhầm tên hoặc đại từ. Xem lý do trong danh sách quy tắc đã duyệt.</p>` : ''}
  </div>`;
}
function correctionRulesHtml() {
  const rules = S.termCorrections || [], pending = rules.filter(r => r.status === 'pending');
  const approved = rules.filter(r => r.status === 'approved');
  const isActive = r => !r.blocked_reason && S.glossary.some(g => g.source === r.source && g.target === r.target && g.locked && (g.variants || []).includes(r.variant));
  return `${correctionApplyResultHtml()}<section class="card" id="correction-rules"><h3>Cách viết đã ghi nhớ</h3>
    <p class="hint">Đây là bộ nhớ biên tập, không phải danh sách lỗi. Khi dịch mới, AI chỉ tham khảo các cách viết theo ngữ cảnh; app không tự thay vào câu sau khi dịch. Các nút bên dưới là thao tác thay thế thủ công theo lựa chọn của bạn.</p>
    ${pending.length ? `<p><b>${pending.length} đề xuất chờ duyệt</b> · Chọn những cách sửa bạn đồng ý.</p>
      <label class="check"><input type="checkbox" onchange="$$('.correction-select').forEach(x => x.checked = this.checked);clearCorrectionPreview()"> Chọn tất cả đề xuất</label>
      <div class="row-flex correction-actions"><button class="primary correction-apply" disabled onclick="reviewCorrectionRules(true)">Sửa và ghi nhớ mục đã chọn (0)</button>
        <button ${jobActive() ? 'disabled' : ''} onclick="previewCorrectionRules()">Xem trước (tùy chọn)</button>
        <button class="ghost" ${jobActive() ? 'disabled' : ''} onclick="reviewCorrectionRules(false)">Bỏ mục đã chọn</button></div>
      ${pending.map(r => `<div class="warning-chapter"><label class="check"><input class="correction-select" type="checkbox" value="${esc(r.id)}" onchange="clearCorrectionPreview()">
        <b>${esc(r.variant)} → ${esc(r.target)}</b> <span class="hint">(từ gốc: ${esc(r.source)})</span></label>
        ${(r.examples || []).slice(0, 1).map(e => `<details><summary>Ví dụ AI đề xuất · chương ${esc(e.cid)}, đoạn ${e.paragraph}</summary>
          <p><b>Gốc:</b> ${esc(e.src)}</p><p><b>Trước:</b> ${esc(e.before)}</p><p><b>AI đề xuất:</b> ${esc(e.after)}</p></details>`).join('')}</div>`).join('')}
      <div class="row-flex"><button class="primary correction-apply" disabled onclick="reviewCorrectionRules(true)">Sửa và ghi nhớ mục đã chọn (0)</button></div>
      <div id="correction-preview" aria-live="polite"></div>` : '<p class="hint">Chưa có đề xuất mới chờ duyệt.</p>'}
    <details><summary>${approved.length} cách viết đã lưu · dùng để tham khảo</summary>
      ${approved.map(r => `<p><b>${esc(r.variant)} → ${esc(r.target)}</b> (${esc(r.source)}) ${isActive(r) ? '' : `<span class="warn">· Không áp dụng: ${esc(r.blocked_reason || 'Thuật ngữ đã đổi hoặc bỏ bắt buộc.')}</span>`}
        <button class="small ghost" ${jobActive() ? 'disabled' : ''} onclick="forgetCorrectionRule('${esc(r.id)}')">Quên quy tắc</button></p>`).join('')}
      ${approved.length ? `<button id="apply-remembered-rules" ${jobActive() || S.applyingRules ? 'disabled' : ''} onclick="applyRememberedRules()">${S.applyingRules ? 'Đang thay thế theo lựa chọn…' : 'Thay thế thủ công theo cách viết đã lưu'}</button>` : ''}</details></section>`;
}
const selectedCorrectionIds = () => $$('.correction-select:checked').map(e => e.value).sort();
function clearCorrectionPreview() {
  S.correctionPreviewIds = null;
  const panel = $('#correction-preview'); if (panel) panel.innerHTML = '';
  const count = selectedCorrectionIds().length;
  $$('.correction-apply').forEach(button => {
    button.textContent = `Sửa và ghi nhớ mục đã chọn (${count})`;
    button.disabled = !count || jobActive() || !!S.correctionsApplying;
  });
}
const previewCorrectionRules = guard(async () => {
  const ids = selectedCorrectionIds();
  if (!ids.length) throw new Error('Chọn ít nhất một đề xuất trước.');
  const r = await api(`/series/${sid()}/corrections/preview`, { json: { ids } });
  if (JSON.stringify(ids) !== JSON.stringify(selectedCorrectionIds())) return;
  S.correctionPreviewIds = ids;
  $('#correction-preview').innerHTML = `<p>Sẽ sửa <b>${r.paragraphs} đoạn trong ${r.chapters} chương</b>. App lưu bản sao trước khi sửa.</p>
    ${r.examples.map(e => `<details><summary>Chương ${esc(e.cid)}, đoạn ${e.paragraph}</summary><p><b>Trước:</b> ${esc(e.before)}</p><p><b>Sau:</b> ${esc(e.after)}</p></details>`).join('')}
    <button class="primary" onclick="reviewCorrectionRules(true)">Duyệt, ghi nhớ và sửa hàng loạt</button>`;
});
const reviewCorrectionRules = guard(async (approve) => {
  const ids = selectedCorrectionIds();
  if (!ids.length) throw new Error('Chọn ít nhất một đề xuất trước.');
  if (S.correctionsApplying || jobActive() || S.applyingRules) return;
  S.correctionsApplying = true;
  $$('#correction-rules button, #correction-rules input').forEach(el => { el.disabled = true; });
  try {
    const r = await api(`/series/${sid()}/corrections/review?approve=${approve}`, { json: { ids, apply: approve } });
    await refreshCurrent();
    if (approve && r.warning_rows) { S.warningReview = r.warning_rows; S.ruleApplyResult = { ...r, series_id: S.cur.id }; }
    renderMain(); renderJobBar();
    desktopOfflineSync();
    toast(approve ? `Đã ghi nhớ ${r.reviewed} quy tắc, sửa và lưu ${r.paragraphs} đoạn trong ${r.chapters} chương.` : 'Đã bỏ các đề xuất đã chọn.');
  } finally {
    S.correctionsApplying = false;
    $$('#correction-rules button, #correction-rules input').forEach(el => { el.disabled = !!jobActive(); });
    clearCorrectionPreview();
  }
});
const forgetCorrectionRule = guard(async (id) => {
  await api(`/series/${sid()}/corrections/${id}`, { method: 'DELETE' });
  await refreshCurrent(); renderMain(); renderJobBar(); toast('Đã quên quy tắc; bản dịch đã sửa vẫn được giữ.');
});
const applyRememberedRules = guard(async () => {
  if (S.applyingRules || S.correctionsApplying || jobActive()) return;
  const id = S.cur.id;
  S.applyingRules = true;
  const button = $('#apply-remembered-rules');
  if (button) { button.disabled = true; button.textContent = 'Đang áp dụng và kiểm tra cảnh báo…'; }
  try {
    const r = await api(`/series/${encodeURIComponent(id)}/corrections/apply`, { method: 'POST' });
    if (S.cur?.id !== id) return;
    await refreshCurrent();
    S.warningReview = r.warning_rows;
    S.ruleApplyResult = { ...r, series_id: id };
    renderMain(); renderJobBar();
    $('.correction-result')?.scrollIntoView({ block: 'center' });
    if (r.paragraphs) desktopOfflineSync([id]);
    toast(`Đã sửa ${r.warnings_fixed} cảnh báo; còn ${r.warnings_remaining}.`);
  } finally {
    S.applyingRules = false;
    const current = $('#apply-remembered-rules');
    if (current) { current.disabled = !!jobActive(); current.textContent = 'Thay thế thủ công theo cách viết đã lưu'; }
  }
});
function glossaryHtml() {
  const kindSel = (v, cls = '') => `<select class="${cls}">${Object.entries(KIND).map(([k, l]) => `<option value="${k}" ${k === v ? 'selected' : ''}>${l}</option>`).join('')}</select>`;
  const f = S.glossFilter.toLowerCase();
  const items = S.glossary.filter((g) => !f || g.source.toLowerCase().includes(f) || g.target.toLowerCase().includes(f));
  const pend = ntPending();
  // thanh công cụ gọn: lọc + 2 nút mở khung thêm; bảng thuật ngữ lên ngay dưới (bộ chưa có thuật ngữ thì mở sẵn khung thêm)
  const addOpen = S.glossAdd ?? !S.glossary.length;
  return `${pend.length ? newTermsHtml(pend, { open: true }) : ''}
    <div class="ch-actions gloss-actions">
      <button class="${addOpen === true ? 'on' : ''}" aria-expanded="${addOpen === true}" aria-controls="g-add" onclick="glossPanel('one')">${ic('plus')}Thêm thuật ngữ</button>
      <button class="${S.glossAdd === 'bulk' ? 'on' : ''}" aria-expanded="${S.glossAdd === 'bulk'}" aria-controls="g-bulk" onclick="glossPanel('bulk')">Thêm hàng loạt</button>
      <input type="search" class="gloss-filter" placeholder="Lọc thuật ngữ…" aria-label="Lọc thuật ngữ" value="${esc(S.glossFilter)}" oninput="S.glossFilter=this.value;filterGlossRows()">
      <span class="muted gloss-count">${S.glossary.length} thuật ngữ</span>
    </div>
    <section id="g-add" class="card" aria-label="Thêm thuật ngữ" ${addOpen === true ? '' : 'hidden'}><div class="grid3">
      <div><label>Từ gốc</label><input id="g-src"></div><div><label>Bản dịch</label><input id="g-tgt"></div>
      <div><label>Loại</label>${kindSel('other').replace('<select', '<select id="g-kind"')}</div>
      <div style="grid-column: span 2"><label>Ghi chú <small>(gửi kèm cho mô hình, ví dụ giới tính, ngữ cảnh dùng)</small></label><input id="g-note"></div>
      <div><label class="check" style="margin-top:34px"><input type="checkbox" id="g-lock"> Dùng làm cách gọi chuẩn theo ngữ cảnh</label></div></div>
      <button class="primary" onclick="addGloss()">Thêm</button></section>
    <section id="g-bulk" class="card" aria-label="Thêm hàng loạt" ${S.glossAdd === 'bulk' ? '' : 'hidden'}>
      <p class="hint" style="margin-top:0">Mỗi dòng: <code>gốc = dịch</code> hoặc <code>gốc = dịch | ghi chú</code>. Dòng bắt đầu bằng # bị bỏ qua. Trùng từ gốc sẽ ghi đè mục cũ.</p>
      <textarea id="gb-text" rows="6" placeholder="萧炎 = Tiêu Viêm | nhân vật chính, nam&#10;斗气 = đấu khí"></textarea>
      <div class="row-flex" style="margin-top:8px"><span>Loại:</span><div style="width:140px">${kindSel('other').replace('<select', '<select id="gb-kind"')}</div>
        <label class="check" style="margin:0"><input type="checkbox" id="gb-lock"> Cách gọi chuẩn</label>
        <button class="primary" onclick="bulkGloss()">Thêm</button></div></section>
    <div class="studio-table-wrap"><table class="gloss-table"><thead><tr><th>Gốc</th><th>Dịch</th><th>Loại</th><th>Ghi chú</th><th title="Cách gọi chuẩn theo ngữ cảnh">🔒</th><th></th></tr></thead>
    <tbody id="g-rows">${items.map(glossRow).join('') || '<tr><td colspan="6" class="muted">Chưa có thuật ngữ.</td></tr>'}</tbody></table></div>
    <p class="hint">Chỉ các mục xuất hiện trong đoạn đang dịch mới được gửi cho mô hình. Sửa trực tiếp trong bảng, tự lưu khi rời ô.</p>`;
}
// 'one' = khung thêm 1 mục, 'bulk' = khung thêm hàng loạt; bấm lại nút đang mở thì đóng
function glossPanel(which) {
  const cur = S.glossAdd ?? (!S.glossary.length ? true : null);
  const curKey = cur === true ? 'one' : cur;
  const next = curKey === which ? null : which;
  S.glossAdd = next === 'one' ? true : (next || false);   // false = người dùng đã đóng, không tự mở lại
  const one = $('#g-add'), bulk = $('#g-bulk');
  if (one) one.hidden = next !== 'one';
  if (bulk) bulk.hidden = next !== 'bulk';
  $$('.gloss-actions [aria-controls]').forEach((b) => {
    const on = (b.getAttribute('aria-controls') === 'g-add' && next === 'one') || (b.getAttribute('aria-controls') === 'g-bulk' && next === 'bulk');
    b.classList.toggle('on', on); b.setAttribute('aria-expanded', String(on));
  });
  if (next) $(next === 'one' ? '#g-src' : '#gb-text')?.focus();
}
function glossRow(g) {
  return `<tr data-id="${esc(g.id)}">
    <td><input class="r-src" value="${esc(g.source)}" onchange="saveGloss('${esc(g.id)}')"></td>
    <td><input class="r-tgt" value="${esc(g.target)}" onchange="saveGloss('${esc(g.id)}')"></td>
    <td><select class="r-kind" onchange="saveGloss('${esc(g.id)}')">${Object.entries(KIND).map(([k, l]) => `<option value="${k}" ${k === g.kind ? 'selected' : ''}>${l}</option>`).join('')}</select></td>
    <td><input class="r-note" value="${esc(g.note)}" onchange="saveGloss('${esc(g.id)}')"></td>
    <td><input type="checkbox" class="r-lock" ${g.locked ? 'checked' : ''} onchange="saveGloss('${esc(g.id)}')"></td>
    <td><button class="small ghost danger" onclick="delGloss('${esc(g.id)}')">Xóa</button></td></tr>`;
}
function filterGlossRows() { const n = $('.gloss-count'); if (n) n.textContent = `${S.glossary.length} thuật ngữ`; $('#g-rows').innerHTML = (S.glossary.filter((g) => {
  const f = S.glossFilter.toLowerCase(); return !f || g.source.toLowerCase().includes(f) || g.target.toLowerCase().includes(f);
}).map(glossRow).join('')) || '<tr><td colspan="6" class="muted">Không có mục nào.</td></tr>'; }

const addGloss = guard(async () => {
  const e = { source: $('#g-src').value.trim(), target: $('#g-tgt').value.trim(), kind: $('#g-kind').value, note: $('#g-note').value.trim(), locked: $('#g-lock').checked };
  if (!e.source || !e.target) throw new Error('Cần nhập cả từ gốc và bản dịch');
  S.glossary = await api(`/series/${sid()}/glossary`, { json: [e] });
  renderMain(); renderJobBar();
});
const bulkGloss = guard(async () => {
  const r = await api(`/series/${sid()}/glossary/bulk`, { json: { text: $('#gb-text').value, kind: $('#gb-kind').value, locked: $('#gb-lock').checked } });
  S.glossary = r.items;
  renderMain(); renderJobBar();
  loadWarningReview();
  toast(`Đã thêm ${r.added} mục` + (r.bad_lines.length ? `. Dòng lỗi định dạng: ${r.bad_lines.join(', ')}` : ''), r.bad_lines.length > 0);
});
const saveGloss = guard(async (id) => {
  const tr = $(`tr[data-id="${id}"]`);
  const body = { source: $('.r-src', tr).value.trim(), target: $('.r-tgt', tr).value.trim(), kind: $('.r-kind', tr).value, note: $('.r-note', tr).value.trim(), locked: $('.r-lock', tr).checked };
  if (!body.source || !body.target) throw new Error('Từ gốc và bản dịch không được để trống');
  const u = await api(`/series/${sid()}/glossary/${id}`, { method: 'PUT', json: body });
  S.glossary = S.glossary.map((g) => (g.id === id ? u : g));
  loadWarningReview();
});
const delGloss = guard(async (id) => {
  await api(`/series/${sid()}/glossary/${id}`, { method: 'DELETE' });
  S.glossary = S.glossary.filter((g) => g.id !== id);
  filterGlossRows();
  loadWarningReview();
});

// ---------- tab học từ bản dịch mẫu ----------
const LEARN_FIELDS = [
  ['style_prompt', 'style', 'Văn phong'],
  ['address_rules', 'address_rules', 'Quy tắc xưng hô'],
  ['context_notes', 'context_notes', 'Bối cảnh / quan hệ nhân vật'],
  ['extra_rules', 'extra_rules', 'Quy tắc khác'],
];

// ---------- học từ bản dịch mẫu: chọn thẳng chương nhóm dịch đã nhập hoặc dán tay ----------
const LEARN_PICK = 4;   // số chương tự chọn: 4 × ~10.000 ký tự vừa giới hạn một lượt gọi
const learnPool = () => {
  const groupOnly = S.chapters.filter((c) => c.vi_only && c.total);
  return groupOnly.length ? groupOnly : S.chapters.filter((c) => c.translated > 0);
};
// "12, 50-52, 186" → id các chương có bản Việt, giữ thứ tự số chương
function learnParse(text) {
  const pool = S.chapters.filter((c) => c.translated > 0), out = new Set();
  for (const part of String(text || '').split(/[,;\s]+/).filter(Boolean)) {
    const m = /^(\d+(?:\.\d+)?)(?:-(\d+(?:\.\d+)?))?$/.exec(part);
    if (!m) continue;
    const a = +m[1], b = m[2] ? +m[2] : a;
    pool.filter((c) => c.number >= Math.min(a, b) && c.number <= Math.max(a, b)).forEach((c) => out.add(c.id));
  }
  return S.chapters.filter((c) => out.has(c.id));
}
const fmtNums = (list) => list.map((c) => c.number).join(', ');
// tự chọn rải rác: chia các chương nhóm dịch thành 4 khúc, mỗi khúc lấy chương dài nhất (tránh trang mục lục / thông báo)
function learnAuto(mode) {
  const pool = learnPool();
  let picks;
  if (mode === 'latest') { const long = pool.filter((c) => c.total >= 20); picks = (long.length >= 3 ? long : pool).slice(-3); }
  else {
    const n = Math.min(LEARN_PICK, pool.length);
    picks = Array.from({ length: n }, (_, i) => pool.slice(Math.floor(i * pool.length / n), Math.floor((i + 1) * pool.length / n))
      .reduce((best, c) => (!best || c.total > best.total ? c : best), null)).filter(Boolean);
  }
  S.learnIn.picks = fmtNums(picks);
  const input = $('#l-picks'); if (input) input.value = S.learnIn.picks;
  learnPicksInfo();
}
function learnPicksInfo() {
  const el = $('#l-picks-info'); if (!el) return;
  const list = learnParse(S.learnIn.picks);
  if (!list.length) { el.innerHTML = S.learnIn.picks.trim() ? '<span class="warn">Không có chương nào có bản Việt khớp số đã nhập.</span>' : ''; return; }
  const per = Math.floor(LEARN_MAX / Math.min(list.length, 12)).toLocaleString('vi-VN');
  const paired = list.filter((c) => !c.vi_only).length;
  el.innerHTML = `${list.length} chương: ${list.slice(0, 12).map((c) => esc(chLabel(c))).join(' · ')}`
    + `<br>Mỗi chương lấy khoảng ${per} ký tự liền mạch có nhiều lời thoại nhất.`
    + (paired ? ` ${paired} chương có bản gốc, thuật ngữ sẽ được ghép đúng từ gốc.` : ' Chương nhóm dịch không có bản gốc nên tên gốc của thuật ngữ do AI suy ra, cần xem lại khi duyệt.')
    + (list.length > 12 ? ' <span class="warn">Chỉ dùng 12 chương đầu.</span>' : '');
}
function learnMode(m) { S.learnIn.mode = m; renderMain(); }
function learnHtml() {
  const I = S.learnIn, pool = learnPool();
  if (!I.mode) I.mode = pool.length ? 'chapters' : 'paste';
  if (I.mode === 'chapters' && !I.picks && pool.length) {
    // gợi ý sẵn lần đầu mở tab
    const n = Math.min(LEARN_PICK, pool.length);
    I.picks = fmtNums(Array.from({ length: n }, (_, i) => pool.slice(Math.floor(i * pool.length / n), Math.floor((i + 1) * pool.length / n))
      .reduce((best, c) => (!best || c.total > best.total ? c : best), null)).filter(Boolean));
  }
  const groupN = S.chapters.filter((c) => c.vi_only).length;
  const chaptersPane = `
      <p class="hint">${groupN ? `Bộ này có <b>${groupN}</b> chương bản Việt nhập sẵn (chương ${S.chapters.find((c) => c.vi_only).number}–${[...S.chapters].reverse().find((c) => c.vi_only).number}).` : 'Chọn các chương đã có bản Việt.'}
        Nên chọn chương <b>nhiều lời thoại</b> và <b>rải rác</b> các giai đoạn truyện: xưng hô chỉ lộ ra trong thoại.</p>
      <label for="l-picks">Số chương <small>(ví dụ: 12, 60-61, 186)</small></label>
      <input id="l-picks" value="${esc(I.picks)}" placeholder="12, 60-61, 186" oninput="S.learnIn.picks=this.value;learnPicksInfo()">
      <div class="row-flex learn-picks-btns">
        <button class="small" onclick="learnAuto('spread')">Tự chọn rải rác (${Math.min(LEARN_PICK, pool.length)} chương)</button>
        <button class="small ghost" onclick="learnAuto('latest')">3 chương nhóm dịch gần nhất</button>
      </div>
      <p class="hint" id="l-picks-info" role="status"></p>`;
  const pastePane = `
      <label for="l-vi" class="sr">Bản dịch của nhóm dịch (tiếng Việt)</label>
      <textarea id="l-vi" rows="10" oninput="S.learnIn.vi=this.value;learnCount('vi')">${esc(I.vi)}</textarea>
      <div class="row-flex l-file"><span class="hint inline">hoặc chọn file .txt:</span>
        <input type="file" accept=".txt,text/plain" multiple onchange="learnFiles(this, 'vi')">
        <span class="hint" style="display:inline" id="l-vi-info">${learnInfo(I.vi)}</span></div>`;
  return `
    <div class="card">
      <p class="hint" style="margin-top:0">Rút ra <b>văn phong</b> của nhóm dịch, cùng <b>xưng hô, tên riêng, chiêu thức</b> và <b>quan hệ nhân vật</b>
        xuất hiện trong các đoạn mẫu. Văn phong thấy rõ chỉ sau vài chương; xưng hô và thuật ngữ chỉ có với những nhân vật, từ ngữ có mặt trong mẫu,
        nên chọn mẫu rải rác, nhiều thoại. Bạn duyệt và sửa lại rồi mới lưu vào hồ sơ bộ truyện.</p>
      <h3 class="step-h"><span class="step-n">1</span>Bản dịch mẫu của nhóm dịch <small>tiếng Việt, bắt buộc</small></h3>
      <div class="add-tabs learn-tabs" role="tablist" aria-label="Nguồn bản dịch mẫu">
        <button role="tab" aria-selected="${I.mode === 'chapters'}" class="${I.mode === 'chapters' ? 'on' : ''}" onclick="learnMode('chapters')">Chọn chương đã nhập</button>
        <button role="tab" aria-selected="${I.mode === 'paste'}" class="${I.mode === 'paste' ? 'on' : ''}" onclick="learnMode('paste')">Dán / chọn file</button>
      </div>
      ${I.mode === 'chapters' ? chaptersPane : pastePane}
      ${I.mode === 'chapters' ? '' : `      <details class="advanced learn-src"${I.src || I.cid || S.learnSrcOpen ? ' open' : ''} ontoggle="S.learnSrcOpen = this.open">
      <summary><span class="step-n">2</span>Bản gốc tương ứng <small>không bắt buộc, nhưng nên có để thuật ngữ ghép đúng với từ gốc</small></summary>
      <div class="grid2">
        <div><label>Bản gốc tương ứng: lấy từ chương đã nhập <small>(không bắt buộc, nhưng nên có)</small></label>
          <select id="l-cid" onchange="S.learnIn.cid=this.value"><option value="">(không dùng)</option>
            ${S.chapters.map((c) => `<option value="${esc(c.id)}" ${c.id === I.cid ? 'selected' : ''}>${esc(chLabel(c))}</option>`).join('')}
          </select></div>
        <div></div>
      </div>
      <label>Hoặc dán bản gốc vào đây <small>(nếu điền ô này thì bỏ qua ô chọn chương)</small></label>
      <textarea id="l-src" rows="5" oninput="S.learnIn.src=this.value;learnCount('src')">${esc(I.src)}</textarea>
      <div class="row-flex l-file"><span class="hint inline">hoặc chọn file .txt:</span>
        <input type="file" accept=".txt,text/plain" multiple onchange="learnFiles(this, 'src')">
        <span class="hint" style="display:inline" id="l-src-info">${learnInfo(I.src)}</span></div>
      </details>`}
      <div class="row-flex learn-run">
        <button class="primary" ${S.learnBusy ? 'disabled' : ''} onclick="runLearn()">${S.learnBusy ? 'Đang phân tích…' : 'Phân tích'}</button>
        <span class="hint inline">Tốn 1 lượt gọi mô hình (khoảng 15–30 nghìn token vào). Mỗi ô dùng tối đa khoảng 40.000 ký tự.</span>
      </div>
    </div>
    <div id="learn-out">${S.learn ? learnResultHtml() : ''}</div>`;
}
// sau khi vẽ tab: hiện mô tả các chương đã chọn
function learnAfterRender() { if (S.tab === 'learn' && S.learnIn.mode === 'chapters') learnPicksInfo(); }

const LEARN_MAX = 40000;
function learnInfo(t) {
  const n = (t || '').trim().length;
  if (!n) return '';
  return `${n.toLocaleString('vi-VN')} ký tự` + (n > LEARN_MAX ? ` · <span class="warn">chỉ ${LEARN_MAX.toLocaleString('vi-VN')} ký tự đầu được dùng</span>` : '');
}
function learnCount(k) { const el = $(`#l-${k}-info`); if (el) el.innerHTML = learnInfo(S.learnIn[k]); }

// Đọc file .txt trên trình duyệt: UTF-8/UTF-16 trước, sau đó bảng mã cũ (giống importer.decode_bytes)
const OLD_ENCODINGS = { zh: ['gb18030', 'big5'], ja: ['shift_jis', 'euc-jp'], ko: ['euc-kr'], en: ['windows-1252'] };
function decodeText(buf, kind) {
  const b = new Uint8Array(buf);
  if (b[0] === 0xff && b[1] === 0xfe) return new TextDecoder('utf-16le').decode(buf);
  if (b[0] === 0xfe && b[1] === 0xff) return new TextDecoder('utf-16be').decode(buf);
  try { return new TextDecoder('utf-8', { fatal: true }).decode(buf); } catch { /* thử bảng mã khác */ }
  const encs = kind === 'vi' ? ['windows-1258']
    : [...(OLD_ENCODINGS[S.cur.source_lang] || []), 'gb18030', 'shift_jis', 'euc-kr'];
  for (const e of encs) {
    try { return new TextDecoder(e, { fatal: true }).decode(buf); } catch { /* tiếp */ }
  }
  return new TextDecoder('utf-8').decode(buf);
}

const learnFiles = guard(async (input, k) => {
  const files = [...input.files].sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
  if (!files.length) return;
  const texts = await Promise.all(files.map(async (f) => decodeText(await f.arrayBuffer(), k).replace(/^﻿/, '').trim()));
  const text = texts.filter(Boolean).join('\n\n');
  S.learnIn[k] = text;
  $(`#l-${k}`).value = text;
  $(`#l-${k}-info`).innerHTML = `${files.length} file · ` + learnInfo(text);
  input.value = '';
  toast(`Đã đọc ${files.length} file vào ô ${k === 'vi' ? 'bản dịch mẫu' : 'bản gốc'}`);
});

const runLearn = async () => {
  const fromChapters = S.learnIn.mode === 'chapters';
  const picks = fromChapters ? learnParse(S.learnIn.picks).slice(0, 12) : [];
  const vi = fromChapters ? '' : S.learnIn.vi.trim();
  if (fromChapters && !picks.length) return toast('Chọn ít nhất một chương có bản Việt', true);
  if (!fromChapters && !vi) return toast('Cần dán bản dịch mẫu', true);
  const id = sid();
  S.learnBusy = true; renderMain(); renderJobBar();
  try {
    const r = await api(`/series/${id}/learn`, { json: fromChapters ? { vi_text: '', vi_chapter_ids: picks.map((c) => c.id) }
      : { vi_text: vi, src_text: S.learnIn.src, chapter_id: S.learnIn.cid || null } });
    if (sid() === id) S.learn = r;
  } catch (e) { toast(e.message || String(e), true); }
  finally {
    S.learnBusy = false;
    if (sid() === id && S.tab === 'learn' && !S.chapter) { renderMain(); renderJobBar(); }
  }
};

function learnResultHtml() {
  const L = S.learn;
  const fields = LEARN_FIELDS.filter(([, k]) => L[k]).map(([f, k, label]) => `
    <div class="l-field" data-f="${f}">
      <div class="row-flex"><label class="check" style="margin:0"><input type="checkbox" checked> <b>${label}</b></label>
        <select style="width:auto"><option value="append">Thêm vào sau nội dung hiện có</option><option value="replace">Thay thế nội dung hiện có</option></select></div>
      <textarea rows="${Math.min(14, L[k].split('\n').length + 1)}">${esc(L[k])}</textarea>
    </div>`).join('');

  const terms = L.terms.length ? `
    <table class="l-terms"><thead><tr><th></th><th>Gốc</th><th>Nhóm dịch dùng</th><th>Loại</th><th>Ghi chú</th><th title="Bắt buộc">🔒</th></tr></thead><tbody>
    ${L.terms.map((t) => `<tr><td><input type="checkbox" class="l-on" ${t.source ? 'checked' : ''}></td>
      <td><input class="l-src" value="${esc(t.source)}" placeholder="điền từ gốc"></td>
      <td><input class="l-tgt" value="${esc(t.target)}"></td>
      <td><select class="l-kind">${Object.entries(KIND).map(([v, l]) => `<option value="${v}" ${v === t.kind ? 'selected' : ''}>${l}</option>`).join('')}</select></td>
      <td><input class="l-note" value="${esc(t.note)}">${t.existing ? '<small class="warn">đã có, sẽ ghi đè</small>' : ''}</td>
      <td><input type="checkbox" class="l-lock"></td></tr>`).join('')}</tbody></table>` : '<p class="muted">Không có thuật ngữ mới.</p>';

  const chars = L.characters.length ? L.characters.map((c, k) => `
    <div class="l-char" data-k="${k}">
      <label class="check"><input type="checkbox" class="l-on" ${c.name_src ? 'checked' : ''}>
        <b>${esc(c.name_vi || c.name_src)}</b> ${c.existing_id ? '<span class="badge">đã có, sẽ bổ sung</span>' : '<span class="badge done">mới</span>'}</label>
      <div class="grid3">
        <div><label>Tên gốc</label><input class="f-name_src" value="${esc(c.name_src)}" placeholder="điền tên gốc"></div>
        <div><label>Tên tiếng Việt</label><input class="f-name_vi" value="${esc(c.name_vi)}"></div>
        <div><label>Giới tính</label><input class="f-gender" value="${esc(c.gender)}"></div>
        <div><label>Biệt danh / cách gọi khác</label><input class="f-aliases" value="${esc(c.aliases.join(', '))}"></div>
        <div style="grid-column: span 2"><label>Vai trò / quan hệ</label><input class="f-description" value="${esc(c.description)}"></div>
      </div>
      <div class="grid2"><div><label>Giọng nói</label><textarea class="f-speech_style" rows="2">${esc(c.speech_style)}</textarea></div>
        <div><label>Xưng hô</label><textarea class="f-address" rows="2">${esc(c.address)}</textarea></div></div>
    </div>`).join('') : '<p class="muted">Không có nhân vật mới.</p>';

  return `
    <div class="card"><b>Kết quả phân tích</b>
      <span class="hint inline"> · sửa nếu cần, bỏ chọn mục không muốn, rồi bấm Lưu ở cuối.</span>
      ${L.sample ? `<p class="hint">Mẫu đã gửi: ${L.sample.chapters} chương, ${L.sample.vi_chars.toLocaleString('vi-VN')} ký tự bản Việt${L.sample.src_chars ? `, kèm ${L.sample.src_chars.toLocaleString('vi-VN')} ký tự bản gốc` : ''}.</p>` : ''}
      ${L.had_source ? '' : '<p class="warn">Không có bản gốc nên một số thuật ngữ và nhân vật chưa có từ gốc. Mục nào thiếu từ gốc thì điền tay, hoặc bỏ chọn.</p>'}
      ${fields || '<p class="muted">Không rút ra được mô tả văn phong.</p>'}</div>
    <div class="card"><b>Thuật ngữ, tên riêng, chiêu thức (${L.terms.length})</b>${terms}</div>
    <div class="card"><b>Nhân vật (${L.characters.length})</b>${chars}</div>
    <div class="row-flex" style="margin-bottom:40px"><button class="primary" onclick="applyLearn()">Lưu các mục đã chọn vào hồ sơ bộ truyện</button>
      <button class="ghost" onclick="S.learn=null;renderMain();renderJobBar()">Bỏ kết quả</button></div>`;
}

const applyLearn = guard(async () => {
  const out = $('#learn-out');
  // gom và kiểm tra trước, chưa lưu gì
  const fields = $$('.l-field', out).filter((el) => $('input[type=checkbox]', el).checked)
    .map((el) => ({ f: el.dataset.f, mode: $('select', el).value, v: $('textarea', el).value.trim() })).filter((x) => x.v);
  const terms = $$('.l-terms tbody tr', out).filter((tr) => $('.l-on', tr).checked).map((tr) => ({
    source: $('.l-src', tr).value.trim(), target: $('.l-tgt', tr).value.trim(), kind: $('.l-kind', tr).value,
    note: $('.l-note', tr).value.trim(), locked: $('.l-lock', tr).checked,
  }));
  if (terms.some((t) => !t.source || !t.target)) throw new Error('Có thuật ngữ đã chọn còn thiếu từ gốc hoặc bản dịch');
  const chars = $$('.l-char', out).filter((el) => $('.l-on', el).checked).map((el) => {
    const v = (k) => $('.f-' + k, el).value.trim();
    return { existing_id: S.learn.characters[+el.dataset.k].existing_id, name_src: v('name_src'), name_vi: v('name_vi'),
      gender: v('gender'), description: v('description'), speech_style: v('speech_style'), address: v('address'),
      aliases: v('aliases').split(/[,，、]/).map((x) => x.trim()).filter(Boolean) };
  });
  if (chars.some((c) => !c.name_src)) throw new Error('Có nhân vật đã chọn còn thiếu tên gốc');
  if (!fields.length && !terms.length && !chars.length) throw new Error('Chưa chọn mục nào');

  if (fields.length) {
    const body = { ...S.cur };
    for (const { f, mode, v } of fields) {
      const old = (body[f] || '').trim();
      body[f] = mode === 'replace' || !old ? v : old.includes(v) ? old : `${old}\n${v}`;
    }
    S.cur = await api(`/series/${sid()}`, { method: 'PUT', json: body });
  }
  if (terms.length) S.glossary = await api(`/series/${sid()}/glossary`, { json: terms });

  // nhân vật đã có (theo id lúc phân tích, hoặc trùng tên gốc) → bổ sung, không tạo trùng
  const byName = new Map(S.chars.map((c) => [c.name_src.toLowerCase(), c]));
  const merge = (a, b) => (!a ? b : !b || a.includes(b) ? a : `${a}; ${b}`);
  for (const { existing_id, ...c } of chars) {
    const old = S.chars.find((x) => x.id === existing_id) || byName.get(c.name_src.toLowerCase());
    if (old) {
      await api(`/series/${sid()}/characters/${old.id}`, { method: 'PUT', json: {
        name_src: old.name_src, name_vi: c.name_vi || old.name_vi, gender: old.gender || c.gender,
        aliases: [...new Set([...old.aliases, ...c.aliases])],
        description: merge(old.description, c.description), speech_style: merge(old.speech_style, c.speech_style),
        address: merge(old.address, c.address) } });
    } else {
      const n = await api(`/series/${sid()}/characters`, { json: c });
      byName.set(n.name_src.toLowerCase(), n); S.chars.push(n);
    }
  }
  S.chars = await api(`/series/${sid()}/characters`);
  S.learn = null;
  await loadSeries(); render();
  toast(`Đã lưu: ${fields.length} mục văn phong/quy tắc, ${terms.length} thuật ngữ, ${chars.length} nhân vật`);
});

// ---------- PWA: tải/cập nhật bộ truyện, tự nối lại khi máy tính bật ----------
S.pwaProgress = '';
S.pwaErrors = {};
function pwaForPhone() {
  return navigator.userAgentData?.mobile === true || /Android|iPhone|iPad|iPod/i.test(navigator.userAgent)
    || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
}
const desktopSaveQueue = new Set();
let desktopSaving = null, desktopSaveTimer = null;
function desktopOfflineSync(ids = S.series.map(s => s.id)) {
  if (pwaForPhone() || !NTOffline.enabled() || NTOffline.offline) return Promise.resolve();
  for (const id of ids) if (id) desktopSaveQueue.add(id);
  if (desktopSaving) return desktopSaving;
  desktopSaving = (async () => {
    while (desktopSaveQueue.size && !NTOffline.offline) {
      if (NTOffline.busy) break;
      const id = desktopSaveQueue.values().next().value;
      desktopSaveQueue.delete(id);
      try { await NTOffline.download(id, () => {}, { completedOnly: true }); }
      catch (e) { console.warn('Chưa cập nhật được bản đọc offline trên máy tính:', e.message); }
    }
  })().finally(() => {
    desktopSaving = null;
    if (desktopSaveQueue.size && !NTOffline.offline && !desktopSaveTimer) {
      desktopSaveTimer = setTimeout(() => { desktopSaveTimer = null; desktopOfflineSync([]); }, 1000);
    }
  });
  return desktopSaving;
}
function pwaInfoHtml() {
  if (!pwaForPhone()) return '';
  const n = Object.keys(NTOffline.index()).length;
  return `<div class="pwa-info" role="status">${NTOffline.offline
    ? `Đang đọc offline · ${n} bộ đã tải. Bật máy tính và kết nối cùng Wi-Fi để cập nhật.`
    : 'Tải truyện về thiết bị để đọc khi máy tính tắt.'}
    <details><summary>Cài lên màn hình chính iPhone</summary><p>Mở bằng Safari → Chia sẻ → Thêm vào MH chính.
      Mở app từ biểu tượng mới, chọn bộ truyện và bấm “Tải truyện về máy”. Giữ app mở đến khi tải xong.</p>
      <p>${NTOffline.enabled() ? 'Thiết bị hỗ trợ đọc offline.' : 'Đọc offline cần HTTPS được điện thoại tin cậy; địa chỉ HTTP trong Wi-Fi chưa hỗ trợ. Xem mục PWA trong README trên máy tính.'}
      Dữ liệu tải chỉ có trên thiết bị và địa chỉ web hiện tại. Không xóa dữ liệu trang web nếu muốn giữ truyện.</p></details></div>`;
}
function pwaPackHtml() {
  if (!pwaForPhone()) return '';
  const pack = NTOffline.index()[S.cur.id];
  return `<div class="card pwa-pack"><div><b>Đọc khi máy tính tắt</b><p class="hint" id="pwa-status" aria-live="polite">${S.pwaProgress || (pack
    ? `Đã tải ${pack.metas.length} chương và ${pack.images} ảnh · ${new Date(pack.at).toLocaleString('vi-VN')}`
    : 'Tải chương và ảnh minh họa về thiết bị này trước khi đọc offline.')}</p></div>
    <div class="row-flex"><button class="primary" ${NTOffline.busy || !NTOffline.enabled() ? 'disabled' : ''} onclick="pwaDownload()">${pack ? 'Cập nhật truyện' : 'Tải truyện về máy'}</button>
      ${pack ? `<button class="ghost" ${NTOffline.busy ? 'disabled' : ''} onclick="pwaRemove()">Xóa bản tải trên thiết bị</button>` : ''}
      <button class="ghost" onclick="pwaReconnect(true)">Kết nối lại</button></div>
    ${S.pwaErrors[S.cur.id] ? `<p class="warn" role="alert">${esc(S.pwaErrors[S.cur.id])}</p>` : ''}
    ${NTOffline.enabled() ? '' : '<p class="hint">Cần mở bằng HTTPS được điện thoại tin cậy để tải offline. Xem hướng dẫn PWA trong README.</p>'}</div>`;
}
function pwaPaint() {
  const status = $('#pwa-status');
  if (status && S.pwaProgress) status.textContent = S.pwaProgress;
  document.body.classList.toggle('is-offline', NTOffline.offline);
  let badge = $('#offline-badge');
  if (!badge) { document.body.insertAdjacentHTML('beforeend', '<span id="offline-badge" role="status" hidden>Đọc offline</span>'); badge = $('#offline-badge'); }
  badge.hidden = !pwaForPhone() || !NTOffline.offline;
}
const pwaDownload = guard(async (quiet = false, id = S.cur && S.cur.id) => {
  if (!pwaForPhone() || !id || NTOffline.busy) return;
  delete S.pwaErrors[id];
  try {
    const r = await NTOffline.download(id, (n, total, kind) => {
      S.pwaProgress = `Đang lưu ${n}/${total} ${kind}… Giữ app mở đến khi hoàn tất.`; pwaPaint();
    });
    await loadSeries();
    if (S.cur && S.cur.id === id) {
      S.chapters = await api(`/series/${encodeURIComponent(id)}/chapters`);
      if (S.chapter && S.chMode === 'read') await reloadChapter();
    }
    if (S.view === 'home') renderMain();
    renderSide();
    if (!quiet || r.changed) toast(`Đã lưu ${r.total} chương để đọc offline${r.changed ? ` · ${r.changed} chương mới/cập nhật` : ' · đã có bản mới nhất'}.`);
  } catch (e) {
    S.pwaErrors[id] = e.message || String(e);
    throw e;
  } finally {
    S.pwaProgress = ''; pwaPaint();
    if (!S.chapter && S.view === 'series' && S.tab === 'chapters') { renderMain(); renderJobBar(); }
  }
});
const pwaRemove = guard(async () => {
  if (!confirm('Xóa bản truyện đã tải trên thiết bị này? Bản trên máy tính và tiến độ đọc vẫn được giữ.')) return;
  await NTOffline.remove(S.cur.id);
  if (NTOffline.offline) { await loadSeries(); await goHome(); } else { renderMain(); renderJobBar(); }
  toast('Đã xóa bản tải trên thiết bị');
});
let pwaConnecting = false, pwaLastUpdate = 0;
async function pwaReconnect(manual = false) {
  if (pwaConnecting || document.visibilityState === 'hidden') return;
  pwaConnecting = true;
  try {
    if (!await NTOffline.reconnect()) { if (manual) toast('Chưa kết nối được máy tính. Vẫn đọc được truyện đã tải.'); return; }
    const meta = await api('/meta');
    S.meta = meta;
    S.serverReaderOnly = !!meta.reader_only;
    const wasReader = S.readerOnly;
    S.readerOnly = S.serverReaderOnly;
    document.body.classList.toggle('reader-only', S.readerOnly);
    await loadReading(S.cur && S.cur.id);
    if (S.chapter) paintBookmark();
    else if (S.view === 'home' || wasReader !== S.readerOnly) { await loadSeries(); render(); }
    if (!NTOffline.busy && Date.now() - pwaLastUpdate > 60000) {
      pwaLastUpdate = Date.now();
      if (!pwaForPhone()) {
        await desktopOfflineSync();
      } else {
        for (const id of Object.keys(NTOffline.index())) {
          if (NTOffline.offline) break;
          await pwaDownload(true, id);
        }
      }
    }
    if (manual) toast('Đã kết nối máy tính và đồng bộ tiến độ đọc.');
  } catch (e) { if (manual) toast(e.message, true); }
  finally { pwaConnecting = false; pwaPaint(); }
}
window.addEventListener('nt-offline-change', () => {
  S.readerOnly = S.serverReaderOnly || NTOffline.offline;
  document.body.classList.toggle('reader-only', S.readerOnly);
  pwaPaint();
});
window.addEventListener('online', () => pwaReconnect());
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') pwaReconnect(); });
setInterval(() => pwaReconnect(), 60000);

// ---------- giao diện mới đã cài xong: không tự tải lại (tránh mất chỗ đọc / bản đang sửa), chỉ mời bấm tải lại ----------
window.addEventListener('nt-shell-updated', () => {
  if ($('#shell-update')) return;
  document.body.insertAdjacentHTML('beforeend', `<div id="shell-update" class="shell-update" role="status">
    <span>Đã có giao diện mới.</span>
    <button class="primary small" onclick="shellReload()">Tải lại</button>
    <button class="ghost small" aria-label="Để sau" onclick="this.parentElement.remove()">Để sau</button></div>`);
});
async function shellReload() {
  if (!(await confirmLeave())) return;
  if (S.chapter && S.chMode === 'read') saveLast(topVisibleIdx());
  location.reload();
}

// ---------- bảng lệnh Ctrl+K: tìm nhanh bộ truyện, chương, mục quản lý, theme và thao tác ----------
const CMDK_TABS = [['chapters', 'Chương'], ['volumes','Chia tập'], ['warnings', 'Cảnh báo'], ['glossary', 'Thuật ngữ'], ['characters', 'Nhân vật'],
  ['settings', 'Văn phong & Prompt'], ['learn', 'Học từ bản dịch mẫu'], ['cover', 'Ảnh bìa']];
let cmdkItems = [], cmdkSel = 0, cmdkReturn = null;
function cmdkSource() {
  const out = [], add = (group, label, run, hint = '') => out.push({ group, label, run, hint, key: foldVi(`${label} ${hint}`) });
  add('Đi tới', 'Trang chủ / thư viện', () => goHome());
  if (!S.readerOnly) {
    add('Đi tới', readingWorkspace() ? 'Chuyển sang khu Dịch truyện' : 'Chuyển sang khu Đọc truyện', () => switchWorkspace(readingWorkspace() ? 'translate' : 'read'));
    if (canManage()) add('Thao tác', 'Tạo bộ truyện mới', () => showNew());
    if (canManage()) add('Đi tới', 'Thùng rác (khôi phục bộ truyện đã xóa)', () => openTrash());
  }
  add('Thao tác', 'Cài đặt hiển thị (theme, font, cỡ chữ)', () => togglePrefs(true));
  if (S.chapter) add('Thao tác', 'Mở mục lục chương', () => toggleToc(true));
  if (S.cur && canManage()) {
    if (!jobActive() && S.chapters.some((c) => c.status !== 'done')) add('Thao tác', 'Dịch tất cả chương chưa xong', () => doTranslate([]), S.cur.title);
    for (const [k, l] of CMDK_TABS) {
      add('Mục quản lý', l, async () => { if (S.chapter) { await closeChapter(); if (S.chapter) return; } setTab(k); }, S.cur.title);
    }
    if(S.cur.content_type!=='manga')add('Mục quản lý','Thông tin truyện',async()=>{if(S.chapter){await closeChapter();if(S.chapter)return;}setTab('info');},S.cur.title);
  }
  for (const s of [...S.series].sort((a,b)=>Number(seriesKind(b)===S.section)-Number(seriesKind(a)===S.section))) add('Bộ truyện', s.title || s.id, () => openSeries(s.id),sectionName(seriesKind(s)));
  if (S.cur) for (const c of S.chapters) add('Chương', chLabel(c), () => openChapter(c.id), `${S.cur.title} · ${STATUS[c.status] || ''}`);
  for (const [k, l] of THEMES) add('Theme', `Theme: ${l}`, () => setPref('theme', k));
  return out;
}
function cmdkOpen() {
  let el = $('#cmdk');
  if (!el) {
    document.body.insertAdjacentHTML('beforeend', `<div id="cmdk-scrim" class="cmdk-scrim" hidden onclick="cmdkClose()"></div>
      <div id="cmdk" class="cmdk" role="dialog" aria-modal="true" aria-label="Tìm nhanh" hidden>
        <input id="cmdk-q" type="search" autocomplete="off" spellcheck="false" placeholder="Tìm bộ truyện, chương, mục, theme…"
          role="combobox" aria-expanded="true" aria-controls="cmdk-list" oninput="cmdkFilter(this.value)">
        <ul id="cmdk-list" class="cmdk-list" role="listbox"></ul>
        <footer class="cmdk-foot"><span><kbd>↑</kbd><kbd>↓</kbd> chọn</span><span><kbd>Enter</kbd> mở</span><span><kbd>Esc</kbd> đóng</span></footer>
      </div>`);
    el = $('#cmdk');
  }
  cmdkReturn = document.activeElement;
  el.hidden = false; $('#cmdk-scrim').hidden = false;
  const q = $('#cmdk-q'); q.value = ''; cmdkFilter('');
  q.focus();
}
function cmdkClose(restore = true) {
  const el = $('#cmdk'); if (!el || el.hidden) return;
  el.hidden = true; $('#cmdk-scrim').hidden = true;
  if (restore && cmdkReturn && cmdkReturn.isConnected) cmdkReturn.focus({ preventScroll: true });
}
function cmdkFilter(v) {
  const words = foldVi(v).split(/\s+/).filter(Boolean);
  const all = cmdkSource();
  // chưa gõ gì: chỉ hiện thao tác + mục quản lý + bộ truyện, chương để dành khi tìm
  cmdkItems = (words.length ? all.filter((it) => words.every((w) => it.key.includes(w))) : all.filter((it) => !['Chương', 'Theme'].includes(it.group))).slice(0, 60);
  cmdkSel = 0; cmdkPaint();
}
function cmdkPaint() {
  const list = $('#cmdk-list'); if (!list) return;
  let last = '';
  list.innerHTML = cmdkItems.length ? cmdkItems.map((it, i) => {
    const head = it.group !== last ? `<li class="cmdk-group" role="presentation">${esc(it.group)}</li>` : '';
    last = it.group;
    return `${head}<li id="cmdk-${i}" role="option" aria-selected="${i === cmdkSel}" class="cmdk-item${i === cmdkSel ? ' on' : ''}"
      onmousemove="cmdkHover(${i})" onclick="cmdkRun(${i})"><span>${esc(it.label)}</span>${it.hint ? `<small>${esc(it.hint)}</small>` : ''}</li>`;
  }).join('') : '<li class="cmdk-none">Không tìm thấy</li>';
  $('#cmdk-q').setAttribute('aria-activedescendant', cmdkItems.length ? `cmdk-${cmdkSel}` : '');
  const on = $('.cmdk-item.on', list); if (on) on.scrollIntoView({ block: 'nearest' });
}
function cmdkHover(i) { if (i === cmdkSel) return; cmdkSel = i; $$('.cmdk-item').forEach((li, k) => { li.classList.toggle('on', k === i); li.setAttribute('aria-selected', String(k === i)); }); }
function cmdkRun(i) { const it = cmdkItems[i]; if (!it) return; cmdkClose(false); it.run(); }
document.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && !e.altKey && (e.key === 'k' || e.key === 'K')) {
    e.preventDefault(); const el = $('#cmdk'); if (el && !el.hidden) cmdkClose(); else cmdkOpen(); return;
  }
  const el = $('#cmdk'); if (!el || el.hidden) return;
  if (e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); cmdkClose(); }
  else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault(); if (!cmdkItems.length) return;
    cmdkSel = (cmdkSel + (e.key === 'ArrowDown' ? 1 : -1) + cmdkItems.length) % cmdkItems.length; cmdkPaint();
  } else if (e.key === 'Enter') { e.preventDefault(); cmdkRun(cmdkSel); }
}, true);

guard(init)();
