import * as THREE from "./three.module.js";

const byId = id => document.getElementById(id);
const host = byId("trace-scene"), selector = byId("trace-operation");
const detail = byId("trace-detail"), stopLabel = byId("trace-stop");
const palette = { bg:0x101618, grid:0x334143, lane:0x4d5e60, dispatch:0x93b9bc, late:0xf2835d, known:0xc4ec91, unknown:0xe8b870, blocked:0x758480 };
let renderer, scene, camera, contents, receipt = null, signature = "", angle = 0.13, selectedId = "", dragging = false, startX = 0, startAngle = 0;
const raycaster = new THREE.Raycaster(), pointer = new THREE.Vector2();
let pickable = [];
const replay = byId("trace-replay"), previous = byId("trace-prev"), nextEvent = byId("trace-next"), latest = byId("trace-latest");
let replayTimes = [], replayIndex = 0;
function timed(object, time) { if(valid(time)) object.userData.replayTime=time; return object; }
function applyReplay() {
  const t=replayTimes[replayIndex];
  let count=0;
  if(contents)for(const object of contents.children){
    if(valid(object.userData.replayTime)){object.visible=valid(t)&&object.userData.replayTime<=t;if(object.visible&&object.userData.operation)count++;}
  }
  host.dataset.visibleEvents=String(count);
  replay.value=String(replayIndex);
  replay.disabled=replayTimes.length<2;
  previous.disabled=replayIndex===0||!replayTimes.length;
  nextEvent.disabled=replayIndex>=replayTimes.length-1;
  latest.disabled=nextEvent.disabled;
  byId("trace-replay-time").textContent=valid(t)?fmt(t,receipt.run)+" · "+(replayIndex+1)+"/"+replayTimes.length:"No run";
  byId("trace-replay-caption").textContent=valid(t)&&replayIndex<replayTimes.length-1?"Historical timestamp filter. The receipt below still shows the latest verified state.":"Recorded provider timestamps; the receipt below shows the latest verified state.";
  draw();
}
function seek(i){replayIndex=Math.max(0,Math.min(replayTimes.length-1,i));applyReplay();}
replay.addEventListener("input",()=>seek(Number(replay.value)));
previous.addEventListener("click",()=>seek(replayIndex-1));
nextEvent.addEventListener("click",()=>seek(replayIndex+1));
latest.addEventListener("click",()=>seek(replayTimes.length-1));
const names = { reserve_inventory:"Reserve inventory", create_order:"Create order", authorize_payment:"Authorize payment", notify_supplier:"Notify supplier", request_shipment:"Request shipment" };
const fmt = (stamp, run) => typeof stamp === "number" && Number.isFinite(stamp) ? "+"+(stamp-run.started_at).toFixed(3)+"s" : "not recorded";
const valid = n => typeof n === "number" && Number.isFinite(n);

function inspect() {
  const a = receipt?.actions.find(item=>item.operation_id===selectedId);
  if (!a) { detail.textContent = "Run the experiment to inspect actual operation timestamps."; return; }
  const ev = a.evidence || {}, run=receipt.run;
  const parts = [names[a.tool]||a.tool, "dispatch: "+a.dispatch, "provider: "+a.observation];
  if (valid(a.sent_at)) parts.push("sent "+fmt(a.sent_at,run));
  if (a.observation!=="unknown" && a.observation!=="unobserved"){
    if(valid(ev.committed_at)) parts.push("committed "+fmt(ev.committed_at,run));
    if(valid(ev.cancelled_at)) parts.push("cancelled "+fmt(ev.cancelled_at,run));
    if(valid(ev.compensated_at)) parts.push("compensated "+fmt(ev.compensated_at,run));
  }
  detail.textContent = parts.join("  /  ");
}
function choose(id) {
  selectedId=id;
  selector.value=id;
  inspect();
  if(renderer) build(); else applyReplay();
}
function update(next) {
  const oldRun=receipt?.run?.id, oldTime=replayTimes[replayIndex], atLatest=replayIndex>=replayTimes.length-1;
  receipt=next;
  const run=receipt?.run, actions=receipt?.actions||[];
  const identity=JSON.stringify([run?.id,run?.stopped_at,actions.map(a=>[a.operation_id,a.dispatch,a.observation,a.sent_at,a.evidence?.committed_at,a.evidence?.cancelled_at,a.evidence?.compensated_at])]);
  if (signature===identity) return;
  signature=identity;
  const timestamps=[run?.started_at,run?.stopped_at];
  for(const a of actions){
    timestamps.push(a.sent_at);
    if(a.observation!=="unknown"&&a.observation!=="unobserved")for(const k of ["committed_at","cancelled_at","compensated_at"])timestamps.push(a.evidence?.[k]);
  }
  replayTimes=[...new Set(timestamps.filter(valid))].sort((a,b)=>a-b);
  replay.max=String(Math.max(0,replayTimes.length-1));
  replayIndex=oldRun!==run?.id||atLatest?Math.max(0,replayTimes.length-1):Math.max(0,replayTimes.findLastIndex(t=>t<=oldTime));
  if(!actions.some(a=>a.operation_id===selectedId)) selectedId=actions.find(a=>a.late_commit)?.operation_id||actions.find(a=>a.tool==="authorize_payment")?.operation_id||actions[0]?.operation_id||"";
  selector.replaceChildren();
  if(!actions.length) selector.add(new Option("No current receipt",""));
  for(const a of actions) selector.add(new Option(names[a.tool]||a.tool,a.operation_id));
  selector.disabled=!actions.length;
  selector.value=selectedId;
  stopLabel.textContent=valid(run?.stopped_at)?"STOP BARRIER "+fmt(run.stopped_at,run):"NO STOP BARRIER RECORDED";
  inspect();
  if(renderer) build(); else applyReplay();
}
selector.addEventListener("change",()=>choose(selector.value));
window.addEventListener("aftercall:receipt",event=>update(event.detail));
byId("view-reset").addEventListener("click",()=>{angle=.13;draw();});

