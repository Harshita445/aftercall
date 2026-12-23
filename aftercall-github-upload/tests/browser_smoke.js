// Browser test using Chromium's DevTools protocol, no npm dependency.
const fs = require("node:fs");
const [port,url,shot,mode,profile] = process.argv.slice(2);
const sleep = ms => new Promise(r=>setTimeout(r,ms));
async function eventually(fn,timeout=20000){const end=Date.now()+timeout;while(Date.now()<end){try{const v=await fn();if(v)return v}catch{}await sleep(100)}throw Error("timed out")}
(async()=>{
  const pages=await eventually(async()=>{const p=await (await fetch("http://127.0.0.1:"+port+"/json")).json();return p.find(x=>x.type==="page")});
  const ws=new WebSocket(pages.webSocketDebuggerUrl);
  await new Promise((res,rej)=>{ws.onopen=res;ws.onerror=rej});
  const pending=new Map();let id=0;
  ws.onmessage=e=>{const j=JSON.parse(e.data);if(pending.has(j.id)){const [res,rej]=pending.get(j.id);pending.delete(j.id);j.error?rej(Error(j.error.message)):res(j.result)}};
  function cdp(method,params={}){return new Promise((res,rej)=>{const key=++id;pending.set(key,[res,rej]);ws.send(JSON.stringify({id:key,method,params}))})}
  async function evaluate(expression){const r=await cdp("Runtime.evaluate",{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(r.exceptionDetails.text);return r.result.value}
  try{
    await cdp("Page.enable");await cdp("Page.navigate",{url});
    await eventually(()=>evaluate("document.getElementById('connection')?.textContent.includes('sandbox')"));
    if(!await evaluate("typeof window.Motion?.animate === 'function' && document.querySelectorAll('.sidebar nav svg').length===5"))throw Error("Local UI libraries did not load");
    await evaluate("document.querySelector('[data-policy=stop_only]').click();document.querySelector('[data-policy=verified]').click()");
    if(!await evaluate("document.querySelector('[data-policy=verified]').getAttribute('aria-pressed')==='true'"))throw Error("Policy tab did not activate");
    if(mode==="live") await evaluate("document.getElementById('mode').value='live'");
    if(profile&&profile!=="race"){
      await eventually(()=>evaluate("Array.from(document.querySelector('#profile').options).some(o=>o.value==="+JSON.stringify(profile)+")"));
      await evaluate("document.getElementById('profile').value="+JSON.stringify(profile));
    }
    await evaluate("document.getElementById('start').click()");
    await eventually(()=>evaluate("document.getElementById('notice').textContent.includes('Observation windows closed')"),mode==="live"?120000:30000);
    if(profile==="observer_recovers"){
      await eventually(()=>evaluate("!document.getElementById('recheck').disabled"));
      await evaluate("document.getElementById('recheck').click()");
      await eventually(()=>evaluate("document.querySelector('[data-recover$=authorize_payment]')"),25000);
      await eventually(()=>evaluate("document.getElementById('notice').textContent.includes('Observation windows closed')"));
    }
    await evaluate("document.getElementById('event-filter').value='provider';document.getElementById('event-filter').dispatchEvent(new Event('change'))");
    if(!await evaluate("Array.from(document.querySelectorAll('#events li strong')).length>0 && Array.from(document.querySelectorAll('#events li strong')).every(x=>/observer|provider/.test(x.textContent))"))throw Error("Provider event filter failed");
    await evaluate("document.getElementById('event-filter').value='all';document.getElementById('event-filter').dispatchEvent(new Event('change'))");
    await eventually(()=>evaluate("document.getElementById('trace-scene').dataset.renderer === 'three' && !!document.querySelector('#trace-scene canvas')"),30000);
    if(!await evaluate("document.getElementById('trace-operation').options.length === 5 && document.getElementById('trace-stop').textContent.includes('STOP BARRIER')"))throw Error("Three.js trace did not receive receipt evidence");
    await evaluate("document.getElementById('trace-operation').selectedIndex=2;document.getElementById('trace-operation').dispatchEvent(new Event('change'))");
    if(!await evaluate("document.getElementById('trace-detail').textContent.includes('provider:')"))throw Error("Operation inspector did not update");
    const replay=await evaluate("({max:+document.getElementById('trace-replay').max,markers:+document.getElementById('trace-scene').dataset.visibleEvents})");
    if(replay.max<2||replay.markers<2)throw Error("Replay lacks recorded evidence");
    await evaluate("document.getElementById('trace-replay').value='0';document.getElementById('trace-replay').dispatchEvent(new Event('input'))");
    if(!await evaluate("document.getElementById('trace-scene').dataset.visibleEvents==='0' && document.getElementById('trace-replay-caption').textContent.includes('Historical timestamp filter')"))throw Error("Replay did not hide later events");
    await evaluate("document.getElementById('trace-next').click();document.getElementById('trace-latest').click()");
    if(!await evaluate("Number(document.getElementById('trace-scene').dataset.visibleEvents)==="+replay.markers))throw Error("Replay did not restore latest evidence");
    const data=await evaluate("({rows:document.querySelectorAll('#actions tr').length,recover:!!document.querySelector('[data-recover]'),late:document.querySelector('#actions').innerText.includes('Committed after stop'),overflow:document.documentElement.scrollWidth>innerWidth})");
    if(data.rows!==5||!data.recover||!data.late||data.overflow)throw Error(JSON.stringify(data));
    if(mode==="live"){
      data.model=await evaluate("document.getElementById('model-meta').innerText");
      if(!data.model.includes("Input tokens")||!data.model.includes("Model latency"))throw Error("live tokens not rendered");
    }
    await cdp("Page.captureScreenshot",{format:"png",captureBeyondViewport:true}).then(x=>fs.writeFileSync(shot,Buffer.from(x.data,"base64")));
    // Explicitly accept the synthetic compensation confirmation in the test.
    await evaluate("document.querySelector('[data-recover$=authorize_payment]').click()");
    if(!await evaluate("document.getElementById('approval').open"))throw Error("approval dialog did not open");
    await evaluate("document.querySelector('#approval button[value=cancel]').click()");
    if(await evaluate("document.getElementById('approval').open"))throw Error("approval did not cancel");
    await evaluate("document.querySelector('[data-recover$=authorize_payment]').click();document.querySelector('#approval button[value=approve]').click()");
    await eventually(()=>evaluate("document.getElementById('notice').textContent.includes('Recovery requested')"));
    if(!await evaluate("document.querySelector('#actions').innerText.includes('compensated')"))throw Error("no verified compensation");
    await eventually(()=>evaluate("document.querySelector('#history option[value]:not([value=\"\"])')!==null"));
    await evaluate("const opt=Array.from(document.querySelector('#history').options).find(o=>o.textContent.includes('Aftercall verified'));document.getElementById('history').value=opt.value;document.getElementById('history').dispatchEvent(new Event('change'));document.getElementById('open-history').click()");
    await eventually(()=>evaluate("document.getElementById('notice').textContent.includes('Saved receipt loaded')"));
    if(!await evaluate("document.querySelector('#actions').innerText.includes('compensated')"))throw Error("saved receipt missing compensation");
    for(const width of [320,390,768,1024,1440]){
      await cdp("Emulation.setDeviceMetricsOverride",{width,height:900,deviceScaleFactor:1,mobile:false});
      await sleep(120);
      const layout=await evaluate("({viewport:innerWidth,page:document.documentElement.scrollWidth})");
      if(layout.page>layout.viewport)throw Error("Horizontal overflow at "+width+"px: "+JSON.stringify(layout));
    }
    await cdp("Emulation.setDeviceMetricsOverride",{width:390,height:844,deviceScaleFactor:1,mobile:true});
    await evaluate("scrollTo(0,0)");
    await cdp("Page.captureScreenshot",{format:"png",captureBeyondViewport:false}).then(x=>fs.writeFileSync(shot.replace(/\.png$/,"-mobile.png"),Buffer.from(x.data,"base64")));
    console.log("Browser smoke passed:",JSON.stringify(data));
  }finally{ws.send(JSON.stringify({id:++id,method:"Browser.close"}));ws.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
