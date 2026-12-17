'use strict';
// Every assignment is an explicit user action. New chapters are never guessed into a volume.
window.NTVolumes=(()=>{
  let book='',draft=null,revision='',dirty=false,saving=false,expanded=new Set(),selected=new Set(),selectionAnchor='';
  const clone=value=>JSON.parse(JSON.stringify(value));
  function ensure(){if(book!==S.cur?.id){expanded.clear();selected.clear();selectionAnchor='';}if(book!==S.cur?.id||!draft||!dirty&&revision!==S.cur.volumes_revision){book=S.cur.id;draft=clone(S.cur.volumes||[]);revision=S.cur.volumes_revision||'';dirty=false;}return draft;}
  const ordered=ids=>S.chapters.filter(c=>ids.includes(c.id)).map(c=>c.id);
  function changed(){dirty=true;const button=document.querySelector('#volume-save');if(button)button.disabled=!!jobActive()||saving;const state=document.querySelector('#volume-state');if(state)state.textContent='Có thay đổi chưa lưu';}
  function redraw(){renderMain();}
  function lockEditor(){if(!saving)return;document.querySelectorAll('.volume-editor input,.volume-editor select,.volume-editor button').forEach(control=>control.disabled=true);const state=document.querySelector('#volume-state');if(state)state.textContent='Đang lưu chia tập…';}
  function leaveOk(){if(!dirty)return true;if(!confirm('Chia tập có thay đổi chưa lưu. Bỏ thay đổi và rời đi?'))return false;dirty=false;draft=null;return true;}
  function range(first,last){const a=S.chapters.findIndex(c=>c.id===first),b=S.chapters.findIndex(c=>c.id===last);if(a<0||b<a)throw Error('Chọn chương bắt đầu và kết thúc theo đúng thứ tự.');return S.chapters.slice(a,b+1).map(c=>c.id);}
  function create(){
    ensure();const name=document.querySelector('#volume-name').value.trim();if(!name)return toast('Nhập tên tập.',true);
    let ids;try{const first=document.querySelector('#volume-start').value,last=document.querySelector('#volume-end').value;ids=S.cur.content_type==='manga'?range(first,last):range(resolveChapter(first),resolveChapter(last));}catch(error){toast(error.message,true);return;}
    if(draft.some(v=>v.chapter_ids.some(id=>ids.includes(id)))&&!confirm('Một số chương đã thuộc tập khác. Chuyển các chương đã chọn sang tập mới?'))return;
    draft.forEach(v=>v.chapter_ids=v.chapter_ids.filter(id=>!ids.includes(id)));draft.push({id:crypto.randomUUID(),name,chapter_ids:ids,order:draft.length,cover:''});changed();redraw();
  }
  function rename(id,name){const v=ensure().find(v=>v.id===id);if(v){v.name=name;changed();}}
  function remove(id){ensure();draft=draft.filter(v=>v.id!==id);changed();redraw();}
  function move(id,delta){ensure();const at=draft.findIndex(v=>v.id===id),to=at+delta;if(at<0||to<0||to>=draft.length)return;const [v]=draft.splice(at,1);draft.splice(to,0,v);changed();redraw();}
  function moveChapter(cid,target){
    ensure();if(!S.chapters.some(c=>c.id===cid)||target&&!draft.some(v=>v.id===target))return;
    draft.forEach(v=>v.chapter_ids=v.chapter_ids.filter(id=>id!==cid));const volume=draft.find(v=>v.id===target);if(volume)volume.chapter_ids=ordered([...volume.chapter_ids,cid]);changed();redraw();
  }
  function split(id){
    const v=ensure().find(v=>v.id===id);if(!v)return;const ids=ordered(v.chapter_ids),cid=document.querySelector(`#volume-split-${id}`).value,at=ids.indexOf(cid);if(at<=0)return;
    v.chapter_ids=ids.slice(0,at);draft.splice(draft.indexOf(v)+1,0,{id:crypto.randomUUID(),name:v.name+' (phần 2)',chapter_ids:ids.slice(at),cover:'',order:0});changed();redraw();
  }
  function merge(id){
    const source=ensure().find(v=>v.id===id),target=draft.find(v=>v.id===document.querySelector(`#volume-merge-${id}`).value);if(!source||!target)return toast('Chọn tập nhận các chương.',true);
    target.chapter_ids=ordered([...target.chapter_ids,...source.chapter_ids]);draft=draft.filter(v=>v!==source);changed();redraw();
  }
  function boundaryPair(first,second){
    const a=ensure().find(v=>v.id===first),b=draft.find(v=>v.id===second);if(!a||!b||!a.chapter_ids.length||!b.chapter_ids.length)return null;
    const x=ordered(a.chapter_ids),y=ordered(b.chapter_ids),all=ordered([...x,...y]),start=S.chapters.findIndex(c=>c.id===all[0]),end=S.chapters.findIndex(c=>c.id===all.at(-1));
    if(end-start+1!==all.length||all.slice(0,x.length).join()!==x.join())return null;return {a,b,all,count:x.length};
  }
  function boundary(first,second,value){const pair=boundaryPair(first,second);if(!pair)return;const at=Math.max(1,Math.min(pair.all.length-1,Number(value)));pair.a.chapter_ids=pair.all.slice(0,at);pair.b.chapter_ids=pair.all.slice(at);changed();redraw();}
  function drag(event,kind,id){if(saving){event.preventDefault();return;}event.dataTransfer.setData('application/json',JSON.stringify({book:S.cur.id,kind,id}));event.dataTransfer.effectAllowed='move';}
  function drop(event,target){
    event.preventDefault();event.stopPropagation();if(saving)return;let data;try{data=JSON.parse(event.dataTransfer.getData('application/json'));}catch{return;}if(data.book!==S.cur.id)return;
    if(data.kind==='chapter')moveChapter(data.id,target);
    else if(data.kind==='volume'&&target&&target!==data.id){ensure();const v=draft.find(v=>v.id===data.id);if(!v)return;draft=draft.filter(item=>item!==v);const to=draft.findIndex(item=>item.id===target);if(to<0)return;draft.splice(to,0,v);changed();redraw();}
  }
  const options=(ids,selected)=>S.chapters.filter(c=>!ids||ids.includes(c.id)).map(c=>`<option value="${c.id}" ${c.id===selected?'selected':''}>${esc(chLabel(c))}</option>`).join('');
  function chapterRows(id){
    if(S.cur.content_type!=='manga')return '';
    const taken=new Set(draft.flatMap(v=>v.chapter_ids)),ids=id?draft.find(v=>v.id===id).chapter_ids:S.chapters.filter(c=>!taken.has(c.id)).map(c=>c.id);
    return S.chapters.filter(c=>ids.includes(c.id)).map(c=>`<div class="volume-chapter" draggable="true" ondragstart="NTVolumes.drag(event,'chapter','${c.id}')"><span>${esc(chLabel(c))}</span><label><span class="sr">Xếp chương ${c.number}</span><select aria-label="Xếp chương ${c.number}" onchange="NTVolumes.moveChapter('${c.id}',this.value)"><option value="" ${!id?'selected':''}>Chưa xếp tập</option>${draft.map(v=>`<option value="${v.id}" ${v.id===id?'selected':''}>${esc(v.name)}</option>`).join('')}</select></label></div>`).join('')||'<p class="hint">Chưa có chương trong nhóm này.</p>';
  }
  function legacyHtml(){
    if(saving)queueMicrotask(lockEditor);
    ensure();return `<section class="volume-editor"><div class="card"><h3>Chia tập bằng tay</h3><p class="hint">Chọn khoảng chương, kéo ranh giới hoặc chuyển từng chương. App không tự đoán; chỉ lưu khi bạn bấm Lưu chia tập. Xóa một tập chỉ chuyển chương về Chưa xếp tập.</p><div class="volume-create"><label>Tên tập<input id="volume-name" maxlength="200" placeholder="Tập 1 – …"></label><label>Từ chương<select id="volume-start">${options()}</select></label><label>Đến chương<select id="volume-end">${options(null,S.chapters.at(-1)?.id)}</select></label><button class="primary" ${S.chapters.length?'':'disabled'} onclick="NTVolumes.create()">Tạo tập</button></div></div>
      ${draft.map((v,index)=>{const pair=draft[index+1]?boundaryPair(v.id,draft[index+1].id):null;return `<article class="card volume-card" data-volume-id="${v.id}" ondragover="event.preventDefault()" ondrop="NTVolumes.drop(event,'${v.id}')"><header class="volume-editor-head" draggable="true" ondragstart="NTVolumes.drag(event,'volume','${v.id}')"><label>Tên tập<input value="${esc(v.name)}" maxlength="200" aria-label="Tên ${esc(v.name)}" oninput="NTVolumes.rename('${v.id}',this.value)"></label><button class="ghost" ${index?'':'disabled'} onclick="NTVolumes.move('${v.id}',-1)" aria-label="Đưa ${esc(v.name)} lên">↑</button><button class="ghost" ${index<draft.length-1?'':'disabled'} onclick="NTVolumes.move('${v.id}',1)" aria-label="Đưa ${esc(v.name)} xuống">↓</button><button class="ghost" onclick="NTVolumes.remove('${v.id}')">Xóa tập</button></header>
        <div class="volume-cover-editor">${v.cover?`<img src="${seriesCoverPath({id:S.cur.id,cover:v.cover})}" alt="Bìa ${esc(v.name)}" loading="lazy">`:''}<label>Ảnh bìa tập <small>Lưu chia tập trước khi chọn ảnh. JPG/PNG/WebP/GIF, tối đa 5 MB.</small><input type="file" accept="image/jpeg,image/png,image/webp,image/gif" ${dirty||saving||jobActive()?'disabled':''} onchange="NTVolumes.cover('${v.id}',this.files[0])"></label>${v.cover?`<button class="ghost" onclick="NTVolumes.clearCover('${v.id}')">Bỏ bìa</button>`:''}</div>
        <details class="volume-chapters" open><summary>${v.chapter_ids.length} chương · chuyển bằng kéo thả hoặc ô chọn</summary>${chapterRows(v.id)}</details><div class="volume-operations">${v.chapter_ids.length>1?`<label>Tách từ chương<select id="volume-split-${v.id}">${options(ordered(v.chapter_ids).slice(1))}</select></label><button class="ghost" onclick="NTVolumes.split('${v.id}')">Tách tập</button>`:''}${draft.length>1?`<label>Ghép vào<select id="volume-merge-${v.id}"><option value="">Chọn tập nhận</option>${draft.filter(other=>other.id!==v.id).map(other=>`<option value="${other.id}">${esc(other.name)}</option>`).join('')}</select></label><button class="ghost" onclick="NTVolumes.merge('${v.id}')">Ghép tập</button>`:''}</div>${pair?`<label class="volume-boundary">Kéo ranh giới với ${esc(pair.b.name)}<input type="range" min="1" max="${pair.all.length-1}" value="${pair.count}" aria-label="Ranh giới ${esc(v.name)}" onchange="NTVolumes.boundary('${v.id}','${pair.b.id}',this.value)"><small>${pair.count} / ${pair.all.length-pair.count} chương</small></label>`:''}</article>`}).join('')}
      <section class="card volume-unassigned" ondragover="event.preventDefault()" ondrop="NTVolumes.drop(event,'')"><h3>Chưa xếp tập</h3>${chapterRows('')}</section><div class="save-bar"><span id="volume-state" role="status">${dirty?'Có thay đổi chưa lưu':'Chia tập đã được lưu'}</span><button class="ghost" onclick="NTVolumes.reload()">Nạp lại</button><button class="primary" id="volume-save" ${!dirty||saving||jobActive()?'disabled':''} onclick="NTVolumes.save()">Lưu chia tập</button></div></section>`;
  }
  async function accept(cfg){if(S.cur?.id!==cfg.id)return;S.cur=cfg;book=cfg.id;draft=clone(cfg.volumes||[]);revision=cfg.volumes_revision;dirty=false;await loadSeries();render();desktopOfflineSync([cfg.id]);}
  const save=guard(async()=>{if(!canManage()||saving||jobActive())return;ensure();saving=true;lockEditor();try{await accept(await api(`/series/${sid()}/volumes`,{method:'PUT',json:{revision,volumes:draft.map((v,i)=>({...v,order:i}))}}));toast('Đã lưu chia tập. Các chương được giữ nguyên.');}finally{saving=false;if(S.tab==='volumes')renderMain();}});
  const reload=guard(async()=>{if(!leaveOk())return;await accept(await api(`/series/${sid()}`));});
  const cover=guard(async(id,file)=>{if(!file||!canManage()||dirty||saving||jobActive())return;const data=new FormData();data.append('file',file);data.append('revision',revision);saving=true;lockEditor();try{await accept(await api(`/series/${sid()}/volumes/${id}/cover`,{method:'POST',body:data}));toast('Đã lưu bìa tập.');}finally{saving=false;if(S.tab==='volumes')renderMain();}});
  function clearCover(id){const v=ensure().find(v=>v.id===id);if(v){v.cover='';changed();redraw();}}
  function groups(){
    const used=new Set(),available=new Map(S.chapters.map(c=>[c.id,c]));
    const groups=[...(S.cur?.volumes||[])].sort((a,b)=>a.order-b.order).map(v=>{const chapters=v.chapter_ids.filter(cid=>available.has(cid)&&!used.has(cid));chapters.forEach(cid=>used.add(cid));return {...v,chapters};});
    const unassigned=S.chapters.filter(c=>!used.has(c.id)).map(c=>c.id);if(unassigned.length)groups.push({id:'unassigned',name:'Chưa xếp tập',cover:'',chapters:unassigned,unassigned:true});return groups;
  }
  function summary(group,current){
    const last=readLast(S.cur.id),index=S.chapters.findIndex(c=>c.id===last?.cid),positions=new Map(S.chapters.map((c,i)=>[c.id,i]));
    const done=rd().library?.status==='done'?group.chapters.length:group.chapters.filter(cid=>positions.get(cid)<index).length,pct=group.chapters.length?Math.round(done/group.chapters.length*100):0;
    return `<summary>${group.cover?`<img src="${seriesCoverPath({id:S.cur.id,cover:group.cover})}" alt="" loading="lazy">`:''}<span><strong>${esc(group.name)}</strong><small>${group.chapters.length} chương · ${done} đã đọc</small></span>${group.chapters.includes(current)?'<i class="current-dot" aria-hidden="true"></i>':''}<span class="volume-chevron" aria-hidden="true">${ic('right')}</span><span class="volume-progress" role="progressbar" aria-label="Tiến độ ${esc(group.name)}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}"><i style="transform:scaleX(${pct/100})"></i></span></summary>`;
  }
  function unassigned(){const used=new Set(ensure().flatMap(v=>v.chapter_ids));return S.chapters.filter(c=>!used.has(c.id));}
  function resolveChapter(value){
    const text=value.trim().toLocaleLowerCase('vi'),chapter=S.chapters.find(c=>c.id===text)||S.chapters.find(c=>String(c.number)===text)||S.chapters.find(c=>chapterHint(c).toLocaleLowerCase('vi')===text);
    if(!chapter)throw Error('Nhập số chương có trong truyện hoặc chọn một gợi ý.');return chapter.id;
  }
  const chapterHint=c=>`${c.number} — ${chLabel(c)}`;
  function defaultRange(){const first=unassigned()[0]||S.chapters[0],at=S.chapters.indexOf(first);return {first,last:S.chapters[Math.min(S.chapters.length-1,at+20)]};}
  function suggestEnd(){try{const at=S.chapters.findIndex(c=>c.id===resolveChapter(document.querySelector('#volume-start').value));document.querySelector('#volume-end').value=String(S.chapters[Math.min(S.chapters.length-1,at+20)].number);}catch{}}
  function quickCreate(){const {first,last}=defaultRange();if(!unassigned().length)return toast('Không còn chương chưa xếp tập.');document.querySelector('#volume-name').value='Tập '+(draft.length+1);document.querySelector('#volume-start').value=String(first.number);document.querySelector('#volume-end').value=String(last.number);create();}
  function chapterList(id){const used=new Set(draft.flatMap(v=>v.chapter_ids));return S.chapters.filter(c=>id?draft.find(v=>v.id===id)?.chapter_ids.includes(c.id):!used.has(c.id));}
  function select(cid,event){
    const list=chapterList(event.target.closest('[data-volume-rows]').dataset.volumeRows),at=list.findIndex(c=>c.id===cid),from=list.findIndex(c=>c.id===selectionAnchor),checked=event.target.checked;
    for(const c of event.shiftKey&&from>=0?list.slice(Math.min(at,from),Math.max(at,from)+1):[list[at]])if(c){if(checked)selected.add(c.id);else selected.delete(c.id);}
    selectionAnchor=cid;document.querySelectorAll('[data-select-chapter]').forEach(input=>input.checked=selected.has(input.dataset.selectChapter));updateSelection();
  }
  function updateSelection(){const count=document.querySelector('#volume-selected-count'),button=document.querySelector('#volume-move-selected');if(count)count.textContent=selected.size+' chương đã chọn';if(button)button.disabled=!selected.size||saving;}
  function moveSelected(){const target=document.querySelector('#volume-bulk-target').value;if(target&&!draft.some(v=>v.id===target))return;const ids=S.chapters.filter(c=>selected.has(c.id)).map(c=>c.id);if(!ids.length)return;draft.forEach(v=>v.chapter_ids=v.chapter_ids.filter(id=>!selected.has(id)));const v=draft.find(v=>v.id===target);if(v)v.chapter_ids=ordered([...v.chapter_ids,...ids]);selected.clear();selectionAnchor='';changed();redraw();}
  function clearSelection(){selected.clear();selectionAnchor='';document.querySelectorAll('[data-select-chapter]').forEach(input=>input.checked=false);updateSelection();}
  function novelRows(id){return chapterList(id).map(c=>`<div class="volume-chapter" draggable="true" ondragstart="NTVolumes.drag(event,'chapter','${c.id}')"><label class="check volume-select"><input type="checkbox" data-select-chapter="${c.id}" aria-label="Chọn chương ${c.number}" ${selected.has(c.id)?'checked':''} onclick="NTVolumes.select('${c.id}',event)"><span>${esc(chLabel(c))}</span></label><label><span class="sr">Xếp chương ${c.number}</span><select aria-label="Xếp chương ${c.number}" onchange="NTVolumes.moveChapter('${c.id}',this.value)"><option value="" ${!id?'selected':''}>Chưa xếp tập</option>${draft.map(v=>`<option value="${v.id}" ${v.id===id?'selected':''}>${esc(v.name)}</option>`).join('')}</select></label></div>`).join('')||'<p class="hint">Chưa có chương trong nhóm này.</p>';}
  function expand(event,id){const el=event.target;if(el.open){expanded.add(id);const rows=el.querySelector('[data-volume-rows]');if(rows&&!rows.children.length)rows.innerHTML=novelRows(id);}else{expanded.delete(id);const rows=el.querySelector('[data-volume-rows]');if(rows)rows.replaceChildren();}}
  function rangeLabel(chapters){return chapters.length?`Chương ${chapters[0].number}–${chapters.at(-1).number}`:'Chưa có chương';}
  function lazyGroup(id,name){const chapters=chapterList(id);return `<details class="volume-chapters" ${expanded.has(id)?'open':''} ontoggle="NTVolumes.expand(event,'${id}')"><summary>${esc(name)} · ${chapters.length} chương <small>${esc(rangeLabel(chapters))}</small></summary><div data-volume-rows="${id}">${expanded.has(id)?novelRows(id):''}</div></details>`;}
  function html(){
    if(S.cur.content_type==='manga')return legacyHtml();
    ensure();const {first,last}=defaultRange();
    // Reuse the tested editing/cover/boundary controls; replace only the novel range and chapter lists.
    const template=document.createElement('template');template.innerHTML=legacyHtml();const root=template.content;
    root.querySelector('.volume-create').outerHTML=`<div class="volume-create"><label>Tên tập<input id="volume-name" maxlength="200" placeholder="Tập ${draft.length+1} – …"></label><label>Từ chương<input id="volume-start" list="volume-chapter-hints" value="${first?.number??''}" autocomplete="off" onchange="NTVolumes.suggestEnd()"></label><label>Đến chương<input id="volume-end" list="volume-chapter-hints" value="${last?.number??''}" autocomplete="off"></label><datalist id="volume-chapter-hints">${S.chapters.map(c=>`<option value="${esc(chapterHint(c))}"></option>`).join('')}</datalist><button class="primary" ${S.chapters.length?'':'disabled'} onclick="NTVolumes.create()">Tạo tập</button><button class="ghost volume-quick-create" ${unassigned().length?'':'disabled'} onclick="NTVolumes.quickCreate()">Tạo tập tiếp theo từ chương chưa xếp đầu tiên</button></div>`;
    for(const card of root.querySelectorAll('.volume-card')){const v=draft.find(v=>v.id===card.dataset.volumeId);card.querySelector('.volume-chapters').outerHTML=lazyGroup(v.id,'Danh sách chương');}
    root.querySelector('.volume-unassigned').innerHTML=lazyGroup('','Chưa xếp tập');
    const bulk=document.createElement('div');bulk.className='card volume-bulk';bulk.innerHTML=`<span id="volume-selected-count" role="status">${selected.size} chương đã chọn</span><label>Chuyển chương đã chọn sang<select id="volume-bulk-target"><option value="">Chưa xếp tập</option>${draft.map(v=>`<option value="${v.id}">${esc(v.name)}</option>`).join('')}</select></label><button class="primary" id="volume-move-selected" ${selected.size?'':'disabled'} onclick="NTVolumes.moveSelected()">Chuyển đã chọn</button><button class="ghost" onclick="NTVolumes.clearSelection()">Bỏ chọn</button><small>Giữ Shift khi chọn để lấy cả khoảng trong cùng nhóm.</small>`;
    root.querySelector('.volume-editor').insertBefore(bulk,root.querySelector('.volume-card,.volume-unassigned'));
    return template.innerHTML;
  }
  return {html,leaveOk,create,rename,remove,move,moveChapter,split,merge,boundary,drag,drop,save,reload,cover,clearCover,groups,summary,expand,select,moveSelected,clearSelection,quickCreate,suggestEnd};
})();
