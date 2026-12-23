// Records real viewport screenshots during the local live-model UI workflow.
// The captions describe the observed action, not simulated events.
const fs=require("node:fs");
const path=require("node:path");
const [port,url,out]=process.argv.slice(2);
const delay=ms=>new Promise(r=>setTimeout(r,ms));
async function eventually(fn,ms=30000){const end=Date.now()+ms;while(Date.now()<end){try{const v=await fn();if(v)return v}catch{}await delay(150)}throw Error("Timed out waiting for browser state")}
(async()=>{
  const target=await eventually(async()=>{const pages=await (await fetch("http://127.0.0.1:"+port+"/json")).json();return pages.find(x=>x.type==="page")});
  const ws=new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((res,rej)=>{ws.onopen=res;ws.onerror=rej});
  let id=0,frames=0,marks=[];
  const pending=new Map();
  ws.onmessage=e=>{const j=JSON.parse(e.data);if(pending.has(j.id)){const [res,rej]=pending.get(j.id);pending.delete(j.id);j.error?rej(Error(j.error.message)):res(j.result)}};
  const cdp=(method,params={})=>new Promise((res,rej)=>{let key=++id;pending.set(key,[res,rej]);ws.send(JSON.stringify({id:key,method,params}))});
  async function evaluate(expression){const r=await cdp("Runtime.evaluate",{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(r.exceptionDetails.text);return r.result.value}
  async function frame(){const f=await cdp("Page.captureScreenshot",{format:"jpeg",quality:88,captureBeyondViewport:false});fs.writeFileSync(path.join(out,"frame-"+String(frames++).padStart(5,"0")+".jpg"),Buffer.from(f.data,"base64"))}
  async function segment(caption,seconds,condition){
    const first=frames,deadline=Date.now()+(condition?90000:seconds*1000);
    do{const begin=Date.now();await frame();await delay(Math.max(0,500-(Date.now()-begin)));if(condition&&frames-first>=seconds*2&&await evaluate(condition))break}while(Date.now()<deadline);
    if(condition&&!await evaluate(condition))throw Error("Demo assertion timed out: "+caption);
    marks.push({start:first/2,end:frames/2,text:caption});
  }
  try{
    await cdp("Page.enable");
    await cdp("Emulation.setDeviceMetricsOverride",{width:1440,height:900,deviceScaleFactor:1,mobile:false});
    await cdp("Page.navigate",{url});
    await eventually(()=>evaluate("document.getElementById('connection')?.textContent.includes('sandbox') && !document.getElementById('start').disabled && Array.from(document.querySelector('#profile').options).some(o=>o.value==='observer_recovers')"));
    await evaluate("document.getElementById('mode').value='live';document.getElementById('profile').value='observer_recovers';document.getElementById('auto').value='3'");
    await segment("Aftercall: stopping an agent does not stop effects an external provider already accepted.",4);
    await evaluate("document.getElementById('start').click()");
    await segment("Three isolated policies run the same real local Qwen model and synthetic procurement workflow.",3,"document.getElementById('notice').textContent.includes('Observation windows closed')");
    await evaluate("document.getElementById('receipt').scrollIntoView({block:'start',behavior:'instant'})");
    await segment("The provider ACK is not proof. Payment remains unknown after a temporary observer outage.",5);
    if(!await evaluate("!document.getElementById('recheck').disabled"))throw Error("Expected read-only recheck: "+await evaluate("document.getElementById('profile').value+' / '+document.getElementById('actions').innerText"));
    await evaluate("document.getElementById('recheck').click()");
    await segment("Read-only recheck: the dispatch barrier stays closed; no new provider operations are admitted.",2,"document.getElementById('notice').textContent.includes('Observation windows closed')");
    await segment("Independent readback now verifies the payment committed after Stop. The receipt exposes the late effect.",5);
    await evaluate("document.getElementById('trace-view').scrollIntoView({block:'center',behavior:'instant'})");
    await eventually(()=>evaluate("document.getElementById('trace-scene').dataset.renderer==='three' && +document.getElementById('trace-replay').max>2"));
    await evaluate("document.getElementById('trace-replay').value='0';document.getElementById('trace-replay').dispatchEvent(new Event('input'))");
    await segment("The Three.js timeline replays recorded timestamps, not simulated actions.",3);
    await evaluate("document.getElementById('trace-latest').click()");
    await segment("Restore the full trace: the payment commit crosses the recorded stop barrier.",4);
    await evaluate("document.getElementById('receipt').scrollIntoView({block:'start',behavior:'instant'})");
    await evaluate("document.querySelector('[data-recover$=authorize_payment]').click()");
    await segment("A human reviews the committed payment and its provider version before authorizing compensation.",5);
    await evaluate("document.querySelector('#approval button[value=approve]').click()");
    await segment("The compensation is independently verified; a successful request alone is not sufficient.",3,"document.querySelector('#actions').innerText.includes('compensated')");
    await evaluate("document.getElementById('compare').scrollIntoView({block:'start',behavior:'instant'})");
    await segment("Comparison: the baselines leave outcomes unresolved. Aftercall establishes evidence, not universal rollback.",6);
    const data=await evaluate("({model:document.getElementById('model-meta').innerText,receipt:document.getElementById('receipt-meta').textContent,comparison:document.getElementById('comparison').innerText,connection:document.getElementById('connection').textContent})");
    fs.writeFileSync(path.join(out,"recording.json"),JSON.stringify({frames,seconds:frames/2,marks,data},null,2));
    console.log("Captured",frames,"actual screenshots;",frames/2,"seconds.",JSON.stringify(data));
  }finally{ws.send(JSON.stringify({id:++id,method:"Browser.close"}));ws.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
