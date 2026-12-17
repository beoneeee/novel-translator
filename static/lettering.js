'use strict';
// One set of measurements in source pixels for the editor, reader and PNG/CBZ.
window.MangaLettering = (() => {
  const fonts = ['Manga Việt', 'Be Vietnam Pro', 'Literata', 'Lora', 'Comic Neue (cũ)'];
  const labels = {normal:'Hội thoại', shout:'Hét', thought:'Suy nghĩ', emphasis:'Nhấn giọng', whisper:'Thì thầm'};
  const selected = series => fonts.includes(series.manga_font) ? series.manga_font : fonts[0];
  const clamp = (v,a,b) => Math.max(a,Math.min(v,b));
  function tone(b) {
    if (b.lettering_override || b.lettering) return b.lettering_override || b.lettering;
    if (b.kind === 'thought') return 'thought';
    if (b.kind !== 'speech') return 'normal';
    // Older pages have no OCR style hint. Use restrained punctuation cues.
    const s = (b.src || b.vi || '').trim();
    if (/[!！]{2,}/u.test(s) || (/[!！]$/u.test(s) && [...s.replace(/\s/g,'')].length <= 9)) return 'shout';
    return /[?？][!！]|[!！][?？]/u.test(s) ? 'emphasis' : 'normal';
  }
  function face(b,series) {
    const style = tone(b), preset = selected(series), comic = preset === fonts[0];
    const caps = series.manga_keep_caps !== false && (b.caps || style === 'shout');
    const display = comic && style === 'shout' && caps;
    const narration=comic&&b.kind==='narration'&&style==='normal';
    const family = narration?'Be Vietnam Pro':comic ? (display ? 'Bangers' : 'Patrick Hand') : preset === fonts[4] ? 'Comic Neue' : preset;
    const stack = '"' + family + '","Be Vietnam Pro",sans-serif';
    const bold = style === 'emphasis' || style === 'shout';
    const italic = !display && (bold || style === 'thought');
    const weight = narration?500:comic ? 400 : bold ? 700 : style === 'whisper' ? 400 : 500;
    const stroke = comic && !display && !narration ? (bold ? .043 : style === 'whisper' ? 0 : .016) : 0;
    const font = size => (italic ? 'italic ' : '') + weight + ' ' + size + 'px ' + stack;
    const raw = (b.vi || '').normalize('NFC').trim();
    const text = caps ? raw.toLocaleUpperCase('vi') : raw;
    return {style,family,stack,weight,italic,stroke,font,text,caps,display};
  }

  // Cap exceptionally short lines relative to the page, with room for emphasis.
  function pageSize(page) {
    const unit = Math.min(page.width,page.height * .84);
    const base = unit * .021;
    const sizes = [];
    for (const b of page.bubbles) {
      if (b.hidden || !b.vi || !['speech','thought'].includes(b.kind) || b.font_size || tone(b)==='shout') continue;
      const chars = b.vi.replace(/\s/g,'').length;
      if (chars < 10) continue;
      const [,,w,h] = b.box;
      sizes.push(Math.sqrt(w * page.width * h * page.height / 1e6 / chars) * .85);
    }
    sizes.sort((a,b) => a-b);
    const typical = sizes.length >= 3 ? sizes[Math.floor(sizes.length/2)] : base;
    return clamp(typical,base * .88,base * 1.01);
  }

  // Lines have different available widths in a sloping balloon. Minimise
  // raggedness over the whole paragraph, including the last line.
  const attachesRight = /^(và|với|của|về|từ|ở|vào|là|đã|bị|được|một|những|các|từng|rất|đang|sẽ|cũng|chúng|hay|sự|trong|để|như|nếu|vì|thì|rằng)$/iu;
  function breaks(tokens,slots,width) {
    const count = tokens.length, n = slots.length;
    let prev = new Map([[0, {cost:0}]]);
    for (let row=0; row<n; row++) {
      const next = new Map(), room = slots[row].w;
      if (room <= 0) return null;
      for (const [start,node] of prev) {
        let line = '';
        for (let end=start+1; end<=count-(n-row-1); end++) {
          const word = tokens[end-1];
          if (line && word.hard) break;
          line += word.sep && line ? ' ' + word.s : word.s;
          const w = width(line);
          if (w > room) break;
          if (row===n-1 && end!==count) continue;
          const short = row===n-1 && n>1 && end===start+1 && line.length<4;
          const joined = end<count && attachesRight.test(word.s);
          const punct = end<count && /^[,.;:!?…]/.test(tokens[end].s);
          const pause = /[,.:;?!…]$/.test(word.s);
          // Prefer keeping Vietnamese pronouns, names and closing punctuation together.
          const nextToken=tokens[end]?.s||'';
          const splitName=/^\p{Lu}\p{Ll}+$/u.test(word.s)&&/^\p{Lu}\p{Ll}+/u.test(nextToken);
          const splitPair=/^(?:chúng (?:ta|tôi|mình)|có (?:thể|lẽ)|không (?:thể|phải|được)|bao giờ|bây giờ|thế nào|tại sao|hôm nay|nữ thần|bóng tối)$/iu.test(word.s+' '+nextToken);
          const cost = node.cost + (room-w)**2 + room*room*(
            (splitPair?.45:0)+(splitName?.22:0)+(/^[”’」』)]/.test(nextToken)?1:0)+
            (short ? .3 : 0) + (joined ? .21 : 0) + (punct ? 1 : 0) - (pause ? .055 : 0));
          if (!next.has(end) || next.get(end).cost>cost) next.set(end,{cost,line,prev:node});
        }
      }
      if (!next.size) return null;
      prev = next;
    }
    let node = prev.get(count);
    if (!node) return null;
    const lines = [];
    while (node.prev) { lines.push(node.line); node=node.prev; }
    return lines.reverse();
  }

  function layout(ctx,b,area,base,series) {
    const f = face(b,series);
    // Include stacked accents (Ế) and marks below the baseline (Ẹ) when
    // setting line pitch, even when these occur on consecutive lines.
    ctx.font=f.font(100);
    const extents=ctx.measureText(f.text);
    const ratio = Math.max(1.1,(extents.actualBoundingBoxAscent+extents.actualBoundingBoxDescent)/100+.105+f.stroke);
    const factor = {normal:1,thought:1,whisper:.86,emphasis:1.08,shout:1.24}[f.style];
    const cap = Math.min(96,area.h,Math.max(8,base*factor));
    const text = b.edited ? f.text : f.text.replace(/\s+/g,' ');
    const words = text.split(/\n/).flatMap((p,j) => p.trim().split(/\s+/).filter(Boolean)
      .map((s,i)=>({s,sep:true,hard:j>0 && !i})));
    const limit = Math.max(1,Math.floor(area.h));
    function attempt(size,split=false) {
      ctx.font = f.font(size);
      const widths = new Map();
      function width(s) {
        if (!widths.has(s)) {
          const m = ctx.measureText(s);
          const overhang = Math.max(0,m.actualBoundingBoxLeft,m.actualBoundingBoxRight-m.width);
          widths.set(s,m.width + 2*overhang + f.stroke*size);
        }
        return widths.get(s);
      }
      const lh = size*ratio;
      const tokens = split ? words.flatMap(t=>width(t.s)<=area.w*.65 ? [t] :
        Array.from(t.s,(s,i)=>({s,sep:i===0,hard:t.hard&&i===0}))) : words;
      const total = tokens.reduce((v,t)=>v+width(t.s),0);
      const max = Math.min(tokens.length,Math.floor((area.h+.01)/lh));
      const min = Math.max(1,Math.ceil(total/area.w*.85),1+tokens.filter(t=>t.hard).length);
      for (let n=min; n<=max; n++) {
        const top = area.y+(area.h-n*lh)/2, slots=[];
        let available=0;
        for (let i=0;i<n;i++) {
          const slot=area.slot(top+i*lh,top+(i+1)*lh,size);
          if (!slot.w) break;
          slots.push(slot); available+=slot.w;
        }
        if (slots.length<n || available<total*.88) continue;
        const lines = breaks(tokens,slots,width);
        if (!lines) continue;
        // Centre the ink, not the font's invisible ascender/descender space.
        const a=ctx.measureText(lines[0]), z=ctx.measureText(lines[n-1]);
        const baseline=area.y+(area.h-(n-1)*lh+a.actualBoundingBoxAscent-z.actualBoundingBoxDescent)/2;
        const offset=(a.fontBoundingBoxAscent-a.fontBoundingBoxDescent)/2 || size*.33;
        return {f,size,lines,slots,lh,baseline,offset};
      }
      return null;
    }
    if (!words.length) return {f,size:cap,lines:[],slots:[],lh:0};
    const requested=b.font_size, top=requested || cap;
    const direct=attempt(top);
    if (direct) {
      // Prefer a slightly smaller block if it eliminates a cramped row.
      if (!requested && direct.lines.length>=4) {
        const compact=attempt(top*.93);
        if (compact && compact.lines.length<direct.lines.length) return compact;
      }
      return direct;
    }
    // Preserve whole words first. Split a long unspaced token only as a last resort.
    for (const split of [false,true]) {
      let lo=split?1:Math.min(6,top), hi=top;
      // Try close to the cap before laying out very long text at tiny sizes.
      const probe=Math.max(lo,hi*.75);
      const candidate=attempt(probe,split);
      if (candidate) lo=probe; else hi=probe;
      let best=candidate||attempt(lo,split);
      if (!best) continue;
      for (let i=0;i<9 && hi-lo>.07;i++) {
        const mid=(lo+hi)/2, t=attempt(mid,split);
        if (t) { best=t;lo=mid; } else hi=mid;
      }
      return best;
    }
    return {f,size:1,lines:[text],slots:[{l:area.x,w:area.w}],lh:1,baseline:area.y+area.h/2,offset:0};
  }

  // Keep the image itself intact. Erase isolated ink on plain light balloons,
  // never the connected contour that runs along the sides of the box.
  function inkMask(image,b,page) {
    if (!image?.naturalWidth || b.box_edited || !['speech','thought'].includes(b.kind)) return null;
    const bg=b.bg.slice(1).match(/../g).map(s=>parseInt(s,16));
    if (Math.min(...bg)<215) return null;
    const [x,y,w,h]=b.box.map((v,i)=>Math.round(v*(i%2?page.height:page.width)/1000));
    if (w*h>1200000 || Math.min(w,h)<14) return null;
    const canvas=document.createElement('canvas');
    canvas.width=w; canvas.height=h;
    const ctx=canvas.getContext('2d',{willReadFrequently:true});
    ctx.drawImage(image,x,y,w,h,0,0,w,h);
    const source=ctx.getImageData(0,0,w,h).data, n=w*h;
    const ink=new Uint8Array(n), queue=new Int32Array(n);
    let dark=0;
    for (let i=0;i<n;i++) {
      const j=4*i;
      if (bg[0]+bg[1]+bg[2]-source[j]-source[j+1]-source[j+2] > 114) {ink[i]=1; dark++;}
    }
    if (dark>n*.48) return null;
    // Only erase islands bordering the central paper. Screentone dots
    // outside a pointed bubble can sit inside its rectangular OCR box.
    let count=0;
    function seed(pos) {
      if (ink[pos]===0) {ink[pos]=3;queue[count++]=pos;}
    }
    for (let v=Math.floor(h*.36);v<h*.64;v++) {
      for (let u=Math.floor(w*.36);u<w*.64;u++) seed(v*w+u);
    }
    for (let head=0;head<count;head++) {
      const p=queue[head];
      if (p%w>0) seed(p-1);
      if (p%w<w-1) seed(p+1);
      if (p>=w) seed(p-w);
      if (p<n-w) seed(p+w);
    }
    const result=ctx.createImageData(w,h), dest=result.data;
    // Leave enough bleed for independent downscaling of the image and its
    // overlay on a phone. Only grow into paper, never across protected ink.
    const halo=clamp(Math.round(Math.min(w,h)*.032),3,7);
    for (let i=0;i<n;i++) {
      if (ink[i]!==1) continue;
      let left=w,top=h,right=0,bottom=0,tail=1,inside=false;
      ink[i]=2;queue[0]=i;
      for (let head=0;head<tail;head++) {
        const pos=queue[head], px=pos%w, py=Math.floor(pos/w);
        left=Math.min(left,px);right=Math.max(right,px);top=Math.min(top,py);bottom=Math.max(bottom,py);
        for (let v=Math.max(0,py-1);v<=Math.min(h-1,py+1);v++) {
          for (let u=Math.max(0,px-1);u<=Math.min(w-1,px+1);u++) {
            const k=v*w+u;
            if (ink[k]===3) inside=true;
            if (ink[k]===1) {ink[k]=2;queue[tail++]=k;}
          }
        }
      }
      const edge=left<2 || top<2 || right>=w-2 || bottom>=h-2;
      const large=right-left>w*.69 || bottom-top>h*.68;
      if (!inside || edge || large) continue;
      for (let k=0;k<tail;k++) ink[queue[k]]=4;
    }
    let tail=0,head=0;
    for (let i=0;i<n;i++) if (ink[i]===4) queue[tail++]=i;
    function grow(pos) {
      if (ink[pos]===0 || ink[pos]===3) {ink[pos]=4;queue[tail++]=pos;}
    }
    for (let r=0;r<halo && head<tail;r++) {
      const end=tail;
      for (;head<end;head++) {
        const p=queue[head];
        if (p%w>0) grow(p-1);
        if (p%w<w-1) grow(p+1);
        if (p>=w) grow(p-w);
        if (p<n-w) grow(p+w);
      }
    }
    for (let i=0;i<tail;i++) {
      const j=4*queue[i];
      dest[j]=bg[0];dest[j+1]=bg[1];dest[j+2]=bg[2];dest[j+3]=255;
    }
    ctx.putImageData(result,0,0);
    return {canvas,x,y};
  }

  return {fonts,selected,labels,tone,face,pageSize,layout,inkMask};
})();
