'use strict';
// Manga dùng chung state, API, workspace và tác vụ dịch hiện có.
window.Manga = (() => {
  let arrangement='single',zoom=100;
  let currentPage=0, currentChapter='', mode='translated', vertical=false, drawing=false, uploadFiles=[], drag=null;
  let selectedBid='',pageObserver=null,observedRoot=null,nearPages=new Set(),exportFormat='png',exportState=null,exportBusy=false;
  const L=window.MangaLettering, fonts=L.fonts;
  const pageUrl=(page,seriesId=sid())=>`/api/series/${seriesId}/images/${encodeURIComponent(page.image)}`;
  const base=()=>`/series/${sid()}/chapters/${S.chapter.id}`;
  const editable=()=>canManage() && S.chMode==='edit';
  const enabled=()=>jobActive()?'disabled':'';
  function inkColor(bg){const rgb=bg.slice(1).match(/../g).map(v=>parseInt(v,16)/255);return rgb[0]*.2126+rgb[1]*.7152+rgb[2]*.0722<.5?'#ffffff':'#111111';}
  const oval=b=>['speech','thought'].includes(b.kind);
  // Khung OCR cũ chỉ có dấu câu ("……", "!?") hay số trang: model hay đặt lệch/quá to, phủ lên sẽ che tranh.
  const junk=b=>!b.edited&&(!/[\p{L}\p{N}]/u.test(b.src||'')||/^\s*\d+\s*$/.test(b.src||''));
  function geometry(b,page){
    const [x,y,w,h]=b.box.map((v,i)=>v*(i%2?page.height:page.width)/1000),inset=oval(b)?.08:0;
    const cover={x:x+w*inset,y:y+h*inset,w:w*(1-2*inset),h:h*(1-2*inset)};
    const px=oval(b)?cover.w*.15:Math.min(4,cover.w*.1),py=oval(b)?cover.h*.15:Math.min(4,cover.h*.1);
    return {cover,text:{x:cover.x+px,y:cover.y+py,w:Math.max(1,cover.w-2*px),h:Math.max(1,cover.h-2*py)}};
  }
  const isSpread=()=>arrangement==='spread'&&!vertical&&!editable();
  const comparing=()=>arrangement==='compare'&&!vertical&&!editable()&&!S.chapter.vi_source;
  // Keep landscape artwork intact. A separate cover is optional per series.
  let cover=false;
  const wide=i=>{const p=S.chapter.pages[i];return p&&p.width>p.height;};
  function endPage(i){
    const n=S.chapter.pages.length;
    if(!isSpread()||(cover&&i===0)||wide(i)||wide(i+1))return Math.min(n,i+1);
    return Math.min(n,i+2);
  }
  function startPage(i){
    if(!isSpread())return i;
    let a=0;
    while(a<i&&a<S.chapter.pages.length){
      const after=endPage(a);
      if(after>i)break;
      a=after;
    }
    return a;
  }
  function toggleCover(){
    cover=!cover;
    try{localStorage.setItem('nt.cover.'+sid(),String(cover));}catch{}
    currentPage=startPage(currentPage);renderMain();rememberPage();
  }
  function jumpPage(index){
    currentPage=startPage(index);selectedBid='';
    renderMain();rememberPage();requestAnimationFrame(scrollPage);
  }
  function thumbnails(){
    const list=S.chapter.pages.map((p,i)=>`<button data-index="${i}" aria-label="Trang ${i+1}" aria-current="${i>=currentPage&&i<endPage(currentPage)}">
      <img alt="" loading="lazy" decoding="async" width="${p.width}" height="${p.height}" src="${pageUrl(p)}"><span>${i+1}</span></button>`).join('');
    const d=TranslationReview.popup('Chọn trang · '+S.chapter.pages.length,`<div class="tq-scroll mg-thumbs">${list}</div>`);
    d.querySelector('[aria-current=true]')?.scrollIntoView({block:'center'});
    d.querySelector('.mg-thumbs').onclick=e=>{
      const btn=e.target.closest('[data-index]');if(!btn)return;
      d.close();jumpPage(+btn.dataset.index);
    };
  }
  function flip(){
    if(editable()||S.chapter.vi_source||comparing())return;
    mode=mode==='original'?'translated':'original';
    for(const stage of $$('.manga-stage'))stage.dataset.mode=mode;
    const select=$('.mg-display');if(select)select.value=mode;
    const btn=$('.mg-flip');if(btn)btn.textContent=mode==='original'?'Xem dịch':'Xem gốc';
    fitAll();
  }
  function pageButtons(){
    const n=S.chapter.pages.length,end=endPage(currentPage);
    return `<button onclick="Manga.go(-1)" aria-label="Trang trước" ${currentPage<=0?'disabled':''}>←</button>
      <span>Trang ${currentPage+1}${end>currentPage+1?'–'+end:''}/${n}</span>
      <button onclick="Manga.go(1)" aria-label="Trang sau" ${end>=n?'disabled':''}>→</button>`;
  }
  function displayOptions(){
    if(editable())return '';
    const selected=vertical?'vertical':arrangement;
    const opts=[['single','Một trang'],['spread','Hai trang'],['vertical','Cuộn dọc']];
    if(!S.chapter.vi_source)opts.push(['compare','Gốc và dịch']);
    return `<label>Bố cục<select class="mg-arrange" onchange="Manga.arrange(this.value)">${opts.map(([v,t])=>`<option value="${v}" ${selected===v?'selected':''}>${t}</option>`).join('')}</select></label>
      <button class="mg-preview" onclick="Manga.thumbnails()">Chọn trang</button>
      ${isSpread()?`<label class="check"><input type="checkbox" onchange="Manga.toggleCover()" ${cover?'checked':''}> Bìa riêng</label>`:''}
      ${!comparing()&&!S.chapter.vi_source?`<button class="mg-flip" onclick="Manga.flip()">${mode==='original'?'Xem dịch':'Xem gốc'}</button>`:''}
      <div class="mg-magnify"><button aria-label="Thu nhỏ" onclick="Manga.zoomBy(-25)" ${zoom<=50?'disabled':''}>−</button>
      <button title="Về kích thước ban đầu" onclick="Manga.zoomBy(0)">${zoom}%</button>
      <button aria-label="Phóng to" onclick="Manga.zoomBy(25)" ${zoom>=300?'disabled':''}>+</button></div>`;
  }
  function arrange(layout){
    if(editable())return;
    vertical=layout==='vertical';arrangement=vertical?'single':layout;
    if(arrangement==='compare'&&S.chapter.vi_source)arrangement='single';
    currentPage=startPage(currentPage);
    renderMain();rememberPage();
    if(vertical)requestAnimationFrame(scrollPage);
  }
  function zoomBy(delta){
    const stack=document.querySelector('.mg-stack');
    if(!stack)return;
    const old=stack.getBoundingClientRect(),y=(innerHeight*.5-old.top)/Math.max(1,old.height);
    const area=stack.parentElement,x=(area.scrollLeft+area.clientWidth*.5)/stack.clientWidth;
    zoom=delta?Math.min(300,Math.max(50,zoom+delta)):100;
    stack.style.setProperty('--scale',zoom+'%');stack.style.setProperty('--zoom-factor',zoom/100);
    const buttons=document.querySelectorAll('.mg-magnify button');
    if(buttons.length){buttons[0].disabled=zoom<=50;buttons[1].textContent=zoom+'%';buttons[2].disabled=zoom>=300;}
    area.scrollLeft=x*stack.clientWidth-area.clientWidth*.5;
    const rect=stack.getBoundingClientRect();
    if(y>0&&y<1)scroller().scrollTop+=rect.top+rect.height*y-innerHeight*.5;
    requestAnimationFrame(fitAll);
  }
  // Bước tiếp theo của một chương: Đọc chữ → Dịch → Đọc. Chỉ một nút chính; thao tác phụ nằm trong menu ⋯.
  function nextStep(c){
    if(c.ocr_pending)return `<button class="small primary-soft" onclick="Manga.ocr('${c.id}',${c.pages})" ${enabled()}>${c.vi_only?'Đọc chữ Việt':'Đọc chữ'}</button>`;
    if(!c.vi_only&&c.status!=='done')return `<button class="small primary-soft" onclick="doTranslate(['${c.id}'])" ${enabled()}>${c.translated?'Dịch tiếp':'Dịch'}</button>`;
    return `<button class="small ghost" onclick="openChapter('${c.id}')">Đọc</button>`;
  }
  function rowHtml(c){
    const state=c.vi_only?'<small class="vi-note">Bản Việt có sẵn, không dịch</small>':c.ocr_pending?`<span class="badge new">Chưa đọc chữ</span>`:`<span class="badge ${c.status}">${STATUS[c.status]}</span>`;
    return `<div class="mg-chapter-row"><button class="link mg-row-title" onclick="openChapter('${c.id}')">${esc(chLabel(c))}</button>
      <span class="mg-row-meta">${c.pages} trang${c.ocr_pending&&c.ocr_pending<c.pages?` (${c.ocr_pending} chưa đọc chữ)`:''} · ${c.total} khung ${state}${c.warnings?` <button class="link warn" onclick="setTab('warnings')">⚠ ${c.warnings}</button>`:''}</span>
      <span class="mg-row-acts">${canManage()?nextStep(c)+rowMoreButton(c):''}</span></div>`;
  }
  function addPanelHtml(open,tab){
    const pane=k=>`class="add-pane" data-pane="${k}" role="tabpanel" aria-labelledby="add-tab-${k}" ${tab===k?'':'hidden'}`;
    const archives=window.MangaFiles&&MangaFiles.isArchives();
    return `<section id="add-panel" class="card add-panel" aria-label="Thêm chương" ${open?'':'hidden'}>
      <header class="panel-head"><h3>Thêm chương</h3><button class="ghost icon" aria-label="Đóng khung thêm chương" onclick="toggleAddPanel(false)">${ic('close')}</button></header>
      <div class="add-tabs" role="tablist" aria-label="Nguồn chương">${[['files','Ảnh / ZIP / CBZ'],['folder','Thư mục FMD2'],['mangadex','MangaDex'],['web','Từ link web']]
        .map(([k,l])=>`<button id="add-tab-${k}" role="tab" aria-selected="${tab===k}" class="${tab===k?'on':''}" onclick="setAddTab('${k}')">${l}</button>`).join('')}</div>
      <div ${pane('files')}><div class="manga-import">
        <p class="hint">Kéo thả ảnh hoặc ZIP/CBZ; ảnh nhỏ dưới 200 px được bỏ qua. Chọn từ 2 file CBZ/ZIP trở lên thì mỗi file là một chương.</p>
        <input id="mg-files" type="file" multiple accept="image/png,image/jpeg,image/webp,image/avif,.zip,.cbz" onchange="Manga.choose(this.files)">
        <label>Cách nhập<select id="mg-import-mode" onchange="MangaFiles.mode(this.value)"><option value="single" ${archives?'':'selected'}>Ảnh lẻ / một chương</option><option value="archives" ${archives?'selected':''}>Nhiều chương (CBZ/ZIP, mỗi file một chương)</option></select></label>
        <div id="mg-upload-list" ${archives?'hidden':''}></div><div id="mg-single-options" ${archives?'hidden':''}><div class="grid3"><label>Số chương<input id="mg-number" type="number" min="0" step=".01" value="${S.chapters.length?Math.floor(Math.max(...S.chapters.map(c=>+c.number)))+1:1}"></label>
        <label style="grid-column:span 2">Tên chương<input id="mg-title"></label></div><label class="check"><input id="mg-folders" type="checkbox"> Một ZIP: tách mỗi thư mục ảnh bên trong thành một chương</label>
        <label class="check"><input id="mg-vi-source" type="checkbox"> Ảnh đã có chữ tiếng Việt (bản dịch có sẵn): OCR lấy chữ Việt, không dịch, dùng làm mẫu văn phong cho chương sau</label>
        <button class="primary" id="mg-single-import" onclick="Manga.upload()" ${enabled()}>Nhập ảnh</button></div></div></div>
      <div ${pane('folder')}>${window.MangaFiles?MangaFiles.folderHtml():''}</div>
      <div id="mg-archives" data-panes="files folder" ${tab==='files'||tab==='folder'?'':'hidden'}>${window.MangaFiles?MangaFiles.html():''}</div>
      <div ${pane('mangadex')}>${window.MangaDex?MangaDex.html():''}</div>
      <div ${pane('web')}>${webImportHtml()}</div></section>`;
  }
  function chaptersHtml(){
    if(!canManage())return `${pwaPackHtml()}<section class="card mg-chapters"><h3>Chương manga</h3>${S.chapters.map(rowHtml).join('')||'<p>Chưa có chương.</p>'}</section>`;
    const ready=S.chapters.filter(c=>!c.vi_only&&!c.ocr_pending&&c.status!=='done'&&c.pages);
    const open=S.addOpen??(!S.chapters.length||S.job?.kind==='web_import');
    const tab=['files','folder','mangadex','web'].includes(S.addTab)?S.addTab:'files';
    return `${pwaPackHtml()}<div class="ch-actions">
        <button class="${open?'on':''}" aria-expanded="${open}" aria-controls="add-panel" onclick="toggleAddPanel()">${ic('plus')}Thêm chương</button>
        ${ready.length?`<button class="primary" ${enabled()} onclick="doTranslate(${esc(JSON.stringify(ready.map(c=>c.id)))})">Dịch ${ready.length} chương đã đọc chữ</button>`:''}
        <span class="spacer"></span></div>
      ${studioTodoHtml()}${addPanelHtml(open,tab)}
      <section class="card mg-chapters"><h3>Chương manga <small class="muted">${S.chapters.length}</small></h3>${S.chapters.map(rowHtml).join('')||'<p class="muted">Chưa có chương. Bấm “Thêm chương” để nhập ảnh, CBZ hoặc tải từ MangaDex.</p>'}</section>`;
  }
  // Cài đặt riêng của manga: nằm ở Thiết lập › Cách dịch & Model, lưu ngay khi đổi.
  function settingsHtml(){
    return `<section class="card manga-settings"><h3>Cài đặt manga</h3><p class="hint">Lưu ngay khi đổi.</p><div class="grid2">
      <label>Hướng đọc<select onchange="Manga.settings('reading_direction',this.value)">${['rtl','ltr','vertical'].map((d,i)=>`<option value="${d}" ${S.cur.reading_direction===d?'selected':''}>${['Phải sang trái','Trái sang phải','Cuộn dọc / webtoon'][i]}</option>`).join('')}</select></label>
      <label>Font chữ trên khung<select onchange="Manga.settings('manga_font',this.value)">${fonts.map(f=>`<option ${L.selected(S.cur)===f?'selected':''}>${f}</option>`).join('')}</select></label></div>
      <label>Model OCR riêng<input value="${esc(S.cur.ocr_model||'')}" placeholder="${S.cur.provider==='gemini'?'gemini-flash-latest':esc(S.cur.model)}" onchange="Manga.settings('ocr_model',this.value)"></label><p class="hint">OCR cần định vị khung chính xác: nên dùng Flash thay cho Flash Lite. Để trống: Gemini dùng gemini-flash-latest; provider khác dùng model chính.</p>
      <label class="check"><input type="checkbox" ${S.cur.manga_translate_images?'checked':''} onchange="Manga.settings('manga_translate_images',this.checked)"> Dịch kèm ảnh (chính xác người nói hơn, tăng token)</label>
      <label class="check"><input type="checkbox" ${S.cur.manga_keep_caps!==false?'checked':''} onchange="Manga.settings('manga_keep_caps',this.checked)"> Giữ kiểu chữ IN HOA như bản gốc (chỉ hiển thị)</label>
      <div class="mg-fit-all"><button class="mg-fit-all-btn" onclick="Manga.fitAllChapters()" ${enabled()}>Căn khung mọi chương</button><p class="hint">Căn khung chữ theo đúng hình bóng thoại trên ảnh (nới ra khi khung OCR ôm sát chữ gốc, thu vào khi khung lấn ra tranh) và tính lại màu nền, để chữ Việt có chỗ xếp mà không tràn khỏi bóng. Chỉ xử lý ảnh trên máy, không tốn lượt AI; khung bạn đã tự kéo, đổi cỡ hay đổi màu nền được giữ nguyên. Chương OCR mới tự làm bước này.</p></div></section>`;
  }
  function choose(files){
    uploadFiles=[...files].sort((a,b)=>a.name.localeCompare(b.name,undefined,{numeric:true}));showUploads();
    if(window.MangaFiles)MangaFiles.choose(uploadFiles);
  }
  function showUploads(){
    const target=$('#mg-upload-list');if(!target)return;
    target.innerHTML=uploadFiles.map((f,i)=>`<div class="mg-upload-item" draggable="true" data-upload="${i}"><span>${i+1}. ${esc(f.name)}</span><button onclick="Manga.moveUpload(${i},-1)">↑</button><button onclick="Manga.moveUpload(${i},1)">↓</button><button onclick="Manga.removeUpload(${i})">Bỏ</button></div>`).join('');
  }
  const upload=guard(async()=>{
    if(!uploadFiles.length)throw Error('Chọn ảnh hoặc ZIP trước.');
    const data=new FormData();for(const f of uploadFiles)data.append('files',f);
    data.append('number',$('#mg-number').value);data.append('title',$('#mg-title').value);data.append('split_by_folder',$('#mg-folders').checked);data.append('vi_source',$('#mg-vi-source').checked);
    const seriesId=sid();
    let pending=true,checking=false;
    const timer=setInterval(async()=>{
      if(!pending||checking)return;checking=true;
      try{const job=await api(`/series/${seriesId}/job`);if(pending&&job?.kind==='manga_import'&&['running','queued'].includes(job.status)&&S.cur?.id===seriesId){S.job=job;startPolling();renderJobBar();clearInterval(timer);}}catch{}finally{checking=false;}
    },300);
    let result;
    try{result=await api(`/series/${seriesId}/manga/import`,{body:data,method:'POST'});}finally{
      pending=false;clearInterval(timer);
      if(S.job?.kind==='manga_import'&&S.job.series_id===seriesId){try{S.job=await api(`/jobs/${S.job.id}`);if(!jobActive())stopPolling();renderJobBar();}catch{}}
    }
    uploadFiles=[];await refreshCurrent();render();toast(`Đã nhập ${result.pages} trang, bỏ ${result.skipped_small} ảnh nhỏ.${data.get('vi_source')==='true'?' Bấm "Đọc chữ Việt (OCR)" để lấy chữ làm bản dịch mẫu.':''}`);
  });
  const settings=guard(async(key,value)=>{const cfg=await api(`/series/${sid()}`);cfg[key]=value;S.cur=await api(`/series/${sid()}`,{method:'PUT',json:cfg});});
  // Số lượt OCR một trang: trang dài (webtoon) được chia dải, khớp page_tiles() phía server.
  function tilesFor(p){if(p.height<=p.width*2.4)return 1;const tile=Math.round(p.width*2),overlap=Math.round(tile*.2);return Math.ceil((p.height-overlap)/(tile-overlap));}
  const ocr=guard(async(cid,count,force=false,pages=undefined,positions_only=false,missing_only=false)=>{
    if(jobActive())return;
    const chapter=S.chapter?.id===cid?S.chapter:await api(`/series/${sid()}/chapters/${cid}`);
    if(missing_only&&!pages)pages=chapter.pages.map((p,i)=>i).filter(i=>chapter.pages[i].ocr_done&&chapter.pages[i].kind!=='credit');
    const todo=(pages||chapter.pages.map((p,i)=>i)).filter(i=>force||!chapter.pages[i].ocr_done);
    count=todo.length;const calls=todo.reduce((n,i)=>n+tilesFor(chapter.pages[i]),0);
    if(!count){toast('Các trang đã OCR xong. Vào Sửa khung để OCR lại từng trang.');return;}
    const model=S.cur.ocr_model||(S.cur.provider==='gemini'?'gemini-flash-latest':S.cur.model)||'model mặc định của provider';
    const lead=missing_only?'Tìm chữ bị sót: chỉ thêm khung mới, không đụng khung và bản dịch đã có. ':positions_only?'Đọc lại vị trí khung, giữ nguyên bản dịch và khung sửa tay. ':'';
    if(!confirm(`${lead}${count} trang ≈ ${calls} lượt OCR${calls>count?' (trang dài được chia dải để chữ đủ nét)':''}, khoảng ${(calls*1300).toLocaleString('vi-VN')} token vào (ước tính, chưa gồm token ra và retry). Model: ${model}. ${missing_only?'':'Trang đã đọc được bỏ qua, trừ khi đọc lại. '}Tiếp tục?`))return;
    S.job=await api(`/series/${sid()}/chapters/${cid}/manga/ocr`,{json:{force,pages,positions_only,missing_only}});S.lastDone=-1;startPolling();render();
  });
  function readerHtml(){
    const opening=currentChapter!==`${sid()}/${S.chapter.id}`;
    if(opening){
      try{cover=localStorage.getItem('nt.cover.'+sid())==='true';}catch{cover=false;}
      if(!currentChapter.startsWith(sid()+'/')){arrangement='single';zoom=100;}
      if(S.chapter.vi_source && arrangement==='compare')arrangement='single';
      selectedBid='';currentChapter=`${sid()}/${S.chapter.id}`;currentPage=Math.min(S.chapter.pages.length-1,getBm()??getPos()??0);vertical=S.cur.reading_direction==='vertical'&&arrangement==='single';}
    currentPage=Math.max(0,Math.min(currentPage,S.chapter.pages.length-1));
    currentPage=startPage(currentPage);
    const edit=editable(),pages=vertical&&!edit?S.chapter.pages.map((p,i)=>i):[currentPage];
    if(endPage(currentPage)>currentPage+1)pages.push(currentPage+1);
    if(isSpread()&&S.cur.reading_direction==='rtl')pages.reverse();
    const body=comparing()?['original','translated'].map((m,i)=>`<div><div class="mg-caption">${i?'Bản dịch':'Bản gốc'}</div>${pageHtml(S.chapter.pages[currentPage],currentPage,false,m)}</div>`).join(''):
      pages.map(i=>pageHtml(S.chapter.pages[i],i,edit)).join('');
    requestAnimationFrame(fitAll);
    if(opening&&vertical&&currentPage>0)requestAnimationFrame(scrollPage);
    return `<section class="manga-reader">${canManage()?'<div id="jobbar" class="jobbar" hidden></div>':''}<div class="mg-toolbar"><button onclick="closeChapter()">Danh sách chương</button><strong>${esc(chLabel(S.chapter))}</strong>${pageButtons()}
      ${comparing()?'':S.chapter.vi_source?'<span class="mg-vi-badge" title="Ảnh đã có chữ tiếng Việt; chữ OCR làm bản dịch mẫu cho chương sau">Bản Việt có sẵn</span>':`<label>Hiển thị<select class="mg-display" onchange="Manga.setMode(this.value)">${['original','translated','parallel'].map((v,i)=>`<option value="${v}" ${mode===v?'selected':''}>${['Gốc','Dịch','Khung + chữ gốc'][i]}</option>`).join('')}</select></label>`}
      ${displayOptions()}<button onclick="Manga.bookmark()">${getBm()===currentPage?'Bỏ đánh dấu':'Đánh dấu trang'}</button>
      ${canManage()?`<button onclick="Manga.edit()">${edit?'Đọc':'Sửa khung'}</button>${S.chapter.vi_source?'':`<button class="mg-check-frames" onclick="Manga.checkFrames()" ${enabled()}>Rà khung</button><button class="mg-spelling" onclick="Manga.spelling('${S.chapter.id}')" ${enabled()}>Kiểm tra / sửa chính tả</button>`}<button class="mg-vi-toggle" onclick="Manga.viSource(${!S.chapter.vi_source})" ${enabled()}>${S.chapter.vi_source?'Bỏ đánh dấu bản Việt':'Đánh dấu: ảnh đã có chữ Việt'}</button><button class="mg-export-action" onclick="Manga.exportPage()" ${exportBusy?'disabled':''}>Xuất PNG trang</button><label>Ảnh trong CBZ<select onchange="Manga.setExportFormat(this.value)"><option value="png" ${exportFormat==='png'?'selected':''}>PNG</option><option value="jpeg" ${exportFormat==='jpeg'?'selected':''}>JPEG 92%</option></select></label><button class="mg-export-action" onclick="Manga.exportCbz()" ${exportBusy?'disabled':''}>Xuất CBZ</button>`:''}</div>
      <div class="mg-export-progress" role="status" aria-live="polite" ${exportState?'':'hidden'}><span id="mg-export-label">${exportMessage()}</span><progress id="mg-export-progress" max="${exportState?.total||1}" value="${exportState?.done||0}"></progress></div>
      ${S.chapter.error?`<p class="warn" role="alert">${esc(S.chapter.error)}</p>`:''}
      ${S.chapter.source_credit?`<p class="hint">${esc(S.chapter.source_credit)} ${/^https:\/\/mangadex\.org\/chapter\/[0-9a-f-]{36}$/.test(S.chapter.source_url)?`· <a href="${esc(S.chapter.source_url)}" target="_blank" rel="noopener noreferrer">Xem nguồn</a>`:''}</p>`:''}
      <div class="mg-layout ${edit?'is-editor':''}"><div class="mg-pages">${edit?body:`<div class="mg-stack ${(isSpread()&&!wide(currentPage))||comparing()?'mg-spread':''}" style="--scale:${zoom}%;--zoom-factor:${zoom/100}">${body}</div>`}</div>
      ${edit?`<aside class="mg-editor"><button onclick="Manga.draw()" ${enabled()}>Vẽ khung mới</button><button onclick="Manga.ocr('${S.chapter.id}',1,true,[${currentPage}])" ${enabled()}>OCR lại trang này</button><button class="mg-reposition-page" onclick="Manga.ocr('${S.chapter.id}',1,true,[${currentPage}],true)" ${enabled()}>Đọc lại vị trí khung trang này</button><button class="mg-missing-page" onclick="Manga.ocr('${S.chapter.id}',1,true,[${currentPage}],false,true)" ${enabled()}>Tìm chữ bị sót trang này</button><button class="mg-fit-page" onclick="Manga.fitBoxes('${S.chapter.id}',[${currentPage}])" ${enabled()}>Căn khung theo bóng thoại (không tốn AI)</button><p class="hint">Kéo khung để di chuyển, kéo góc để đổi cỡ. Tọa độ được lưu khi thả. Đọc lại giữ bản dịch khớp chữ và các khung sửa tay; khung chưa khớp được giữ để sửa tiếp.</p>${S.chapter.pages[currentPage].bubbles.map(b=>bubbleEditor(b)).join('')}</aside>`:''}</div>
      <div class="mg-toolbar"><button onclick="Manga.prevChapter()" ${neighbors().prev?'':'disabled'}>Chương trước</button>${pageButtons()}<button onclick="Manga.nextChapter()" ${neighbors().next?'':'disabled'}>Chương tiếp</button></div></section>`;
  }
  function pageHtml(page,index,edit,displayMode=mode){
    return `<div class="manga-stage ${edit?'is-editable':''}" data-page="${index}" data-mode="${displayMode}" data-drawing="${drawing}"><img class="manga-image" src="${pageUrl(page)}" width="${page.width}" height="${page.height}" loading="lazy" decoding="async" alt="Trang ${index+1}" onload="Manga.fitPage(this.closest('.manga-stage'))" draggable="false">
      ${page.bubbles.filter(b=>comparing()&&displayMode==='original'?false:S.chapter.vi_source?edit:edit||!junk(b)&&((!b.hidden&&b.vi)||mode==='parallel'&&!b.hidden)).map(b=>`<div class="manga-bubble ${b.hidden?'is-hidden':''} ${b.caps&&S.cur.manga_keep_caps!==false?'mg-caps':''} ${selectedBid===b.id?'is-selected':''}" tabindex="0" data-bid="${b.id}" style="left:${b.box[0]/10}%;top:${b.box[1]/10}%;width:${b.box[2]/10}%;height:${b.box[3]/10}%;color:${inkColor(b.bg)};text-align:${b.align}" title="${esc(b.src)}"><span class="mg-fill" style="${fillStyle(b)}"></span><span class="mg-text"><span class="mg-letters">${esc(b.vi||'')}</span></span><small class="mg-order">${b.order+1}</small>${edit?'<span class="mg-resize" aria-label="Đổi cỡ"></span>':''}</div>`).join('')}</div>${page.error?`<p class="warn">${esc(page.error)}</p>`:''}`;
  }
  function bubbleEditor(b){
    return `<div class="mg-bubble-editor ${selectedBid===b.id?'is-selected':''}" data-edit-bid="${b.id}"><b>Khung ${b.order+1}</b>${S.chapter.vi_source?'':`<label>Chữ gốc<textarea onchange="Manga.patch('${b.id}',{src:this.value})">${esc(b.src)}</textarea></label>`}<label>${S.chapter.vi_source?'Chữ tiếng Việt trên ảnh (sửa nếu OCR đọc sai)':'Bản dịch'}<textarea class="mg-vi" onchange="Manga.patch('${b.id}',{vi:this.value})">${esc(b.vi||'')}</textarea></label>
      <label>Loại: ${esc(b.kind)} · Thứ tự<input type="number" min="0" value="${b.order}" onchange="Manga.patch('${b.id}',{order:+this.value})"></label><label>Cỡ chữ (trống: tự vừa khung)<input type="number" min="4" max="200" value="${b.font_size||''}" onchange="Manga.patch('${b.id}',{font_size:this.value?+this.value:null})"></label>
      <label>Người nói<input maxlength="80" value="${esc(b.speaker||'')}" placeholder="Chưa rõ" onchange="Manga.patch('${b.id}',{speaker:this.value.trim()})"></label>
      <label>Người nghe<input maxlength="80" value="${esc(b.listener||'')}" placeholder="Chưa rõ" onchange="Manga.patch('${b.id}',{listener:this.value.trim()})"></label>
      ${S.chapter.vi_source?(b.roles_edited && b.speaker?'<small>Đã xác nhận vai thoại · dùng làm mẫu xưng hô</small>':b.speaker?`<button class="ghost small" onclick="Manga.confirmRoles('${b.id}')">Xác nhận vai thoại làm mẫu</button>`:'<small>Điền người nói để dùng câu Việt này làm mẫu xưng hô.</small>'):`<label>Kiểu thoại<select class="mg-lettering" onchange="Manga.patch('${b.id}',{lettering_override:this.value||null})"><option value="">Tự động · ${L.labels[L.tone({...b,lettering_override:null})]}</option>${Object.entries(L.labels).map(([key,name])=>`<option value="${key}" ${b.lettering_override===key?'selected':''}>${name}</option>`).join('')}</select></label>`}
      <label>Màu nền<input type="color" value="${b.bg}" onchange="Manga.patch('${b.id}',{bg:this.value})"></label><label>Căn chữ<select onchange="Manga.patch('${b.id}',{align:this.value})"><option value="center" ${b.align==='center'?'selected':''}>Giữa</option><option value="left" ${b.align==='left'?'selected':''}>Trái</option></select></label>
      <label class="check"><input type="checkbox" ${b.hidden?'checked':''} onchange="Manga.patch('${b.id}',{hidden:this.checked})"> Ẩn / bỏ dịch</label><button onclick="Manga.cropOcr('${b.id}')">OCR khung này</button><button onclick="Manga.remove('${b.id}')">Xóa khung</button></div>`;
  }
  function rememberPage(){
    if(!S.cur||!S.chapter)return;
    setPos(currentPage);saveLast(currentPage);
  }
  function scrollPage(){document.querySelector(`.manga-stage[data-page="${currentPage}"]`)?.scrollIntoView({block:'start',behavior:'instant'});}
  const go=guard(async(delta)=>{if(S.pendingSave)await S.pendingSave;const next=delta>0?endPage(currentPage):currentPage-1;
    if(next>=0&&next<S.chapter.pages.length)jumpPage(next);});
  const nextChapter=guard(async()=>{const next=neighbors().next;if(next)await openChapter(next.id);});
  function confirmRoles(id){
    const b=S.chapter.pages[currentPage].bubbles.find(item=>item.id===id);
    if(b?.speaker)return patch(id,{speaker:b.speaker,listener:b.listener});
  }
  const patch=guard(async(id,body)=>{
    const chapterId=S.chapter.id,path=base()+`/pages/${currentPage}/bubbles/${id}`;
    const promise=api(path,{method:'PATCH',json:body});S.pendingSave=promise;
    try {const ch=await promise;if(S.chapter?.id===chapterId){
      const scroll=document.querySelector('.mg-editor')?.scrollTop;
      S.chapter=ch;renderMain();
      const panel=document.querySelector('.mg-editor');
      if(panel && scroll!=null)panel.scrollTop=scroll;
      desktopOfflineSync([S.cur.id]);
    }}
    finally{if(S.pendingSave===promise)S.pendingSave=null;}
  });
  function changed(ch){S.chapter=ch;renderMain();desktopOfflineSync([S.cur.id]);}
  const remove=guard(async(id)=>{const ch=await api(base()+`/pages/${currentPage}/bubbles/${id}`,{method:'DELETE'});if(selectedBid===id)selectedBid='';changed(ch);});
  const cropOcr=guard(async(id)=>{if(!confirm('Đọc chữ trong khung này: 1 lượt gọi AI. Tiếp tục?'))return;const result=await api(base()+`/pages/${currentPage}/bubbles/${id}/ocr`,{json:{}});changed(result.chapter);});
  // Căn khung theo lòng bóng thoại: chỉ xử lý ảnh phía server, không gọi AI.
  async function fitChapter(cid,pages){
    const result=await api(`/series/${sid()}/chapters/${cid}/manga/fit-boxes`,{json:pages?{pages}:{}});
    if(S.chapter?.id===cid)changed(result.chapter);
    return result;
  }
  const fitBoxes=guard(async(cid,pages)=>{
    if(jobActive())return;
    toast('Đang căn khung theo bóng thoại…');
    const r=await fitChapter(cid,pages);
    toast(`Đã căn ${r.fitted} khung trên ${r.pages} trang${r.skipped?`; ${r.skipped} trang đang được sửa nên bỏ qua`:''}.`);
  });
  const fitAllChapters=guard(async()=>{
    if(jobActive())return;
    const list=S.chapters.filter(c=>!c.vi_only&&c.total);
    if(!list.length){toast('Chưa có chương nào đã đọc chữ.');return;}
    if(!confirm(`Căn lại khung và màu nền cho ${list.length} chương (xử lý ảnh trên máy, không tốn lượt AI). Khung đã sửa tay giữ nguyên. Tiếp tục?`))return;
    let fitted=0,done=0;
    for(const c of list){toast(`Đang căn khung: chương ${done+1}/${list.length}…`);fitted+=(await fitChapter(c.id)).fitted;done++;}
    toast(`Xong: đã căn ${fitted} khung trong ${done} chương.`);
  });
  const add=guard(async(box)=>{const ch=await api(base()+`/pages/${currentPage}/bubbles`,{json:{box,order:S.chapter.pages[currentPage].bubbles.length}});drawing=false;changed(ch);});
  // ---- Xếp chữ Việt vào bóng thoại ----
  // Mỗi bóng là một đa giác: hình bóng thật (b.shape, do server tách từ ảnh) hoặc elip/chữ nhật suy từ khung cũ.
  // Từng dòng lấy đúng bề rộng của bóng tại độ cao dòng đó; không cắt đôi một từ khi còn cỡ chữ khác xếp được.
  // Đa giác lớp phủ (tọa độ ảnh gốc).
  function outline(b,page){
    const [x,y,w,h]=b.box.map((v,i)=>v*(i%2?page.height:page.width)/1000);
    if(b.shape)return b.shape.map(([u,v])=>[x+u/1000*w,y+v/1000*h]);
    const c=geometry(b,page).cover;
    if(!oval(b))return [[c.x,c.y],[c.x+c.w,c.y],[c.x+c.w,c.y+c.h],[c.x,c.y+c.h]];
    return Array.from({length:40},(_,k)=>{const a=k/40*Math.PI*2;return [c.x+c.w/2+Math.cos(a)*c.w/2,c.y+c.h/2+Math.sin(a)*c.h/2];});
  }
  // Đoạn ngang [trái, phải] của đa giác tại độ cao y: lấy đoạn chứa trục giữa, không có thì đoạn rộng nhất.
  function chordAt(poly,y,mid){
    const xs=[];
    for(let i=0;i<poly.length;i++){const [x1,y1]=poly[i],[x2,y2]=poly[(i+1)%poly.length];if((y1<=y&&y2>y)||(y2<=y&&y1>y))xs.push(x1+(y-y1)*(x2-x1)/(y2-y1));}
    xs.sort((a,b)=>a-b);let best=null;
    for(let i=0;i+1<xs.length;i+=2){const seg=[xs[i],xs[i+1]];if(seg[0]<=mid&&mid<=seg[1])return seg;if(!best||seg[1]-seg[0]>best[1]-best[0])best=seg;}
    return best;
  }
  // Vùng chữ: khung bao (x,y,w,h) và slot(y0,y1) → {l,w} chỗ đặt một dòng, đã chừa lề so với viền bóng.
  function textArea(b,page,scale=1){
    const poly=outline(b,page).map(([x,y])=>[x*scale,y*scale]);
    const xs=poly.map(p=>p[0]),ys=poly.map(p=>p[1]),minX=Math.min(...xs),maxX=Math.max(...xs),minY=Math.min(...ys),maxY=Math.max(...ys);
    const W=maxX-minX,H=maxY-minY,rect=!b.shape&&!oval(b),padX=rect?Math.min(4*scale,W*.1):W*.07,padY=rect?Math.min(4*scale,H*.1):H*.08,mid=(minX+maxX)/2;
    return {x:minX,y:minY+padY,w:W,h:Math.max(1,H-2*padY),slot(y0,y1,size){
      let l=-Infinity,r=Infinity;
      const ys=[y0,(y0+y1)/2,y1];
      for(const [,y] of poly)if(y>y0&&y<y1)ys.push(y);
      for(const y of ys){const seg=chordAt(poly,Math.min(maxY-.01,Math.max(minY+.01,y)),mid);if(!seg)return {l:mid,w:0};l=Math.max(l,seg[0]);r=Math.min(r,seg[1]);}
      const pad=rect?padX:padX+size*.15;return {l:l+pad,w:Math.max(0,r-l-2*pad)};
    }};
  }
  function fillStyle(b){
    if(b.shape)return 'inset:0;clip-path:polygon('+b.shape.map(([u,v])=>u/10+'% '+v/10+'%').join(',')+');background:'+b.bg;
    return 'inset:'+(oval(b)?8:0)+'%;border-radius:'+(oval(b)?'50%':'4px')+';background:'+b.bg;
  }

  const measured=new WeakMap(), meter=document.createElement('canvas').getContext('2d');
  let fontRevision=0;
  // Look for similarly sized dark glyphs on neighbouring baselines outside known OCR boxes.
  // Normalized boxes are visual hints only. Never create, erase or move user text here.
  function uncoveredText(rgba,w,h,boxes){
    const count=w*h,ink=new Uint8Array(count),queue=new Int32Array(count),letters=[];
    for(let i=0;i<count;i++)ink[i]=rgba[4*i+1]<134 && rgba[4*i+3]>100?1:0;
    const minH=Math.max(5,w*.005),maxH=Math.min(58,Math.max(22,w*.037));
    for(let i=0;i<count;i++){
      if(!ink[i])continue;
      let l=i%w,r=l,t=Math.floor(i/w),b=t,head=0,tail=1;
      queue[0]=i;ink[i]=0;
      while(head<tail){
        const k=queue[head++],x=k%w,y=Math.floor(k/w);
        l=Math.min(l,x);r=Math.max(r,x);b=Math.max(b,y);
        for(let yy=Math.max(0,y-1);yy<=Math.min(h-1,y+1);yy++)
          for(let xx=Math.max(0,x-1);xx<=Math.min(w-1,x+1);xx++){
            const j=yy*w+xx;
            if(ink[j]){ink[j]=0;queue[tail++]=j;}
          }
      }
      const W=r-l+1,H=b-t+1,density=tail/(W*H);
      if(H<minH||H>maxH||W<.19*H||W>1.65*H||density<.15||density>.84)continue;
      const cx=(l+r)*500/w,cy=(t+b)*500/h;
      if(boxes.some(([x,y,a,c])=>cx>=x-3&&cx<=x+a+3&&cy>=y-2&&cy<=y+c+2))continue;
      letters.push({l,r,t,b,H});
    }
    const rows=[];
    for(const g of letters){
      let row;
      for(let j=rows.length-1;j>=0;j--){
        const a=rows[j];if(g.t-a.t>maxH)break;
        if(Math.abs(g.b-a.b)<=a.H*.23&&Math.abs(g.H-a.H)<=a.H*.28){row=a;break;}
      }
      if(!row){row={...g,glyphs:[]};rows.push(row);}
      row.glyphs.push(g);
    }
    const runs=[];
    for(const row of rows){
      let run;
      for(const g of row.glyphs.sort((a,b)=>a.l-b.l)){
        if(!run||g.l-run.r>row.H*.96){run={...g,n:1};runs.push(run);}
        else {run.r=g.r;run.n++;}
      }
    }
    const lines=runs.filter(a=>a.n>=3 && a.r-a.l>a.H*2.1).slice(0,600);
    const groups=[];
    for(const a of lines){
      const nearby=lines.some(b=>b!==a&&a.n+b.n>=8&&Math.abs(b.H-a.H)<a.H*.34&&
        Math.abs(b.b-a.b)>a.H*.96&&Math.abs(b.b-a.b)<a.H*2.55&&b.l<a.r&&b.r>a.l);
      if(!nearby)continue;
      const found=groups.find(z=>a.t-z.b<2.2*a.H&&a.l<=z.r&&a.r>=z.l);
      if(found){found.l=Math.min(found.l,a.l);found.r=Math.max(found.r,a.r);found.b=Math.max(found.b,a.b);found.n+=a.n;}
      else groups.push({...a});
    }
    return groups.sort((a,b)=>b.n-a.n).slice(0,5).map(a=>[a.l*1000/w,a.t*1000/h,(a.r-a.l+1)*1000/w,(a.b-a.t+1)*1000/h].map(Math.round));
  }

  function frameWarnings(page){
    const visible=page.bubbles.filter(b=>!b.hidden&&!junk(b));
    const base=L.pageSize(page),problems=[];
    if(!page.ocr_done){problems.push({text:'Chưa đọc chữ trên trang.'});return problems;}
    if(!visible.length && page.kind!=='credit')problems.push({text:'Không thấy khung chữ, kiểm tra trang gốc.'});
    visible.forEach((b,i)=>{
      const notes=[],[x,y,w,h]=b.box;
      if(!b.vi)notes.push('Chưa dịch');
      else {
        const area=textArea(b,page),fit=L.layout(meter,b,area,base,S.cur);
        if(fit.size<base*.61)notes.push('Chữ nhỏ so với trang');
        meter.font=fit.f.font(fit.size);
        if(fit.lines.some((line,j)=>meter.measureText(line).width>fit.slots[j].w+1)||
           fit.lines.length*fit.lh>area.h+2)notes.push('Có thể tràn khung');
      }
      if(x+w>1000||y+h>1000||w*h>112000)notes.push('Khung lớn hoặc vượt mép, kiểm tra phần tranh bị che');
      if(b.text_box){
        const [l,t,a,c]=b.text_box;
        if(l<x-4||t<y-4||l+a>x+w+4||t+c>y+h+4)notes.push('Chữ gốc có thể lộ ngoài nền');
      }
      for(const other of visible.slice(0,i)){
        const [l,t,a,c]=other.box;
        const overlap=Math.max(0,Math.min(x+w,l+a)-Math.max(x,l))*Math.max(0,Math.min(y+h,t+c)-Math.max(y,t));
        if(overlap>.16*Math.min(w*h,a*c))notes.push('Chồng khung '+(other.order+1));
      }
      if(notes.length)problems.push({bid:b.id,text:'Khung '+(b.order+1)+' · '+notes.join(' · ')});
    });
    return problems;
  }

  const checkFrames=guard(async()=>{
    if(S.pendingSave)await S.pendingSave;
    const ch=S.chapter;
    if(!ch || ch.vi_source || !canManage())return;
    const d=TranslationReview.popup('Rà khung và chữ sót',`<div class="tq-scroll tq-pad">
      <p class="hint">Đo cỡ chữ, phần tràn, khung chồng và tìm cụm nét giống chữ ngoài vùng OCR. Tranh và hiệu ứng có thể gây báo nhầm.</p>
      <div class="tq-frame-status" role="status">Đang đo chữ…</div>
      <div class="tq-list tq-frame-list"></div></div>
      <footer><span class="hint">Bấm vào một dòng để mở trang và sửa khung.</span><button class="ghost tq-missing" disabled>Tìm chữ sót bằng AI</button></footer>`);
    const status=d.querySelector('.tq-frame-status'),list=d.querySelector('.tq-frame-list');
    const cv=document.createElement('canvas'),ctx=cv.getContext('2d',{willReadFrequently:true});
    const suspected=[];
    await document.fonts.ready;
    let total=0,errors=0;
    for(let i=0;i<ch.pages.length;i++){
      if(!d.open || S.chapter!==ch)return;
      const page=ch.pages[i],problems=frameWarnings(page);
      if(page.ocr_done && page.kind!=='credit'){
        try{
          const img=new Image();img.src=pageUrl(page);
          await img.decode();
          if(!d.open||S.chapter!==ch)return;
          const scale=Math.min(1,1250/img.naturalWidth,2600/img.naturalHeight);
          const w=cv.width=Math.max(1,Math.round(img.naturalWidth*scale)),h=cv.height=Math.max(1,Math.round(img.naturalHeight*scale));
          ctx.drawImage(img,0,0,w,h);
          const boxes=page.bubbles.filter(b=>!junk(b)).map(b=>b.text_box||b.box);
          const candidates=uncoveredText(ctx.getImageData(0,0,w,h).data,w,h,boxes);
          if(candidates.length || !boxes.length)suspected.push(i);
          for(const box of candidates){
            const [x,y]=box;
            problems.push({box,text:`Có thể sót chữ · ngang ${Math.round(x/10)}%, dọc ${Math.round(y/10)}%`});
          }
        }catch(e){errors++;problems.push({text:'Chưa kiểm tra được ảnh gốc.'});}
      }
      for(const issue of problems){
        const button=document.createElement('button');
        button.className='link';button.textContent='Trang '+(i+1)+' · '+issue.text;
        button.onclick=()=>{
          if(S.chapter!==ch || !canManage())return;
          d.close();currentPage=i;S.chMode='edit';selectedBid=issue.bid||'';renderMain();
          requestAnimationFrame(()=>{
            if(selectedBid)selectBubble(selectedBid);
            if(issue.box){
              const [x,y,w,h]=issue.box,mark=document.createElement('div');
              mark.className='tq-mark';
              Object.assign(mark.style,{left:x/10+'%',top:y/10+'%',width:w/10+'%',height:h/10+'%'});
              document.querySelector('.manga-stage[data-page="'+i+'"]')?.append(mark);
              mark.scrollIntoView({block:'center'});
            }
          });
        };
        list.append(button);total++;
      }
      status.textContent=`Đã rà ${i+1}/${ch.pages.length} trang · ${total} mục cần xem${errors?' · '+errors+' ảnh chưa đọc được':''}`;
      if(i%3===0)await new Promise(resolve=>setTimeout(resolve,0));
    }
    cv.width=cv.height=1;
    if(suspected.length){
      const button=d.querySelector('.tq-missing');
      button.disabled=jobActive();button.textContent='Tìm chữ sót bằng AI · '+suspected.length+' trang';
      button.onclick=()=>{if(S.chapter===ch && canManage()){d.close();ocr(ch.id,suspected.length,true,suspected,false,true);}};
    }
  });

  function fitText(element,base){
    const stage=element.closest('.manga-stage'),page=S.chapter.pages[+stage.dataset.page];
    const bubble=page.bubbles.find(b=>b.id===element.dataset.bid);
    if(!bubble)return;
    const image=stage.querySelector('.manga-image');
    const fill=element.querySelector('.mg-fill');
    if(image.complete && image.naturalWidth && !fill.dataset.ready){
      fill.dataset.ready='true';
      const mask=L.inkMask(image,bubble,page);
      if(mask){
        fill.style.cssText='inset:0;background:transparent';
        fill.replaceChildren(mask.canvas);
      }
    }
    const scale=stage.getBoundingClientRect().width/page.width;
    if(!scale)return;
    let cached=measured.get(element);
    if(!cached || cached.revision!==fontRevision || cached.series!==S.cur){
      const area=textArea(bubble,page);
      const fit=L.layout(meter,bubble,area,base||L.pageSize(page),S.cur);
      cached={revision:fontRevision,series:S.cur,fit};
      measured.set(element,cached);
    }
    if(cached.scale===scale)return;
    cached.scale=scale;
    const {f,size,lines,slots,lh,baseline,offset}=cached.fit;
    const bx=bubble.box[0]*page.width/1000,by=bubble.box[1]*page.height/1000;
    const target=element.querySelector('.mg-text');
    Object.assign(target.style,{inset:'0'});
    Object.assign(element.style,{fontFamily:f.stack,fontSize:size*scale+'px',fontWeight:f.weight,
      fontStyle:f.italic?'italic':'normal',lineHeight:lh*scale+'px'});
    element.style.setProperty('--mg-stroke',f.stroke*size*scale+'px');
    element.dataset.lettering=f.style;
    element.classList.toggle('mg-caps',!!f.caps);
    const letters=element.querySelector('.mg-letters');
    letters.replaceChildren();
    lines.forEach((line,i)=>{
      if(i)letters.append(' ');
      const span=document.createElement('span');
      span.className='mg-line';span.textContent=line;
      Object.assign(span.style,{left:(slots[i].l-bx)*scale+'px',width:slots[i].w*scale+'px',
        top:(baseline+i*lh-offset-lh/2-by)*scale+'px'});
      letters.append(span);
    });
  }
  function fitPage(stage){
    if(!stage?.isConnected||S.chapter?.kind!=='manga')return;
    const r=stage.getBoundingClientRect();if(r.bottom< -600||r.top>innerHeight+600)return;
    const base=L.pageSize(S.chapter.pages[+stage.dataset.page]);
    stage.querySelectorAll('.manga-bubble').forEach(el=>fitText(el,base));
  }
  function fitAll(){
    if(S.chapter?.kind!=='manga')return;
    const root=document.querySelector('.mg-pages');if(!root)return;
    if(observedRoot!==root){
      pageObserver?.disconnect();nearPages.clear();observedRoot=root;
      const observer=new IntersectionObserver(entries=>{
        if(observedRoot!==root){observer.disconnect();return;}
        if(!root.isConnected){observer.disconnect();nearPages.clear();observedRoot=null;return;}
        for(const entry of entries){if(entry.isIntersecting){nearPages.add(entry.target);fitPage(entry.target);}else nearPages.delete(entry.target);}
      },{root:scroller()===document.scrollingElement?null:scroller(),rootMargin:'600px 0px'});
      pageObserver=observer;
      for(const stage of root.querySelectorAll('.manga-stage')){observer.observe(stage);const r=stage.getBoundingClientRect();if(r.bottom>=-600&&r.top<=innerHeight+600)nearPages.add(stage);}
    }
    for(const stage of nearPages)fitPage(stage);
  }
  const exportCanvas=async(index,chapter=S.chapter,series=S.cur)=>{
    const page=chapter.pages[index],image=new Image();image.src=pageUrl(page,series.id);
    const shown=chapter.vi_source?[]:page.bubbles.filter(b=>!b.hidden&&b.vi&&!junk(b));
    const loads=new Set(shown.map(b=>L.face(b,series).font(16)));
    await Promise.all([image.decode(), ...Array.from(loads,font=>document.fonts.load(font,'KẺ MẠNH ƠI! ư ế'))]);
    await document.fonts.ready;
    const canvas=document.createElement('canvas');canvas.width=page.width;canvas.height=page.height;
    const ctx=canvas.getContext('2d');ctx.drawImage(image,0,0,page.width,page.height);
    const base=L.pageSize(page);
    // All erasure precedes lettering, including adjacent balloons.
    for(const b of shown){
      const mask=L.inkMask(image,b,page);
      if(mask){ctx.drawImage(mask.canvas,mask.x,mask.y);continue;}
      ctx.beginPath();outline(b,page).forEach(([x,y],i)=>i?ctx.lineTo(x,y):ctx.moveTo(x,y));
      ctx.closePath();ctx.fillStyle=b.bg;ctx.fill();
    }
    for(const b of shown){
      ctx.save();
      const {f,size,lines,slots,lh,baseline}=L.layout(ctx,b,textArea(b,page),base,series);
      ctx.font=f.font(size);ctx.fillStyle=ctx.strokeStyle=inkColor(b.bg);ctx.textBaseline='alphabetic';ctx.textAlign=b.align;
      ctx.lineJoin='round';ctx.lineWidth=size*f.stroke;
      lines.forEach((line,i)=>{
        const slot=slots[i],x=b.align==='center'?slot.l+slot.w/2:slot.l,y=baseline+i*lh;
        if(f.stroke)ctx.strokeText(line,x,y);
        ctx.fillText(line,x,y);
      });
      ctx.restore();
    }
    return canvas;
  };
  function download(blob,name){const a=document.createElement('a'),url=URL.createObjectURL(blob);a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),60000);}
  const exportPage=guard(async()=>{const canvas=await exportCanvas(currentPage);download(await new Promise(resolve=>canvas.toBlob(resolve,'image/png')),`page-${currentPage+1}.png`);});
  function zipStore(entries){
    const encoder=new TextEncoder(),parts=[],central=[];let offset=0,centralSize=0;
    const crc=data=>{let value=0xffffffff;for(const byte of data){value^=byte;for(let n=0;n<8;n++)value=(value>>>1)^((value&1)?0xedb88320:0);}return (value^0xffffffff)>>>0;};
    const header=(size)=>{const bytes=new Uint8Array(size);return [bytes,new DataView(bytes.buffer)];};
    for(const [name,data] of entries){
      const filename=encoder.encode(name),checksum=crc(data),[local,v]=header(30);v.setUint32(0,0x04034b50,true);v.setUint16(4,20,true);v.setUint16(6,0x800,true);v.setUint32(14,checksum,true);v.setUint32(18,data.length,true);v.setUint32(22,data.length,true);v.setUint16(26,filename.length,true);
      parts.push(local,filename,data);const [directory,d]=header(46);d.setUint32(0,0x02014b50,true);d.setUint16(4,20,true);d.setUint16(6,20,true);d.setUint16(8,0x800,true);d.setUint32(16,checksum,true);d.setUint32(20,data.length,true);d.setUint32(24,data.length,true);d.setUint16(28,filename.length,true);d.setUint32(42,offset,true);central.push(directory,filename);centralSize+=46+filename.length;offset+=30+filename.length+data.length;
    }
    const [end,e]=header(22);e.setUint32(0,0x06054b50,true);e.setUint16(8,entries.length,true);e.setUint16(10,entries.length,true);e.setUint32(12,centralSize,true);e.setUint32(16,offset,true);return new Blob([...parts,...central,end],{type:'application/zip'});
  }
  function exportMessage(){return exportState?`${exportBusy?'Đang xuất':exportState.error?'Xuất lỗi ở':'Đã xuất'} trang ${exportState.done}/${exportState.total} (${exportState.format.toUpperCase()})`:'';}
  function paintExport(){
    const panel=document.querySelector('.mg-export-progress');if(!panel)return;panel.hidden=false;
    panel.querySelector('span').textContent=exportMessage();const progress=panel.querySelector('progress');progress.max=exportState.total;progress.value=exportState.done;
    $$('.mg-export-action').forEach(b=>b.disabled=exportBusy);
  }
  const exportCbz=guard(async(format=exportFormat)=>{
    if(exportBusy)return;if(!['png','jpeg'].includes(format))throw Error('Định dạng CBZ không hợp lệ.');
    const chapter=S.chapter,series=S.cur,entries=[];exportBusy=true;exportState={done:0,total:chapter.pages.length,format};paintExport();
    try{
      for(let i=0;i<chapter.pages.length;i++){
        const canvas=await exportCanvas(i,chapter,series);
        if(format==='jpeg'){const ctx=canvas.getContext('2d');ctx.globalCompositeOperation='destination-over';ctx.fillStyle='#ffffff';ctx.fillRect(0,0,canvas.width,canvas.height);}
        const blob=await new Promise(r=>canvas.toBlob(r,format==='jpeg'?'image/jpeg':'image/png',.92));
        if(!blob)throw Error('Không tạo được ảnh xuất.');
        entries.push([`${String(i+1).padStart(4,'0')}.${format==='jpeg'?'jpg':'png'}`,new Uint8Array(await blob.arrayBuffer())]);
        canvas.width=canvas.height=0;exportState.done=i+1;paintExport();await new Promise(requestAnimationFrame);
      }
      download(zipStore(entries),`chapter-${chapter.number}${format==='jpeg'?'-jpeg':''}.cbz`);
    }catch(error){exportState.error=true;throw error;}finally{exportBusy=false;paintExport();}
  });
  function selectBubble(id,scroll=true){
    selectedBid=id;
    $$('.manga-bubble').forEach(el=>el.classList.toggle('is-selected',el.dataset.bid===id));
    $$('.mg-bubble-editor').forEach(el=>el.classList.toggle('is-selected',el.dataset.editBid===id));
    if(scroll)document.querySelector(`[data-edit-bid="${id}"]`)?.scrollIntoView({block:'nearest',behavior:'smooth'});
  }
  document.addEventListener('dragstart',e=>{const item=e.target.closest?.('[data-upload]');if(item)e.dataTransfer.setData('text/plain',item.dataset.upload);});
  document.addEventListener('dragover',e=>{if(e.target.closest?.('.manga-import'))e.preventDefault();});
  document.addEventListener('drop',e=>{const panel=e.target.closest?.('.manga-import');if(!panel)return;e.preventDefault();if(e.dataTransfer.files.length)choose(e.dataTransfer.files);else {const target=e.target.closest('[data-upload]'),from=+e.dataTransfer.getData('text/plain');if(target&&uploadFiles[from]){const file=uploadFiles.splice(from,1)[0];uploadFiles.splice(+target.dataset.upload,0,file);showUploads();}}});
  document.addEventListener('pointerdown',e=>{
    const stage=e.target.closest?.('.manga-stage');if(!stage||!S.chapter)return;
    if(!editable()){drag={swipe:true,x:e.clientX,y:e.clientY,started:performance.now()};const bubble=e.target.closest('.manga-bubble');if(bubble){bubble.classList.add('mg-reveal');const reset=()=>bubble.classList.remove('mg-reveal');drag.reset=reset;}return;}
    const target=e.target.closest('.manga-bubble'),rect=stage.getBoundingClientRect();
    if(drawing&&!target){drag={draw:true,x:e.clientX,y:e.clientY,rect,stage};stage.setPointerCapture(e.pointerId);return;}
    if(!target||jobActive())return;const b=S.chapter.pages[+stage.dataset.page].bubbles.find(b=>b.id===target.dataset.bid);
    selectBubble(b.id,false);target.focus({preventScroll:true});
    drag={x:e.clientX,y:e.clientY,rect,box:[...b.box],target,id:b.id,resize:e.target.classList.contains('mg-resize')};target.setPointerCapture(e.pointerId);e.preventDefault();
  });
  document.addEventListener('pointermove',e=>{
    if(!drag||drag.swipe||drag.draw)return;const dx=(e.clientX-drag.x)/drag.rect.width*1000,dy=(e.clientY-drag.y)/drag.rect.height*1000;
    const [x,y,w,h]=drag.box;drag.next=drag.resize?[x,y,Math.max(5,Math.min(1000-x,w+dx)),Math.max(5,Math.min(1000-y,h+dy))]:[Math.max(0,Math.min(1000-w,x+dx)),Math.max(0,Math.min(1000-h,y+dy)),w,h];
    if(drag.resize){drag.target.style.width=drag.next[2]/10+'%';drag.target.style.height=drag.next[3]/10+'%';}else drag.target.style.transform=`translate(${(drag.next[0]-x)/1000*drag.rect.width}px,${(drag.next[1]-y)/1000*drag.rect.height}px)`;
  });
  document.addEventListener('pointerup',e=>{
    if(!drag)return;const d=drag;drag=null;
    if(d.swipe){
      d.reset?.();
      const dx=e.clientX-d.x,dy=e.clientY-d.y;
      const balloon=e.target.closest?.('.manga-bubble');
      if(balloon&&d.reset&&Math.hypot(dx,dy)<6&&performance.now()-d.started<420){
        quickBubble(balloon);return;
      }
      if(vertical||zoom>100)return;if(Math.abs(dx)>60&&Math.abs(dx)>Math.abs(dy))go((dx>0?1:-1)*(S.cur.reading_direction==='rtl'?1:-1));else if(Math.abs(dx)<5&&e.target.classList.contains('manga-image'))go((e.clientX-e.target.getBoundingClientRect().left<e.target.clientWidth/2?1:-1)*(S.cur.reading_direction==='rtl'?1:-1));return;}
    if(d.draw){const x=Math.max(0,Math.min(d.x,e.clientX)-d.rect.left),y=Math.max(0,Math.min(d.y,e.clientY)-d.rect.top);const box=[x/d.rect.width*1000,y/d.rect.height*1000,Math.abs(e.clientX-d.x)/d.rect.width*1000,Math.abs(e.clientY-d.y)/d.rect.height*1000].map(Math.round);box[2]=Math.min(box[2],1000-box[0]);box[3]=Math.min(box[3],1000-box[1]);if(box[2]>5&&box[3]>5)add(box);return;}
    if(d.next)patch(d.id,{box:d.next.map(Math.round)});else selectBubble(d.id);
  });
  function quickBubble(el){
    const index=S.chapter.paragraphs.findIndex(p=>p.bubble===el.dataset.bid);
    if(index>=0)TranslationReview.quick(index+1);
  }
  document.addEventListener('pointercancel',()=>{drag?.reset?.();if(drag&&!drag.swipe)renderMain();drag=null;});
  document.addEventListener('keydown',e=>{
    if(S.chapter?.kind!=='manga')return;
    if(e.key==='Tab'&&e.target.classList.contains('mg-vi')){const inputs=$$('.mg-vi'),i=inputs.indexOf(e.target);e.preventDefault();inputs[(i+(e.shiftKey?-1:1)+inputs.length)%inputs.length].focus();return;}
    if(document.querySelector('.tq-dialog[open]') || /INPUT|TEXTAREA|SELECT/.test(e.target.tagName))return;
    if(!editable()&&e.key==='Enter'&&e.target.matches('.manga-bubble')){
      e.preventDefault();e.stopImmediatePropagation();quickBubble(e.target);return;
    }
    if(e.key==='Delete'&&editable()&&selectedBid&&!jobActive()){e.preventDefault();e.stopImmediatePropagation();remove(selectedBid);return;}
    if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.stopImmediatePropagation();e.preventDefault();go((e.key==='ArrowLeft'?1:-1)*(S.cur.reading_direction==='rtl'?1:-1));}
  },true);
  window.addEventListener('resize',fitAll);document.fonts.ready.then(fitAll);document.fonts.addEventListener('loadingdone',()=>{fontRevision++;fitAll();});
  const viSource=guard(async(value)=>{
    if(jobActive())return;
    const has=S.chapter.pages.some(p=>p.bubbles.some(b=>b.vi));
    const text=value?'Đánh dấu chương này là ảnh đã có chữ tiếng Việt: chương không được dịch, chữ trên ảnh (đọc bằng OCR) làm bản dịch mẫu cho các chương sau.':'Bỏ đánh dấu: chương sẽ được OCR theo ngôn ngữ gốc rồi dịch như bình thường.';
    if(!confirm(text+(has?' Khung và chữ hiện có sẽ bị xóa, cần OCR lại.':'')+' Tiếp tục?'))return;
    S.chapter=await api(base()+'/manga/vi-source',{json:{value,confirm:has}});await refreshCurrent();renderMain();
    toast(value?'Đã đánh dấu bản Việt có sẵn. Bấm "Đọc chữ Việt (OCR)" trong danh sách chương.':'Đã bỏ đánh dấu bản Việt.');
  });
  const spelling=guard(async(cid)=>{if(jobActive()||!confirm('Kiểm tra âm tiết trên máy và dịch lại khung nghi lỗi, rồi AI soát lỗi gõ dấu (vd BÓN TỐI → BÓNG TỐI) cho mọi khung, khoảng 1 lượt gọi cho mỗi 60 khung. Khung sửa tay được giữ. Tiếp tục?'))return;S.job=await api(`/series/${sid()}/chapters/${cid}/manga/spelling`,{json:{}});S.lastDone=-1;startPolling();render();});
  return {endPage,thumbnails,toggleCover,flip,arrange,zoomBy,prevChapter:guard(async()=>{const prev=neighbors().prev;if(prev)await openChapter(prev.id);}),chaptersHtml,settingsHtml,readerHtml,choose,upload,settings,ocr,spelling,viSource,fitBoxes,fitAllChapters,patch,checkFrames,uncoveredText,frameWarnings,confirmRoles,remove,cropOcr,go,nextChapter,fitAll,fitPage,fitText,exportCanvas,exportPage,exportCbz,zipStore,selectBubble,setExportFormat(value){if(['png','jpeg'].includes(value))exportFormat=value;},
    position:()=>currentPage,bookmark(){setBm(getBm()===currentPage?null:currentPage);rememberPage();renderMain();},
    trackPosition(){if(vertical&&!editable()){let best=0;for(const page of $$('.manga-stage')){const r=page.getBoundingClientRect(),visible=Math.max(0,Math.min(innerHeight,r.bottom)-Math.max(0,r.top));if(visible>best){best=visible;currentPage=+page.dataset.page;}}}rememberPage();},
    moveUpload(i,delta){const j=i+delta;if(j>=0&&j<uploadFiles.length){[uploadFiles[i],uploadFiles[j]]=[uploadFiles[j],uploadFiles[i]];showUploads();}},removeUpload(i){uploadFiles.splice(i,1);showUploads();},
    setMode(value){mode=value;renderMain();},toggleScroll(){arrange(vertical?'single':'vertical');},edit(){S.chMode=editable()?'read':'edit';renderMain();},draw(){drawing=!drawing;renderMain();toast(drawing?'Kéo trên ảnh để vẽ khung.':'Đã tắt vẽ khung.');}};
})();
