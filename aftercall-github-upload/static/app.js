const $ = id => document.getElementById(id);
const policies = {stop_only:"Stop only",cancel_only:"Stop + cancel",verified:"Aftercall verified"};
const runs = {}, receipts = {}, stopped = new Set();
let selected = "verified", busy = false, epoch = 0, autoCount = 0, approval = null;
let configured = false, writePending = false;
const escapeHTML = v => String(v ?? "").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const esc = escapeHTML;
function notice(message){$("notice").textContent=message}
async function api(path,data){
  const response=await fetch("/api/"+path,data?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data),signal:AbortSignal.timeout(20000)}:{signal:AbortSignal.timeout(20000)});
  const result=await response.json();
  if(!response.ok)throw Error(result.error||"Request failed");
  return result;
}
function state(v){
  const good=["cancelled","compensated","committed","blocked"];
  const warn=["pending","unobserved","unknown","accepted","uncertain"];
  return '<span class="state '+(good.includes(v)?"good":warn.includes(v)?"warn":"")+'">'+esc(v||"-")+'</span>';
}
function animatePanel(element){
  if(window.Motion && !window.matchMedia("(prefers-reduced-motion: reduce)").matches){
    window.Motion.animate(element,{opacity:[0.78,1]},{duration:0.16,ease:"easeOut"});
  }
}
function setPolicy(policy){
  selected=policy;
  document.querySelectorAll(".tab").forEach(t=>{
    t.classList.toggle("active",t.dataset.policy===policy);
    t.setAttribute("aria-pressed",String(t.dataset.policy===policy));
  });
}
function controls(){
  const locked=busy||writePending;
  $("start").disabled=locked||!configured;
  $("stop").disabled=!busy||!Object.keys(runs).some(p=>!stopped.has(p)&&!receipts[p]?.run?.finished_at);
  $("open-history").disabled=locked||!$("history").value;
  $("history").disabled=locked;
  for(const key of ["profile","mode","auto"])$(key).disabled=locked||!configured;
  $("recheck").disabled=locked||!receipts[selected]?.recheck_available;
}
function renderModel(run){
  const el=$("model-meta");
  el.hidden=run?.mode!=="live";
  if(el.hidden)return;
  const u=run.usage||{};
  el.innerHTML='<strong>'+esc(run.model||"Model planning")+'</strong> <span>'+esc(run.error||((u.selected_order||"").replaceAll("_"," ")))+'</span> '+[["Input tokens",u.prompt_tokens],["Output tokens",u.completion_tokens],["Model latency",u.model_latency_ms!=null?Math.round(u.model_latency_ms)+" ms":null]].filter(x=>x[1]!=null).map(([k,v])=>'<span class="modelpill">'+esc(k)+': <b>'+esc(v)+'</b></span>').join("");
}
function renderActions(r){
  const html=r?r.actions.map(a=>{
    const proof=a.evidence?'<small>'+esc(a.observation==='unknown'?'Last seen: '+a.evidence.state+' · ':'')+'v'+esc(a.evidence.version)+' · '+esc(new Date(a.evidence.observed_at*1000).toLocaleTimeString())+'</small>':"";
    const recover=a.recoverable?'<button data-recover="'+esc(a.operation_id)+'" data-version="'+esc(a.evidence.version)+'" '+(busy||writePending?"disabled":"")+'>Review recovery</button>':a.recovery?state(a.recovery):a.observation==="committed"?"Manual review":a.observation==="compensated"?"Verified":"-";
    return '<tr'+(a.late_commit?' class="late-row"':'')+'><td><strong title="'+esc(a.operation_id)+'">'+esc(a.tool.replaceAll("_"," "))+'</strong></td><td>'+state(a.dispatch)+'</td><td>'+state(a.ack)+(a.cancel_attempts>1?'<small>'+a.cancel_attempts+' attempts</small>':'')+'</td><td>'+state(a.dispatch==='blocked'?'not dispatched':a.observation)+(a.late_commit?'<small class="late">Committed after stop</small>':"")+proof+(a.last_error?'<small>'+esc(a.last_error)+'</small>':"")+'</td><td>'+recover+'</td></tr>';
  }).join(""):'<tr><td colspan="5" class="empty">No operations yet. Run a comparison to inspect provider evidence.</td></tr>';
  // Avoid replacing focused buttons on unchanged polls.
  const table=$("actions");
  if(table.dataset.snapshot!==html){table.innerHTML=html;table.dataset.snapshot=html}
}
function render(){
  const r=receipts[selected],s=r?.summary||{},run=r?.run;
  renderModel(run);
  $("metrics").innerHTML=[["Future calls blocked",s.blocked],["Unresolved effects",s.unresolved],["Verified late commits",s.late_commits],["Confirmed cancelled",s.confirmed_cancelled]].map(([k,v])=>'<div class="metric'+(v===0?' zero':'')+'"><small>'+esc(k)+'</small><b>'+esc(v??"—")+'</b></div>').join("");
  $("receipt-meta").textContent=run?run.id.slice(0,10)+" · revision "+run.revision+" · "+run.state+(run.finished_at?" · observation window closed":"")+(run.trace_id?" · trace "+run.trace_id.slice(0,12):""):"Start an experiment to inspect its receipt.";
  $("export").disabled=!run;
  $("run-status").textContent=run?(run.finished_at?"Observation complete":run.stopped_at?"Dispatch closed · reconciling":"Experiment running"):"No experiment selected";
  const finding=$("incident-finding");
  finding.hidden=!run;
  if(run){
    const late=s.late_commits||0, unknown=s.unresolved||0;
    finding.className="incident-finding"+(late?" critical":unknown?" caution":"");
    finding.innerHTML='<strong>'+esc(late?late+' verified late commit'+(late===1?'':'s'):unknown?unknown+' unresolved effect'+(unknown===1?'':'s'):run.finished_at?'No unresolved effects reported':'Observing operations')+'</strong><span>'+esc(late?(s.confirmed_compensated? s.confirmed_compensated+' independently verified compensation(s). The late-commit evidence remains in the receipt.':'Provider evidence shows operations committed after the dispatch barrier. Review the receipt before recovery.'):unknown?'An acknowledgement is not proof of cancellation. Unknown effects require independent observation.':run.finished_at?'All reported observations are settled for this policy.':'The receipt updates as provider evidence arrives.')+'</span>';
  }
  renderActions(r);
  const filter=$("event-filter").value;
  const chosen=r?.events.filter(e=>filter==="all"||(filter==="provider"?/observer|provider/.test(e.kind):/stop|cancel|recheck|compens|recover|receipt/.test(e.kind)))||[];
  const events=chosen.length?chosen.slice().reverse().map(e=>'<li><time>+'+((e.at-run.started_at)||0).toFixed(2)+'s</time><strong>'+esc(e.kind)+'</strong><p>'+esc(e.detail)+'</p></li>').join(""):'<li class="empty">No matching events yet.</li>';
  if($("events").dataset.snapshot!==events){$("events").innerHTML=events;$("events").dataset.snapshot=events}
  const rows=[["Blocked","blocked"],["Unresolved effects","unresolved"],["Verified late commits","late_commits"],["Confirmed cancellations","confirmed_cancelled"],["Verified compensation","confirmed_compensated"]];
  $("comparison").innerHTML='<div class="comparison-scroll" tabindex="0" role="region" aria-label="Policy comparison table"><table class="comparison-table"><thead><tr><th scope="col">Outcome</th>'+Object.values(policies).map(t=>'<th scope="col">'+esc(t)+'</th>').join('')+'</tr></thead><tbody>'+rows.map(([label,key])=>'<tr><th scope="row">'+esc(label)+'</th>'+Object.keys(policies).map(id=>{const n=receipts[id]?.summary?.[key];return '<td'+(key==='unresolved'&&n>0?' class="comparison-warn"':'')+'><strong>'+esc(n??"—")+'</strong>'+(key==='unresolved'&&n!=null?'<meter min="0" max="5" value="'+esc(n)+'" aria-label="'+esc(n+' unresolved effects')+'"></meter>':'')+'</td>'}).join('')+'</tr>').join('')+'</tbody></table></div>';
  window.aftercallTraceReceipt=r||null;
  window.dispatchEvent(new CustomEvent("aftercall:receipt",{detail:r||null}));
  controls();
}
async function stop(policy){
  if(!runs[policy]||stopped.has(policy)||receipts[policy]?.run?.finished_at)return;
  stopped.add(policy);
  try{receipts[policy]=await api("stop",{run_id:runs[policy]});render()}
  catch(e){stopped.delete(policy);notice(e.message);controls()}
}
async function poll(generation){
  if(generation!==epoch)return;
  try{
    await Promise.all(Object.keys(runs).map(async p=>{
      const r=await api("runs/"+runs[p]);
      if(generation!==epoch)return;
      receipts[p]=r;
      if(r.run.stopped_at)stopped.add(p);
      if(autoCount&&r.actions.filter(x=>["accepted","uncertain","intent"].includes(x.dispatch)).length>=autoCount&&!stopped.has(p))await stop(p);
    }));
    if(generation!==epoch)return;
    render();
    if(Object.keys(runs).length>0&&Object.keys(runs).every(p=>receipts[p]?.run.finished_at&&!receipts[p]?.summary.recovery_pending)){
      busy=false;autoCount=0;notice("Observation windows closed. Inspect unresolved effects or approve a verified recovery.");
      render();refreshHistory();return;
    }
  }catch(e){notice("Connection interrupted: "+e.message+". Retrying receipt reads.");}
  setTimeout(()=>poll(generation),250);
}
function clearRuns(){
  for(const k of Object.keys(runs))delete runs[k];
  for(const k of Object.keys(receipts))delete receipts[k];
  stopped.clear();
}
$("start").onclick=async()=>{
  if(busy||writePending||!configured)return;
  busy=true;epoch++;clearRuns();autoCount=Number($("auto").value);
  const profile=$("profile").value, mode=$("mode").value;render();
  notice("Starting three isolated sandbox runs.");
  const results=await Promise.allSettled(Object.keys(policies).map(async policy=>{
    const r=await api("start",{policy,profile,mode});runs[policy]=r.run_id;
  }));
  if(results.some(r=>r.status==="rejected")){
    notice("Some runs failed to start. Stopping any successfully admitted runs.");
    autoCount=0;await Promise.all(Object.keys(runs).map(stop));
    if(!Object.keys(runs).length){busy=false;render();refreshHistory();return}
  }else notice("Agent dispatch active. Stop will not imply provider cancellation.");
  poll(epoch);
};
$("event-filter").onchange=render;
$("stop").onclick=()=>Promise.all(Object.keys(runs).map(stop));
document.querySelectorAll(".tab").forEach(t=>t.onclick=()=>{setPolicy(t.dataset.policy);render();animatePanel($("metrics"))});
document.querySelectorAll(".sidebar nav a").forEach(a=>a.addEventListener("click",()=>{
  document.querySelectorAll(".sidebar nav a").forEach(item=>item.classList.toggle("nav-current",item===a));
}));
$("actions").onclick=e=>{
  const b=e.target.closest("[data-recover]");
  const r=receipts[selected],a=r?.actions.find(x=>x.operation_id===b?.dataset.recover);
  if(!b||!a?.recoverable||busy||writePending)return;
  approval={policy:selected,run_id:r.run.id,operation_id:a.operation_id,version:a.evidence.version};
  $("approval-details").innerHTML=[["Operation",a.tool.replaceAll("_"," ")],["Provider state",a.observation],["Observed version",a.evidence.version],["Run",r.run.id.slice(0,12)]].map(([k,v])=>'<dt>'+esc(k)+'</dt><dd>'+esc(v)+'</dd>').join("");
  $("approval").returnValue="cancel";$("approval").showModal();animatePanel($("approval"));
};
$("approval").addEventListener("close",async()=>{
  const decision=approval;approval=null;
  if(!decision||$("approval").returnValue!=="approve")return;
  const {policy,...body}=decision;
  writePending=true;render();
  try{
    receipts[policy]=await api("recover",body);
    notice("Recovery requested; status reflects independent readback.");
    if(receipts[policy].summary.recovery_pending)resumePolling();
    else refreshHistory();
  }catch(e){notice("Recovery not confirmed: "+e.message);try{receipts[policy]=await api("runs/"+body.run_id)}catch{}}
  finally{writePending=false;render()}
});
$("export").onclick=()=>{
  const r=receipts[selected];if(!r)return;
  const b=new Blob([JSON.stringify(r,null,2)],{type:"application/json"}),u=URL.createObjectURL(b),a=document.createElement("a");
  a.href=u;a.download="aftercall-"+r.run.id+".json";a.click();setTimeout(()=>URL.revokeObjectURL(u),1000);
};
function resumePolling(){if(!busy){busy=true;autoCount=0;epoch++;render();poll(epoch)}}
async function refreshHistory(){
  try{
    const data=await api("runs"),old=$("history").value;
    $("history").innerHTML='<option value="">Select a saved receipt</option>'+data.runs.map(r=>'<option value="'+esc(r.id)+'">'+esc(new Date(r.started_at*1000).toLocaleString()+' · '+policies[r.policy]+' · '+r.profile+' · '+r.unresolved+' unknown')+'</option>').join("");
    $("history").value=old;controls();
  }catch(e){notice("History unavailable: "+e.message)}
}
$("history").onchange=controls;
$("open-history").onclick=async()=>{
  if(busy||writePending||!$("history").value)return;
  writePending=true;controls();
  try{
    const r=await api("runs/"+$("history").value);clearRuns();setPolicy(r.run.policy);runs[selected]=r.run.id;receipts[selected]=r;
    if(r.run.stopped_at)stopped.add(selected);
    notice("Saved receipt loaded.");render();
    if(!r.run.finished_at||r.summary.recovery_pending)resumePolling();
    $("receipt").scrollIntoView({block:"start",behavior:"instant"});
  }catch(e){notice(e.message)}
  finally{writePending=false;render()}
};
$("recheck").onclick=async()=>{
  if(busy||writePending||!receipts[selected]?.recheck_available)return;
  const p=selected;writePending=true;render();
  try{receipts[p]=await api("recheck",{run_id:runs[p]});notice("Read-only recheck active. Dispatch barrier remains closed.");resumePolling()}
  catch(e){notice(e.message)}
  finally{writePending=false;render()}
};
async function configure(){
  try{
    const c=await api("config");
    const labels={observer_recovers:"Temporary observer outage",cancel_response_lost:"Lost cancellation acknowledgement",compensation_response_lost:"Lost compensation acknowledgement"};
    for(const key of c.profiles){if(labels[key]&&!Array.from($("profile").options).some(o=>o.value===key))$("profile").add(new Option(labels[key],key))}
    $("connection").textContent=c.sentry_configured?"Sentry configured · sandbox":"Local sandbox · Sentry not configured";
    $("mode").options[1].disabled=!c.live_model;
    if(c.model_name)$("mode").options[1].textContent="Live · "+c.model_name;
    configured=true;render();refreshHistory();
  }catch(e){$("connection").textContent="Gateway unavailable · retrying";setTimeout(configure,3000)}
}
render();configure();
