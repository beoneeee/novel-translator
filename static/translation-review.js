'use strict';
window.TranslationReview = (() => {
  function popup(title,html,extra='') {
    const dialog=document.createElement('dialog');
    dialog.className='tq-dialog tq-popup '+extra;
    dialog.setAttribute('aria-label',title);
    dialog.innerHTML=`<header><h3>${esc(title)}</h3><button class="ghost tq-dismiss">Đóng</button></header>${html}`;
    document.body.append(dialog);
    dialog.querySelector('.tq-dismiss').onclick=()=>dialog.close();
    dialog.addEventListener('close',()=>dialog.remove());
    dialog.showModal();
    return dialog;
  }

  const memory=guard(async (prefill={})=>{
    if(!canManage())return;
    const series=sid(),path='/series/'+series+'/translation-memory';
    let state=await api(path);
    if(series!==S.cur?.id)return;
    const d=popup('Bộ nhớ dịch thuật',`<div class="tq-scroll tq-pad">
      <p class="hint">Quy tắc áp dụng riêng cho bộ truyện này. Trong chế độ Theo mạch truyện, các câu sửa tay ở chương trước cũng được chọn làm mẫu khi khớp ngữ cảnh.</p>
      <form class="tq-mform">
      <label>Ghi nhớ<select name="kind"><option value="pair">Xưng hô theo chiều nói</option><option value="term">Tên riêng hoặc cụm từ</option></select></label>
      <label><span class="tq-from">Người nói</span><input name="source" maxlength="100" required></label>
      <label class="tq-to">Người nghe<input name="listener" maxlength="100"></label>
      <label class="tq-rule"><span>Cách xưng hô</span><input name="target" maxlength="240" required></label>
      <button class="primary">Lưu quy tắc</button></form>
      <p class="tq-msg" role="status"></p><div class="tq-rules"></div></div>`,'tq-memory');
    const form=d.querySelector('form'),fields=form.elements,msg=d.querySelector('.tq-msg'),list=d.querySelector('.tq-rules');
    const display=r=>r.kind==='pair'?r.source+' → '+r.listener:r.source;
    function draw(){
      list.innerHTML=state.rules.map((r,i)=>`<div><span><b>${esc(display(r))}</b><br>${esc(r.target)}</span>
        <button type="button" class="ghost small" data-edit="${i}">Sửa</button>
        <button type="button" class="ghost small" data-remove="${i}">Xóa</button></div>`).join('')||'<p class="muted">Chưa có quy tắc riêng.</p>';
    }
    function mode(){
      const pair=fields.kind.value==='pair';
      form.querySelector('.tq-from').textContent=pair?'Người nói':'Tên hoặc cụm từ gốc';
      form.querySelector('.tq-to').hidden=!pair;
      fields.listener.required=pair;
      form.querySelector('.tq-rule span').textContent=pair?'Cách xưng hô':'Bản Việt ưu tiên';
      fields.target.placeholder=pair?'Ví dụ, xưng em và gọi chị':'Cách dịch đã duyệt';
    }
    function fill(rule){
      for(const k of ['kind','listener','source','target'])fields.namedItem(k).value=rule[k]||(k==='kind'?'pair':'');
      mode();
    }
    fields.kind.onchange=mode;
    let busy=false;
    async function save(json){
      if(busy || series!==S.cur?.id || !canManage())return;
      busy=true;
      try{
        state=await api(path,{json:{...json,revision:state.revision}});
        msg.textContent='Đã lưu bộ nhớ cho các lượt dịch sau.';fill({kind:fields.kind.value});draw();
      }catch(e){msg.textContent=e.message;}finally{busy=false;}
    }
    form.onsubmit=e=>{
      e.preventDefault();
      const rule=Object.fromEntries(new FormData(form));
      const old=state.rules.find(r=>r.kind===rule.kind && display(r).toLowerCase()===display(rule).toLowerCase());
      if(!old || confirm('Thay quy tắc đã lưu cho '+display(old)+'?'))save(rule);
    };
    list.onclick=e=>{
      const {edit,remove}=e.target.dataset;
      if(edit!=null){fill(state.rules[+edit]);fields.namedItem('target').focus();}
      if(remove!=null && confirm('Xóa quy tắc của '+display(state.rules[+remove])+'?'))save({delete:+remove});
    };
    fill(prefill);draw();
  });

  async function plan(ids,force,keepEdited){
    const series=sid(),data=await api('/series/'+series+'/estimate-translation',
      {json:{chapter_ids:ids,force,keep_edited:keepEdited}});
    if(series!==S.cur?.id)return null;
    if(!data.ids.length){toast('Không có đoạn cần dịch. Đã bỏ qua chương Việt, trang chưa OCR và các mục sửa tay được giữ lại.');return null;}
    const rateKey='nt-rate-'+JSON.stringify([data.provider,data.model]);
    let prices=['',''];
    try{prices=JSON.parse(localStorage.getItem(rateKey))||prices;}catch{}
    const d=popup('Ước tính trước khi dịch',`<div class="tq-scroll tq-pad">
      <p>${esc(data.provider)} · ${esc(data.model||'Model mặc định')}</p>
      <p><b>${data.ids.length} chương · ${data.lines} đoạn</b>${data.images?' · '+data.images+' ảnh':''}</p>
      ${data.skipped.length?'<p class="hint">Đã loại '+data.skipped.length+' chương chưa OCR, đã đủ nội dung hoặc có sẵn tiếng Việt.</p>':''}
      <label class="check tq-option"><input type="checkbox" class="tq-polish" ${data.editor_calls?'':'disabled'}> Biên tập AI lượt hai · thêm khoảng ${data.editor_calls} lượt văn bản</label>
      <p class="hint">Kiểm tra nghĩa và trau chuốt văn phong. Đề xuất được giữ ở Đối chiếu bản dịch, chờ bạn duyệt.</p>
      ${data.aux_calls?`<p class="hint">Gồm khoảng ${data.aux_calls} lượt phụ · ${Object.entries(data.auxiliary).map(([k,n])=>esc(k)+' × '+n).join(' · ')}</p>`:''}
      <div class="tq-totals"></div>
      <details><summary>Ước tính bằng đơn giá của bạn</summary>
      <div class="tq-price">${['Đầu vào','Đầu ra'].map((t,i)=>`<label>${t} · USD / triệu token<input type="number" step="any" min="0" placeholder="Chưa nhập" value="${esc(prices[i])}"></label>`).join('')}</div>
      <small>Đơn giá được nhớ trên trình duyệt theo nhà cung cấp và model.</small></details>
      <p class="hint">Số liệu gần đúng theo độ dài văn bản và ảnh. Chưa tính lượt thử lại, sửa thuật ngữ theo lỗi phát sinh và OCR. Chi phí thực tế có thể khác.</p>
      ${force?'<p class="warn">Dịch lại từ đầu. '+(keepEdited?'Giữ câu đã sửa tay.':'Bao gồm cả câu đã sửa tay.')+'</p>':''}</div>
      <footer><button class="ghost tq-cancel">Hủy</button><button class="primary tq-start">Bắt đầu dịch</button></footer>`,'tq-plan');
    const check=d.querySelector('.tq-polish'),rates=[...d.querySelectorAll('.tq-price input')],num=n=>n.toLocaleString('vi-VN');
    function calc(){
      const input=data.input+data.aux_input+(check.checked?data.editor_input:0),output=data.output+data.aux_output+(check.checked?data.editor_output:0);
      const cost=rates.every(r=>r.value!==''&&r.validity.valid)?(input*(+rates[0].value)+output*(+rates[1].value))/1e6:null;
      d.querySelector('.tq-totals').textContent='≈ '+num(data.calls+data.aux_calls+(check.checked?data.editor_calls:0))+' lượt · '+num(input)+' token vào · '+num(output)+' token ra'+(cost===null?'':' · ≈ '+cost.toFixed(5)+' USD');
    }
    d.oninput=calc;calc();
    return new Promise(resolve=>{
      d.querySelector('.tq-cancel').onclick=()=>d.close();
      d.querySelector('.tq-start').onclick=()=>{
        try{localStorage.setItem(rateKey,JSON.stringify(rates.map(r=>r.value)));}catch{}
        d.close('start');
      };
      d.addEventListener('close',()=>resolve(d.returnValue==='start'?{ids:data.ids,polish:check.checked}:null));
    });
  }

  function panel() {
    return `<section class="card tq-scan">
      <h3>Đối chiếu bản dịch</h3>
      <p class="hint">Tìm dấu hiệu lệch đoạn, nhầm vai, trùng câu và sót tiếng gốc. Manga còn được kiểm tra chính tả và cách gọi thuật ngữ. Bỏ qua chương chỉ có bản Việt.</p>
      <button type="button" onclick="TranslationReview.scan(this)">Quét trên máy · không tốn AI</button>
      <button type="button" class="ghost" onclick="TranslationReview.memory()">Bộ nhớ dịch thuật</button>
      <div role="status" class="tq-results"></div>
    </section>`;
  }
  const scan=guard(async button=>{
    const target=button.closest(".tq-scan").querySelector(".tq-results"),series=sid();
    button.disabled=true;target.textContent='Đang đối chiếu các chương…';
    try {
      const r=await api('/series/'+series+'/translation-quality');
      if(!target.isConnected || S.cur?.id!==series)return;
      target.innerHTML=`<p>Đã quét ${r.inspected} chương · ${r.chapters.length} chương có dấu hiệu cần xem. Các gợi ý có thể chưa chính xác.</p>
        <p class="hint">Đã đối chiếu ${r.items.toLocaleString('vi-VN')} đoạn song ngữ. Cảnh báo chỉ tính trên phần đã dịch và cần được kiểm tra lại.</p>
        <label class="check"><input type="checkbox" class="tq-all"> Hiện cả chương đã đủ và không có cảnh báo</label>
        <div class="tq-list"></div>`;
      const draw=()=>{target.querySelector('.tq-list').innerHTML=(target.querySelector('.tq-all').checked?r.all:r.chapters)
        .map(c=>`<button class="link" onclick="TranslationReview.open('${esc(c.id)}')"><span>${esc(c.label)}</span><b>Đã dịch ${c.total}/${c.available} (${c.coverage}%) · ${c.total?c.count+"/"+c.total+" cần xem":"Chưa có câu để kiểm tra"}</b></button>`).join('');};
      target.querySelector('.tq-all').onchange=draw;draw();
    } catch(e){target.textContent=e.message;} finally{button.disabled=false;}
  });

  // Token-level differences. For very long paragraphs bound memory with a common-edge fallback.
  function differences(before,after){
    const split=s=>s.match(/[\p{L}\p{M}\p{N}]+|\s+|[^\s]/gu)||[];
    const a=split(before),b=split(after),m=a.length,n=b.length;
    if(before===after)return '';
    let i=0,j=0,html='';
    const add=()=>html+='<ins>'+esc(b[j++])+'</ins>',del=()=>html+='<del>'+esc(a[i++])+'</del>';
    if(m*n>90000){
      while(i<m&&a[i]===b[j]){html+=esc(a[i++]);j++;}
      let k=0;
      while(k<m-i&&k<n-j&&a[m-1-k]===b[n-1-k])k++;
      while(i<m-k)del();while(j<n-k)add();
      html+=esc(a.slice(i).join(''));
    }else{
      const lengths=Array.from({length:m+1},()=>new Uint16Array(n+1));
      for(let x=m-1;x>=0;x--)for(let y=n-1;y>=0;y--)
        lengths[x][y]=a[x]===b[y]?1+lengths[x+1][y+1]:Math.max(lengths[x+1][y],lengths[x][y+1]);
      while(i<m||j<n){
        if(i<m&&a[i]===b[j]){html+=esc(a[i++]);j++;}
        else if(j===n||(i<m&&lengths[i+1][j]>=lengths[i][j+1]))del();
        else add();
      }
    }
    return '<div class="tq-diff" aria-label="Thay đổi so với bản đang lưu">'+html+'</div>';
  }

  function viewFrame(x){
    const [left,top,w,h]=x.box;
    const d=popup(x.label,`<div class="tq-scroll tq-art"><div><img alt="Trang gốc" src="${imgUrl(x.image)}">
        <span style="left:${left/10}%;top:${top/10}%;width:${w/10}%;height:${h/10}%"></span></div></div>
        <footer><button class="ghost">Phóng to khung</button><span>${esc(x.source)}</span></footer>`);
    const img=d.querySelector('img'),marker=d.querySelector('.tq-art span'),area=d.querySelector('.tq-art');
    function center(){
      const a=area.getBoundingClientRect(),b=marker.getBoundingClientRect();
      area.scrollBy({left:b.x+b.width/2-a.x-a.width/2,top:b.y+b.height/2-a.y-a.height/2,behavior:'instant'});
    }
    img.onload=center;if(img.complete)center();
    d.querySelector('footer button').onclick=e=>{
      const zoom=img.parentElement.classList.toggle('enlarge');
      e.currentTarget.textContent=zoom?'Vừa màn hình':'Phóng to khung';center();
    };
  }

  const quick=guard(async index=>{
    if(!S.chapter||S.chMode!=='read')return;
    const ch=S.chapter,p=ch.paragraphs[index-1];
    if(!p||p.img)return;
    const series=sid(),cid=ch.id;
    const same=()=>S.cur?.id===series&&S.chapter?.id===cid;
    const title=p.bubble?'Trang '+(p.page+1)+' · Lời thoại':'Đoạn '+index;
    const editable=p.src&&!S.readerOnly&&!NTOffline.offline&&!ch.vi_source;
    const d=popup(title,`<div class="tq-scroll tq-pad">${p.src?`<small>Nguyên tác</small><p>${esc(p.src)}</p>`:''}
      <small>Bản hiện tại</small><p>${esc(p.vi||'Chưa dịch')}</p><div class="tq-manual"></div>
      <div role="status"></div></div>
      ${editable?`<footer><button class="primary">${canManage()?'Sửa bản dịch':'Sang Dịch để sửa'}</button></footer>`:''}`,'tq-quick');
    if(!editable)return;
    const btn=d.querySelector('footer button'),status=d.querySelector('[role=status]'),path='/series/'+series+'/chapters/'+cid;
    let revision,field,locked=false;
    d.addEventListener('cancel',e=>{
      if(locked||(field&&field.value!==(p.vi||'')&&!confirm('Bỏ thay đổi chưa lưu?')))e.preventDefault();
    });
    d.querySelector('.tq-dismiss').onclick=()=>{if(d.dispatchEvent(new Event('cancel',{cancelable:true})))d.close();};
    btn.onclick=async()=>{
      if(!same()||jobActive()||S.readerOnly||NTOffline.offline){status.textContent='Chưa thể sửa. Kiểm tra kết nối và tác vụ đang chạy.';return;}
      btn.disabled=locked=true;
      try{
        if(!field){
          const data=await api(path+'/comparison'),x=data.items.find(t=>t.index===index);
          if(!same()||!d.open)return;
          if(!x||x.source!==p.src||x.vi!==(p.vi||''))throw Error('Nội dung đã thay đổi. Hãy mở lại chương.');
          if(!canManage()){
            S.workspace='translate';rememberWorkspace();await refreshCurrent();
            if(!same()||!canManage())return;
            render();
          }
          revision=data.revision;
          const container=d.querySelector('.tq-manual');
          container.innerHTML='<label>Bản chỉnh sửa<textarea rows="5"></textarea></label><div></div>';
          field=container.querySelector('textarea');field.value=p.vi||'';
          field.oninput=()=>container.lastElementChild.innerHTML=differences(p.vi||'',field.value);
          btn.textContent='Lưu bản sửa';field.focus();return;
        }
        if(!canManage())return;
        if(!field.value.trim()||field.value.trim()===(p.vi||''))throw Error('Nhập nội dung thay đổi để lưu.');
        field.disabled=true;
        await api(path+'/approve-translation',{json:{revision,manual:true,indices:[index],changes:{[index]:field.value.trim()}}});
        desktopOfflineSync([series]);
        const fresh=await api(path);
        if(same()){
          S.chapter=fresh;await refreshCurrent();
          if(same()){
            render();
            if(!p.bubble&&!NTDesk.paged())scrollToPara(index,{focus:false,instant:true});
          }
        }
        d.close();toast('Đã lưu câu sửa và giữ bản trước trong lịch sử.');
      }catch(e){status.textContent=e.message;}
      finally{btn.disabled=locked=false;if(field)field.disabled=false;}
    };
  });

  function chargeHint(items,withImage){
    const input=Math.ceil(1400+items.reduce((n,x)=>n+(x.source.length+x.vi.length)*.7+220,0)+(withImage?1300:0));
    const output=Math.ceil(100+items.reduce((n,x)=>n+x.source.length*.8+100,0));
    let price='';
    try{
      const rates=JSON.parse(localStorage.getItem('nt-rate-'+JSON.stringify([S.cur.provider,S.cur.model])));
      if(rates?.length===2&&rates.every(v=>v!==''&&isFinite(+v)&&+v>=0))
        price=' · ≈ '+((input*rates[0]+output*rates[1])/1e6).toFixed(5)+' USD';
    }catch{}
    return '\nƯớc tính 1 lượt · '+input+' token vào · '+output+' token ra'+price+'. Ngữ cảnh thực tế có thể khác.';
  }

  const open=guard(async cid=>{
    if(!canManage() || jobActive())return;
    const series=sid(),path='/series/'+series+'/chapters/'+cid;
    let data=await api(path+'/comparison'),busy=false,dirty=false,selected=new Set();
    if(!canManage() || S.cur?.id!==series)return;
    const dialog=document.createElement('dialog');
    dialog.className='tq-dialog';
    dialog.setAttribute('aria-labelledby','tq-title');
    document.body.append(dialog);
    const get=sel=>dialog.querySelector(sel);
    const small=matchMedia('(max-width:760px)');
    function menuMode(){
      const ai=get('.tq-ai');
      if(ai)ai.open=!small.matches;
    }
    small.addEventListener('change',menuMode);
    dialog.addEventListener('close',()=>small.removeEventListener('change',menuMode),{once:true});
    const unchanged=()=>!dirty || confirm('Bỏ các thay đổi chưa lưu trong bảng đối chiếu?');
    dialog.addEventListener('cancel',e=>{if(busy || !unchanged())e.preventDefault();});
    dialog.addEventListener('close',()=>dialog.remove());
    async function showHistory(history){
      if(!unchanged())return;
      const previous=history.value;
      const preview=await api(path+'/translation-history/'+encodeURIComponent(previous));
      if(preview.revision!==data.revision)throw Error('Chương đã thay đổi. Mở lại bảng để đối chiếu.');
      const rows=data.items.filter(x=>preview.changes[x.index]);
      const d=popup('Đối chiếu với bản cũ',`<div class="tq-scroll"><article>
        <b>${esc(history.selectedOptions[0].text)}</b>
        <p>${rows.length} mục có bản dịch cũ khác hiện tại. Chọn tối đa 8 mục để lấy lại. Các mục khác giữ nguyên.</p>
        ${preview.can_restore?'':'<p class="warn">Chương đã được chỉnh sửa thêm. Chỉ có thể lấy lại từng mục.</p>'}</article>
        ${rows.map(x=>`<article><label class="check"><input type="checkbox" value="${x.index}"><b>${esc(x.label)}</b>${x.edited?' · Đã sửa tay':''}</label>
          <div class="tq-pair"><div><small>Hiện tại</small><p>${esc(x.vi||'Chưa dịch')}</p></div>
          <div><small>Bản cũ</small><p>${esc(preview.changes[x.index])}</p></div></div>${differences(x.vi,preview.changes[x.index])}</article>`).join('')}</div>
        <footer><div role="status"></div>${preview.can_restore?'<button class="ghost tq-whole">Cả chương</button>':''}
        <button class="primary tq-merge" disabled>Lấy lại mục đã chọn</button></footer>`);
      const status=d.querySelector('[role=status]'),selectedIds=()=>[...d.querySelectorAll('input:checked')].map(el=>+el.value);
      d.onchange=()=>{
        const n=selectedIds().length;
        d.querySelector('.tq-merge').disabled=!n||n>8;
        status.textContent=n>8?'Chọn tối đa 8 mục.':'Đã chọn '+n;
      };
      let saving=false;
      d.addEventListener('cancel',e=>{if(saving)e.preventDefault();});
      d.querySelector('footer').onclick=async e=>{
        const b=e.target.closest('button');if(!b||saving)return;
        const whole=b.classList.contains('tq-whole'),indices=selectedIds();
        if(!canManage()||S.cur?.id!==series||jobActive()){status.textContent='Kiểm tra bộ truyện và tác vụ đang chạy.';return;}
        if(!confirm((whole?'Khôi phục toàn bộ chương':'Thay '+indices.length+' mục đã chọn, kể cả câu đã sửa tay')+'? Bản hiện tại sẽ được sao lưu.'))return;
        saving=true;d.querySelectorAll('button,input').forEach(el=>el.disabled=true);
        try{
          if(whole)await api(path+'/restore-translation',{json:{revision:data.revision,version:previous}});
          else await api(path+'/approve-translation',{json:{revision:data.revision,indices,previous}});
          desktopOfflineSync([series]);
          data=await api(path+'/comparison');d.close();
          if(S.cur?.id===series){await refreshCurrent();render();}
          renderDialog(indices[0]);update(whole?'Đã khôi phục cả chương.':'Đã lấy lại '+indices.length+' mục.');
        }catch(err){status.textContent=err.message;}
        finally{saving=false;d.querySelectorAll('button,input').forEach(el=>el.disabled=false);}
      };
    }
    function renderDialog(anchor=0) {
      selected.clear();dirty=false;
      const flagged=data.items.filter(row=>row.reasons.length);
      dialog.innerHTML=`<header><div><h3 id="tq-title">Đối chiếu bản dịch</h3><p>${esc(data.label)}</p></div>
        <button class="ghost" data-act="close">Đóng</button></header>
        <div class="tq-tools"><label><span class="tq-wide">Cần xem </span><select aria-label="Đến mục cần xem" ${flagged.length?'':'disabled'}>
        <option value="">${flagged.length} mục cần xem</option>${flagged.map(x=>`<option value="${x.index}">${esc(x.label)}</option>`).join('')}</select></label>
        ${data.has_backup?`<div class="tq-versions"><select aria-label="Phiên bản đã lưu">${data.versions.map((v,i)=>`<option value="${esc(v.revision)}">${i?'Bản '+(i+1):'Bản trước'} · ${esc(new Date(v.updated).toLocaleString('vi-VN'))} · ${v.count} đoạn</option>`).join('')}</select>
        <button class="ghost small" data-act="history">So sánh</button></div>`:''}</div>
        <div class="tq-scroll">${data.items.map(x=>`<article data-n="${x.index}" class="${x.reasons.length?'flagged':''}">
          <label class="check"><input type="checkbox" ${x.edited?'disabled':''}><b>${esc(x.label)}</b>${x.edited?' · Đã sửa tay':''}</label>
          ${x.image&&x.box?'<button data-act="frame" class="link tq-frame">Xem khung gốc</button>':''}
          ${x.reasons.map(t=>`<div class="warn">${esc(t)}</div>`).join('')}
          <div class="tq-pair"><div><small>Nguyên tác</small><p>${esc(x.source)}</p></div><div><small>Bản hiện tại</small><p>${esc(x.vi||'Chưa dịch')}</p></div></div>
          <div class="tq-feedback" role="status"></div>
          ${x.suggestion?`<p class="tq-proposal"><b>Đề xuất lượt hai</b> · ${esc(x.suggestion)}</p>`:''}
          ${x.edited?'':`<label class="tq-change" hidden>Bản đề xuất · có thể chỉnh trước khi lưu<textarea rows="3">${esc(x.suggestion||x.vi)}</textarea></label>`}
          <div class="tq-changes"></div>
          ${x.speaker||x.listener?`<button data-act="remember" class="link">Ghi nhớ xưng hô · ${esc(x.speaker||'?')} → ${esc(x.listener||'?')}</button>`:''}
        </article>`).join('') || '<p>Không có đoạn song ngữ để đối chiếu.</p>'}</div>
        <footer><div role="status" class="tq-status"></div><div class="row-flex">
        <details class="tq-ai"><summary>Thao tác AI</summary><div>
        <button data-act="verify" class="ghost">Kiểm nghĩa AI</button>
        <button data-act="polish" class="ghost">Trau chuốt AI</button>
        <button data-act="suggest" class="ghost">Dịch lại AI</button></div></details>
        <button data-act="save" class="primary">Lưu bản đã chọn</button></div></footer>`;
      menuMode();get('select').onchange=e=>jump(+e.target.value);
      update();
      requestAnimationFrame(()=>jump(anchor || flagged[0]?.index));
    }
    const row=i=>get('[data-n="'+i+'"]');
    function jump(i){if(i && dialog.open)row(i)?.scrollIntoView({block:'nearest'});}
    function showDiff(i){
      const x=data.items.find(t=>t.index===i),el=row(i);
      if(!el||!x)return;
      el.querySelector('.tq-changes').innerHTML=selected.has(i)?differences(x.vi,el.querySelector('textarea').value):'';
    }
    function update(message=''){
      for(const button of dialog.querySelectorAll('button[data-act]')){
        button.disabled=busy || (!selected.size && ['save','suggest','verify','polish'].includes(button.dataset.act));
      }
      get('.tq-status').textContent=message || (selected.size ? 'Đã chọn '+selected.size+' mục. Chỉ lưu các câu đã thay đổi.' :
        'Chọn tối đa 8 đoạn hoặc các khung cùng trang. Gợi ý chưa được lưu.');
    }
    dialog.onchange=e=>{
      if(e.target.type!=='checkbox')return;
      const item=e.target.closest('article'),i=+item.dataset.n;
      if(e.target.checked && selected.size>=8){
        e.target.checked=false;update('Chọn tối đa 8 mục mỗi lần.');return;
      }
      if(e.target.checked && selected.size && data.items.find(t=>t.index===i).page!==data.items.find(t=>t.index===[...selected][0]).page){
        e.target.checked=false;update('Chọn các khung cùng trang để đối chiếu đúng ảnh.');return;
      }
      if(e.target.checked)selected.add(i);else selected.delete(i);
      item.querySelector('.tq-change').hidden=!e.target.checked;
      showDiff(i);
      update();
    };
    dialog.oninput=e=>{if(e.target.tagName==='TEXTAREA'){dirty=true;showDiff(+e.target.closest('article').dataset.n);}};
    dialog.onclick=async event=>{
      const act=event.target.closest('[data-act]')?.dataset.act;
      if(small.matches&&!event.target.closest('.tq-ai summary'))get('.tq-ai').open=false;
      if(!act || busy)return;
      if(act==='frame')return viewFrame(data.items.find(t=>t.index===+event.target.closest('article').dataset.n));
      if(act==='close'){if(unchanged())dialog.close();return;}
      if(sid()!==series || !canManage() || jobActive()){update('Chưa thể thao tác. Vui lòng kiểm tra bộ truyện và tác vụ đang chạy.');return;}
      const chosen=data.items.filter(x=>selected.has(x.index)),value=x=>row(x.index).querySelector('textarea').value.trim();
      if(act==='remember'){
        const x=data.items.find(t=>t.index===+event.target.closest('article').dataset.n);
        return memory({source:x.speaker,listener:x.listener});
      }
      const editor=['verify','polish'].includes(act),history=get('.tq-versions select');
      if(act==='history'){
        busy=true;update('Đang so sánh…');
        try{await showHistory(history);update();}catch(e){update(e.message);}
        finally{busy=false;update(get('.tq-status').textContent);}
        return;
      }
      if(editor && chosen.some(x=>!x.vi)){update('Chỉ chọn những mục đã dịch.');return;}
      if(editor && !confirm('Gửi '+chosen.length+' mục kèm văn bản ngữ cảnh để '+(act==='verify'?'kiểm tra nghĩa':'biên tập văn phong')+'? Một lượt AI có tính token. Đề xuất mới có thể thay nội dung ô đang sửa.'+chargeHint(chosen,false)))return;
      if(act==='suggest' && !confirm('Gửi '+chosen.length+' mục cùng ngữ cảnh'+(S.cur.content_type==='manga'&&S.cur.manga_translate_images?' và ảnh trang':'')+' cho AI? Một lượt có tính token, thay nội dung ô đề xuất, chưa lưu vào truyện.'+chargeHint(chosen,S.cur.content_type==='manga'&&S.cur.manga_translate_images)))return;
      const changed=chosen.filter(x=>value(x)!==x.vi);
      if(act==='save' && !changed.length){update('Chưa có thay đổi trong các mục đã chọn.');return;}
      if(act==='save' && !confirm('Lưu '+changed.length+' mục dưới dạng sửa tay? Bản cũ được sao lưu. Các thay đổi chưa chọn sẽ bị bỏ.'))return;
      busy=true;update((act==='suggest'||editor)?'Đang xin đề xuất…':'Đang lưu…');
      const inputs=dialog.querySelectorAll('textarea,input:not(:disabled)');
      inputs.forEach(el=>el.disabled=true);
      try {
        if(editor){
          const result=await api(path+'/editor-review',{json:{revision:data.revision,indices:chosen.map(x=>x.index),mode:act}});
          for(const x of chosen){
            const note=result.notes[x.index],el=row(x.index);
            el.querySelector('.tq-feedback').textContent=note?'AI · '+note.reason:'AI chưa thấy điểm cần sửa ở bản đang lưu.';
            if(note?.suggestion){el.querySelector('textarea').value=note.suggestion;dirty=true;showDiff(x.index);}
          }
          jump(chosen[0].index);
          update('AI lưu ý '+Object.keys(result.notes).length+'/'+chosen.length+' mục · '+result.input_tokens+' token vào, '+result.output_tokens+' token ra. Chưa lưu.');
          return;
        }
        if(act==='suggest'){
          const result=await api(path+'/suggest-translation',{json:{revision:data.revision,indices:chosen.map(x=>x.index)}});
          for(const [i,text] of Object.entries(result.suggestions))row(i).querySelector('textarea').value=text;
          chosen.forEach(x=>showDiff(x.index));dirty=true;jump(chosen[0].index);
          update('AI trả '+Object.keys(result.suggestions).length+'/'+chosen.length+' mục · '+result.input_tokens+' token vào, '+result.output_tokens+' token ra. Kiểm tra rồi bấm lưu.');
          return;
        }
        await api(path+'/approve-translation',{json:{revision:data.revision,indices:changed.map(x=>x.index),changes:Object.fromEntries(changed.map(x=>[x.index,value(x)]))}});
        dirty=false;
        desktopOfflineSync([series]);
        data=await api(path+'/comparison');
        if(S.cur?.id===series){await refreshCurrent();render();}
        renderDialog(changed[0]?.index);update('Đã lưu và đánh dấu sửa tay.');
      } catch(e) {update(e.message);}
      finally{
        busy=false;inputs.forEach(el=>el.disabled=false);update(get('.tq-status').textContent);
      }
    };
    renderDialog();dialog.showModal();
  });
  return {panel,scan,open,plan,memory,popup,quick};
})();
