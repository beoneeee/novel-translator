'use strict';
// Reading-only annotations. Anchors are UTF-16 offsets in translated paragraphs.
window.NTNotebook=(()=>{
  let selection=null,selectionTimer=null,paintedRoot=null,paintedSignature='',editing=null,pending=null,returnFocus=null;
  const eligible=()=>S.cur&&S.cur.content_type!=='manga';
  const notes=()=>eligible()?Object.entries(rd().annotations||{}).filter(([,n])=>!n.deleted):[];
  const noteById=id=>pending?.id===id?pending.record:rd().annotations?.[id];
  function captureSelection(){
    if(!eligible()||!S.chapter||S.chMode!=='read'||isOpen())return null;
    const sel=getSelection();if(!sel||sel.isCollapsed||sel.rangeCount!==1)return null;
    const range=sel.getRangeAt(0),start=range.startContainer.nodeType===3?range.startContainer.parentElement:range.startContainer,end=range.endContainer.nodeType===3?range.endContainer.parentElement:range.endContainer;
    const p=start.closest?.('.reading p:not(.untrans)'),last=end.closest?.('.reading p:not(.untrans)');if(!p||!last||p.closest('.reading')!==last.closest('.reading'))return null;
    const segments=[];
    for(const paragraph of document.querySelectorAll('.reading p:not(.untrans)')){
      if(!range.intersectsNode(paragraph))continue;
      let from=0,to=paragraph.textContent.length;
      if(paragraph===p){const before=document.createRange();before.selectNodeContents(paragraph);before.setEnd(range.startContainer,range.startOffset);from=before.toString().length;}
      if(paragraph===last){const before=document.createRange();before.selectNodeContents(paragraph);before.setEnd(range.endContainer,range.endOffset);to=before.toString().length;}
      const quote=paragraph.textContent.slice(from,to);if(quote)segments.push({para:Number(paragraph.dataset.i),start:from,end:to,quote});
    }
    const quote=segments.map(s=>s.quote).join('\n\n');if(!quote.trim()||quote.length>4000||segments.length>30)return null;
    return {sid:S.cur.id,cid:S.chapter.id,...segments[0],quote,segments,rect:range.getBoundingClientRect()};
  }
  function hideSelection(){document.querySelector('#selection-actions')?.remove();selection=null;}
  function showSelection(){
    if(document.activeElement?.closest('#selection-actions'))return;
    const found=captureSelection();if(!found){hideSelection();return;}
    selection=found;let bar=document.querySelector('#selection-actions');
    if(!bar){document.body.insertAdjacentHTML('beforeend','<div id="selection-actions" class="selection-actions" role="toolbar" aria-label="Lưu đoạn đã chọn"><button type="button" data-annotation-create="highlight">Đánh dấu</button><button type="button" data-annotation-create="note">Ghi chú</button><button type="button" data-annotation-create="compare">Đối chiếu</button><button type="button" data-annotation-create="close" aria-label="Đóng thao tác">×</button></div>');bar=document.querySelector('#selection-actions');}
    const bounds=bar.getBoundingClientRect();bar.style.left=Math.max(8,Math.min(found.rect.left,innerWidth-bounds.width-8))+'px';bar.style.top=Math.max(8,Math.min(found.rect.top-bounds.height-8,innerHeight-bounds.height-8))+'px';
  }
  function apply(id,record){
    if(!eligible())return;
    const dialog=document.querySelector('#notebook-dialog');if(dialog?.open&&dialog.dataset.sid!==S.cur.id)return;
    const entry={...record,updated_at:Date.now()};rd().annotations={...(rd().annotations||{}),[id]:entry};pushReading(S.cur.id,{annotations:{[id]:entry}},true);paint();
  }
  function create(withNote=false){
    const picked=selection||captureSelection();if(!picked||picked.sid!==S.cur?.id||picked.cid!==S.chapter?.id)return;
    const same=notes().find(([,n])=>n.cid===picked.cid&&n.para===picked.para&&n.start===picked.start&&n.end===picked.end&&n.quote===picked.quote);
    const id=same?.[0]||crypto.randomUUID(),record=same?.[1]||{cid:picked.cid,para:picked.para,start:picked.start,end:picked.end,quote:picked.quote,segments:picked.segments,note:'',deleted:false};
    hideSelection();getSelection()?.removeAllRanges();
    if(withNote){pending={id,record};open(id);}else{apply(id,record);toast('Đã đánh dấu. Mở Sổ tay để xem hoặc ghi chú.');}
  }
  function textNodes(root){
    const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT),out=[];let node,offset=0;
    while(node=walker.nextNode()){out.push({node,start:offset,end:offset+node.length});offset+=node.length;}return out;
  }
  function paint(force=false){
    const root=document.querySelector('.reading');if(!root||!eligible()||!S.chapter||S.chapter.kind==='manga'||S.chMode!=='read'){paintedRoot=null;return;}
    const entries=notes().filter(([,n])=>n.cid===S.chapter.id),signature=JSON.stringify(entries);
    if(!force&&root===paintedRoot&&signature===paintedSignature)return;
    root.querySelectorAll('mark[data-note-id]').forEach(mark=>mark.replaceWith(...mark.childNodes));root.normalize();
    for(const [id,note] of entries.sort((a,b)=>a[1].updated_at-b[1].updated_at))for(const n of note.segments?.length?note.segments:[note]){
      const p=root.querySelector(`#p-${n.para}`);if(!p||p.textContent.slice(n.start,n.end)!==n.quote)continue;
      for(const {node,start,end} of textNodes(p).reverse()){
        const from=Math.max(start,n.start),to=Math.min(end,n.end);if(from>=to)continue;
        const middle=node.splitText(from-start);middle.splitText(to-from);const mark=document.createElement('mark');mark.dataset.noteId=id;mark.setAttribute('aria-label',n.note?'Xem ghi chú':'Xem đoạn đánh dấu');
        if(!middle.parentElement.closest('button')){mark.tabIndex=0;mark.setAttribute('role','button');}
        middle.replaceWith(mark);mark.append(middle);
      }
    }
    paintedRoot=root;paintedSignature=signature;
  }
  function cleanHTML(element){const copy=element.cloneNode(true);copy.querySelectorAll('mark[data-note-id]').forEach(mark=>mark.replaceWith(...mark.childNodes));copy.normalize();return copy.innerHTML;}
  function render(){
    const dialog=document.querySelector('#notebook-dialog');if(!dialog)return;
    const selected=editing?noteById(editing):null;
    dialog.innerHTML=`<header class="notebook-head"><div><h2 id="notebook-title">Sổ tay</h2><small>${esc(S.cur.title)} · ${notes().length} đoạn đã lưu</small></div><button type="button" class="ghost icon" data-note-action="close" aria-label="Đóng sổ tay">${ic('close')}</button></header>
      ${selected?`<section class="notebook-editor"><p>${esc(labelOf(selected.cid))} · Đoạn ${selected.para}</p><blockquote>${esc(selected.quote)}</blockquote><label for="notebook-text">Ghi chú</label><textarea id="notebook-text" rows="4" maxlength="10000">${esc(selected.note)}</textarea><div class="row-flex"><button class="primary" data-note-action="save">Lưu ghi chú</button><button class="ghost" data-note-action="cancel">Quay lại sổ tay</button></div></section>`:''}
      <div class="notebook-items">${notes().map(([id,n])=>`<article data-notebook-id="${esc(id)}"><p class="hint">${esc(labelOf(n.cid))} · Đoạn ${n.para}</p><blockquote>${esc(n.quote)}</blockquote>${n.note?`<p class="notebook-note">${esc(n.note)}</p>`:''}<div class="row-flex"><button class="ghost small" data-note-action="go" data-id="${esc(id)}">Tới đoạn</button><button class="ghost small" data-note-action="edit" data-id="${esc(id)}">Sửa ghi chú</button><button class="ghost small" data-note-action="delete" data-id="${esc(id)}">Xóa</button></div></article>`).join('')||'<p class="muted">Chưa có đoạn đánh dấu. Bôi đen chữ trong một đoạn rồi chọn Đánh dấu hoặc Ghi chú. Phím tắt: Alt+H / Alt+N.</p>'}</div>`;
  }
  function open(id=null){
    if(!eligible())return;
    closeTermPopover(false);hideToc();document.querySelector('#selection-actions')?.remove();selection=null;
    let dialog=document.querySelector('#notebook-dialog');if(!dialog){dialog=document.createElement('dialog');dialog.id='notebook-dialog';dialog.className='notebook-dialog';dialog.setAttribute('aria-labelledby','notebook-title');document.body.append(dialog);dialog.addEventListener('close',()=>{pending=null;editing=null;if(returnFocus?.isConnected)returnFocus.focus({preventScroll:true});});}
    if(!dialog.open)returnFocus=document.activeElement;dialog.dataset.sid=S.cur.id;editing=id;render();if(!dialog.open)dialog.showModal();
    (document.querySelector('#notebook-text')||dialog.querySelector('button')).focus({preventScroll:true});
  }
  function close(){document.querySelector('#notebook-dialog')?.close();pending=null;editing=null;}
  function isOpen(){return !!document.querySelector('#notebook-dialog')?.open;}
  async function go(id){const n=noteById(id),series=S.cur?.id;if(!n)return;close();if(S.chapter?.id!==n.cid)await openChapter(n.cid);if(S.cur?.id!==series||S.chapter?.id!==n.cid)return;scrollToPara(n.para,{focus:false,instant:true});if((n.segments?.length?n.segments:[n]).some(part=>document.querySelector(`#p-${part.para}`)?.textContent.slice(part.start,part.end)!==part.quote))toast('Đoạn đã thay đổi. Giữ trích dẫn trong Sổ tay, không tô nhầm vị trí.');}
  function cleanup(){hideSelection();const dialog=document.querySelector('#notebook-dialog');if(dialog?.open&&dialog.dataset.sid!==S.cur?.id)close();}
  document.addEventListener('selectionchange',()=>{clearTimeout(selectionTimer);selectionTimer=setTimeout(showSelection,150);});
  document.addEventListener('pointerdown',event=>{if(event.target.closest?.('#selection-actions'))event.preventDefault();});
  document.addEventListener('click',event=>{
    const createButton=event.target.closest?.('[data-annotation-create]');if(createButton){const action=createButton.dataset.annotationCreate;if(action==='compare'){
      const info=selection;hideSelection();getSelection()?.removeAllRanges();
      if(info&&info.sid===S.cur?.id&&info.cid===S.chapter?.id)TranslationReview.quick(info.para);
    }else if(action==='close')hideSelection();else create(action==='note');return;}
    const action=event.target.closest?.('#notebook-dialog [data-note-action]');if(action){
      const id=action.dataset.id;
      if(action.dataset.noteAction==='close')close();
      else if(action.dataset.noteAction==='save'){const record=noteById(editing);if(record){apply(editing,{...record,note:document.querySelector('#notebook-text').value});pending=null;editing=null;render();}}
      else if(action.dataset.noteAction==='cancel'){pending=null;editing=null;render();}
      else if(action.dataset.noteAction==='edit')open(id);
      else if(action.dataset.noteAction==='delete'){const record=noteById(id);if(record){apply(id,{...record,deleted:true});if(editing===id){editing=null;pending=null;}render();}}
      else if(action.dataset.noteAction==='go')go(id);
      return;
    }
    const mark=event.target.closest?.('mark[data-note-id]')||event.target.closest?.('.term-link')?.querySelector('mark[data-note-id]');if(mark&&(!getSelection()||getSelection().isCollapsed))open(mark.dataset.noteId);
    const dialog=document.querySelector('#notebook-dialog');if(event.target===dialog){const r=dialog.getBoundingClientRect();if(event.clientX<r.left||event.clientX>r.right||event.clientY<r.top||event.clientY>r.bottom)close();}
  });
  document.addEventListener('keydown',event=>{
    if(event.key==='Escape'&&document.querySelector('#selection-actions')){event.preventDefault();event.stopImmediatePropagation();hideSelection();return;}
    if(event.altKey&&['n','h'].includes(event.key.toLowerCase())){const picked=captureSelection();if(picked){event.preventDefault();event.stopImmediatePropagation();selection=picked;create(event.key.toLowerCase()==='n');}return;}
    const mark=event.target.closest?.('mark[data-note-id]');if(mark&&['Enter',' '].includes(event.key)){event.preventDefault();open(mark.dataset.noteId);}
  },true);
  return {open,close,isOpen,paint,cleanHTML,cleanup,captureSelection,showSelection,create};
})();