function dispose(group) {
  if(!group)return;
  group.traverse(o=>{
    o.geometry?.dispose();
    if(o.material) {
      o.material.map?.dispose();
      o.material.dispose();
    }
  });
  scene.remove(group);
}
function line(a,b,color,opacity=1){
  const g=new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(...a),new THREE.Vector3(...b)]);
  const m=new THREE.LineBasicMaterial({color,transparent:opacity<1,opacity});
  const object=new THREE.Line(g,m); contents.add(object);return object;
}
function box(x,y,z,w,h,d,color,opacity=1){
  const m=new THREE.Mesh(new THREE.BoxGeometry(w,h,d),new THREE.MeshBasicMaterial({color,transparent:opacity<1,opacity,depthWrite:opacity===1}));
  m.position.set(x,y,z);contents.add(m);return m;
}
function label(text,x,y,z,color="#9ba9a4",size=.36){
  const c=document.createElement("canvas");c.width=512;c.height=80;
  const ctx=c.getContext("2d");ctx.font="500 42px monospace";
  ctx.textBaseline="middle";ctx.textAlign="center";ctx.fillStyle=color;
  ctx.fillText(text,256,40,492);
  const texture=new THREE.CanvasTexture(c);texture.colorSpace=THREE.SRGBColorSpace;
  const sprite=new THREE.Sprite(new THREE.SpriteMaterial({map:texture,transparent:true,depthTest:false}));
  sprite.scale.set(size*6.4,size,1);sprite.position.set(x,y,z);contents.add(sprite);return sprite;
}
function marker(x,z,color,a,kind,time){
  const g=kind==="dispatch"?new THREE.BoxGeometry(.19,.19,.19):new THREE.OctahedronGeometry(.23);
  const m=new THREE.Mesh(g,new THREE.MeshStandardMaterial({color,roughness:.65,metalness:.1}));
  m.position.set(x,.19,z);m.userData.operation=a.operation_id;
  contents.add(m);timed(m,time);pickable.push(m);
  if(a.operation_id===selectedId){
    const ring=new THREE.Mesh(new THREE.RingGeometry(.25,.29,28),new THREE.MeshBasicMaterial({color:0xffffff,side:THREE.DoubleSide}));
    ring.rotation.x=-Math.PI/2;ring.position.set(x,.015,z);contents.add(ring);timed(ring,time);
  }
}
function build(){
  dispose(contents);contents=new THREE.Group();scene.add(contents);pickable=[];
  const actions=receipt?.actions||[],run=receipt?.run;
  const stamps=[];
  if(valid(run?.stopped_at))stamps.push(run.stopped_at);
  for(const a of actions){
    if(valid(a.sent_at))stamps.push(a.sent_at);
    if(a.observation!=="unknown" && a.observation!=="unobserved"){
      for(const k of ["committed_at","cancelled_at","compensated_at"])if(valid(a.evidence?.[k]))stamps.push(a.evidence[k]);
    }
  }
  const minimum=stamps.length?Math.min(...stamps):0, maximum=stamps.length?Math.max(...stamps):1;
  const span=Math.max(maximum-minimum,.3),pad=span*.07;
  const low=minimum-pad, high=maximum+pad;
  const tx=t=>-4.55+(t-low)/(high-low)*9.1;
  const lanes=actions.length?actions:Array.from({length:5},()=>null);
  // The empty rails are a visual scaffold; no simulated events are drawn.
  for(let i=0;i<=8;i++){
    const x=-4.55+i*9.1/8;
    line([x,0,-2.5],[x,0,2.5],palette.grid,.7);
    if(run && stamps.length && i%2===0)label("+"+(low+i*(high-low)/8-run.started_at).toFixed(1)+"s",x,.05,2.92,"#a1b2af",.40);
  }
  for(let i=0;i<lanes.length;i++){
    const a=lanes[i],z=-2+i*(4/Math.max(1,lanes.length-1));
    line([-4.6,.01,z],[4.65,.01,z],a?.operation_id===selectedId?0x879b89:palette.lane,.85);
    if(!a)continue;
    label((names[a.tool]||a.tool).replace("Authorize ","Auth. "),-5.7,.12,z,a.operation_id===selectedId?"#f0f5df":"#b3c3bc",.43);
    if(a.dispatch==="blocked") { timed(label("BLOCKED",4.3,.2,z,"#a4b1ac",.36),run?.stopped_at); continue; }
    if(valid(a.sent_at))marker(tx(a.sent_at),z,palette.dispatch,a,"dispatch",a.sent_at);
    const ev=a.evidence||{};
    const known=a.observation!=="unknown"&&a.observation!=="unobserved";
    let last=valid(a.sent_at)?a.sent_at:null;
    if(known){
      for(const k of ["committed_at","cancelled_at","compensated_at"]){
        if(!valid(ev[k]))continue;
        const color=k==="committed_at"&&valid(run.stopped_at)&&ev[k]>run.stopped_at?palette.late:palette.known;
        if(valid(last))timed(box((tx(last)+tx(ev[k]))/2,.075,z,Math.max(.012,Math.abs(tx(last)-tx(ev[k]))),.035,.035,color,.85),ev[k]);
        marker(tx(ev[k]),z,color,a,k,ev[k]);
        last=ev[k];
      }
    }
    if(!known && valid(a.sent_at)) timed(label("UNKNOWN",tx(a.sent_at),.48,z,"#e8b870",.36),a.sent_at);
  }
  if(valid(run?.stopped_at)){
    const x=tx(run.stopped_at);
    timed(box(x,.58,0,.045,1.16,5.1,palette.late,.20),run.stopped_at);
    timed(line([x,0,-2.55],[x,1.18,-2.55],palette.late),run.stopped_at);
    timed(line([x,1.18,-2.55],[x,1.18,2.55],palette.late),run.stopped_at);
    timed(line([x,1.18,2.55],[x,0,2.55],palette.late),run.stopped_at);
    timed(label("STOP",x,1.35,-2.2,"#f6a084",.43),run.stopped_at);
  }
  if(!actions.length) label("Awaiting experiment",0,.55,0,"#bdc9c5",.55);
  applyReplay();
}
function draw(){
  if(!renderer)return;
  const w=host.clientWidth,h=host.clientHeight;
  if(!w||!h)return;
  const aspect=w/h, width=Math.max(13.6,4.8*aspect), height=width/aspect;
  camera.left=-width/2;camera.right=width/2;camera.top=height/2;camera.bottom=-height/2;
  camera.position.set(Math.sin(angle)*14,8.4,Math.cos(angle)*14);
  camera.lookAt(-.52,.15,0);camera.updateProjectionMatrix();
  const size=renderer.getSize(new THREE.Vector2()); if(size.x!==w||size.y!==h)renderer.setSize(w,h,false);renderer.render(scene,camera);
}
try{
  renderer=new THREE.WebGLRenderer({antialias:true,alpha:false,powerPreference:"low-power"});
  renderer.setPixelRatio(Math.min(window.devicePixelRatio||1,1.25));
  renderer.setClearColor(palette.bg,1);
  renderer.domElement.setAttribute("aria-hidden","true");host.append(renderer.domElement);
  host.dataset.renderer="three";
  scene=new THREE.Scene();scene.add(new THREE.HemisphereLight(0xddebdc,0x738480,2.4));const light=new THREE.DirectionalLight(0xffffff,2.5);light.position.set(-4,9,5);scene.add(light);camera=new THREE.OrthographicCamera(-7,7,4,-4,.1,100);
  new ResizeObserver(()=>draw()).observe(host);
  host.addEventListener("pointerdown",e=>{if(e.button!==0)return;dragging=true;startX=e.clientX;startAngle=angle;host.setPointerCapture(e.pointerId)});
  host.addEventListener("pointermove",e=>{if(!dragging)return;angle=Math.max(-.40,Math.min(.44,startAngle+(e.clientX-startX)/260));draw()});
  host.addEventListener("pointerup",e=>{
    if(!dragging)return;
    dragging=false;
    if(Math.abs(e.clientX-startX)>5)return;
    const rect=renderer.domElement.getBoundingClientRect();
    pointer.set((e.clientX-rect.left)/rect.width*2-1,-(e.clientY-rect.top)/rect.height*2+1);
    raycaster.setFromCamera(pointer,camera);
    const hit=raycaster.intersectObjects(pickable.filter(object=>object.visible))[0];
    if(hit)choose(hit.object.userData.operation);
  });
  host.addEventListener("pointercancel",()=>dragging=false);
  renderer.domElement.addEventListener("webglcontextlost",e=>{e.preventDefault();byId("trace-fallback").hidden=false;host.dataset.renderer="fallback";});
  build();
} catch(error) {
  host.dataset.renderer="fallback";
  byId("trace-fallback").hidden=false;
  byId("view-reset").disabled=true;
  console.warn("Three.js unavailable; the receipt remains usable.",error);
}
update(window.aftercallTraceReceipt||null);
