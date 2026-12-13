'use strict';
const CDN='https://cdn.jsdelivr.net/pyodide/v0.29.3/full/';
let py=null, ready=false, w=100,h=34, queue=Promise.resolve();
const send=(type, extra={})=>postMessage({type,...extra});
function status(text){send('loading',{text});}
async function checkedFetch(path){
  const r=await fetch(new URL(path,self.location.href));
  if(!r.ok)throw Error(path+' returned '+r.status);
  return new Uint8Array(await r.arrayBuffer());
}
async function start(message){
  status('Loading Python WebAssembly…');
  importScripts(CDN+'pyodide.js');
  py=await loadPyodide({indexURL:CDN,stdout:s=>console.log(s),stderr:s=>console.warn(s)});
  status('Loading Markdown and Unicode packages…');
  await py.loadPackage(['micropip','regex','prompt_toolkit','Pygments','ssl']);
  await py.runPythonAsync("import micropip\nawait micropip.install(['markdown-it-py==4.2.0','mdit-py-plugins==0.6.1'])");
  status('Loading MDBM workspace and themes…');
  const manifest=JSON.parse(new TextDecoder().decode(await checkedFetch('runtime/assets.json')));
  if(!Array.isArray(manifest.files)||manifest.files.length>100)throw Error('Invalid runtime manifest.');
  py.FS.mkdirTree('/runtime');
  await Promise.all(manifest.files.map(async file=>{
    if(!/^(mdbm\.py|mdbm\.conf|themes\/[a-z0-9_.-]+\.theme|examples\/[a-z0-9_.-]+\.md)$/.test(file.path))throw Error('Unexpected runtime path');
    const data=await checkedFetch('runtime/'+file.path);
    if(file.sha){
      const header=new TextEncoder().encode('blob '+data.length+'\0');
      const bytes=new Uint8Array(header.length+data.length);
      bytes.set(header);bytes.set(data,header.length);
      const hash=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-1',bytes)),n=>n.toString(16).padStart(2,'0')).join('');
      if(hash!==file.sha)throw Error('Runtime integrity check failed: '+file.path);
    }
    const target='/runtime/'+file.path;
    py.FS.mkdirTree(target.slice(0,target.lastIndexOf('/')));
    py.FS.writeFile(target,data);
  }));
  py.FS.writeFile('/runtime/adapter.py',await checkedFetch('adapter.py'));
  py.globals.set('_saved',message.saved||null);
  const info=JSON.parse(py.runPython("import sys, json\nsys.path.insert(0,'/runtime')\nimport adapter\njson.dumps(adapter.configure(_saved))"));
  py.globals.delete('_saved');
  ready=true;
  send('ready',{...info,source:manifest.source});
  render();
}
function render(){
  if(!ready)return;
  const frame=JSON.parse(py.runPython('adapter.frame('+w+','+h+')'));
  send('frame',{frame});
}
async function handle(m){
  if(m.type==='start'){await start(m);return;}
  if(!ready)return;
  if(m.type==='resize'){w=Math.max(20,Math.min(180,Math.floor(m.width)));h=Math.max(6,Math.min(80,Math.floor(m.height)));render();return;}
  if(m.type==='tick'){render();return;}
  if(m.type==='snapshot'){
    try{const saved=py.runPython('adapter.snapshot()');send('snapshot',{saved:saved||null});}
    catch(e){send('storageError',{text:String(e).split('\n').filter(Boolean).slice(-1)[0]});}
    return;
  }
  if(m.type==='events'){
    try{
      for(const e of m.events){
        py.globals.set('_event',JSON.stringify(e));
        const result=JSON.parse(py.runPython('json.dumps(adapter.event(json.loads(_event)))'));
        py.globals.delete('_event');
        if(result.download)send('download',result.download);
        if(result.external)send('external',{url:result.external});
      }
      render();
    }finally{send('ack');}
  }
}
onmessage=e=>{
  queue=queue.then(()=>handle(e.data)).catch(err=>{
    send('error',{text:String(err),fatal:!ready});
    if(ready)send('ack');
  });
};
