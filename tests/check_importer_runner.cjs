// Chrome bridge transport tests; no network, browser profile or API keys.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const nodes=new Map();
let requests=[], injected=0, capture={error:'HTTP 403'}, serverFails=false;
const ctx=vm.createContext({URL,AbortController,Blob,Date,console,
  setTimeout:(fn,ms)=>setTimeout(fn,ms===1500?0:ms),clearTimeout,
  document:{querySelector:selector=>{
    if(!nodes.has(selector))nodes.set(selector,{textContent:'',value:'https://127.0.0.1:8000',addEventListener(){}});
    return nodes.get(selector);
  }},localStorage:{getItem(){return null;},setItem(){}},
  chrome:{permissions:{request:async()=>false},tabs:{update:async()=>({}),create:async()=>({id:42})},
    scripting:{executeScript:async()=>{injected++;return [{result:capture}];}}},
  fetch:async(url,options)=>{
    requests.push({url,options});
    if(url.includes('/api/'))return {ok:!serverFails,status:403,json:async()=>serverFails?{detail:'Server HTTP 403'}:{url:'https://images.example/a.png',mime:'image/png',data:'YQ=='}};
    return {ok:false,status:403};
  }
});
vm.runInContext(fs.readFileSync('browser-extension/runner.js','utf8'),ctx);
(async()=>{
  vm.runInContext("origin='https://127.0.0.1:8000';sourceTab=42",ctx);
  const job={id:'test',token:'test-token',url:'https://fiction.example/chapter/1',options:{continue_on_image_error:true}};
  ctx.job=job;
  const image=await vm.runInContext("loadImage('https://images.example/a.png',job)",ctx);
  assert.equal(image.mime,'image/png');
  assert.equal(requests.length,2);
  assert.equal(requests[0].options.credentials,'include');
  assert.ok(requests[1].url.endsWith('/image'));
  assert.equal(requests[1].options.headers['X-Import-Token'],'test-token');
  capture={url:'https://images.example/a.png',mime:'image/png',data:'YQ=='};
  requests=[];
  await vm.runInContext("loadImage('https://images.example/a.png',job)",ctx);
  assert.equal(requests.length,0,'successful page capture does not refetch');
  capture={error:'HTTP 403'};serverFails=true;
  await assert.rejects(()=>vm.runInContext("loadImage('https://images.example/a.png',job)",ctx),/403/);
  const payloads=[];
  ctx.record=(path,body)=>{payloads.push({path,body});return {};};
  ctx.page={url:job.url,title:'Chapter 1',html:'<p>fixture</p>',imageUrls:['https://images.example/a.png'],next_url:''};
  vm.runInContext('api=async(path,body)=>record(path,body);waitForPage=async()=>page;loadImage=async()=>{throw new Error("HTTP 403")};running=true',ctx);
  await vm.runInContext('processJob(job)',ctx);
  assert.equal(payloads.at(-1).body.images.length,0);
  assert.equal(payloads.at(-1).body.image_errors['https://images.example/a.png'],'HTTP 403');
  assert.equal(payloads.at(-1).body.requested_url,job.url);
  job.options.continue_on_image_error=false;
  await assert.rejects(()=>vm.runInContext('processJob(job)',ctx),/403/);
  vm.runInContext('running=false',ctx);
  injected=0;
  await vm.runInContext('connect()',ctx);
  assert.equal(injected,0,'denied permission does not read any source page');
  assert.ok(nodes.get('#status').textContent.includes('cho phép'));
  console.log('PASS: image 403 reaches server fallback; page capture, recoverable/strict modes and permission denial work.');
})().catch(e=>{console.error(e);process.exitCode=1;});
