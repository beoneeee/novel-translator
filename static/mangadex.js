'use strict';
// Biểu mẫu MangaDex riêng; giữ lựa chọn cục bộ theo từng bộ như nhập web.
window.MangaDex=(()=>{
  let view=null;
  const languages={en:'Anh',ja:'Nhật',zh:'Trung giản thể','zh-hk':'Trung phồn thể',ko:'Hàn'};
  function state(){
    if(view?.sid!==S.cur.id){
      let saved={};try{saved=JSON.parse(localStorage.getItem(`nt.mangadex.${S.cur.id}`)||'{}');}catch{}
      view={sid:S.cur.id,form:{url:'',lang:'en',group:'',data_saver:false,ocr:false,translate:false,allow_pornographic:false,...saved},preview:null,selected:new Set(),busy:false};
    }return view;
  }
  function update(){
    const v=state(),before=JSON.stringify([v.form.url,v.form.lang,v.form.group,v.form.allow_pornographic]);
    for(const key of ['url','lang','group'])if($(`#md-${key}`))v.form[key]=$(`#md-${key}`).value.trim();
    for(const key of ['data_saver','ocr','translate','allow_pornographic'])if($(`#md-${key}`))v.form[key]=$(`#md-${key}`).checked;
    localStorage.setItem(`nt.mangadex.${v.sid}`,JSON.stringify(v.form));
    if(before!==JSON.stringify([v.form.url,v.form.lang,v.form.group,v.form.allow_pornographic])){
      v.preview=null;v.selected.clear();if($('#md-results'))$('#md-results').innerHTML='Bấm Xem danh sách chương để nạp lựa chọn mới.';
    }
    paintCost();
  }
  function html(){
    const v=state(),f=v.form,available=v.preview?.manga.languages||Object.keys(languages);
    const options=Object.entries(languages).filter(([code])=>available.includes(code)||code===f.lang);
    return `<section class="card md-import"><h3>Từ MangaDex</h3><p>API chính thức · tải từng trang theo thứ tự. Nguồn và nhóm dịch được ghi cùng chương.</p>
      <label>Link bộ truyện hoặc chương<input id="md-url" type="url" value="${esc(f.url)}" placeholder="https://mangadex.org/title/…" onchange="MangaDex.update()"></label>
      <div class="grid2"><label>Ngôn ngữ nguồn<select id="md-lang" onchange="MangaDex.update()">${options.map(([code,name])=>`<option value="${code}" ${f.lang===code?'selected':''}>${name}</option>`).join('')}</select></label>
      <label>Nhóm ưu tiên<select id="md-group" onchange="MangaDex.update()"><option value="">Bản mới nhất có ảnh</option>${f.group&&!(v.preview?.groups||[]).some(([id])=>id===f.group)?`<option value="${esc(f.group)}" selected>Nhóm ưu tiên đã lưu</option>`:''}${(v.preview?.groups||[]).map(([id,name])=>`<option value="${esc(id)}" ${f.group===id?'selected':''}>${esc(name)}</option>`).join('')}</select></label></div>
      <label class="check"><input id="md-allow_pornographic" type="checkbox" ${f.allow_pornographic?'checked':''} onchange="MangaDex.update()"> Bao gồm chương gắn nhãn pornographic trên MangaDex</label>
      <button id="md-preview" onclick="MangaDex.preview()" ${v.busy||jobActive()?'disabled':''}>${v.busy?'Đang lấy danh sách…':'Xem danh sách chương'}</button>
      <div id="md-results">${rowsHtml(v)}</div>
      <div class="row-flex"><label class="check"><input id="md-data_saver" type="checkbox" ${f.data_saver?'checked':''} onchange="MangaDex.update()"> Ảnh nhẹ (data-saver)</label>
      <label class="check"><input id="md-ocr" type="checkbox" ${f.ocr?'checked':''} onchange="MangaDex.update()"> Đọc chữ sau khi tải</label>
      <label class="check"><input id="md-translate" type="checkbox" ${f.translate?'checked':''} onchange="MangaDex.update()"> Dịch luôn (bao gồm OCR)</label></div>
      <p id="md-cost" class="hint">${cost(v)}</p><button class="primary" id="md-import" onclick="MangaDex.run()" ${jobActive()||v.busy||!v.selected.size?'disabled':''}>Nhập chương đã chọn</button></section>`;
  }
  function exists(c){return c.existing||c.number!=null&&S.chapters.some(m=>+m.number===+c.number);}
  function selectable(c){return !c.disabled&&!exists(c);}
  function quickCandidates(v){return (v.preview?.chapters||[]).filter(c=>selectable(c)&&!c.vietnamese&&!c.before_start);}
  function rowsHtml(v){
    if(!v.preview)return '<p class="hint">Dán link rồi xem danh sách để chọn chương cần nhập.</p>';
    return `<h4>${esc(v.preview.manga.title)}</h4><p class="hint">Mỗi số chương lấy một bản: ưu tiên nhóm đã chọn, sau đó bản mới nhất. Bản Việt mặc định bỏ chọn; vẫn có thể chọn tay. Tối đa 200 chương mỗi lượt.</p>
      <div class="row-flex"><button onclick="MangaDex.quick('all')">Chọn chương chưa có, bỏ qua bản Việt</button><button onclick="MangaDex.quick('none')">Bỏ chọn hết</button></div>
      <div class="row-flex md-range"><label>Từ chương<input id="md-from" type="number" step=".01" min="0" placeholder="12"></label><label>Đến chương<input id="md-to" type="number" step=".01" min="0" placeholder="30"></label><button onclick="MangaDex.quick('range')">Chọn khoảng</button><label>Số chương tiếp theo<input id="md-count" type="number" min="1" max="200" value="10"></label><button onclick="MangaDex.quick('next')">Chọn N chương</button></div>
      <div class="table-wrap md-table"><table><thead><tr><th>Chọn</th><th>Chương</th><th>Tiêu đề</th><th>Nhóm</th><th>Trang</th><th>Trạng thái</th></tr></thead><tbody>${v.preview.chapters.map(c=>`<tr><td><input class="md-check" type="checkbox" data-md-id="${c.id}" aria-label="Chọn chương ${esc(c.chapter??'oneshot')}" ${v.selected.has(c.id)&&!exists(c)?'checked':''} ${selectable(c)?'':'disabled'} onchange="MangaDex.pick('${c.id}',this.checked)"></td><td>${esc(c.chapter??'Oneshot')}</td><td>${esc(c.title)}</td><td>${esc(c.group)}</td><td>${c.pages}</td><td>${exists(c)?'<span class="badge done">Đã có</span>':''} ${c.vietnamese?'<span class="badge">Đã có bản Việt trên MangaDex</span>':''} ${c.external?'<span class="badge">Link ngoài</span>':''} ${c.unsupported_number||c.pages>500?'<span class="badge">Chưa hỗ trợ số/trang này</span>':''}</td></tr>`).join('')||'<tr><td colspan="6">Chưa có chương ở ngôn ngữ này; thử chọn ngôn ngữ nguồn khác.</td></tr>'}</tbody></table></div>`;
  }
  function selected(v){return (v.preview?.chapters||[]).filter(c=>v.selected.has(c.id)&&selectable(c));}
  function cost(v){const pages=selected(v).reduce((sum,c)=>sum+c.pages,0),ocr=v.form.ocr||v.form.translate;
    return `${selected(v).length} chương · ${pages} trang. Ước tính ${ocr?pages:0} lượt OCR${v.form.translate?` + khoảng ${pages} lượt dịch`:''}${ocr?` · khoảng ${(pages*1300).toLocaleString('vi-VN')} token vào cho OCR`:''}. Chưa gồm retry, token trả lời và các bước tóm tắt/kiểm tra ngữ cảnh.`;
  }
  function paintCost(){const v=state();if($('#md-cost'))$('#md-cost').textContent=cost(v);const button=$('#md-import');if(button)button.disabled=jobActive()||v.busy||!selected(v).length||selected(v).length>200;}
  const preview=guard(async()=>{
    update();const v=state();v.busy=true;renderMain();
    try{
      v.preview=await api(`/series/${v.sid}/mangadex/preview`,{json:v.form});
      v.selected=new Set(quickCandidates(v).slice(0,200).map(c=>c.id));
    }finally{v.busy=false;if(S.cur?.id===v.sid&&!S.chapter)renderMain();}
  });
  function pick(id,on){const v=state();if(on)v.selected.add(id);else v.selected.delete(id);paintCost();}
  const quick=guard(async(kind)=>{
    const v=state();let list=quickCandidates(v);
    if(kind==='range'){
      const from=$('#md-from').value,to=$('#md-to').value;
      if(from===''||to===''||+from>+to)throw Error('Nhập khoảng chương hợp lệ.');
      list=list.filter(c=>c.number!=null&&c.number>=+from&&c.number<=+to);
    }else if(kind==='next')list=list.slice(0,Math.max(1,Math.min(200,+$('#md-count').value||10)));
    else if(kind==='none')list=[];
    if(list.length>200)throw Error('Có hơn 200 chương; hãy chọn một khoảng hoặc N chương mỗi lượt.');
    v.selected=new Set(list.map(c=>c.id));$('#md-results').innerHTML=rowsHtml(v);paintCost();
  });
  const run=guard(async()=>{
    update();const v=state(),chapters=selected(v);
    if(!chapters.length||chapters.length>200)throw Error('Chọn từ 1 đến 200 chương trước khi nhập.');
    const current=await api(`/series/${v.sid}`),target=v.form.lang==='zh-hk'?'zh':v.form.lang;
    let change_language=false;
    if(S.chapters.length&&current.source_lang!==target){
      if(!confirm(`Bộ truyện đang dùng ngôn ngữ ${current.source_lang}, các chương sắp nhập dùng ${target}. Đổi ngôn ngữ nguồn của bộ sang ${target}?`))return;
      change_language=true;
    }
    if(!confirm(`${cost(v)}\nTải tuần tự các chương đã chọn?`))return;
    S.job=await api(`/series/${v.sid}/mangadex/import`,{json:{...v.form,change_language,chapter_ids:chapters.map(c=>c.id)}});
    S.lastDone=-1;startPolling();render();
  });
  return {html,update,preview,pick,quick,run};
})();
