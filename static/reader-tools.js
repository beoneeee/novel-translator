'use strict';
window.NTDesk=(()=>{
  const fmt=n=>Number(n||0).toLocaleString('vi-VN');
  const when=t=>new Date(t).toLocaleString('vi-VN',{day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit'});
  const get=(name,fallback='')=>{try{return localStorage.getItem('nt.desk.'+name)??fallback;}catch{return fallback;}};
  const put=(name,value)=>{try{localStorage.setItem('nt.desk.'+name,value);}catch{}};
  const tabs=()=>[['shelf','Bộ sưu tập'],['history','Lịch sử đọc'],['sync','Đồng bộ'],...(!S.readerOnly&&!NTOffline.offline?[['usage','Sử dụng API'],['vault','Sao lưu']]:[])];
  let autoChecked=false;
  function mount(){
    const home=document.querySelector('#library-root');
    if(home && document.querySelector('.desk-strip')?.dataset.local!==String(!S.readerOnly&&!NTOffline.offline))document.querySelector('.desk-strip')?.remove();
    if(home && !document.querySelector('.desk-strip')){
      const strip=document.createElement('nav');strip.className='desk-strip';strip.dataset.local=String(!S.readerOnly&&!NTOffline.offline);strip.setAttribute('aria-label','Công cụ thư viện');
      strip.innerHTML=tabs().map(([id,title])=>`<button data-tool="${id}" onclick="NTDesk.open('${id}')">${title}</button>`).join('');
      home.before(strip);
    }
    if(home && !S.readerOnly && !NTOffline.offline && !autoChecked && S.meta){
      autoChecked=true;
      api('/desk/backups').then(async info=>{
        if(info.daily&&!info.busy&&!jobActive()){
          await NTOffline.flushReading();
          await api('/desk/backups',{json:{action:'daily'}});
        }
      }).catch(e=>{if(!NTOffline.offline)console.warn('Sao lưu thư viện',e.message);});
    }
    mountNovel();
  }
  function open(tab='shelf'){
    const d=TranslationReview.popup('Thư viện của bạn',`<div class="desk-tabs"></div><div class="tq-scroll tq-pad desk-panel"></div>`,'desk-window');
    const host=d.querySelector('.desk-panel'),nav=d.querySelector('.desk-tabs');
    let busy=false,sequence=0;
    const safe=fn=>async(...args)=>{
      if(busy)return;
      busy=true;
      try{await fn(...args);}catch(e){
        if(!d.open)return;
        const p=document.createElement('p');p.className='warn';p.setAttribute('role','alert');p.textContent=e.message||String(e);host.prepend(p);
      }finally{busy=false;}
    };
    async function show(id){
      const n=++sequence;
      tab=id;
      nav.innerHTML=tabs().map(([key,title])=>`<button data-tabid="${key}" aria-pressed="${id===key}">${title}</button>`).join('');
      host.innerHTML='<p class="hint">Đang tải…</p>';host.scrollTop=0;
      const page=document.createElement('div');host.replaceChildren(page);
      const render={shelf,history:historyList,sync,usage,vault}[id];
      if(render && tabs().some(x=>x[0]===id))await render(page);
      if(n===sequence)host.scrollTop=0;
    }
    nav.onclick=e=>{if(e.target.dataset.tabid)safe(show)(e.target.dataset.tabid);};
    const jump=safe(async (book,cid)=>{
      d.close();
      if(!readingWorkspace())await switchWorkspace('read');
      if(!readingWorkspace())return;
      await openSeries(book.id);
      if(cid&&S.cur?.id===book.id&&S.chapters.some(x=>x.id===cid))await openChapter(cid);
    });
    function shelf(page){
      const tags=book=>rd(book.id).library?.collections||[];
      const all=[...new Set(S.series.flatMap(tags))].sort((a,b)=>a.localeCompare(b,'vi'));
      page.innerHTML=`<div class="desk-pair"><label>Bộ sưu tập<select class="desk-tags"><option value="">Tất cả truyện</option>${all.map(s=>`<option>${esc(s)}</option>`).join('')}</select></label>
        <label>Tìm trong thư viện<input type="search" placeholder="Tên truyện…"></label></div>
        <div class="desk-books"></div>`;
      const sel=page.querySelector('select'),search=page.querySelector('input'),list=page.querySelector('.desk-books');
      function draw(){
        const arr=S.series.filter(b=>(!sel.value||tags(b).includes(sel.value))&&b.title.toLowerCase().includes(search.value.toLowerCase()));
        list.innerHTML=arr.map((b,i)=>{
          const r=rd(b.id),labels=tags(b),latest=r.last;
          const label=b.cover?`<img alt="" loading="lazy" src="${esc(seriesCoverPath(b))}">`:esc(b.title.trim().slice(0,1));
          return `<article class="desk-book"><div class="desk-title"><div class="desk-cover">${label}</div><div><button class="link desk-name"  data-jump="${i}">${esc(b.title)}</button>
            <div class="hint">${b.content_type==='manga'?'Manga':'Light Novel'} · ${latest?`Chương ${esc(latest.number)} · ${Math.round(Number(latest.progress)||0)}% chương`:'Chưa đọc'}</div>
            ${labels.map(t=>`<span class="desk-chip">${esc(t)}</span>`).join('')}</div></div>
            <button class="ghost small" data-tag="${i}">${labels.length?'Chỉnh nhóm':'+ Thêm vào nhóm'}</button>
            <form data-id="${i}" hidden><label>Tên nhóm, cách nhau bằng dấu phẩy<input maxlength="500" value="${esc(labels.join(', '))}" placeholder="Đọc cuối tuần, Yêu thích"></label>
              <button class="primary small">Lưu</button><button type="button" class="ghost small" data-cancel>Hủy</button></form></article>`;
        }).join('')||'<p class="hint">Chưa có truyện phù hợp.</p>';
        list.onclick=e=>{
          const b=e.target.dataset;
          if(b.jump!=null)jump(arr[+b.jump],rd(arr[+b.jump].id).last?.cid);
          if(b.tag!=null){const form=e.target.closest('article').querySelector('form');form.hidden=!form.hidden;if(!form.hidden)form.querySelector('input').focus();}
          if(b.cancel!=null)e.target.closest('form').hidden=true;
        };
        list.onsubmit=e=>{
          e.preventDefault();
          const input=e.target.querySelector('input'),names=input.value.split(',').map(t=>t.trim().replace(/\s+/g,' ')).filter(Boolean);
          if(names.length>24||names.some(s=>s.length>48)){input.setCustomValidity('Tối đa 24 nhóm, mỗi tên dài tối đa 48 ký tự.');input.reportValidity();input.oninput=()=>input.setCustomValidity('');return;}
          const groups=[...new Map(names.map(t=>[t.toLowerCase(),t])).values()];
          setLibraryState(arr[+e.target.dataset.id].id,{collections:groups});shelf(page);
        };
      }
      sel.onchange=draw;search.oninput=draw;draw();
    }
    function historyList(page){
      const rows=S.series.flatMap(b=>{
        const r=rd(b.id),last=r.last||{},dates={...r.pos_at};
        if(last.cid)dates[last.cid]=Math.max(Number(last.at)||0,Number(dates[last.cid])||0);
        return Object.entries(dates).filter(([cid,at])=>/^\d+(\.\d+)?$/.test(cid)&&Number(at)>0)
          .map(([cid,at])=>({b,cid,at,atLine:r.pos?.[cid]??0,last:last.cid===cid?last:null}));
      }).sort((a,b)=>b.at-a.at).slice(0,100);
      page.innerHTML='<p class="hint">100 chương mở gần nhất, theo thời điểm đọc trên các thiết bị đã đồng bộ.</p>'+ (rows.map(({b,cid,at,atLine,last},i)=>`<button data-row="${i}" class="desk-result">
        <b>${esc(b.title)}</b><span>Chương ${+cid} · ${b.content_type==='manga'?'Trang '+(Number(atLine)+1):'Đoạn '+Math.max(1,Number(atLine))} ${last?' · '+Math.round(Number(last.progress)||0)+'%':''}</span>
        <small>${esc(when(at))}</small></button>`).join('')||'<p>Chưa có lịch sử đọc.</p>');
      page.onclick=e=>{const button=e.target.closest('[data-row]');if(button){const r=rows[+button.dataset.row];jump(r.b,r.cid);}};
    }
    function sync(page){
      const n=NTOffline.pendingSync(),last=+get('synced');
      page.innerHTML=`<h4>${NTOffline.offline?'Đang dùng bản ngoại tuyến':'Tiến độ đọc trên thiết bị này'}</h4>
       <p>${n?fmt(n)+' bộ còn thay đổi chưa gửi':'Không còn thay đổi chờ gửi'}.</p>
       <p class="hint">Đồng bộ vị trí đọc, đánh dấu, sổ tay và bộ sưu tập với máy chủ của bạn. Máy tính và điện thoại cần mở cùng máy chủ.</p>
       ${last?`<p>Lần đồng bộ thủ công gần nhất · ${esc(when(last))}</p>`:''}
       <button class="primary desk-sync">Đồng bộ ngay</button><p role="status"></p>`;
      const btn=page.querySelector('button'),status=page.querySelector('[role=status]');
      btn.onclick=safe(async()=>{
        btn.disabled=true;status.textContent='Đang gửi thay đổi và nhận tiến độ mới…';
        try{
          if(NTOffline.offline)await NTOffline.reconnect();
          await NTOffline.flushReading();
          if(NTOffline.offline || NTOffline.pendingSync())throw Error('Còn dữ liệu chờ đồng bộ. Kiểm tra kết nối tới máy chủ.');
          const fresh=await api('/reading');
          if(NTOffline.offline || NTOffline.pendingSync())throw Error('Chưa xác nhận được đồng bộ.');
          S.reading=fresh;put('synced',Date.now());renderMain();sync(page);
          page.querySelector('[role=status]').textContent='Đã đồng bộ tiến độ đọc.';
        }finally{btn.disabled=false;}
      });
    }
    async function usage(page,days=30){
      const result=await api('/desk/usage?days='+days),rows=result.rows;
      const summaries=new Map(),daily=new Map();
      for(const row of rows){
        const key=JSON.stringify([row.provider,row.model]);
        let s=summaries.get(key);
        if(!s){s={provider:row.provider,model:row.model,key,requests:0,failures:0,cut:0,quota:0,tokens_in:0,tokens_out:0,cached:0,elapsed:0};summaries.set(key,s);}
        for(const k of ['requests','failures','cut','quota','tokens_in','tokens_out','cached','elapsed'])s[k]+=row[k];
        daily.set(row.day,(daily.get(row.day)||0)+row.tokens_in+row.tokens_out);
      }
      const models=[...summaries.values()],peak=Math.max(1,...daily.values());
      const today=daily.get(result.today)||0,total=[...daily.values()].reduce((a,b)=>a+b,0);
      page.innerHTML=`<div class="desk-pair"><label>Khoảng thời gian<select>${[1,7,30,90].map(n=>`<option value="${n}" ${n===days?'selected':''}>${n===1?'Hôm nay':n+' ngày'}</option>`).join('')}</select></label>
      <label>Mốc theo dõi token mỗi ngày<input class="desk-limit" type="number" min="0" step="1" value="${esc(get('budget'))}" placeholder="Tùy chọn"></label></div>
      <div class="desk-metrics"><div><small>Token hôm nay</small><strong>${fmt(today)}</strong></div><div><small>Trong kỳ</small><strong>${fmt(total)}</strong></div><div><small>Chi phí ước tính</small><strong class="desk-cost">—</strong></div></div>
      <div class="desk-budget"></div>
      <p class="hint">Mốc do bạn đặt để theo dõi. Không chặn dịch và không lấy số dư của nhà cung cấp. Dữ liệu tính từ ngày nâng cấp, mỗi lượt tính cả thời gian chờ và thử lại nội bộ.</p>
      ${models.map((m,i)=>`<article class="desk-model"><b>${esc(m.provider)} · ${esc(m.model||'Mặc định')}</b>
        <p>${fmt(m.requests)} lượt · ${fmt(m.failures)} lỗi (${fmt(m.quota)} hết hạn mức) · ${m.cut} bị cắt · ${(m.elapsed/m.requests).toFixed(1)} giây/lượt</p>
        <p>${fmt(m.tokens_in)} vào · ${fmt(m.tokens_out)} ra · ${fmt(m.cached)} token bộ nhớ đệm</p>
        <details><summary>Đơn giá USD / triệu token</summary><div class="desk-pair">${['Đầu vào','Đầu ra'].map((t,j)=>`<label>${t}<input type="number" step="any" min="0" data-rate="${i}" data-idx="${j}"></label>`).join('')}</div></details>
        <small class="desk-model-cost"></small></article>`).join('')||'<p>Chưa ghi nhận lượt dùng API trong khoảng này.</p>'}
        ${daily.size?`<details><summary>Token theo ngày</summary>${[...daily].map(([day,value])=>`<div class="desk-day"><span>${esc(day)}</span><progress max="${peak}" value="${value}"></progress><span>${fmt(value)}</span></div>`).join('')}</details>`:''}
        <p class="hint">Giá lưu trên trình duyệt và dùng chung với màn hình ước tính. Tính theo token được trả về, chưa trừ ưu đãi bộ nhớ đệm hay gói miễn phí.</p>`;
      page.querySelector('select').onchange=e=>safe(usage)(page,+e.target.value);
      const limit=page.querySelector('.desk-limit');
      const prices=models.map((m,i)=>{
        let pair=[];try{pair=JSON.parse(localStorage.getItem('nt-rate-'+m.key))||[];}catch{}
        const fields=[...page.querySelectorAll('[data-rate="'+i+'"]')];
        fields.forEach((el,j)=>{el.value=pair[j]??'';});
        return fields;
      });
      function compute(){
        const cap=Math.max(0,Math.floor(+limit.value));put('budget',cap||'');
        page.querySelector('.desk-budget').innerHTML=cap?`<progress max="${cap}" value="${today}"></progress> <span class="${today>=cap?'warn':''}">${today>=cap?'Đã đạt mốc':'Còn '+fmt(cap-today)+' token đến mốc'}</span>`:'';
        let amount=0,known=0;
        prices.forEach((fields,i)=>{
          const m=models[i],rates=fields.map(f=>f.value);
          if(fields.every(f=>f.validity.valid)){try{localStorage.setItem('nt-rate-'+m.key,JSON.stringify(rates));}catch{}}
          const ok=fields.every(f=>f.value!==''&&f.validity.valid);
          const cost=(m.tokens_in*+rates[0]+m.tokens_out*+rates[1])/1e6;
          if(ok){known++;amount+=cost;}
          page.querySelectorAll('.desk-model-cost')[i].textContent=ok?'≈ '+cost.toFixed(5)+' USD':'Chưa đủ đơn giá';
        });
        page.querySelector('.desk-cost').textContent=known!==models.length?'Thiếu giá':amount.toFixed(4)+' USD';
      }
      page.oninput=compute;compute();
    }
    async function vault(page){
      const result=await api('/desk/backups');
      page.innerHTML=`<h4>Bản sao trên máy chủ</h4>
       <p class="hint">Lưu chương, ảnh, ghi chú, hồ sơ và tiến độ trong data/library-vault. Các bản dùng chung tệp giống nhau để tiết kiệm dung lượng. Không chứa .env hay khóa API.</p>
       <label class="check"><input type="checkbox" class="desk-daily" ${result.daily?'checked':''}> Sao lưu mỗi ngày khi mở thư viện trên máy chủ</label>
       <p class="hint">Phục hồi tạo bộ truyện riêng, giữ nguyên bản hiện có. Các bản sao trên cùng ổ đĩa vẫn có thể mất nếu ổ hỏng.</p>
       <button class="primary desk-save" ${result.busy?'disabled':''}>Sao lưu thư viện</button>
       <button class="ghost desk-reload">Làm mới</button>
       <p role="status">${result.busy?'Đang xử lý bản sao…':''}</p>
       ${result.snapshots.map((r,i)=>`<article class="desk-model"><b>${esc(when(r.at))} · ${r.auto?'Hằng ngày':'Thủ công'}</b>
        <p>${r.books.length} bộ · ${fmt(r.count)} tệp · ${(r.size/1048576).toFixed(1)} MB nội dung</p>
        <div class="desk-recover"><select aria-label="Bộ truyện muốn phục hồi">${r.books.map(b=>`<option value="${esc(b.id)}">${esc(b.title)}</option>`).join('')}</select>
        <button class="ghost" data-restore="${i}">Phục hồi bản sao</button></div></article>`).join('')||'<p>Chưa có bản sao.</p>'}`;
      const status=page.querySelector('[role=status]'),daily=page.querySelector('.desk-daily');
      daily.onchange=safe(async()=>{
        try{await api('/desk/backups',{json:{action:'preference',daily:daily.checked}});status.textContent='Đã lưu lựa chọn.';}
        catch(e){daily.checked=!daily.checked;throw e;}
      });
      page.onclick=safe(async e=>{
        const btn=e.target.closest('button');if(!btn)return;
        if(btn.classList.contains('desk-reload'))return vault(page);
        let json={action:'create'};
        if(btn.dataset.restore!=null){
          const info=result.snapshots[+btn.dataset.restore],select=btn.parentElement.querySelector('select');
          if(!confirm('Tạo bản khôi phục riêng cho '+select.selectedOptions[0].text+' từ '+when(info.at)+'? Bản hiện tại vẫn giữ nguyên.'))return;
          json={action:'restore',series:select.value,snapshot:info.id};
        }
        btn.disabled=true;status.textContent=json.action==='create'?'Đang sao lưu thư viện…':'Đang kiểm tra dữ liệu và phục hồi…';
        try{
          await NTOffline.flushReading();
          if(NTOffline.pendingSync())throw Error('Còn thay đổi chờ đồng bộ. Hãy đồng bộ trước khi sao lưu.');
          const data=await api('/desk/backups',{json});
          if(data.id){await loadSeries();await loadReading();render();}
          await vault(page);
          page.querySelector('[role=status]').textContent=data.id?'Đã tạo '+data.title:'Đã sao lưu thư viện.';
        }finally{btn.disabled=false;if(status.isConnected)status.textContent='';}
      });
    }
    safe(show)(tab);
  }

  let pageIndex=0,anchor=0,offset=0,active=null,measureWatch=null,swipe=null;
  const paged=()=>active?.isConnected && active.classList.contains('desk-paper');
  const width=()=>active.clientWidth+40;
  const count=()=>Math.max(1,Math.round((active.scrollWidth+40)/width()));
  // Use UTF-16 offsets, including annotated text and inline glossary links.
  function glyph(p,at){
    const nodes=document.createTreeWalker(p,NodeFilter.SHOW_TEXT),range=document.createRange();
    for(let node;node=nodes.nextNode();){
      if(at>=node.length){at-=node.length;continue;}
      range.setStart(node,at);range.setEnd(node,at+1);
      return range.getClientRects()[0];
    }
  }
  function firstOffset(p,edge,axis='right'){
    let lo=0,hi=p.textContent.length;
    while(lo<hi){
      const mid=(lo+hi)>>1,box=glyph(p,mid);
      if(box&&box[axis]>edge)hi=mid;else lo=mid+1;
    }
    return lo<p.textContent.length?lo:0;
  }
  function remaining(pct){
    const el=$('.desk-eta');if(!el)return;
    const mins=Math.ceil(Number(el.dataset.minutes)*(100-pct)/100);
    el.textContent=mins?'Còn khoảng '+mins+' phút':'Cuối chương';
  }
  function resumeScroll(i,at){
    const p=document.getElementById('p-'+i);
    if(!at||!p)return false;
    const r=glyph(p,at);if(!r)return false;
    const scroll=scroller(),edge=Math.max(barBottom(),scroll===document.scrollingElement?0:scroll.getBoundingClientRect().top);
    scroll.scrollBy({top:r.top-edge,behavior:'instant'});return true;
  }
  function visible(){
    if(!paged())return 0;
    const box=active.getBoundingClientRect();
    for(const p of active.querySelectorAll('[data-i]')){
      if([...p.getClientRects()].some(r=>r.right>box.left+1&&r.left<box.right-1))return +p.dataset.i;
    }
    return 0;
  }
  function percent(){return paged()?Math.round((pageIndex+1)/count()*100):null;}
  function updatePage(index,remember=true){
    if(!paged()||!active.clientWidth)return;
    const n=count();pageIndex=Math.min(n-1,Math.max(0,index));
    active.scrollLeft=pageIndex*width();
    remaining(100*pageIndex/n);
    const label=$('.desk-current');
    if(label)label.textContent=(pageIndex+1)+' / '+n;
    const prev=$('.desk-prev'),next=$('.desk-next');
    if(prev)prev.disabled=!pageIndex;if(next)next.disabled=pageIndex===n-1;
    for(const el of $$('#readpct,#mobile-readpct'))el.textContent=percent()+'%';
    const bar=$('#read-progress');if(bar)bar.style.transform='scaleX('+(percent()/100)+')';
    if(remember){
      anchor=visible();
      const p=active.querySelector('[data-i="'+anchor+'"]');
      offset=p?firstOffset(p,active.getBoundingClientRect().left+1):0;
      setPos(anchor,offset);saveLast(anchor);
    }
  }
  function seek(i,remember=false,at=0){
    if(!paged())return false;
    const p=active.querySelector('[data-i="'+Number(i)+'"]');
    // Never replace the resume character with an earlier paragraph on reflow.
    anchor=Number(i);offset=at;
    const left=(p&&at?glyph(p,at)?.left:null)??p?.getClientRects()[0]?.left;
    const x=left==null?0:left-active.getBoundingClientRect().left+active.scrollLeft;
    updatePage(Math.floor((x+4)/width()),remember);
    return true;
  }
  function turn(step){
    if(!paged())return;
    updatePage(pageIndex+step);
    if(step>0 && pageIndex===count()-1 && count()>1)recordReadingActivity(0,true);
  }
  function mountNovel(){
    measureWatch?.disconnect();measureWatch=null;
    active=null;
    const paper=$('#rows .reading'),toolbar=$('.desk-reading');
    if(!paper||!toolbar||!S.chapter||S.chapter.kind==='manga'||S.chMode!=='read')return;
    active=paper;
    const book=get('book')==='on';
    paper.classList.toggle('desk-paper',book);
    toolbar.classList.toggle('is-book',book);
    toolbar.querySelector('.desk-mode').textContent=book?'Cuộn dọc':'Lật trang';
    toolbar.querySelector('.desk-mode').setAttribute('aria-pressed',String(book));
    if(!book)return;
    document.body.classList.remove('chrome-hidden');
    anchor=getBm()??getPos()??0;
    offset=anchor===getPos()?(rd().offsets?.[S.chapter.id]||0):0;
    pageIndex=0;
    seek(anchor,false,offset);
    measureWatch=new ResizeObserver(()=>{if(active===paper)seek(anchor,false,offset);});
    measureWatch.observe(paper);
    document.fonts.ready.then(()=>{if(active===paper)seek(anchor,false,offset);});
    for(const img of paper.querySelectorAll('img')){
      img.loading='eager';
      img.addEventListener('load',()=>{if(active===paper)seek(anchor,false,offset);},{once:true});
    }
    paper.ontouchstart=e=>{swipe=e.touches.length===1?e.touches[0]:null;};
    paper.ontouchend=e=>{
      if(!swipe||!window.getSelection().isCollapsed)return;
      const dx=e.changedTouches[0].clientX-swipe.clientX,dy=e.changedTouches[0].clientY-swipe.clientY;
      if(Math.abs(dx)>60&&Math.abs(dx)>Math.abs(dy)*1.4)turn(dx>0?-1:1);
      swipe=null;
    };
  }
  function toggleBook(){
    const at=paged()?anchor:firstVisibleIdx(),toBook=!paged(),previous=offset;
    put('book',toBook?'on':'off');mountNovel();
    if(toBook){
      seek(at,true);$('.desk-reading').scrollIntoView({block:'start'});
    }else{
      if(active)active.scrollLeft=0;
      if(!resumeScroll(at,previous))scrollToPara(at,{flash:false,instant:true});
      updatePct();
    }
  }
  function search(){
    const d=TranslationReview.popup('Tìm trong chương',`<div class="tq-scroll tq-pad"><label>Từ hoặc câu trong bản dịch hay nguyên tác<input type="search" placeholder="Nhập để tìm…" class="desk-query"></label><p role="status"></p><div class="desk-found"></div></div>`);
    const input=d.querySelector('input'),found=d.querySelector('.desk-found'),status=d.querySelector('[role=status]');
    const flat=t=>t.normalize('NFD').replace(/\p{M}/gu,'').toLowerCase().replaceAll('đ','d');
    function draw(){
      const q=flat(input.value.trim());let n=0;
      found.replaceChildren();
      if(q)S.chapter.paragraphs.forEach((p,i)=>{
        if(p.img)return;
        const t=[p.vi,p.src].find(x=>x&&flat(x).includes(q));if(!t)return;
        n++;if(n>80)return;
        const j=flat(t).indexOf(q),start=Math.max(0,j-60);
        const btn=document.createElement('button');btn.className='desk-result';
        btn.textContent=`Đoạn ${i+1} · ${start?'…':''}${t.slice(start,j+q.length+80)}`;
        btn.onclick=()=>{d.close();scrollToPara(i+1,{focus:false});};
        found.append(btn);
      });
      status.textContent=q?(n>80?'Hiện 80 trong '+n+' kết quả':n+' kết quả'):'';
    }
    input.oninput=draw;input.focus();
  }
  function focusMode(enabled=!document.body.classList.contains('desk-focus')){
    document.body.classList.toggle('desk-focus',enabled);
    const btn=$('.desk-focus-btn');
    if(btn){btn.setAttribute('aria-pressed',String(enabled));btn.textContent=enabled?'Thoát':'Tập trung';}
    if(paged())$('.desk-reading')?.scrollIntoView({block:'start',behavior:'instant'});
    if(enabled)toast('Chạm vào trang hoặc nhấn Esc để hiện thanh công cụ.');
  }
  document.addEventListener('click',e=>{
    if(document.body.classList.contains('desk-focus')&&e.target.closest?.('.reading')&&
      !e.target.closest('a,button,mark,.term')&&getSelection()?.isCollapsed)focusMode(false);
  });
  function novelTools(){
    const minutes=S.chapter.paragraphs.reduce((n,p)=>n+((p.vi||p.src||'').match(/\S+/g)||[]).length,0)/230;
    const focus=document.body.classList.contains('desk-focus');

    return `<nav class="desk-reading" aria-label="Chế độ đọc"><button class="desk-mode" onclick="NTDesk.toggleBook()">Lật trang</button>
    <button class="desk-search" aria-label="Tìm trong chương" onclick="NTDesk.search()">Tìm<span> trong chương</span></button>
    <button class="desk-focus-btn" aria-pressed="${focus}" onclick="NTDesk.focusMode()">${focus?'Thoát':'Tập trung'}</button>
    <span class="desk-eta" data-minutes="${minutes}">Khoảng ${Math.max(1,Math.ceil(minutes))} phút</span>
    <span class="desk-turn"><button class="desk-prev" aria-label="Trang trước" onclick="NTDesk.turn(-1)">‹</button>
    <span class="desk-current" aria-live="polite"></span><button class="desk-next" aria-label="Trang sau" onclick="NTDesk.turn(1)">›</button></span></nav>`;
  }
  document.addEventListener('keydown',e=>{
    if(e.key==='Escape'&&document.body.classList.contains('desk-focus')&&!document.querySelector('dialog[open]')){
      e.stopImmediatePropagation();focusMode(false);return;
    }
    if(!paged()||e.defaultPrevented||e.ctrlKey||e.metaKey||e.altKey||e.target.closest?.('input,textarea,select,[contenteditable=true]')||
      document.querySelector('dialog[open],#prefs:not([hidden]),#toc:not([hidden]),#term-popover')||window.NTNotebook?.isOpen())return;
    if(['PageUp','ArrowLeft','PageDown','ArrowRight'].includes(e.key)){
      e.preventDefault();e.stopImmediatePropagation();turn(['PageUp','ArrowLeft'].includes(e.key)?-1:1);
    }
  },true);
  function profile(write){
    const select=$('#desk-profile'),slot=select.value,key='profile.'+slot;
    const name=select.selectedOptions[0].text;
    const options=['font','size','width','align','paragraph','lh','theme','ui'];
    if(write){
      if(get(key)&&!confirm('Thay cấu hình '+name+' bằng thiết lập hiện tại?'))return;
      const snapshot=Object.fromEntries(options.map(k=>[k,S.prefs[k]]));
      put(key,JSON.stringify(snapshot));toast('Đã lưu cấu hình '+name);return;
    }
    const presets={day:{theme:'paper',size:18},night:{theme:'dark',size:19},phone:{theme:'system',size:17,width:'narrow',lh:'airy'}};
    let prefs=presets[slot];
    try{prefs=JSON.parse(get(key))||prefs;}catch{}
    for(const opt of options)if(opt in prefs)S.prefs[opt]=prefs[opt];
    setPref('size',S.prefs.size);$('#desk-profile').value=slot;
    toast('Đã áp dụng cấu hình '+name);
  }
  function reflow(){if(paged())seek(anchor,false,offset);}
  return {profile,reflow,firstOffset,resumeScroll,remaining,focusMode,open,mount,novelTools,mountNovel,toggleBook,paged,percent,turn,seek,visible,search};
})();
