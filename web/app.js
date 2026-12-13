'use strict';
const $=id=>document.getElementById(id),canvas=$('screen'),input=$('terminal-input'),stage=$('stage'),ctx=canvas.getContext('2d');
let worker,ready=false,inflight=false,events=[],frame=null,cols=100,rows=34,cw=9,ch=18,dpr=1,fontSize=14,animationPending=false,resizePending=false,snapshotTimer=null;
let db=null,persist=false,savedClean=false,storageFailed=false,lastMove=null,lastMouse=null;
const font='ui-monospace, "Cascadia Mono", Consolas, "Liberation Mono", monospace';
const commands=Array.from(document.querySelectorAll('button[data-command]'));
function storageStatus(text,error=false){$('storage').textContent=text;$('storage').classList.toggle('error',error);}
function openDB(){return new Promise((resolve,reject)=>{
  const req=indexedDB.open('mdbm-browser-v1',1);
  req.onupgradeneeded=()=>req.result.createObjectStore('workspaces');
  req.onsuccess=()=>resolve(req.result);req.onerror=()=>reject(req.error);
});}
function readDB(){return new Promise((resolve,reject)=>{
  const tx=db.transaction('workspaces','readonly'),r=tx.objectStore('workspaces').get('workspace');
  r.onsuccess=()=>resolve(r.result||null);r.onerror=()=>reject(r.error);
});}
function writeDB(value){return new Promise((resolve,reject)=>{
  const tx=db.transaction('workspaces','readwrite');tx.objectStore('workspaces').put(value,'workspace');
  tx.oncomplete=resolve;tx.onerror=()=>reject(tx.error);tx.onabort=()=>reject(tx.error||Error('Storage transaction aborted'));
});}
async function storage(){
  if(!navigator.locks||!window.indexedDB){storageStatus('Temporary workspace · download files to keep them',true);return null;}
  const hasLock=await new Promise(resolve=>{
    navigator.locks.request('mdbm-browser-workspace-v1',{ifAvailable:true},lock=>{
      resolve(!!lock);
      if(lock)return new Promise(()=>{}); // Released automatically when this page closes.
    }).catch(()=>resolve(false));
  });
  if(!hasLock){storageStatus('Another MDBM tab owns storage · temporary workspace',true);return null;}
  try{db=await openDB();const value=await readDB();persist=true;storageStatus('Browser autosave enabled');return value;}
  catch(e){storageStatus('Storage unavailable · download files',true);return null;}
}
function setControls(on){for(const el of [...commands,$('import'),$('export'),$('smaller'),$('larger')])el.disabled=!on;}
function send(type,extra={}){worker.postMessage({type,...extra});}
function focusInput(){input.focus({preventScroll:true});}
function requestSnapshot(){
  if(!persist||!ready)return;
  clearTimeout(snapshotTimer);
  snapshotTimer=setTimeout(()=>{if(inflight||events.length){requestSnapshot();return;}send('snapshot');},500);
}
function enqueue(e){
  if(!ready)return;
  if(e.type!=='focus'&&!(e.type==='mouse'&&e.event==='move')){
    savedClean=false;requestSnapshot();
  }
  if(e.type==='mouse'&&e.event==='move'&&events.length&&events[events.length-1].type==='mouse'&&events[events.length-1].event==='move'){
    events[events.length-1]=e;
  }else events.push(e);
  pump();
}
function pump(){
  if(inflight||!ready)return;
  if(events.length){inflight=true;send('events',{events:[events.shift()]});return;}
  if(resizePending){resizePending=false;send('resize',{width:cols,height:rows});}
}
function resize(){
  const r=stage.getBoundingClientRect();
  dpr=Math.min(2,window.devicePixelRatio||1);
  ctx.font=fontSize+'px '+font;
  cw=Math.ceil(ctx.measureText('M').width);ch=Math.ceil(fontSize*1.32);
  cols=Math.max(20,Math.min(180,Math.floor(r.width/cw)));
  rows=Math.max(6,Math.min(80,Math.floor(r.height/ch)));
  canvas.width=Math.max(1,Math.round(r.width*dpr));canvas.height=Math.max(1,Math.round(r.height*dpr));
  ctx.setTransform(dpr,0,0,dpr,0,0);
  if(frame)paint(frame);
  if(ready){resizePending=true;pump();}
}
function paint(f){
  ctx.setTransform(dpr,0,0,dpr,0,0);ctx.fillStyle='#050708';ctx.fillRect(0,0,canvas.width/dpr,canvas.height/dpr);
  const s=f.styles;ctx.textBaseline='middle';ctx.textAlign='left';
  for(let y=0;y<f.rows.length;y++){
    const row=f.rows[y];
    for(let x=0;x<row.length;){
      const id=row[x][1],bg=s[id][1];let end=x+1;
      while(end<row.length&&s[row[end][1]][1]===bg)end++;
      ctx.fillStyle=bg;ctx.fillRect(x*cw,y*ch,(end-x)*cw,ch);x=end;
    }
    for(let x=0;x<row.length;x++){
      const [glyph,id,continuation]=row[x];if(continuation||glyph===' ')continue;
      const [fg,bg,bold,italic,underline,dim,strike]=s[id],span=(x+1<row.length&&row[x+1][2])?2:1;
      ctx.font=(italic?'italic ':'')+(bold?'bold ':'')+fontSize+'px '+font;ctx.fillStyle=fg;ctx.globalAlpha=dim?.62:1;
      const width=span*cw;
      ctx.save();ctx.beginPath();ctx.rect(x*cw,y*ch,width,ch);ctx.clip();
      ctx.fillText(glyph,x*cw,y*ch+ch*.53,width);
      if(underline)ctx.fillRect(x*cw,(y+1)*ch-2,width,1);
      if(strike)ctx.fillRect(x*cw,y*ch+Math.floor(ch*.55),width,1);
      ctx.restore();ctx.globalAlpha=1;
    }
  }
  if(f.cursor&&document.activeElement===input){ctx.fillStyle='#ffffff';ctx.fillRect(f.cursor[0]*cw,f.cursor[1]*ch+ch-2,cw,2);}
  $('status').textContent=f.status;$('status').classList.toggle('error',f.error);
  $('geometry').textContent=f.width+'×'+f.height+' · '+f.theme;
  document.body.dataset.ready='true';
  // Available for deterministic browser regression checks and accessible diagnostics.
  canvas.dataset.text=f.plain;
}
function download(name,data){
  const raw=Uint8Array.from(atob(data),c=>c.charCodeAt(0)),url=URL.createObjectURL(new Blob([raw],{type:'text/plain;charset=utf-8'}));
  const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),3000);
}
function fail(text,fatal){
  $('status').textContent=text.split('\n').filter(Boolean).slice(-1)[0];$('status').classList.add('error');
  if(fatal){$('loading').hidden=false;$('loading-text').textContent=text;$('retry').hidden=false;setControls(false);}
}
async function boot(){
  setControls(false);
  let saved=await storage();
  worker=new Worker('worker.js');
  worker.onerror=e=>fail(e.message,true);
  worker.onmessage=async e=>{
    const m=e.data;
    if(m.type==='loading'){$('loading-text').textContent=m.text;return;}
    if(m.type==='ready'){
      ready=true;$('loading').hidden=true;$('version').textContent=m.version+' · '+m.themes+' themes';
      setControls(true);resize();focusInput();requestSnapshot();return;
    }
    if(m.type==='frame'){frame=m.frame;paint(frame);animationPending=false;return;}
    if(m.type==='ack'){inflight=false;pump();return;}
    if(m.type==='snapshot'&&m.saved&&persist){
      try{await writeDB(m.saved);savedClean=!inflight&&!events.length;storageFailed=false;storageStatus('Workspace saved in browser');}
      catch(e){storageFailed=true;storageStatus('Autosave failed · download important files',true);}
      return;
    }
    if(m.type==='storageError'){storageFailed=true;storageStatus(m.text,true);return;}
    if(m.type==='download'){download(m.name,m.data);return;}
    if(m.type==='external'){
      // The original controller already confirmed the destination; browsers
      // can still block an asynchronous popup, so offer an explicit click.
      const a=document.createElement('a');a.href=m.url;a.target='_blank';a.rel='noopener';a.textContent='Open confirmed external link';
      $('status').replaceChildren(a);return;
    }
    if(m.type==='error')fail(m.text,m.fatal);
  };
  send('start',{saved});
}
for(const b of commands)b.addEventListener('click',()=>{enqueue({type:'command',id:b.dataset.command});focusInput();});
$('retry').onclick=()=>location.reload();
$('import').onclick=()=>$('files').click();
$('export').onclick=()=>{enqueue({type:'export'});focusInput();};
$('smaller').onclick=()=>{fontSize=Math.max(10,fontSize-1);resize();focusInput();};
$('larger').onclick=()=>{fontSize=Math.min(25,fontSize+1);resize();focusInput();};
async function importFiles(list){
  for(const file of Array.from(list).slice(0,32)){
    if(file.size>4*1024*1024){fail('File exceeds 4 MiB: '+file.name,false);continue;}
    const bytes=new Uint8Array(await file.arrayBuffer());
    let binary='';for(let i=0;i<bytes.length;i+=16384)binary+=String.fromCharCode(...bytes.subarray(i,i+16384));
    enqueue({type:'import',name:file.name,data:btoa(binary)});
  }
  focusInput();
}
$('files').onchange=e=>{importFiles(e.target.files);e.target.value='';};
stage.addEventListener('dragover',e=>{e.preventDefault();e.dataTransfer.dropEffect='copy';});
stage.addEventListener('drop',e=>{e.preventDefault();if(ready)importFiles(e.dataTransfer.files);});
function mouse(e,event){
  if(!frame)return;
  const r=canvas.getBoundingClientRect(),x=Math.floor((e.clientX-r.left)/cw),y=Math.floor((e.clientY-r.top)/ch);
  if(event==='move'&&lastMouse&&lastMouse[0]===x&&lastMouse[1]===y)return;
  lastMouse=[x,y];
  enqueue({type:'mouse',event,x,y,button:e.button===2?'right':e.button===1?'middle':'left',shift:e.shiftKey});
}
canvas.addEventListener('pointerdown',e=>{if(!ready)return;e.preventDefault();focusInput();canvas.setPointerCapture(e.pointerId);mouse(e,'down');});
canvas.addEventListener('pointerup',e=>{mouse(e,'up');if(canvas.hasPointerCapture(e.pointerId))canvas.releasePointerCapture(e.pointerId);});
canvas.addEventListener('pointermove',e=>mouse(e,'move'));
canvas.addEventListener('pointercancel',()=>enqueue({type:'focus',focused:false}));
canvas.addEventListener('wheel',e=>{if(ready){e.preventDefault();mouse(e,e.deltaY<0?'scroll_up':'scroll_down');}},{passive:false});
canvas.addEventListener('contextmenu',e=>e.preventDefault());
const special={ArrowLeft:'left',ArrowRight:'right',ArrowUp:'up',ArrowDown:'down',PageUp:'pageup',PageDown:'pagedown',Home:'home',End:'end',Backspace:'backspace',Delete:'delete',Enter:'enter',Escape:'escape',Tab:'tab'};
input.addEventListener('keydown',e=>{
  if(!ready||e.isComposing)return;
  const raw=e.key,ctrl=e.ctrlKey||e.metaKey;
  let key=special[raw]||(/^F([1-9]|1[0-2])$/.test(raw)?raw.toLowerCase():null);
  if(ctrl&&raw.toLowerCase()==='v')return; // Actual browser clipboard paste.
  if(e.altKey&&!ctrl&&raw.length===1)key='escape '+raw.toLowerCase();
  else if(ctrl&&(key||raw.length===1))key='c-'+(key||raw.toLowerCase());
  else if(e.shiftKey&&key&&['left','right','up','down','home','end','tab'].includes(key))key='s-'+key;
  if(key){e.preventDefault();enqueue({type:'key',key});}
});
let composing=false;
input.addEventListener('compositionstart',()=>{composing=true;});
input.addEventListener('compositionend',()=>{composing=false;const text=input.value;input.value='';if(text)enqueue({type:'text',text,paste:false});});
input.addEventListener('input',()=>{if(composing)return;const text=input.value;input.value='';if(text)enqueue({type:'text',text,paste:false});});
input.addEventListener('paste',e=>{e.preventDefault();const text=e.clipboardData.getData('text/plain');if(text)enqueue({type:'text',text,paste:true});});
window.addEventListener('focus',()=>enqueue({type:'focus',focused:true}));
window.addEventListener('blur',()=>enqueue({type:'focus',focused:false}));
document.addEventListener('visibilitychange',()=>{if(document.hidden&&persist&&ready)send('snapshot');});
window.addEventListener('beforeunload',e=>{if(frame?.dirty&&(!persist||storageFailed||!savedClean)){e.preventDefault();e.returnValue='';}});
new ResizeObserver(resize).observe(stage);
setInterval(()=>{if(ready&&!document.hidden&&!inflight&&!events.length&&!animationPending){animationPending=true;send('tick');}},200);
boot().catch(e=>fail(String(e),true));
