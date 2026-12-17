'use strict';
(() => {
  if(globalThis.NovelMangaProfiles?.version==='2.3.0')return;
  const text=e=>(e?.textContent||'').replace(/\s+/g,' ').trim();
  const escape=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const profiles={
    'mangafire.to':{name:'MangaFire',path:/^\/title\/[^/]+\/chapter\/[^/]+\/?$/,root:'.reader-surface--strip',slots:'.reader-page',
      mode(){
        if(document.querySelector(this.root)){document.querySelector('.settings__done')?.click();return true;}
        const strip=[...document.querySelectorAll('button')].find(b=>text(b)==='Long strip');
        if(strip)strip.click();else document.querySelector('[aria-label="Reader settings"]')?.click();
        return false;
      },
      expected(){return Math.max(0,...[...document.querySelectorAll('.reader-progress__segment')].map(b=>+(b.getAttribute('aria-label')?.match(/of\s+(\d+)/i)?.[1]||0)));},
      series(){return new URL(location.pathname.split('/chapter/')[0],location.origin).href;},
      next(){return '';},
      nextButton(){return document.querySelector('button[aria-label^="Next chapter"]')||document.querySelector('.reader-end__button--next');}},
    'atsu.moe':{name:'atsu.moe',path:/^\/read\/[A-Za-z0-9_-]+\/[A-Za-z0-9_-]+\/?$/,root:'#reader-scroll-inner',slots:'img,canvas,[data-manga-background]',
      mode(){if(document.querySelector(this.root))return true;document.querySelector('svg[data-icon="read-ttb"]')?.closest('button')?.click();return false;},
      chapterSelect(){const current=location.pathname.split('/')[3];return [...document.querySelectorAll('select')].find(s=>[...s.options].some(o=>o.value===current&&/^Chapter\s+\d/i.test(text(o))));},
      expected(){return Math.max(document.querySelector(this.root)?nodes(document.querySelector(this.root)).length:0,...[...document.querySelectorAll('select')].map(s=>[...s.options].filter(o=>/^Page\s+\d/i.test(text(o))).length));},
      series(){return new URL('/manga/'+location.pathname.split('/')[2],location.origin).href;},
      title(){const chapter=[...(this.chapterSelect()?.options||[])].find(o=>o.value===location.pathname.split('/')[3]);
        const series=[...document.querySelectorAll('a[href]')].find(a=>a.getAttribute('href')==='/manga/'+location.pathname.split('/')[2]&&text(a));
        return chapter?`${text(series)||document.title.replace(/\s*[-–]\s*Chapter\s+.*$/i,'')} - ${text(chapter)}`:document.title;},
      accepts(node){
        if(node.tagName!=='IMG')return true;
        const path=new URL(source(node),location.href).pathname;
        return !path.startsWith('/static/pages/')||path.startsWith(`/static/pages/${location.pathname.split('/')[2]}/${location.pathname.split('/')[3]}/`);
      },
      next(){
        const select=this.chapterSelect();if(!select)return '';
        const current=[...select.options].find(o=>o.value===location.pathname.split('/')[3]),number=+text(current).match(/Chapter\s+(\d+(?:\.\d+)?)/i)?.[1];
        if(!Number.isFinite(number))return '';
        const next=[...select.options].map(o=>({id:o.value,number:+text(o).match(/Chapter\s+(\d+(?:\.\d+)?)/i)?.[1]}))
          .filter(o=>Number.isFinite(o.number)&&o.number>number&&/^[A-Za-z0-9_-]+$/.test(o.id)).sort((a,b)=>a.number-b.number)[0];
        return next?new URL(`/read/${location.pathname.split('/')[2]}/${next.id}`,location.origin).href:'';
      }}
  };
  let session=null;
  function current(){return profiles[location.hostname]||null;}
  function source(img){return img.getAttribute('data-original')||img.getAttribute('data-src')||img.getAttribute('data-lazy-src')||img.currentSrc||img.getAttribute('src')||'';}
  function dimensions(node){return [node.naturalWidth>40?node.naturalWidth:node.width||node.clientWidth,node.naturalHeight>40?node.naturalHeight:node.height||node.clientHeight];}
  function excluded(node){
    if(node.closest('.ads,.advertisement,.reader-ad,[data-ad],nav,header,footer'))return true;
    const anchor=node.closest('a[href]');if(anchor){try{if(new URL(anchor.href).hostname!==location.hostname)return true;}catch{return true;}}
    const [w,h]=dimensions(node);return w>0&&h>0&&(w<=300||h<200||w/h>=5);
  }
  function nodes(root){return [...root.querySelectorAll('img,canvas,[data-manga-background],[style*="background-image"]')].filter(n=>!excluded(n));}
  function loaded(node){
    if(node.tagName==='IMG')return node.complete&&node.naturalWidth>300&&node.naturalHeight>=200;
    if(node.tagName==='CANVAS'){
      if(node.width<=300||node.height<200)return false;
      try{
        const probe=document.createElement('canvas');probe.width=probe.height=8;const ctx=probe.getContext('2d');ctx.drawImage(node,0,0,8,8);
        return [...ctx.getImageData(0,0,8,8).data].some((n,i)=>i%4===3&&n>0);
      }catch{throw Error('Canvas bị tainted: trình duyệt không cho đọc ảnh; chưa gửi trang trống.');}
    }
    // Ảnh nền chỉ được xác nhận sau khi tài nguyên đã tải.
    const url=background(node);return !!url&&!!session?.backgrounds?.get(url)?.complete;
  }
  function background(node){return getComputedStyle(node).backgroundImage.match(/^url\(["']?(.*?)["']?\)$/)?.[1]||'';}
  function step(options={},now=Date.now()){
    if(options.content_type!=='manga')return null;
    const profile=globalThis.NovelMangaProfiles.current();if(!profile)return null;
    if(!profile.path.test(location.pathname))throw Error(`${profile.name}: cần link một chương đang đọc, không dùng link trang bộ.`);
    if(!session||session.url!==location.href)session={url:location.href,started:now,stable:now,last:'',cursor:0,ready:false,backgrounds:new Map()};
    if(!profile.mode()){
      if(now-session.started>60000)throw Error(`${profile.name}: chưa bật được chế độ đọc dọc. Chọn Long strip/đọc dọc trong tab rồi thử lại.`);
      return {ready:false,loaded:0,total:profile.expected(),message:`${profile.name}: đang bật chế độ đọc dọc…`};
    }
    const root=document.querySelector(profile.root);if(!root)throw Error(`${profile.name}: không tìm thấy vùng ảnh đã khảo sát.`);
    const pages=nodes(root);
    for(const node of pages)if(!['IMG','CANVAS'].includes(node.tagName)){const url=background(node);if(url&&!session.backgrounds.has(url)){const image=new Image();image.src=url;session.backgrounds.set(url,image);}}
    const slots=[...root.querySelectorAll(profile.slots)].filter(n=>!excluded(n)),expected=profile.expected(),total=expected||Math.max(slots.length,pages.length);
    if(total>500)throw Error('Một chương tối đa 500 trang.');
    const done=pages.filter(node=>(!profile.accepts||profile.accepts(node))&&loaded(node)).length;
    const signature=`${total}/${done}/${pages.map(n=>n.tagName==='IMG'?source(n):n.tagName).join('|')}`;
    if(signature!==session.last){session.last=signature;session.stable=now;}
    const all=total>0&&done===total&&pages.length===total;
    if(all&&now-session.stable>=2000&&(expected>0||session.cursor>=slots.length)){
      session.ready=true;return {ready:true,loaded:done,total,message:`${profile.name}: đã tải ${done}/${total} trang.`};
    }
    if(now-session.started>60000)throw Error(`${profile.name}: mới tải được ${done}/${total||'?'} trang sau 60 giây. Kiểm tra tab rồi thử lại; chưa lưu chương thiếu trang.`);
    if(slots.length){const next=slots[session.cursor%slots.length];next.scrollIntoView({block:'start',behavior:'instant'});session.cursor++;}
    else window.scrollBy(0,Math.max(400,innerHeight*.8));
    return {ready:false,loaded:done,total,message:`${profile.name}: mới tải được ${done}/${total||'?'} trang…`};
  }
  function snapshot(options={}){
    if(options.content_type!=='manga')return null;
    const profile=globalThis.NovelMangaProfiles.current();if(!profile)return null;
    const progress=step(options);
    if(!progress.ready)return {profile_progress:progress};
    const root=document.querySelector(profile.root),pages=nodes(root),inline=new Map(),imageUrls=[];
    for(let i=0;i<pages.length;i++){
      const node=pages[i];let src=node.tagName==='IMG'?source(node):background(node);
      if(node.tagName==='CANVAS'){
        try{src=node.toDataURL('image/webp',.92);}catch{throw Error('Canvas bị tainted, không thể chụp trang manga.');}
      }
      let url;
      if(/^(?:data:image\/|blob:)/i.test(src)){
        url=new URL('/__novel_importer_inline__/manga-'+i,location.origin).href;
        inline.set(url,{src,index:[...document.images].indexOf(node)});
      }else{const address=new URL(src,location.href);if(!['http:','https:'].includes(address.protocol))throw Error('Nguồn ảnh manga không hợp lệ.');url=address.href;}
      imageUrls.push(url);
    }
    globalThis.__NovelInlineImages=inline;
    const title=(profile.title?.()||document.title).trim(),nextButton=profile.nextButton?.();
    return {url:location.href,title,titles:[title],html:imageUrls.map(u=>`<figure><img src="${escape(u)}"></figure>`).join(''),
      next_url:profile.next(),next_action:!!nextButton&&!nextButton.disabled&&!/\bNone\b/.test(text(nextButton)),
      series_url:profile.series(),series_title:'',imageUrls,textLength:0,warnings:[],browser_only_images:true,source_profile:profile.name};
  }
  function advance(){
    const profile=globalThis.NovelMangaProfiles.current(),button=profile?.nextButton?.();
    if(!button||button.disabled||/\bNone\b/.test(text(button)))return false;
    button.click();return true;
  }
  globalThis.NovelMangaProfiles={version:'2.3.0',profiles,current,step,snapshot,advance};
})();
