'use strict';
window.MangaFiles=(()=>{
  let view=null,files=[],filesSid='';
  function state(){if(view?.sid!==S.cur.id)view={sid:S.cur.id,token:'',items:[],busy:false,archives:false};return view;}
  function folderHtml(){return `<label>Thư mục tải FMD2 trên máy tính<input id="mf-folder" value="${esc(S.cur.manga_folder||'')}" placeholder="D:\\FMD2\\downloads\\Tên bộ"></label><div class="row-flex"><button onclick="MangaFiles.saveFolder()">Lưu thư mục</button><button id="mf-scan" onclick="MangaFiles.scan()" ${state().busy?'disabled':''}>Quét thư mục</button></div><label class="check"><input id="mf-auto" type="checkbox" ${S.cur.manga_auto_scan?'checked':''} onchange="MangaFiles.saveFolder()"> Tự quét khi mở bộ truyện (chỉ báo chương mới)</label><p id="mf-folder-status" role="status">Chỉ đọc file, không xóa/sửa thư mục nguồn. Chỉ dùng trên máy tính chạy app.</p>`;}
  const saveFolder=guard(async()=>{
    const sid=S.cur.id,cfg=await api(`/series/${sid}`);cfg.manga_folder=$('#mf-folder')?.value||'';cfg.manga_auto_scan=!!$('#mf-auto')?.checked;
    const saved=await api(`/series/${sid}`,{method:'PUT',json:cfg});if(S.cur?.id===sid)S.cur=saved;
    if($('#mf-folder-status'))$('#mf-folder-status').textContent='Đã lưu thư mục và lựa chọn tự quét.';
  });
  const scan=guard(async(auto=false)=>{
    const v=state();if(v.busy)return;const folder=auto?S.cur.manga_folder:($('#mf-folder')?.value||S.cur.manga_folder);v.busy=true;repaint();
    if($('#mf-folder-status'))$('#mf-folder-status').textContent='Đang quét thư mục…';
    try{
      const result=await api(`/series/${v.sid}/manga/folder/scan`,{json:{folder}}),fresh=result.items.filter(r=>!r.error&&!r.existing&&!r.updated).length;
      if(!auto){v.token=result.token;v.items=initialRows(result);v.archives=true;}
      if(S.cur?.id===v.sid){if($('#mf-folder-status'))$('#mf-folder-status').textContent=`Quét xong: ${fresh} chương mới · ${result.items.filter(r=>r.updated).length} bản mới · ${result.items.filter(r=>r.error).length} file lỗi.`;if(auto)toast(`FMD2: có ${fresh} chương mới, chưa nhập.`);}
    }catch(error){if(S.cur?.id===v.sid&&$('#mf-folder-status'))$('#mf-folder-status').textContent=error.message;throw error;}
    finally{v.busy=false;if(S.cur?.id===v.sid){repaint();if(!auto)mode('archives');}}
  });
  function onOpen(){if(S.cur?.content_type==='manga'&&S.cur.manga_auto_scan&&S.cur.manga_folder&&canManage()&&!S.offline)scan(true);}
  function html(){const v=state();return `<p class="hint">Mỗi CBZ/ZIP là một chương; ComicInfo.xml được ưu tiên. File hỏng được báo riêng.</p><button id="mf-preview" onclick="MangaFiles.preview()" ${v.busy||jobActive()?'disabled':''}>Xem trước các file CBZ/ZIP</button><div id="mf-results">${rows(v)}</div>`;}
  function repaint(){const el=$('#mg-archives');if(el)el.innerHTML=html();}
  function initialRows(result){let count=0;return result.items.map(r=>({...r,skip:!!(r.error||r.existing||r.updated||count++>=300)}));}
  function choose(selected){const v=state();files=selected;filesSid=v.sid;v.items=[];v.token='';v.archives=files.length>=2&&files.every(f=>/\.(cbz|zip)$/i.test(f.name));mode(v.archives?'archives':'single');if(v.archives)preview();}
  function mode(value){const v=state();v.archives=value==='archives';if($('#mg-import-mode'))$('#mg-import-mode').value=value;if($('#mg-upload-list'))$('#mg-upload-list').hidden=v.archives;if($('#mg-single-options'))$('#mg-single-options').hidden=v.archives;if($('#mg-single-import'))$('#mg-single-import').disabled=v.archives||jobActive();repaint();}
  function conflicts(v){const counts=new Map();for(const r of v.items)if(!r.skip&&r.number!==null&&r.number!=='')counts.set(+r.number,(counts.get(+r.number)||0)+1);return counts;}
  function rows(v){if(!v.items.length)return '';
    const counts=conflicts(v),selected=v.items.filter(r=>!r.skip),pages=selected.reduce((s,r)=>s+r.pages,0);
    return `<div class="row-flex"><button onclick="MangaFiles.selectNew()">Chọn tất cả chương chưa có</button><button onclick="MangaFiles.numberNext()">Tự đánh số chương chưa rõ</button></div><div class="table-wrap"><table><thead><tr><th>Chọn</th><th>File</th><th>Số chương</th><th>Tiêu đề</th><th>Trang / trạng thái</th></tr></thead><tbody>${v.items.map((r,i)=>`<tr><td><input type="checkbox" ${r.skip?'':'checked'} ${r.error?'disabled':''} onchange="MangaFiles.edit(${i},'skip',!this.checked)"></td><td>${esc(r.name)}</td><td><input aria-label="Số chương ${i+1}" type="number" min="0" max="999999" step=".01" value="${r.number??''}" onchange="MangaFiles.edit(${i},'number',this.value===''?null:+this.value)"></td><td><input aria-label="Tiêu đề ${i+1}" value="${esc(r.title)}" onchange="MangaFiles.edit(${i},'title',this.value)"></td><td>${r.pages} trang ${r.existing?'<span class="badge">Đã có</span>':''} ${r.updated?'<span class="badge">Có bản mới</span>':''} ${r.number==null?'<span class="warn">Chưa rõ số chương</span>':''} ${!r.skip&&counts.get(+r.number)>1?'<span class="warn">Trùng số</span>':''}<span class="warn">${esc(r.error||r.warning||'')}</span></td></tr>`).join('')}</tbody></table></div>
      <label class="check"><input id="mf-ocr" type="checkbox" ${v.ocr?'checked':''} onchange="MangaFiles.option('ocr',this.checked)"> Đọc chữ sau khi nhập</label><label class="check"><input id="mf-translate" type="checkbox" ${v.translate?'checked':''} ${v.vi_source?'disabled':''} onchange="MangaFiles.option('translate',this.checked)"> Dịch luôn (bao gồm OCR)</label><label class="check"><input id="mf-vi-source" type="checkbox" ${v.vi_source?'checked':''} onchange="MangaFiles.option('vi_source',this.checked)"> Ảnh đã có chữ tiếng Việt (bản dịch có sẵn, không dịch; nên bật Đọc chữ)</label><p id="mf-cost">${selected.length} chương · ${pages} trang · ước tính ${v.ocr||v.translate?pages:0} lượt OCR${v.translate&&!v.vi_source?` + khoảng ${pages} lượt dịch`:''}, chưa gồm retry/các bước phụ.</p><button id="mf-import" class="primary" onclick="MangaFiles.run()" ${v.busy||jobActive()||!selected.length||selected.some(r=>r.number==null||counts.get(+r.number)>1)?'disabled':''}>Nhập chương đã chọn</button>`;
  }
  function edit(i,key,value){state().items[i][key]=value;repaint();}
  function option(key,value){state()[key]=value;repaint();}
  function selectNew(){let count=0;for(const row of state().items)row.skip=!!(row.existing||row.error||row.updated||count++>=300);repaint();}
  function numberNext(){const v=state(),used=new Set([...S.chapters,...v.items.filter(r=>r.number!=null)].map(r=>+r.number));let n=Math.floor(Math.max(0,...used))+1;for(const r of v.items)if(!r.error&&r.number==null){while(used.has(n))n++;r.number=n;used.add(n++);r.warning='Số chương được tự đánh theo thư viện.';}repaint();}
  const preview=guard(async()=>{
    if(!files.length||filesSid!==S.cur.id)throw Error('Chọn file CBZ/ZIP cho bộ truyện này trước.');
    const v=state();v.busy=true;repaint();const form=new FormData();for(const f of files)form.append('files',f);
    try{const result=await api(`/series/${v.sid}/manga/archives/preview`,{method:'POST',body:form});v.token=result.token;v.items=result.items.map(r=>({...r,skip:!!(r.existing||r.error||r.updated)}));v.archives=true;if(S.cur?.id===v.sid)mode('archives');}finally{v.busy=false;if(S.cur?.id===v.sid)repaint();}
  });
  const run=guard(async()=>{const v=state();if(!confirm('Nhập các chương đã chọn? Các chương đã có sẽ được giữ nguyên.'))return;
    const selected=v.items.filter(r=>!r.skip);if(!selected.length||selected.length>300)throw Error('Chọn từ 1 đến 300 chương mỗi lượt.');
    S.job=await api(`/series/${v.sid}/manga/archives/import`,{json:{token:v.token,items:selected.map(({name,number,title,skip})=>({name,number,title,skip})),ocr:!!v.ocr,translate:!!v.translate&&!v.vi_source,vi_source:!!v.vi_source}});S.lastDone=-1;startPolling();render();
  });
  return {html,folderHtml,saveFolder,scan,onOpen,choose,mode,preview,edit,option,selectNew,numberNext,run,isArchives:()=>state().archives};
})();
