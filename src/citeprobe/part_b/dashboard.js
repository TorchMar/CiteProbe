"use strict";
const $ = (s,root=document)=>root.querySelector(s);
const $$ = (s,root=document)=>Array.from(root.querySelectorAll(s));
const {records:R,works:W,breakdowns:B,scholar:S,traces:T,categories:C,generated_at,audit,review,eco,bench,defense_cases}=JSON.parse($("#citeprobe-state").textContent);
const report=$("#report-text").content;
const main=$("#content");
const esc=x=>String(x??"").replace(/[<>&"']/g,c=>({"<":"&lt;",">":"&gt;","&":"&amp;",'"':"&quot;","'":"&#39;"}[c]));
const fmt=x=>x==null?"–":x.toLocaleString("en-US");
const pct=(x,y=1)=>y?(x/y*100).toFixed(1)+"%":"–";
const rec=new Map(R.map(r=>[r.evidence_id,r]));
const checked=new Map((review?.items||[]).map(r=>[r.evidence_id,r]));
const disputed=r=>checked.get(r.evidence_id)?.category_match===false;
const positive=r=>r.included_in_positive_impact;
const independent=r=>r.independence==="独立第三方";
const ofWork=w=>R.filter(r=>!w||w===r.target_work_id);
const pid=r=>r.evidence_id;
// Evidence numbers are local to each run. Rank examples by the supporting traces.
const hasTrace=(r,code)=>r.traces.some(t=>t.trigger_code.startsWith(code+"_"));
const ranked=(rows,score)=>rows.slice().sort((a,b)=>score(b)-score(a)||pid(a).localeCompare(pid(b)));
const picks=defense_cases.map(c=>rec.get(c.evidence_id));
const resource=picks.find(r=>r.citation_category==="Resource_Reuse_Only");
// A human-audit disagreement supplements the three defense examples.
const disagreement=ranked(R.filter(r=>disputed(r)&&positive(r)&&!picks.includes(r)),
  r=>2*(checked.get(pid(r)).error_cause==="Baseline_Comparison_Overreach")+Number(!!r.overlap.length)
)[0];
if(disagreement)picks.push(disagreement);
// Use the original editorial headings only for the corresponding paper and decision.
const headlines={
  "2404.18746":["Method_Extension","从新闻摘要到图像检索"],
  "2408.12095":["Method_Extension","医学摘要实验中的方法组合"],
  "2406.00303":["Resource_Reuse_Only","复用了测试集，是否算采纳方法？"]
};
const cases=picks.map(r=>{
  const label=r===disagreement?"人工复核分歧":r===resource?"资源与方法区分":
    hasTrace(r,"T6")?"证据不足，停止核查":r.mentions.some(m=>m.was_expanded)?"跨章节扩读":
    hasTrace(r,"T3")?"预印本全文回退":r.category_label;
  const headline=headlines[r.arxiv_id];
  if(r===disagreement&&checked.get(pid(r)).error_cause==="Baseline_Comparison_Overreach")
    return [pid(r),"基线比较中的误判",label];
  return headline?.[0]===r.citation_category?[pid(r),headline[1],label]:[pid(r),label,r.category_label];
});
const colors=["#118167","#60bd90","#b9d88c","#e9ab50","#527683","#c8735f","#bbc9c7"];
const cats=Object.keys(C);
const color=r=>colors[cats.indexOf(r.citation_category)];
const paths={
  overview:"M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  works:"M12 6Q8 3 2 4v15q6-1 10 2 4-3 10-2V4q-6-1-10 2v15",
  evidence:"M4 3h12l4 4v5M15 3v5h5M8 9h3M8 13h2M4 3v18h7M20 16a4 4 0 1 1-8 0 4 4 0 0 1 8 0m-1 3 3 3",
  graph:"M15 5a3 3 0 1 1-6 0 3 3 0 1 1 6 0M8 18a3 3 0 1 1-6 0 3 3 0 1 1 6 0m14 0a3 3 0 1 1-6 0 3 3 0 1 1 6 0M10 8l-4 7m8-7 4 7M8 18h8",
  decisions:"M2 12h5l3-9 4 18 3-9h5",
  evaluation:"M4 3v18h17M9 16v-5m5 5V5m5 11V9",
  eco:"M4 15C1 4 16 7 21 3c0 11-2 18-14 16m-4 3 12-12",
  report:"M5 2h14v20H5zM9 7h6M9 11h6M9 15h4",
  play:"M3 4h18v13H3zM12 17v4m-4 0h8M10 8l5 2.5-5 2.5z",
  right:"M4 12h16m-6-6 6 6-6 6", up:"M6 18 18 6M7 6h11v11",
  find:"M18 10a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0m-2 6 5.5 5.5",
  menu:"M3 5h18M3 12h18M3 19h18",
  print:"M6 9V3h12v6M6 17H2V9h20v8h-4M6 14h12v7H6zM18 11.5h1",
  playon:"M6 4v16l14-8z",pause:"M8 5v14m8-14v14",
  replay:"M3 4v6h6M3 10a9 9 0 1 1 2 8",
  school:"M2 9l10-6 10 6H2m3 3v6m5-6v6m4-6v6m5-6v6M2 21h20",
  close:"M5 5l14 14M5 19 19 5",back:"M20 12H4l6 6m-6-6 6-6",
  expand:"M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6",
  check:"M4 12l5 5L20 6"
};
const icon=(k,n=18)=>`<svg aria-hidden="true" width="${n}" height="${n}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round"><path d="${paths[k]}"/></svg>`;
const link=(url,title)=>/^https?:\/\//i.test(url)?`<a class="ext" href="${esc(url)}" target="_blank" rel="noreferrer noopener">${esc(title)} ${icon("up",14)}</a>`:esc(title);
const pages={overview:"研究总览",works:"代表作分析",evidence:"证据浏览器",graph:"团队关系",decisions:"决策轨迹",evaluation:"评测与复核",eco:"开源生态",report:"完整报告","defense-case":"答辩演示"};
const group=(title,keys)=>`<h2>${title}</h2>`+keys.map(k=>`<a href="#${esc(k)}" data-route="${esc(k)}">${icon(k,19)}${pages[k]}${k==="evidence"?`<span class="mono">${R.length}</span>`:""}</a>`).join("");
$("#nav").innerHTML=group("研究空间　 /　 01",["overview","works","evidence"])+group("分析工具　 /　 02",["graph","decisions",...(review||bench?["evaluation"]:[]),...(eco?["eco"]:[])])+group("归档　 /　 03",["report"]);
["find","print","menubtn"].forEach(k=>$("#"+k).innerHTML=icon(k==="menubtn"?"menu":k,19));
$("#defense").hidden=!cases.length;
$("#defense").innerHTML=icon("play")+"答辩演示";
$("#replay").innerHTML=icon("replay",16)+"重播片头";
const title=(s,code,end="")=>`<div class="title"><h1>${s}</h1><span class="eyeline">${code}</span>${end}</div>`;
const head=(s,i,end="")=>`<div class="head"><h2>${s}</h2><span class="fig">${i}</span>${end}</div>`;
const more=(href,t)=>`<a class="more" href="#${esc(href)}">${esc(t)} ${icon("right",16)}</a>`;
const ev=(id,t="")=>`<a class="ev" href="#evidence/${esc(id)}">${esc(t||id)}</a>`;
const badge=r=>`<span class="badge" style="--dot:${color(r)}">${r.category_label}</span>`;
const opts=(entries,sel)=>entries.map(([v,t])=>`<option value="${esc(v)}" ${sel===v?"selected":""}>${esc(t)}</option>`).join("");
const workName=id=>methods[id]?.topic||id||"全部代表作";
const workTabs=(w,view)=>`<div class="tabs worktabs">${W.map(x=>`<a href="#${view}/${esc(x.work_id)}" aria-current="${x.work_id===w}">${esc(x.work_id)} <span>${esc(workName(x.work_id))}</span></a>`).join("")}</div>`;
const counts=rows=>cats.map(k=>rows.filter(r=>r.citation_category===k).length);
const hashFor=(type,w="")=>`#evidence/?${new URLSearchParams({type,w})}`;
function ring(rows,w=""){
  let start=0;
  const ns=counts(rows);
  const arcs=ns.map((n,i)=>{
    if(!n)return "";
    const part=n/rows.length*100, offset=start;
    start+=part;
    return `<circle data-cat="${i}" cx="100" cy="100" r="78" fill="none" stroke="${colors[i]}" stroke-width="23" pathLength="100" stroke-dasharray="${Math.max(.1,part-.42)} 100" stroke-dashoffset="${-offset}" transform="rotate(-90 100 100)"/>`;
  }).join("");
  return `<div class="distribution"><div class="ring"><svg viewBox="0 0 200 200" aria-hidden="true">${arcs}</svg><div><b>${rows.length}</b><small>施引样本</small></div></div>
  <div class="legend">${ns.map((n,i)=>`<a href="${hashFor(cats[i],w)}" data-cat="${i}"><i style="background:${colors[i]}"></i>${C[cats[i]]}<b>${n}</b><small>${pct(n,rows.length)}</small></a>`).join("")}</div></div>`;
}
function matrix(){
  const columns=Math.max(1,...W.map(w=>ofWork(w.work_id).length));
  return `<div class="matrix" style="--columns:${columns}">${W.map((w,i)=>`<div class="mrow">
  <a class="wcode" href="#works/${esc(w.work_id)}" title="${esc(w.title)}">${esc(w.work_id)}</a>
  ${ofWork(w.work_id).map((r,j)=>`<a class="unit" href="#evidence/${esc(pid(r))}" style="--tile:${color(r)};--delay:${(i+j)*26}ms" data-cat="${cats.indexOf(r.citation_category)}" data-id="${esc(pid(r))}" aria-label="${esc(pid(r))} ${r.category_label}"><i></i></a>`).join("")}
  <b>${w.positive_count}</b></div>`).join("")}
  <div class="mrow scale"><span></span>${Array.from({length:columns},(r,i)=>`<span>${i===0||i%3===2?String(i+1).padStart(2,"0"):""}</span>`).join("")}<span></span></div></div>`;
}
function funnel(w=""){
  const rows=B.filter(x=>!w||x.target_work_id===w);
  const sum=k=>rows.reduce((a,x)=>a+x[k],0);
  const ns=[sum("raw_citation_records"),sum("deduplicated_total"),sum("selected_for_fulltext"),sum("fulltext_count"),sum("positive_impact_count")];
  return `<div class="funnel">${["双库原始记录","跨库去重","抽样核查","取得全文","正向实质影响"].map((s,i)=>`<div><span>${s}</span><div class="barbox"><i style="--bar:${ns[0]?ns[i]/ns[0]*100:0}%;--tone:${i===4?"#00634e":"#65ae90"}"></i></div><b>${fmt(ns[i])}</b><small>${i?pct(ns[i],ns[i-1]):"基准"}</small></div>`).join("")}</div>`;
}
const casesList=()=>`<div class="cases">${cases.map(([id,t,why],i)=>`<a href="#defense-case/${esc(id)}"><span class="mono">${esc(id)}</span><strong>${t}</strong><small>${why}</small>${icon("up",16)}</a>`).join("")}</div>`;

const pigments=["#157982","#926326","#087356","#405a92"];
const workColor=wid=>pigments[W.findIndex(w=>w.work_id===wid)]||pigments[0];
const initialVolume=cases[0]?.[0];
let volumeId=initialVolume;
let network=null;
const pad2=n=>String(n).padStart(2,"0");
const sideKeys=()=>`<button class="disc" data-step="-1" aria-label="上一篇论文">${icon("back")}</button><button class="disc" data-step="1" aria-label="下一篇论文">${icon("right")}</button>`;


function volume(r,i,at){
  const first=r.authors[0]?.name||"";
  const byline=first+(r.authors.length>1?" et al.":"");
  return `<button class="volume" data-volume="${esc(pid(r))}" style="--tint:${color(r)}" aria-pressed="${i===at}" aria-label="论文 ${esc(pid(r))} ${r.category_label}" tabindex="${i===at?0:-1}">
    <span class="sleeve" aria-hidden="true">
      <b>${pad2(i+1)}</b>
      <span class="file-pocket">
        <span class="file-record"><small>CITEPROBE</small><strong>${esc(pid(r))}</strong><span>${r.category_label}</span></span>
        <svg class="ties" viewBox="0 0 40 96" fill="none">
          <g fill="#ae613b" stroke="#864426" stroke-width="1.6"><circle cx="20" cy="19" r="14"/><circle cx="20" cy="76" r="14"/></g>
          <path d="M29 94C34 78 7 40 10 18C12 3 32 7 30 21L10 73C7 89 31 94 30 75L10 18C9 5 28 4 30 18L11 74" stroke="#fff2c8" stroke-width="2.3" stroke-linecap="round"/>
          <g fill="#ffdfa2" stroke="#7c4a28" stroke-width="1.6"><circle cx="20" cy="19" r="4.6"/><circle cx="20" cy="76" r="4.6"/></g>
        </svg>
      </span>
    </span>
    <span class="manuscript" aria-hidden="true">
      <span class="paper-face">
        <span class="publication"><span>${esc(r.citing_venue||"")}</span><time>${r.citing_year}</time></span>
        <strong lang="en">${esc(r.citing_title)}</strong>
        <span class="byline" lang="en">${esc(byline)}</span>
        <span class="typeset">
          <span><b>Abstract</b><i></i><i></i></span>
          <span><i></i><b>1　Introduction</b><i></i></span>
        </span>

      </span>
      <svg class="wire" viewBox="0 0 27 66" fill="none" stroke-linecap="round" stroke-linejoin="round">
        <path d="M20 15V8Q20 2 12 2T4 10V53Q4 62 11 62Q18 62 18 54V21Q18 16 13.5 16T9 21V48" stroke="#51605c" stroke-width="3.6"/>
        <path d="M19 15V8Q19 2 12 2T4 10V53Q4 61 11 61Q17 61 17 54V21Q17 16 13.5 16T9 21V48" stroke="#fafbf7" stroke-width="1.45"/>
      </svg>
    </span>
  </button>`;
}
function citationCaption(r){
  return `<div class="caption-meta"><b>${esc(pid(r))}</b>${badge(r)}<span>${r.citing_year} · ${r.version_read.tier_short}</span>
    ${disputed(r)?'<span class="warn-label">人工分歧</span>':""}</div>
    <a href="#evidence/${esc(pid(r))}" class="caption-title" title="${esc(r.citing_title)}" lang="en">${esc(r.citing_title)}</a>`;
}
function volumeDesk(){
  return `<section class="volume-desk" aria-label="论文档案">
    <div class="deck-head"><h2>论文档案</h2><span class="mono">PAPER INDEX</span>
    <div class="work-switch">${W.map(w=>`<button ${ofWork(w.work_id).length?"":"disabled"} data-bank="${esc(w.work_id)}" title="${esc(w.title)}" aria-label="${esc(w.work_id)} ${esc(workName(w.work_id))}">${esc(w.work_id)}</button>`).join("")}</div></div>
    <div class="bank"><span id="banklabel"></span><span class="rulen"></span><span class="sighting mono" hidden></span><span class="mono" id="track"></span></div>
    <div class="rack" role="group" aria-label="左右拖动或按左右键抽取文件袋，上下键切换代表作，点击已选文件袋查看证据">
      <div class="faint-target" aria-hidden="true"></div>
      <div class="conveyor"></div>
      <div class="controls">${sideKeys()}</div>
    </div>
    <div class="caption">
      <div id="caption-body" aria-live="polite"></div>
      <div class="transport"><div class="indices" role="group" aria-label="论文编号"></div>
      <a id="openVolume" class="primary">读取证据 ${icon("right",16)}</a></div>
    </div>
  </section>`;
}

// Center the selected paper for both even and odd sample sizes.
const slotOffset=(n,count)=>((n+Math.floor(count/2))%count+count)%count-Math.floor(count/2);
function archiveCase(w,selected,initial){
  const k=w.work_id,rows=ofWork(k),current=k===selected;
  return `<div class="file-case" style="--accent:${workColor(k)};--edge:${Math.ceil(rows.length/2)}" data-center="${initial}" ${current?"":"inert"}>
    <div class="case-back" aria-hidden="true"></div>
    <div class="manuscripts">${rows.map((item,i)=>`<div class="slot" style="--slot:${slotOffset(i-initial,rows.length)}">${volume(item,i,current?initial:-1)}</div>`).join("")}</div>
    <div class="case-lip" aria-hidden="true"><b>${esc(k)}</b><i></i></div>
  </div>`;
}
function centerCase(box,at,animate){
  cancelAnimationFrame(box.slideFrame);
  const slots=$$(".slot",box),count=slots.length;
  const start=Number(box.dataset.center),delta=slotOffset(at-start,count);
  const position=center=>{
    box.dataset.center=center;
    slots.forEach((slot,i)=>slot.style.setProperty("--slot",slotOffset(i-center,count).toFixed(4)));
  };
  if(!animate||Math.abs(delta)<.001){position(at);return}
  // Fade the wrapping tab at the two ends while the other tabs move one slot.
  const began=performance.now(),duration=310+Math.min(210,Math.abs(delta)*40);
  function advance(now){
    if(!box.isConnected)return;
    const t=Math.max(0,Math.min(1,(now-began)/duration));
    if(t===1||!moving){position(at);return}
    position(start+delta*(1-(1-t)**3));
    box.slideFrame=requestAnimationFrame(advance);
  }
  box.slideFrame=requestAnimationFrame(advance);
}
function updateVolume(r){
  const desk=$(".volume-desk",main);
  if(!desk)return;
  const w=r.target_work_id, rows=ofWork(w), at=rows.indexOf(r);
  const belt=$(".conveyor",desk),previous=desk.dataset.bank;
  const bank=W.findIndex(item=>item.work_id===w);
  const changed=!!previous && previous!==w;
  const previousBox=$(".file-case:not([inert])",belt);
  if(!previous){
    belt.style.setProperty("--case",bank);
    belt.innerHTML=W.map(item=>archiveCase(item,w,at)).join("");
  }
  const box=belt.children[bank];
  const animate=moving&&!!previous;
  if(previous)document.body.classList.remove("instant");
  if(changed){
    const prior=$(".volume[aria-pressed=true]",previousBox);
    prior.setAttribute("aria-pressed","false");prior.tabIndex=-1;prior.title="";
    previousBox.inert=true;
    previousBox.classList.remove("arriving","shifting");
    box.inert=false;
    belt.classList.toggle("running",animate);
    belt.style.setProperty("--case",bank);
  }
  box.classList.toggle("arriving",animate&&changed);
  box.classList.toggle("shifting",animate&&!changed);
  centerCase(box,at,animate&&!changed);
  desk.style.setProperty("--accent",workColor(w));
  $("#track").textContent=pad2(at+1)+" / "+rows.length;
  if(previous!==w){
    desk.dataset.bank=w;
    $("#banklabel").textContent=workName(w);
    $$("[data-bank]",desk).forEach(b=>b.setAttribute("aria-pressed",b.dataset.bank===w));
    $(".indices",desk).innerHTML=rows.map((item,i)=>`<button data-index="${esc(pid(item))}" aria-label="定位 ${esc(pid(item))}" title="${esc(pid(item))} · ${item.category_label}"><i></i></button>`).join("");
  }
  $$(".volume",box).forEach((a,i)=>{
    a.setAttribute("aria-pressed",i===at);
    a.tabIndex=i===at?0:-1;
    a.title=i===at?"读取证据 · "+pid(r):"";
  });
  $$("[data-index]",desk).forEach(b=>b.setAttribute("aria-pressed",b.dataset.index===pid(r)));
  previewVolume();
  $("#openVolume").href="#evidence/"+pid(r);
  $("#caption-body").innerHTML=citationCaption(r);
}
function previewVolume(id){
  const previous=$(".volume.peek");
  if(previous?.dataset.volume===id && id!==undefined)return;
  previous?.classList.remove("peek");
  const target=$$(".file-case:not([inert]) .volume").find(el=>el.dataset.volume===id);
  const label=$(".sighting");
  label.hidden=!target||id===volumeId;
  if(!label.hidden){
    target.classList.add("peek");
    label.textContent=id;
  }
}
function initRack(){
  let origin,swiping=false;
  const rack=$(".rack"),desk=$(".volume-desk");
  desk.onpointerover=e=>{
    if(e.pointerType==="touch"||origin)return;
    const item=e.target.closest("[data-volume],[data-index]");
    previewVolume(item?.dataset.volume||item?.dataset.index);
  };
  desk.onpointerleave=()=>previewVolume();
  desk.onfocusin=e=>{if(keyboard)previewVolume(e.target.dataset.index)};
  desk.onfocusout=()=>previewVolume();
  rack.onpointerdown=e=>{
    if(e.button||e.target.closest(".controls")){swiping=false;return}
    previewVolume();
    origin={x:e.clientX,y:e.clientY,id:e.pointerId};swiping=false;
  };
  rack.onpointermove=e=>{
    if(!origin||e.pointerId!==origin.id)return;
    if(!e.buttons&&e.pointerType==="mouse"){origin=null;return}
    const dx=e.clientX-origin.x;
    if(Math.abs(dx)>26&&Math.abs(dx)>Math.abs(e.clientY-origin.y)){
      rack.setPointerCapture(e.pointerId);
      stepVolume(-Math.sign(dx));origin.x=e.clientX;swiping=true;
    }
  };
  rack.onlostpointercapture=rack.onpointercancel=rack.onpointerup=()=>{origin=null};
  rack.addEventListener("click",e=>{
    if(swiping&&e.detail){swiping=false;e.stopPropagation()}
  },true);
}
function stepVolume(d,bank=false){
  const r=rec.get(volumeId),rows=ofWork(r.target_work_id);
  const banks=W.filter(w=>ofWork(w.work_id).length);
  const i=rows.indexOf(r),j=banks.findIndex(w=>w.work_id===r.target_work_id);
  const group=bank?ofWork(banks[(j+d+banks.length)%banks.length].work_id):rows;
  const current=bank?Math.min(i,group.length-1):(i+d+rows.length)%rows.length;
  const wasVolume=document.activeElement.matches(".volume");
  chooseVolume(pid(group[current]));
  if(wasVolume)$(".volume[aria-pressed=true]").focus({preventScroll:true});
}
function chooseVolume(id,team=""){
  if(!rec.has(id))return;
  volumeId=id;
  const r=rec.get(id);
  updateVolume(r);
  network?.select(id,team);
  if(route==="graph"||route==="overview"){
    const p=route==="graph"?new URLSearchParams(params):new URLSearchParams();
    p.set("e",id);
    if(team)p.set("team",team);else p.delete("team");
    history.replaceState(null,"","#"+route+(route==="graph"?"/"+(key==="focus"?"focus":"all"):"")+"?"+p);
  }
}

function atlasPanel(compact){
  return `<section class="atlas ${compact?"compact":""}" aria-label="放射状团队关系">
    <div class="deck-head"><h2>团队关系</h2><span class="mono">CITATION MAP</span>
      ${compact?`<a class="disc" id="openNet" aria-label="展开关系图" title="展开关系图">${icon("expand",17)}</a>`:`<div class="scale-tools"><button class="disc" disabled data-zoom="-1" aria-label="缩小">−</button><button class="zoom-reset" data-zoom="0" aria-label="复位关系图">100%</button><button class="disc" data-zoom="1" aria-label="放大">＋</button></div>`}
    </div>
    <div class="bloom">
      <svg viewBox="-330 -330 660 660" aria-label="目标学者、代表作、施引论文及核验团队的关联路径"></svg>
      <div class="nodehint" hidden></div>
    </div>
    <div class="graph-key"><span><i></i>代表作</span><span><i></i>施引论文</span><span><i></i>核验团队</span></div>
    ${compact?`<div id="graph-note"></div>`:""}
  </section>`;
}
function graphWorkspace(mode,query){
  const scope=mode==="focus"?"focus":"all";
  const w=W.find(w=>w.work_id===query.get("w"))?.work_id||"";
  return `<div class="net-tools">
    <div class="tabs"><a href="#graph/all?w=${esc(w)}" aria-current="${scope==="all"}">全部证据</a><a href="#graph/focus?w=${esc(w)}" aria-current="${scope==="focus"}">仅正向</a></div>
    <select id="gwork" aria-label="选择代表作">${opts([["","全部代表作"],...W.map(w=>[w.work_id,w.work_id+" · "+workName(w.work_id)])],w)}</select>
    <a class="quiet end" href="#graph/${scope==="focus"?"list-focus":"list"}?w=${esc(w)}">列表视图 ${icon("right",16)}</a></div>
    <div class="net-main">${atlasPanel(false)}<article class="sheet inspect" id="net-info" aria-live="polite"></article></div>`;
}
function layoutFlower(rows){
  const nodes=[],edges=[];
  const add=(k,kind,name,angle,radius,ids,w)=>{
    const n={k,kind,name,angle,radius,ids,w,seed:nodes.length*2.39996};
    nodes.push(n);return n;
  };
  const root=add("root","scholar",S.name_zh,0,0,rows.map(pid),"");
  const groups=W.filter(w=>rows.some(r=>r.target_work_id===w.work_id));
  const slice=2*Math.PI/Math.max(1,groups.length);
  groups.forEach(({work_id:w},sector)=>{
    const papers=rows.filter(r=>r.target_work_id===w);
    const base=(sector+.5)*slice-Math.PI, opening=slice*(groups.length===1?.95:.89);
    const center=add(w,"work",w,base,groups.length===1?0:88,papers.map(pid),w);
    if(groups.length===1)nodes.splice(nodes.indexOf(root),1);
    else edges.push([root,center]);
    const teams=new Map();
    papers.forEach((r,i)=>{
      const angle=base+opening*((i+.5)/papers.length-.5);
      // Stagger densely sampled papers and let adjacent points move together.
      const dist=papers.length>10?153+43*(i%2)+8*Math.cos(angle*13):178+20*Math.cos(angle*5);
      const n=add(pid(r),"paper",pid(r),angle,dist,[pid(r)],w);
      edges.push([center,n]);
      for(const a of r.notable_authors){
        if(!teams.has(a.name))teams.set(a.name,{a,parents:[],sum:0});
        const entry=teams.get(a.name);
        entry.parents.push(n);entry.sum+=angle;
      }
    });
    const byAngle=Array.from(teams.values()).sort((a,b)=>a.sum/a.parents.length-b.sum/b.parents.length);
    byAngle.forEach(({a,parents},i)=>{
      const angle=base+opening*((i+.5)/byAngle.length-.5);
      const radius=251+45*(i%2)+Math.sin(i*4.57+sector)*13;
      const n=add(w+"-"+i,"team",a.name,angle,radius,parents.map(n=>n.k),w);
      n.author=a;
      parents.forEach(p=>edges.push([p,n]));
    });
  });
  return {nodes,edges};
}
function inspector(r,team,ids){
  const names=r.notable_authors;
  return `<div class="eyeline">引用证据　 /　 EVIDENCE</div>
    ${citationCaption(r)}
    <p class="scope-line">${r.independence}　·　${positive(r)?"计入正向":"未计入正向"}</p>
    <div class="note">${esc(r.decision_rationale)}</div>
    <h3>${esc(workName(r.target_work_id))} · ${esc(r.target_work_id)}</h3>
    <p class="muted">核验团队 ${names.length} 组</p>
    ${names.map(a=>`<button data-team="${esc(a.name)}" aria-pressed="${a.name===team}"><b>${esc(a.display_team_name)}</b><small>${a.role_label} · ${a.source_label}</small></button>`).join("")||"<p>本篇未命中团队核验条件。</p>"}
    ${team?`<p>该团队在本作下关联的证据</p><div class="chips">${ids.map(id=>`<button data-net-id="${esc(id)}" class="ev">${esc(id)}</button>`).join("")}</div>`:""}
    <div class="net-actions"><a class="primary" href="#evidence/${esc(pid(r))}${team?"?tab=source":""}">${team?"核验作者来源":"查看原文与轨迹"} ${icon("right",16)}</a>
    <a class="quiet" href="#overview?e=${esc(pid(r))}">定位论文</a></div>`;
}
function startFlower(){
  const panel=$(".atlas",main);
  if(!panel)return;
  const mini=panel.classList.contains("compact");
  const w=mini?"":W.find(w=>w.work_id===params.get("w"))?.work_id||"";
  const rows=ofWork(w).filter(r=>mini||key!=="focus"||positive(r));
  const box=$(".bloom",panel),hint=$(".nodehint",panel),svg=$("svg",box);
  if(!rows.length){
    $(".scale-tools",panel).hidden=true;
    $(".graph-key",panel).hidden=true;
    box.innerHTML='<div class="nothing">这篇代表作在抽样范围内没有正向记录。</div>';
    $("#net-info").innerHTML=`<h2>${esc(workName(w))}</h2><p>查看其他引用性质与未取得全文的论文。</p>${more("graph/all?w="+w,"显示全部证据")}`;
    return;
  }
  const {nodes,edges}=layoutFlower(rows);
  const byId=new Map(nodes.map(n=>[n.k,n]));
  const size=n=>({scholar:41,work:w?34:21,paper:positive(rec.get(n.k)||{})?9:6.7,team:n.ids.length>1?6:4.2})[n.kind];
  const caption=n=>n.kind==="paper"?`${n.k} · ${rec.get(n.k).category_label}`:n.kind==="team"?`${n.author.display_team_name} · ${n.ids.length} 篇`:n.kind==="work"?`${n.w} · ${workName(n.w)} · ${n.ids.length} 篇`:S.name_zh;
  const ticks=Array.from({length:120},(_,i)=>`<path transform="rotate(${i*3})" d="M0 -323v${i%5?3:9}"/>`).join("");
  svg.innerHTML=`<defs>
    <radialGradient id="nucleus" cx=".28" cy=".17" r=".88"><stop stop-color="#39957d"/><stop offset="1" stop-color="#103c34"/></radialGradient>
    <radialGradient id="dew" cx=".3" cy=".2" r=".7"><stop stop-color="white" stop-opacity=".95"/><stop offset=".62" stop-color="white" stop-opacity="0"/><stop offset="1" stop-color="#0e493f" stop-opacity=".14"/></radialGradient>
    </defs><g class="universe">
    <g class="calibration">${ticks}<circle r="317"/><circle r="271"/><circle r="181"/><circle r="87"/><path d="M-308 0H308M0 -308V308"/></g>
    <g class="branches">${edges.map(([,b])=>`<path stroke="${workColor(b.w)}" class="b-${b.kind}"/>`).join("")}</g>
    <g class="pollen"></g>
    ${nodes.map(n=>{
      const rt=n.kind==="scholar",work=n.kind==="work",c=rt?"#0f453d":workColor(n.w);
      const r=size(n);
      const label=rt?S.name_zh:n.w;
      return `<g data-node="${esc(n.k)}" class="point n-${n.kind}" style="--pig:${c}" ${rt?"":`role="button" tabindex="${mini||n.kind==="team"?"-1":"0"}"`} aria-label="${esc(caption(n))}">
      <circle class="hit" r="${Math.max(r+3,n.kind==="team"?10:15)}"/>
      <circle class="halo" r="${r+4}"/>
      <circle class="core" r="${r}" fill="${work?"#ffffff":rt?"url(#nucleus)":c}"/>
      ${rt||work?`<text y="1">${esc(label)}</text>`:`<circle r="${r}" fill="url(#dew)"/>`}</g>`;
    }).join("")}
    <g class="locator"><circle r="14"/><circle r="21" stroke-dasharray="9 24"/></g></g>`;
  const layer=$(".universe",svg),locator=$(".locator",svg);
  const points=$$(".point",layer);
  nodes.forEach((n,i)=>n.el=points[i]);
  const links=$$(".branches path",svg);
  const pollen=$(".pollen",svg);
  let selected,pinned,team="",hover=null,anim=0,phase=0,last=0,inView=false,alive=true,scale=1,dx=0,dy=0,drag,pan=false;
  function accent(){
    const hot=hover||pinned||selected;
    if(!hot)return;
    const ids=hot.ids;
    const match=n=>hot.kind==="team"&&n.kind==="team"?n===hot:n.ids.some(id=>ids.includes(id));
    const strong=!!hover||!!team;
    nodes.forEach(n=>{
      const on=match(n);
      n.el.classList.toggle("muted-node",strong&&!on);
      n.el.classList.toggle("lit",on);
    });
    let pulses=0;
    edges.forEach(([a,b],i)=>{
      const on=b.kind==="team"?match(a)&&match(b):match(b);
      links[i].classList.toggle("hot",on);
      links[i].classList.toggle("muted-node",strong&&!on);
      links[i].pulse=on&&pulses<12?pulses++:-1;
    });
    pollen.innerHTML=`<circle r="3.7" fill="#f6af3e" stroke="white"/>`.repeat(pulses);
  }
  function draw(now){
    cancelAnimationFrame(anim);
    if(!inView||!alive)return;
    if(moving&&!hover)anim=requestAnimationFrame(draw);
    if(now-last<31&&moving)return;
    if(last&&!hover&&moving&&!drag)phase+=Math.min(60,now-last)*.001;
    last=now;
    for(const n of nodes){
      const drift=.028*Math.sin(phase*.48+n.angle*2)+.015*Math.cos(phase*.31);
      const a=n.angle+drift+Math.sin(phase*.65+n.seed)*(n.kind==="team"?.011:.005);
      const r=n.radius*(1+Math.sin(phase*.71+n.seed)*.026+Math.cos(phase*.51+n.angle*4)*.022);
      n.x=r*Math.cos(a);n.y=r*Math.sin(a);
      n.el.setAttribute("transform",`translate(${n.x.toFixed(2)} ${n.y.toFixed(2)})`);
    }
    edges.forEach(([a,b],i)=>{
      const e=links[i],f=b.kind==="paper"?28:b.kind==="team"?25:14;
      const cx=a.x+f*Math.cos(a.radius?a.angle:b.angle-.5),cy=a.y+f*Math.sin(a.radius?a.angle:b.angle-.5);
      const ex=b.x-f*Math.cos(b.angle+.36),ey=b.y-f*Math.sin(b.angle+.36);
      e.setAttribute("d",`M${a.x} ${a.y}C${cx} ${cy} ${ex} ${ey} ${b.x} ${b.y}`);
      if(e.pulse>=0){
        const p=pollen.children[e.pulse],u=(phase*.42+e.pulse*.37)%1,v=1-u;
        const cubic=(a,b,c,d)=>v**3*a+3*v*v*u*b+3*v*u*u*c+u**3*d;
        p.setAttribute("cx",cubic(a.x,cx,ex,b.x));p.setAttribute("cy",cubic(a.y,cy,ey,b.y));
      }
    });
    if(selected)locator.setAttribute("transform",`translate(${selected.x} ${selected.y})`);
  }
  function select(id,name){
    const point=byId.get(id);
    if(!point)return;
    const r=rec.get(id);
    selected=point;
    const friend=nodes.find(n=>n.kind==="team"&&n.name===name&&n.w===r.target_work_id);
    hover=null;hint.hidden=true;
    pinned=friend;team=friend?.name||"";
    accent();
    if(mini){
      $("#openNet").href="#graph/all?e="+id+(friend?"&team="+encodeURIComponent(friend.name):"");
      $("#graph-note").innerHTML=`<b>${esc(id)}</b>　${r.notable_authors.length?`关联 ${r.notable_authors.length} 个核验团队`:"暂无核验团队"}　${more("graph/all?e="+id+(friend?"&team="+encodeURIComponent(friend.name):""),"探索关系")}`;
    } else {
      const info=$("#net-info"),same=info.dataset.paper===id;
      const y=same?info.scrollTop:0;
      info.dataset.paper=id;
      info.innerHTML=inspector(r,team,friend?.ids||[]);
      info.scrollTop=y;
    }
    last=0;draw(performance.now());
  }
  function pick(n){
    if(!n)return;
    if(n.kind==="work"){
      if(mini){chooseVolume(n.ids.includes(volumeId)?volumeId:n.ids[0]);return}
      location.hash=`graph/${key==="focus"?"focus":"all"}?w=${n.w===w?"":n.w}&e=${n.ids[0]}`;return;
    }
    if(n.kind==="scholar")return;
    const id=n.ids.includes(volumeId)?volumeId:n.ids[0];
    chooseVolume(id,n.kind==="team"&&team!==n.name?n.name:"");

  }
  function transform(){
    const limit=(scale-1)*330;
    dx=Math.min(limit,Math.max(-limit,dx));dy=Math.min(limit,Math.max(-limit,dy));
    layer.setAttribute("transform",`translate(${dx} ${dy}) scale(${scale})`);
    box.classList.toggle("zoomed",scale>1);
    if(!mini){
      $(".zoom-reset").textContent=Math.round(scale*100)+"%";
      $('[data-zoom="-1"]').disabled=scale===1;
      $('[data-zoom="1"]').disabled=scale===2.75;
    }
  }
  panel.onclick=e=>{
    const z=e.target.closest("[data-zoom]");
    if(z){const d=Number(z.dataset.zoom);scale=d?Math.min(2.75,Math.max(1,scale+d*.35)):1;transform();return}
    if(!pan||e.detail===0)pick(byId.get(e.target.closest("[data-node]")?.dataset.node));
  };
  function preview(e){
    if(drag)return;
    const n=byId.get(e.target.closest("[data-node]")?.dataset.node);
    if(hover===n||(!hover&&!n))return;
    hover=n;accent();
    hint.hidden=!n;
    if(n){
      const b=box.getBoundingClientRect(),p=n.el.getBoundingClientRect();
      hint.textContent=caption(n);
      hint.style.left=Math.max(5,Math.min(b.width-hint.offsetWidth-5,p.left-b.left+(p.width-hint.offsetWidth)/2))+"px";
      hint.style.top=(p.top-b.top<hint.offsetHeight+10?p.bottom-b.top+5:p.top-b.top-hint.offsetHeight-5)+"px";
    }
    last=0;draw(performance.now());
  }
  box.onpointermove=e=>{
    if(!drag){if(e.pointerType!=="touch")preview(e);return}
    const x=e.clientX-drag.x,y=e.clientY-drag.y;
    if(Math.hypot(x,y)<4&&!pan)return;
    pan=true;box.setPointerCapture(e.pointerId);
    const k=660/Math.min(svg.clientWidth,svg.clientHeight);
    dx=drag.dx+x*k;dy=drag.dy+y*k;transform();
  };
  box.onpointerdown=e=>{pan=false;if(scale>1)drag={x:e.clientX,y:e.clientY,dx,dy}};
  box.onpointerup=box.onpointercancel=box.onlostpointercapture=()=>drag=null;
  box.onpointerleave=()=>{drag=null;hover=null;hint.hidden=true;accent();last=0;draw(performance.now())};
  box.onfocusin=preview;
  box.onfocusout=box.onpointerleave;
  box.onkeydown=e=>{if(["Enter"," "].includes(e.key)){e.preventDefault();pick(byId.get(e.target.dataset.node))}};
  const obs=new IntersectionObserver(([entry])=>{inView=entry.isIntersecting;last=0;draw(performance.now())});
  obs.observe(panel);
  network={select,refresh:()=>{last=0;draw(performance.now())},dispose:()=>{alive=false;cancelAnimationFrame(anim);obs.disconnect()}};
  if(!byId.has(volumeId))volumeId=pid(rows[0]);
  select(volumeId,params.get("team")||"");
}

function overview(printing=false){
  const results=R.filter(positive);
  const kpis=[
    ["正向实质影响",results.length,"positive",`采用 ${counts(R)[0]} · 扩展 ${counts(R)[1]}`],
    ["独立第三方正向",results.filter(independent).length,"independent",`另计合著延续 ${results.filter(r=>r.overlap.length).length} 篇`],
    ["仅资源复用",counts(R)[3],cats[3],"不计入正向影响"],
    ["未完成核查",counts(R)[6],cats[6],"引用性质未知"]
  ];
  return `<section class="sheet dossier">
    <div class="profile">
      <div class="specimen"></div><canvas id="field" aria-hidden="true"></canvas>
      <div class="identity"><div class="label"><b>学者档案</b><span>SCHOLAR PROFILE</span></div>
      <h1>${esc(S.name_zh)}<span lang="en">${esc(S.name_en)}</span></h1>
      <div class="affil">${icon("school",17)} ${esc(S.affiliations[0])}</div>
      <div class="sample"><a href="#works"><strong>${W.length}</strong> 篇代表作</a><a href="#evidence"><strong>${R.length}</strong> 篇施引样本</a><a href="${hashFor("full")}"><strong>${R.filter(r=>r.has_fulltext).length}</strong> 篇公开全文</a></div></div>
      <div class="registration">FIG. 01 &nbsp; / &nbsp; GINKGO BILOBA &nbsp; ＋</div>
    </div>
    <div class="kpis">${kpis.map(([s,n,v,d])=>`<a href="${hashFor(v)}"><span>${s} ${icon("up",15)}</span><b>${n}</b> 篇<small>${d}</small></a>`).join("")}</div>
  </section>
  ${printing||!R.length?"":`<div class="laboratory">${volumeDesk()}${atlasPanel(true)}</div>`}
  <div class="pair linked rise">
    <section class="sheet block gridpanel">${head("施引证据矩阵","01",more("evidence","全部证据"))}
      <div class="splitnote"><span>每格对应一篇施引论文</span><span>正向 / 篇</span></div>${matrix()}
      <div class="readout" id="cellinfo">${initialInfo()}</div>
    </section>
    <section class="sheet block">${head("引用性质分布","02",`<span class="fig end">N = ${R.length}</span>`)}${ring(R)}</section>
  </div>
  <div class="pair rise">
    <section class="sheet block">${head("核查覆盖","03",'<span class="end muted">逐级留存率</span>')}${funnel()}</section>
    <section class="sheet block">${head("案例索引","04",cases.length?more("defense-case","演示"):"")}${cases.length?casesList():"当前没有可展示的证据。"}</section>
  </div>
  <div class="status">${icon("check",15)}规则审计${!audit?"未执行":audit.passed?"通过":"待复核"}
  ${review?`<span>人工复核 ${review.exact_category_matches} / ${review.sampled_count} 条分类一致</span>${more("evaluation","查看分歧")}`:""}</div>`;
}
function initialInfo(){
  return `<span class="cross">＋</span> 按代表作排列，点击色块查看原文`;
}


// Dynamic scholar-agnostic method diagrams & card metadata derived from extracted contribution anchors.
function deriveMethodMeta(w,idx){
  const text=[w.title,...(w.core_method_anchors||[]),...(w.resource_anchors||[])].join(" ").toLowerCase();
  let art=["weight","syntax","elements","translation"][idx%4];
  if(/\b(graph|tree|syntax|syntactic|sql|relation|structure|dependency|parse|lgesql)\b/.test(text))art="syntax";
  else if(/\b(element|cot|chain-of-thought|summary|summarization|agent|extract|judge|bench|eval|reason)\b/.test(text))art="elements";
  else if(/\b(translat|select|candidat|rerank|multimodal|dialogue|chemdfm|prompt|strategy)\b/.test(text))art="translation";
  else if(/\b(weight|adapt|domain|align|optim|loss|train|embed|math)\b/.test(text))art="weight";
  const colonIdx=w.title.indexOf(":");
  const prefix=colonIdx>0?w.title.slice(0,colonIdx).trim():"";
  const subtitle=colonIdx>0?w.title.slice(colonIdx+1).trim():w.title;
  const primaryAnchor=(w.core_method_anchors&&w.core_method_anchors[0])||"";
  const name=(prefix&&prefix.length<=30)?prefix:(primaryAnchor&&primaryAnchor.length<=34?primaryAnchor:w.title.slice(0,34));
  const rawTopic=subtitle.split(/\s+(?:with|via|using|for|in|on)\s+/i)[0].trim();
  const topic=(rawTopic&&rawTopic.toLowerCase()!==name.toLowerCase())?rawTopic.slice(0,32):(w.venue||"代表性工作");
  const rawSurname=(w.first_author_surname||"").trim();
  const author=rawSurname?rawSurname.split("-").map(s=>s?s[0].toUpperCase()+s.slice(1):"").join("-"):"";
  const venue=(w.venue||"学术发表").replace(new RegExp("\\s*"+w.year+"\\b"),"").trim()||w.venue||"学术发表";
  const anchorSummary=(w.core_method_anchors||[]).slice(0,2).join("、");
  const resSummary=(w.resource_anchors||[]).slice(0,2).join("、");
  const idea=(w.contribution_summary||"").trim()||(anchorSummary?`核心贡献聚焦 ${anchorSummary}`+(resSummary?`，资源比对线索含 ${resSummary}。`:"。"):w.selection_rationale||"");
  const doi=(w.doi||"").trim();
  let ref="";
  if(/^10\.18653\/v1\//i.test(doi)){
    let aclId=doi.slice(12);
    if(/^[a-z]\d\d-\d+$/i.test(aclId))aclId=aclId.toUpperCase();
    ref="https://aclanthology.org/"+aclId+"/";
  }else if(w.arxiv_id){
    ref="https://arxiv.org/abs/"+w.arxiv_id;
  }else if(doi){
    ref="https://doi.org/"+doi;
  }
  return {art,name,topic,author,venue,idea,ref};
}
const methods=Object.fromEntries(W.map((w,idx)=>[w.work_id,deriveMethodMeta(w,idx)]));
function methodMark(k){
  const kind=methods[k].art;
  const pigment=workColor(k);
  const id="ink-"+W.findIndex(w=>w.work_id===k);
  const range=(n,fn)=>Array.from({length:n},(_,i)=>fn(i,i/(n-1))).join("");
  const edge=(d,w=1,opacity=.85,stroke=pigment)=>`<path d="${d}" stroke="${stroke}" fill="none" stroke-width="${esc(w)}" opacity="${opacity}" stroke-linecap="round"/>`;
  const joint=(x,y,r=3,c=pigment)=>`<circle cx="${x}" cy="${y}" r="${r+1.2}" fill="#f8fff5" stroke="${c}" stroke-width=".8"/><circle cx="${x}" cy="${y}" r="${r}" fill="${c}"/>`;
  const leaf=(x,y,angle,length,width,c=pigment)=>`<g transform="translate(${x} ${y}) rotate(${angle}) scale(${length/100} ${width/100})">
    <path d="M0 0C34 -76 82 -38 100 0C83 22 60 74 0 0" fill="${c}" opacity=".11"/>
    ${range(28,(_,t)=>edge(`M0 0C${32-13*t} ${-76+126*t} ${77+12*t} ${-38+80*t} 100 0`,.79,.63,c))}
    ${edge("M-3 0Q55 -6 100 0",1.7,.9,c)}</g>`;
  const bead=(x,y,r)=>`<g transform="translate(${x} ${y}) rotate(-30)">
    <circle r="${r}" fill="url(#${esc(id)})" stroke="${pigment}" stroke-width=".85"/>
    ${range(17,(_,t)=>`<ellipse rx="${Math.max(.15,Math.sin(t*Math.PI/2))*r}" ry="${r}" fill="none" stroke="#fff" stroke-width=".52" opacity=".66"/>`)}</g>`;
  const gold="#b78a36";
  let art="";
  if(kind==="weight"){
    const row=[[87,42,6],[117,64,14],[135,102,22],[92,136,9],[130,155,5]];
    art=row.map(([x,y,r],i)=>{
      const sy=49+i*25;
      return range(10,(_,t)=>edge(`M28 ${sy}Q64 ${sy+(t-.5)*27} ${x} ${y}C${x+30} ${y+(t-.5)*r*3} 178 ${79+(t-.5)*42} 215 82`,.69,.42))
        +joint(28,sy,2)+bead(x,y,r);
    }).join("")+joint(215,82,5,gold);
  }else if(kind==="syntax"){
    const tree=[[119,27],[72,66],[164,61],[45,108],[104,102],[144,111],[201,97],[78,150],[131,153]];
    const links=[[0,1],[0,2],[1,3],[1,4],[2,5],[2,6],[4,7],[4,8]];
    art=links.map(([a,b])=>{
      const [x,y]=tree[a],[u,v]=tree[b],hi=[1,4,7].includes(b);
      return range(8,(_,t)=>edge(`M${x} ${y}C${x+(t-.5)*18} ${y+27} ${u+(t-.5)*9} ${v-24} ${u} ${v}`,1,.52,hi?"#804624":"#bb8e40"))
    }).join("");
    art+=leaf(72,66,-172,48,25)+leaf(45,108,113,47,33)+leaf(164,61,-24,50,27)+leaf(201,97,67,49,30)+leaf(144,111,48,57,31)
      +range(9,(_,t)=>edge(`M78 150Q${4+42*t} ${40+31*t} 119 27`,.72,.6,gold))
      +tree.map(([x,y],i)=>joint(x,y,i?3.3:6.5,[0,1,4,7].includes(i)?"#743f22":"#bd8d38")).join("");
  }else if(kind==="elements"){
    art=range(4,i=>`<g transform="translate(122 92) rotate(${i*90-30})">
      ${leaf(0,0,0,89,75,i%2?"#218468":"#095745")}
      ${leaf(6,0,25,65,30,"#4d986e")}
      ${joint(88,0,2.65)}
    </g>`)+bead(122,92,13)+joint(122,92,5,gold);
  }else if(kind==="translation"){
    art=[[26,56],[34,113],[65,156]].map(([x,y],i)=>
      range(26,(_,t)=>edge(`M${x} ${y}C${72+t*56} ${y-94+t*96} ${116+t*30} ${40+i*68-t*65} 194 86`,.89,.67,i===1?"#344776":"#5878a8"))
      +joint(x,y,4.2)).join("")+
      edge("M193 86L221 86",1.9)+edge("M170 86L194 62L218 86L194 110Z",1.3,.93,gold)+joint(194,86,6,gold)+joint(224,86,2);
  }else{
    art=leaf(48,143,-32,160,95,pigment)+bead(118,100,13);
  }
  return `<svg class="method-mark" viewBox="0 0 248 188" aria-hidden="true" focusable="false">
    <defs><radialGradient id="${esc(id)}" cx=".31" cy=".2" r=".85"><stop stop-color="#edf8de"/><stop offset=".48" stop-color="${pigment}"/><stop offset="1" stop-color="#143b33"/></radialGradient></defs>
    <g stroke="${pigment}" fill="none" stroke-width=".62" opacity=".44">
      <circle cx="124" cy="94" r="90" stroke-dasharray="1 4"/><circle cx="124" cy="94" r="76"/>
      <path d="M8 94H240M124 1V187" stroke-dasharray="2 5"/>
      <path d="M21 22h10m-5-5v10M217 165h10m-5-5v10M121 4h6m-6 180h6"/>
    </g><g class="engraving">${art}</g></svg>`;
}

function portfolio(){
  const ordered=[...W].sort((a,b)=>a.year-b.year);
  return `<section class="plate sheet" aria-labelledby="plate-head">
    <header class="plate-head"><div><div class="eyeline">SELECTED WORKS　/　${ordered[0].year} – ${ordered.at(-1).year}</div><h1 id="plate-head">代表作分析</h1></div>
    <div class="folio-count">${W.length} 篇代表作　 ·　 ${R.length} 篇施引样本</div></header>
    <div class="collection">
      <ol class="work-index timeline" style="--works:${ordered.length}" aria-label="按发表年份排列的代表作">
        ${ordered.map((w,i)=>{
          const k=w.work_id,m=methods[k],rows=ofWork(k);
          return `<li style="--row:${i+1};--ink-tone:${workColor(k)}">
            <a href="#works/${esc(k)}" class="specimen-link" aria-label="${esc(k)} ${esc(m.name)} · ${w.year} 年 · ${esc(w.title)}" aria-describedby="desc-${esc(k)}">
              <span class="year-link"><i></i><time datetime="${w.year}">${w.year}</time></span>
              ${methodMark(k)}
              <span class="mark-label">
                <span class="mark-meta">${esc(k)}　/　${esc(m.venue)}</span>
                <strong lang="en">${esc(m.name)}</strong>
                <span class="mark-sub">${esc(m.topic)} ${icon("up",14)}</span>
              </span>
              <span class="unfurl" id="desc-${esc(k)}">
                <span class="mark-meta">${esc(k)}　/　${esc(m.venue)}　·　${w.year}</span>
                <b lang="en">${esc(w.title)}</b>
                <em lang="en">${m.author?esc(m.author)+" et al.":""}</em>
                <span class="mark-data">${rows.length} 篇施引样本　·　${rows.filter(positive).length} 篇正向</span>
                <span class="access">查看详细分析 ${icon("right",14)}</span>
              </span>
            </a>
          </li>`;
        }).join("")}
      </ol>
    </div>
    <footer class="plate-foot"><span>代表作索引</span><span class="usage">悬停预览　/　点击查看分析</span><span class="touch-usage">轻触图示查看分析</span></footer>
  </section>`;
}
function works(id){
  const w=W.find(x=>x.work_id===id);
  if(!w)return portfolio();
  const k=w.work_id,m=methods[k];
  const section=$(`[data-work-heading="${CSS.escape(k)}"]`,report);
  let prose="";
  for(let el=section?.nextElementSibling;el&&!el.dataset.workHeading;el=el.nextElementSibling)prose+=el.outerHTML;
  return title("代表作分析","SELECTED WORKS",`<a href="#works" class="quiet end">${icon("back",15)} 返回图谱</a>`)+workTabs(k,"works")+`
  <section class="sheet block book rise">
  <div class="book-lead">${methodMark(k)}
    <div><div class="label"><b>${esc(k)}</b> ${w.year}　/　${esc(m.venue)}</div>
    <h2 lang="en">${esc(w.title)}</h2>
    <span class="muted" lang="en">${m.author?esc(m.author)+" et al.":""}</span>
    <p class="book-summary"><b>${esc(m.name)}</b>　${esc(m.idea)}</p>
    </div>
  </div>
  <p>${esc(w.selection_rationale)}</p>
  <div class="anchors"><div><small>核心方法</small>${esc(w.core_method_anchors.join(" · "))}</div>
  <div><small>资源匹配线索</small>${esc(w.resource_anchors.join(" · ")||"未标注")}</div></div>
  <div class="status">${m.ref?link(m.ref,"原文"):""}${w.doi?link("https://doi.org/"+w.doi,"论文 DOI"):""}${more("evidence/?w="+k,`查看 ${ofWork(k).length} 篇样本`)}</div></section>
  <div class="pair"><section class="sheet block">${head("核查覆盖",k)}${funnel(k)}</section>
  <section class="sheet block">${head("引用性质",k)}${ring(ofWork(k),k)}</section></div>
  <article class="sheet block prose">${prose}</article>`;
}
const glossary={...C};
function clean(s){
  return esc(s).replace(/扩读复核后由 (\w+) 修正为 \1。/g,"扩读复核后仍为 $1。").replace(/[A-Za-z_]+/g,k=>glossary[k]||k);
}
function trace(t){
  return `<div class="event"><div class="code">${esc(t.trigger_label)}</div><small class="mono">${esc(t.trace_id)}</small>
  <p><b>信息缺口</b> ${clean(t.observed_gap)}</p><p><b>核查动作</b> ${clean(t.action_taken)}</p>
  <p><b>核查结果</b> ${clean(t.action_result)}</p><div class="note"><b>缺少这项材料</b>　${clean(t.conclusion_delta)}</div></div>`;
}
function source(r){
  const v=r.version_read;
  return `<h3>实际阅读版本</h3><p>${esc(v.tier_label)}　${link(v.read_url,v.version_label||"未读取全文")}</p>
    <h3>施引作者</h3><p lang="en">${r.authors.map(a=>esc(a.name)).join(", ")||"未提供"}</p>
    <h3>团队核验</h3>${r.notable_authors.map(a=>`<div class="event"><b>${esc(a.display_team_name)}</b>　${esc(a.role_label)}<br>${esc(a.affiliation)}<p>${esc(a.honor_title)} · ${link(a.verification_url,a.source_label)}</p><small>${esc(a.verification_snippet)}</small></div>`).join("")||"没有符合核验条件的作者记录。"}
    <h3>合并版本</h3>${r.merged_versions.map(v=>`<p>${link(v.url,v.source_label)}　${esc(v.detail_label)}</p>`).join("")||"未记录其他版本"}`;
}
function paragraphs(r){
  const para=p=>`<div class="quote"><small>§ ${p.para_idx}　${esc(p.section_title)}　${p.is_expanded_anchor?"扩读命中":p.is_target?"引文原段":"邻接上下文"}</small><p lang="en">${p.highlight_html}</p></div>`;
  const windows=r.contexts.map(c=>{
    const hit=c.paragraphs.filter(p=>p.is_target);
    const next=c.paragraphs.filter(p=>!p.is_target&&hit.some(h=>h.para_idx+1===p.para_idx)&&r.has_t2_expansion);
    const extra=c.paragraphs.filter(p=>!p.is_target&&!next.includes(p));
    return c.paragraphs.filter(p=>!extra.includes(p)).map(para).join("")+
    c.fallback_quotes.map(f=>`<div class="quote"><small>${esc(f.location_label)}</small><p lang="en">${f.quote_html}</p></div>`).join("")+
    (extra.length?`<details><summary>展开其余上下文 · ${extra.length} 段</summary>${extra.map(para).join("")}</details>`:"");
  }).join("");
  return windows||`<div class="note">${r.has_fulltext?"未提取到可定位的原文短引。":"未取得公开全文，系统停止推断，未将该文计入正向影响。"}</div>`;
}
function detail(r,tab="quote"){
  const v=r.version_read, a=checked.get(pid(r));
  const labels={quote:"原文证据",trace:`决策轨迹 ${r.traces.length}`,source:"来源与作者"};
  return `<div class="read-head"><div class="chips"><b class="code">${esc(pid(r))}</b>${badge(r)}<span>${r.independence}</span><span>${positive(r)?"计入正向":"未计入正向"}</span></div>
    <h2 lang="en">${esc(r.citing_title)}</h2>
    <div class="muted">${r.citing_year}　${esc(r.citing_venue)}　${link(v.read_url,v.tier_label)}</div>
    <div class="note"><b>系统判断</b>　${esc(r.decision_rationale)}${r.overlap.length?`<br>重叠作者　${esc(r.overlap.join(", "))}`:""}</div>
    ${a?`<details class="review ${disputed(r)?"conflict":""}" ${disputed(r)?"open":""}><summary>${disputed(r)?"人工分类有分歧":"人工复核一致"} · ${C[a.human_gold_category]}</summary><p>${esc(a.audit_notes)}</p></details>`:""}</div>
    <div class="tabs">${Object.entries(labels).map(([k,t])=>`<button data-tab="${esc(k)}" aria-pressed="${tab===k}">${t}</button>`).join("")}</div>
    <div class="read-body">${tab==="source"?source(r):tab==="trace"?(r.traces.map(trace).join("")||"本条记录未触发额外核查动作。"):paragraphs(r)}</div>`;
}
const types=[["","全部性质"],["positive","所有正向影响"],["independent","独立第三方正向"],["full","已获取全文"],...(review?[["diff","人工复核有分歧"]]:[]),...Object.entries(C)];
const searchText=r=>[pid(r),r.citing_title,r.citing_venue,r.decision_rationale,...r.authors.map(a=>a.name),...r.notable_authors.map(a=>a.name),...r.mentions.map(m=>m.verbatim_quote)].join(" ").toLowerCase();
const texts=R.map(searchText);
function evidence(id,q){
  return `<div class="toolbar"><label class="local">${icon("find")}<input type="search" id="term" placeholder="证据编号、标题、作者或原句" aria-label="在证据中搜索" value="${esc(q.get("q"))}"></label>
  <select id="work" aria-label="代表作">${opts([["","全部代表作"],...W.map(w=>[w.work_id,w.work_id+" · "+workName(w.work_id)])],q.get("w"))}</select>
  <select id="type" aria-label="引用性质">${opts(types,q.get("type"))}</select>
  <select id="by" aria-label="独立性">${opts([["","全部来源"],["solo","独立第三方"],["team","含目标学者或合作团队"],["pending","待核验"]],q.get("by"))}</select>
  <select id="tier" aria-label="全文层级">${opts([["","全文层级"],["L1","L1 公开网页"],["L2","L2 正式版"],["L3","L3 预印本回退"],["L4","L4 缺失"]],q.get("tier"))}</select>
  <button id="reset" class="quiet">重置</button></div>
  <section class="reader"><div class="catalog sheet"><div class="counter" aria-live="polite"></div><div id="hits"></div></div><article class="sheet" id="reading"></article></section>`;
}
let active="", currentTab="quote", displayed=[];
function showRecord(id,tab="quote",jump=false){
  const r=rec.get(id);
  active=id;currentTab=tab;
  const view=$("#reading");
  view.innerHTML=r?detail(r,tab):`<div class="empty">没有匹配的证据。<button class="quiet" data-clear>清空筛选</button></div>`;
  view.scrollTop=0;
  $$(".result").forEach(el=>el.setAttribute("aria-current",String(id===el.dataset.pick)));
  if(jump&&matchMedia("(max-width: 850px)").matches)view.scrollIntoView({block:"start"});
}
function filterList(id,tab){
  const query=$("#term").value.trim().toLowerCase(), work=$("#work").value, by=$("#by").value, tier=$("#tier").value, type=$("#type").value;
  const test={positive,independent:r=>positive(r)&&independent(r),full:r=>r.has_fulltext,diff:disputed}[type];
  displayed=R.filter((r,i)=>(!query||texts[i].includes(query))&&(!work||r.target_work_id===work)&&
    (!tier||tier===r.version_read.tier_short)&&(!by||(by==="solo"?independent(r):by==="team"?r.overlap.length:r.independence==="待核验"))&&
    (!type||(test?test(r):r.citation_category===type)));
  $(".counter").innerHTML=`<b>证据目录</b><span class="mono">${displayed.length} / ${R.length}</span>`;
  $("#hits").innerHTML=displayed.map(r=>`<button class="result" data-pick="${esc(pid(r))}"><span><b class="code">${esc(pid(r))}</b>${badge(r)}${disputed(r)?'<i>分歧</i>':""}</span><strong lang="en">${esc(r.citing_title)}</strong><small>${r.citing_year}　·　${r.independence}　·　${r.version_read.tier_short}</small></button>`).join("");
  showRecord(displayed.some(r=>pid(r)===id)?id:displayed[0]?.evidence_id,tab);
  const hit=$(".result[aria-current=true]");
  if(hit)$("#hits").scrollTop=hit.offsetTop-$("#hits").clientHeight/3;
}
function saveFilter(){
  const p=new URLSearchParams();
  for(const [key,sel] of Object.entries({q:"#term",w:"#work",by:"#by",tier:"#tier",type:"#type"})){
    const value=$(sel).value;
    if(value)p.set(key,value);
  }
  if(currentTab!=="quote")p.set("tab",currentTab);
  history.replaceState(null,"","#evidence/"+(active||"")+(p.size?"?"+p:""));
}

function graph(id,q){
  const all=id==="all", work=W.find(w=>w.work_id===q.get("w"))?.work_id||"";
  const html=W.filter(w=>!work||w.work_id===work).map(w=>{
    const rows=ofWork(w.work_id).filter(r=>r.notable_authors.length&&(all||positive(r)));
    if(!rows.length)return `<div class="nothing">${esc(w.work_id)}　当前范围无已核验团队</div>`;
    const teams=new Map();
    for(const r of rows)for(const a of r.notable_authors){
      if(!teams.has(a.name))teams.set(a.name,{a,ids:[]});
      teams.get(a.name).ids.push(pid(r));
    }
    const list=Array.from(teams.values()),h=Math.max(list.length*50,rows.length*54);
    const curve=(l,r,y,z,ids)=>`<path pathLength="260" d="M${l} ${y} C${l+6} ${y} ${r-6} ${z} ${r} ${z}" data-ids="${esc(ids.join(" "))}" vector-effect="non-scaling-stroke"/>`;
    const mid=i=>h*(i+.5)/rows.length, end=i=>h*(i+.5)/list.length;
    return `<div class="tree" style="height:${h}px">
      <svg viewBox="0 0 100 ${h}" preserveAspectRatio="none" aria-hidden="true">${rows.map((r,i)=>curve(20,33,h/2,mid(i),[pid(r)])+list.map((t,j)=>t.ids.includes(pid(r))?curve(55,69,mid(i),end(j),[pid(r)]):"").join("")).join("")}</svg>
      <a class="root" href="#works/${esc(w.work_id)}">${esc(w.work_id)}　${esc(workName(w.work_id))}</a>
      ${rows.map((r,i)=>`<a class="twig" style="top:${mid(i)}px" data-ids="${esc(pid(r))}" href="#evidence/${esc(pid(r))}" title="${esc(r.citing_title)}"><b>${esc(pid(r))}</b>${badge(r)}</a>`).join("")}
      ${list.map(({a,ids},i)=>`<a class="leaf" style="top:${end(i)}px" data-ids="${esc(ids.join(" "))}" href="#evidence/${esc(ids[0])}?w=${esc(w.work_id)}&q=${encodeURIComponent(a.name)}&tab=source${all?"":"&type=positive"}" title="${esc(a.display_team_name)} · ${a.source_label}">${esc(a.display_team_name)} <small>${a.verification_source_type==="static_fellow_snapshot"?"会士":a.verification_source_type==="official_homepage"?"主页":"指标"} · ${ids.length}</small></a>`).join("")}
    </div>`;
  }).join("");
  return title("团队关系","CITATION NETWORK",more("graph/"+(all?"all":"focus")+"?w="+work,"放射图"))+`<div class="toolbar">
    <div class="tabs"><a href="#graph/list-focus?w=${esc(work)}" aria-current="${!all}">正向证据</a><a href="#graph/list?w=${esc(work)}" aria-current="${all}">全部团队</a></div>
    <select id="gwork" aria-label="选择代表作">${opts([["","全部代表作"],...W.map(w=>[w.work_id,w.work_id])],work)}</select></div>
    <p class="muted">仅展示命中身份核验的团队，同一代表作内合并同名节点。点击团队可以查看作者顺位和核验来源。</p>
    <section class="sheet block scroller"><div class="forest"><div class="key"><b>代表作</b><b>施引论文与分类</b><b>已核验团队与关联篇数</b></div>${html}</div></section>`;
}
function decisions(id){
  const codes=[...new Set(T.map(t=>t.trigger_label))].sort();
  const code=c=>c.slice(0,2);
  const which=codes.find(c=>code(c)===id)||codes[1]||codes[0];
  if(!which)return title("决策轨迹","DECISION LOG")+"<p>暂无决策轨迹。</p>";
  const rows=c=>T.filter(t=>t.trigger_label===c);
  return title("决策轨迹","DECISION LOG")+`<div class="log"><nav class="sheet">
    <div class="counter">触发类型 <b>${T.length} 次</b></div>
    ${codes.map(c=>`<a href="#decisions/${code(c)}" aria-current="${c===which}"><b>${code(c)}</b>${esc(c.slice(5))}<span>${rows(c).length}</span></a>`).join("")}</nav>
    <article class="sheet block">${head(esc(which.slice(5)),code(which),`<small class="end">${rows(which).length} 次</small>`)}
    ${rows(which).map((t,i)=>{
      const r=R.find(x=>x.citing_work_id===t.citing_work_id);
      return `<details ${i?"":"open"}><summary><b class="code">${esc(r?pid(r):t.target_work_id)}</b> ${esc(r?r.citing_title:"目标学者身份核对")}<small>${esc(t.trace_id)}</small></summary>${trace(t)}${r?more("evidence/"+pid(r),"回查原文"):""}</details>`;
    }).join("")}</article></div>`;
}
function evaluation(){
  const fields={accuracy_7class:"七类准确率",macro_f1_7class:"宏平均 F1",positive_precision:"正向查准率",positive_recall:"正向查全率",positive_f1:"正向 F1",resource_separation_f1:"资源切分 F1",verbatim_quote_grounding_rate:"原文回查率",restraint_compliance_rate:"克制合规率"};
  const errs=(review?.items||[]).filter(a=>!a.category_match);
  return title("评测与复核","VALIDATION")+`${review?`<section class="sheet block">
  ${head("人工复核","01")}<div class="audit-summary"><b>${pct(review.exact_accuracy)}</b><span>${review.sampled_count} 条分层样本中，${review.exact_category_matches} 条与系统分类一致。<br>规则审计只检查输出规范，分类正确性由人工独立复核。</span></div>
  <div class="audit-strip">${review.items.map(a=>`<a class="${a.category_match?"":"fault"}" href="#evidence/${esc(a.evidence_id)}" title="${esc(a.evidence_id)} · ${a.category_match?"一致":"分歧"}" aria-label="${esc(a.evidence_id)}"></a>`).join("")}</div>
  </section><section class="sheet block">${head("分类分歧","02",more("evidence/?type=diff",`查看 ${errs.length} 条原文`))}
  <div class="scroller"><table><thead><tr><th>证据</th><th>系统判定</th><th>人工判定</th><th>人工复核依据</th></tr></thead><tbody>
  ${errs.map(a=>`<tr><td>${ev(a.evidence_id)}</td><td>${C[a.system_category]}</td><td>${C[a.human_gold_category]}</td><td>${esc(a.audit_notes)}</td></tr>`).join("")}
  </tbody></table></div></section>`:""}
  ${bench?`<section class="sheet block">${head("消融对照","03")}
  <p>各组按表头所列样本量计算，分母见下方说明。</p>
  <div class="scroller"><table class="bench"><thead><tr><th>指标</th>${bench.systems.map(s=>`<th>${esc(s.system_label_zh)}<br><small>n = ${s.evaluated_count}</small></th>`).join("")}</tr></thead><tbody>
  ${Object.entries(fields).map(([k,v])=>`<tr><td>${v}</td>${bench.systems.map(s=>`<td>${pct(s[k])}</td>`).join("")}</tr>`).join("")}</tbody></table></div>
  <details><summary>查看样本数和指标分母</summary>${bench.systems.map(s=>`<h3>${esc(s.system_label_zh)}</h3><p>${esc(s.notes)}</p>`).join("")}</details></section>`:""}`;
}
function ecosystem(){
  if(!eco)return "";
  return title("开源生态","OPEN SOURCE")+`<section class="sheet block">${head("项目与数据集","01")}
    <div class="note">平台数据采集于 ${esc(eco.generated_at.slice(0,10))}，独立于论文核查结果。收藏、派生和下载均不计入学术影响。</div>
    <div class="scroller"><table><thead><tr><th>开源成果</th><th>平台</th><th>关联论文</th><th>收藏 / 派生</th><th>近 30 天下载 / 赞</th><th>下游模型</th></tr></thead>
    <tbody>${eco.artifacts.map(a=>`<tr><td>${link(a.url,a.name)}<small>${esc(a.repo_id)}</small></td><td>${a.platform==="github"?"GitHub":a.platform.endsWith("dataset")?"Hugging Face 数据集":"Hugging Face 模型"}</td><td>${a.linked_work_id?more("works/"+a.linked_work_id,a.linked_work_id):"独立成果"}</td><td>${fmt(a.stars)} / ${fmt(a.forks)}</td><td>${fmt(a.downloads_30d)} / ${fmt(a.likes)}</td><td>${fmt(a.downstream_model_count)}</td></tr>`).join("")}</tbody></table></div>
    ${eco.artifacts.map(a=>`<details><summary>${esc(a.name)} · ${a.fetch_status==="ok"?"已取得":"未取得"} <small>${esc(a.last_updated?.slice(0,10))}</small></summary><p>${esc(a.scholar_role_note)}　${esc(a.note)}</p><p>许可证　${esc(a.license_name||"未提供")}</p>${a.downstream_examples?.length?`<p>下游示例　${esc(a.downstream_examples.join(" · "))}</p>`:""}</details>`).join("")}
    </section>`;
}
function reportView(){
  return title("完整报告","RESEARCH REPORT",`<button data-print class="quiet">${icon("print")} 打印报告</button>`)+`
  <article class="sheet block prose"><h2>${esc(S.name_zh)}的正向学术影响核查</h2>
  <p class="muted">${esc(generated_at.slice(0,10))}　·　核查报告正文${review?'　·　分类分歧见<a class="ext" href="#evaluation">人工复核</a>':""}</p>
  ${ $("#coverage").innerHTML }
  ${$("#report-text").innerHTML}</article>
  <section class="sheet block">${head("完整证据目录",R.length)}<div class="scroller"><table><thead><tr><th>证据</th><th>施引论文</th><th>年份</th><th>系统分类</th><th>来源</th><th>全文</th><th>人工复核</th></tr></thead>
  <tbody>${R.map(r=>`<tr><td>${ev(pid(r))}</td><td lang="en">${esc(r.citing_title)}</td><td>${r.citing_year}</td><td>${r.category_label}</td><td>${r.independence}</td><td>${r.version_read.tier_short}</td><td>${disputed(r)?"有分歧":checked.has(pid(r))?"一致":"未抽样"}</td></tr>`).join("")}</tbody></table></div></section>`;
}

let caseIdx=0,previous="#overview",route="",key="",params=new URLSearchParams();
function presentation(id,printing=false){
  const before=caseIdx;
  caseIdx=Math.max(0,cases.findIndex(c=>c[0]===id));
  const [eid,t,desc]=cases[caseIdx],r=rec.get(eid);
  const snap=checked.get(eid);
  const order=hasTrace(r,"T6")?["T6"]:r.has_t5_downgrade?["T5"]:["T2","T3","T4"];
  const action=order.map(code=>r.traces.find(t=>t.trigger_code.startsWith(code+"_"))).find(Boolean)
    ||r.traces.find(t=>t.citing_work_id===r.citing_work_id);
  const expanded=r.mentions.filter(m=>m.was_expanded);
  const boundary=r.has_t5_downgrade?r.mentions.filter(m=>/\b(test sets?|datasets?|we compare|baselines?)\b/i.test(m.verbatim_quote)):[];
  const evidence=boundary.length?boundary:expanded.length?expanded:r.mentions;
  const quotes=evidence.map(m=>`<div class="fragment" lang="en"><b>${esc(m.location_label)}</b>
    ${esc(m.section_title)}<br><mark>${esc(m.verbatim_quote)}</mark></div>`).join("");
  const next=r.contexts.flatMap(c=>c.paragraphs).find(p=>p.para_idx===evidence[0]?.para_idx+1&&!p.is_target);
  const context=r.has_t2_expansion&&next&&!expanded.length&&positive(r)?
    `<details open><summary>邻接上下文 · 第 ${next.para_idx} 段</summary><p lang="en">${esc(next.text)}</p></details>`:"";
  const team=r.notable_authors.map(a=>link(a.verification_url,a.display_team_name)+" · "+a.role_label+" · "+a.source_label).join("　");
  const otherActions=r.traces.filter(t=>t!==action&&t.citing_work_id===r.citing_work_id);
  const decision=action?`<strong class="code">${esc(action.trigger_label)} · ${esc(action.trace_id)}</strong>
    <p>${clean(action.observed_gap)}</p><p>${clean(action.action_taken)}</p><p>${clean(action.action_result)}</p>
    ${otherActions.map(t=>`<details ${printing?"open":""}><summary>${esc(t.trigger_label)}</summary>${trace(t)}</details>`).join("")}`:"本条记录未附加决策轨迹。";
  const q=(n,h,body)=>`<article class="qa" style="--slot:${n}"><h2><span>0${n}</span>${h}</h2>${body}</article>`;
  return `<section class="stage" id="${printing?"print-"+esc(eid):"defense-case"}">
  <div class="stagebar" style="--from:${(before+1)/cases.length};--progress:${(caseIdx+1)/cases.length}"><a href="${esc(previous)}" class="quiet">${icon("back")} 返回工作台</a><span class="eyeline">CITEPROBE　 /　 CASE STUDY</span>
  <div class="end tabs">${cases.map(([k])=>`<a href="#defense-case/${esc(k)}" aria-current="${k===eid}">${esc(k)}</a>`).join("")}</div>
  <button data-motion class="iconbtn" title="切换动效" aria-label="切换动效">${icon(moving?"pause":"playon")}</button>
  ${document.fullscreenEnabled?`<button id="full" class="iconbtn" aria-label="切换全屏" title="切换全屏">${icon("expand")}</button>`:""}</div>
  <div class="scene"><div class="sceneart"></div><div class="label"><b>${esc(eid)}</b> ${desc}</div>
  <h1>${t}</h1><div class="chips">${badge(r)}<span>${r.independence}</span><span>${!snap?"未人工复核":snap.category_match?"人工复核一致":"人工复核有分歧"}</span></div></div>
  <div class="story">
    ${q(1,"判断依据所在",`<h3 lang="en">${esc(r.citing_title)}</h3><p>${r.citing_year}　${esc(r.citing_venue)}　${link(r.version_read.read_url,r.version_read.tier_short+" 原文")}</p>${team?`<p>${team}</p>`:""}<div class="steps">${[...new Set(r.traces.map(t=>t.trigger_label))].map(s=>`<i>${s}</i>`).join("")}</div>`)}
    ${q(2,"原文支撑理由",quotes+context+`<p>${esc(r.decision_rationale)}</p>`)}
    ${q(3,"下一步动作的决策依据",decision)}
    ${q(4,"缺少该材料时结论如何调整",`<p>${action?clean(action.conclusion_delta):"缺少原文时，保留未知，不推断正向影响。"}</p>
      ${snap?`<small>${snap.category_match?"人工复核":"分歧说明"}　${esc(snap.audit_notes)}</small>`:""}`)}
  </div>
  <div class="stagefoot">${more("evidence/"+eid,"查阅完整证据")}<span class="mono">0${caseIdx+1} / 0${cases.length}</span>
  <a class="quiet" href="#defense-case/${cases[(caseIdx+cases.length-1)%cases.length][0]}">${icon("back")} 上一例</a>
  <a class="primary" href="#defense-case/${cases[(caseIdx+1)%cases.length][0]}">下一例 ${icon("right")}</a></div></section>`;
}

// A field of fine trajectories over the botanical plate. Only the data points move.
let frame=0, disposeField=()=>{};
function startField(){
  disposeField();
  const canvas=$("#field");
  if(!canvas)return;
  const ctx=canvas.getContext("2d");
  let w,h,visible=true,px=0,py=0,x=0,y=0;
  const host=canvas.parentElement;
  const resize=new ResizeObserver(()=>{
    w=canvas.clientWidth;h=canvas.clientHeight;
    const d=Math.min(window.devicePixelRatio,2);
    canvas.width=w*d;canvas.height=h*d;ctx.setTransform(d,0,0,d,0,0);
    draw(performance.now());
  });
  const observer=new IntersectionObserver(([entry])=>{visible=entry.isIntersecting;draw(performance.now())});
  function draw(now){
    cancelAnimationFrame(frame);
    if(!w||!visible)return;
    ctx.clearRect(0,0,w,h);
    const t=moving?now/1000:0;
    x+=(px-x)*.055;y+=(py-y)*.055;
    const cx=.67*w+(moving?x:0),cy=h*.52+(moving?y:0);
    ctx.save();ctx.translate(cx,cy);
    for(let j=0;j<3;j++){
      const radius=(.46+j*.23)*h;
      ctx.save();
      ctx.rotate(t*(j%2?.08:-.046)+j*1.71);
      ctx.strokeStyle=j===1?"#fcfffee0":"#06493762";
      ctx.lineWidth=.8;
      ctx.beginPath();ctx.arc(0,0,radius,0,Math.PI*(j===1?1.63:.81));ctx.stroke();
      for(let i=0;i<28;i++){
        ctx.rotate(.047);
        ctx.beginPath();ctx.moveTo(radius,0);ctx.lineTo(radius+(i%4?3:7),0);ctx.stroke();
      }
      ctx.rotate(-1.316);
      ctx.fillStyle=j===1?"#f7ae3d":"#fff";
      ctx.fillRect(radius-3,-3,6,6);
      ctx.restore();
    }
    ctx.restore();

    // Four reference trajectories share a source before separating into the leaf.
    if(w>320){
      const point=(u,j)=>{
        const wave=Math.sin(t*.55+j*.22+u*5)*.041;
        return [w*(.015+.73*u),h*(1.04-.37*u+(.08+j*.011)*Math.sin(2*Math.PI*u-1.0)+wave+(j-1.5)*.15*u*u)+y*u];
      };
      for(let j=0;j<4;j++){
        ctx.beginPath();
        for(let k=0;k<=72;k++)ctx.lineTo(...point(k/72,j));
        ctx.strokeStyle=j%2?"#1e755566":"#3e795f69";ctx.lineWidth=.8;ctx.stroke();
        const phase=(t*.094+j*.245)%1;
        ctx.globalAlpha=Math.sin(phase*Math.PI);
        ctx.beginPath();
        for(let k=0;k<=12;k++)ctx.lineTo(...point(Math.max(0,phase-k*.006),j));
        ctx.strokeStyle="#faffd4";ctx.lineWidth=1.5;ctx.stroke();
        const [xx,yy]=point(phase,j);
        ctx.fillStyle=j===2?"#de9336":"#107459";ctx.fillRect(xx-2,yy-2,4,4);
        ctx.globalAlpha=1;
      }
    }

    // Independent seed particles, damped pointer response and gentle vertical drift.
    for(let i=0;i<37;i++){
      const a=(i*29.69+t*(2+i%4))%(h+24), u=(.15+((i*71)%100)*.0084)*w;
      const size=1.1+i%3*.85;
      ctx.fillStyle=i%9===0?"#155746":"#fff";
      ctx.globalAlpha=Math.sin(a/(h+24)*Math.PI)*.92;
      ctx.beginPath();ctx.arc(u+Math.sin(t*.54+i)*11+x*.6,h+12-a+y*.35,size,0,Math.PI*2);ctx.fill();
    }
    ctx.globalAlpha=1;
    if(moving)frame=requestAnimationFrame(draw);
  }
  host.onpointermove=e=>{const b=host.getBoundingClientRect();px=((e.clientX-b.x)/b.width-.5)*27;py=((e.clientY-b.y)/b.height-.5)*17};
  host.onpointerleave=()=>{px=py=0};
  resize.observe(canvas);observer.observe(canvas);
  disposeField=()=>{visible=false;cancelAnimationFrame(frame);observer.disconnect();resize.disconnect();host.onpointermove=host.onpointerleave=null};
}
let moving=!media.matches, timer=0, skyFrame=0, keyboard=false;

// The projected ribbon changes curvature with a low frequency torsion wave.
const ribbon=$("#ribbon"), pen=ribbon.getContext("2d");
let waveFrame=0, lastWave=-100, waveVisible=false;
function drawRibbon(time){
  cancelAnimationFrame(waveFrame);
  if(!waveVisible)return;
  if(moving)waveFrame=requestAnimationFrame(drawRibbon);
  if(moving&&time-lastWave<40)return;
  lastWave=time;
  const t=moving?time*.00046:0;
  pen.clearRect(0,0,540,210);
  for(let i=0;i<26;i++){
    const z=(i-12.5)/12.5;
    pen.beginPath();
    for(let j=0;j<=100;j++){
      const u=j*.01;
      const twist=4.2*u+.65*Math.sin(t+u*2.6)-.6;
      const y=106+46*Math.sin(5.4*u+.7*Math.sin(t)-.8)+z*50*Math.sin(twist);
      const depth=1+z*.14*Math.cos(twist);
      pen.lineTo(270+325*(2*u-1)*depth,y/depth);
    }
    pen.lineWidth=i%5===0?1.3:.75;
    pen.strokeStyle=i===0||i===25?"#d4f4eead":"#b2ded580";
    pen.stroke();
  }
}
const waveObserver=new IntersectionObserver(([entry])=>{
  waveVisible=entry.isIntersecting;
  drawRibbon(performance.now());
});
waveObserver.observe(ribbon);

function endIntro(){
  cancelAnimationFrame(skyFrame);clearTimeout(timer);
  document.body.classList.remove("boot");$("#intro").hidden=true;
  $("#sky").width=1;$("#sky").height=1;
}
function setMotion(value){
  moving=value;document.body.classList.toggle("still",!value);
  const btn=$("#motion");
  btn.title=value?"暂停动效":"开启动效";
  btn.setAttribute("aria-label",btn.title);btn.setAttribute("aria-pressed",String(value));
  btn.innerHTML=icon(value?"pause":"playon");
  if($("[data-motion]"))$("[data-motion]").innerHTML=btn.innerHTML;
  $("#replay").disabled=!value;
  if(!value)endIntro();
  network?.refresh();
  drawRibbon(performance.now());
  startField();
}

function intro(){
  if(!moving)return;
  endIntro();
  const curtain=$("#intro"),canvas=$("#sky"),ctx=canvas.getContext("2d",{alpha:true});
  document.body.classList.add("boot");curtain.hidden=false;
  const born=performance.now(),tau=Math.PI*2;
  let width,height,seed=72;
  const random=()=>((seed=(Math.imul(seed,1664525)+1013904223)>>>0)/4294967296);
  const clamp=t=>Math.min(1,Math.max(0,t));
  const ease=t=>{const q=clamp(t);return q*q*(3-2*q)};
  // Each point retains a position on a twisting sheet in perspective.
  const count=Math.min(22200,Math.max(5600,Math.round(innerWidth*innerHeight/59)));
  const dust=Array.from({length:count},(_,i)=>{
    const u=random(),v=random()-.5;
    const bloom=(random()+random()+random()-1.5)*(i%5?.062:.47);
    return [u,v,bloom,random()*tau,i%11===0?1:0];
  });
  const glow=document.createElement("canvas");
  glow.width=glow.height=48;
  const pen=glow.getContext("2d"),light=pen.createRadialGradient(24,24,0,24,24,24);
  light.addColorStop(0,"#ffffff");light.addColorStop(.16,"#fffef2");
  light.addColorStop(.29,"#fafff8bb");light.addColorStop(.48,"#ccfbe92c");light.addColorStop(1,"#dcfff000");
  pen.fillStyle=light;pen.fillRect(0,0,48,48);
  // Local sky coordinates, relative brightness and the beat when each star lights up.
  const jade="#adf1dc",gold="#ffe3a8";
  const constellations=[
    { // Big Dipper: the handle leads into the two sides of the bowl.
      at:[.19,.31],narrow:[.27,.235],tilt:.12,delay:.22,color:jade,
      stars:[[-.154,-.024,.82,0],[-.101,-.062,.69,1],[-.049,-.05,.88,2],
        [.011,-.025,.61,3],[.036,.047,.78,4],[.133,.044,.82,5],[.15,-.044,1.12,4]],
      links:[[0,1],[1,2],[2,3],[3,4],[3,6],[4,5],[6,5]]
    },
    { // Cassiopeia: an uneven W, traced from right to left.
      at:[.72,.235],narrow:[.745,.319],tilt:-.26,delay:.48,color:gold,
      stars:[[.123,-.046,.74,0],[.084,.042,.92,1],[.008,-.029,1.04,2],
        [-.052,.052,.72,3],[-.116,-.064,.64,4]],
      links:[[0,1],[1,2],[2,3],[3,4]]
    },
    { // Orion: the three belt stars light first, then shoulders and knees.
      at:[.302,.73],narrow:[.26,.68],tilt:-.12,delay:.72,color:gold,
      stars:[[0,0,.86,0],[-.024,.01,.7,1],[.024,-.01,.72,1],
        [-.08,-.081,1.08,2],[.052,-.092,.78,2],[-.054,.118,.72,3],
        [.072,.089,1.14,3],[-.014,-.127,.51,3]],
      links:[[0,1],[0,2],[1,3],[2,4],[1,5],[2,6],[3,7],[4,7]]
    }
  ];
  // M51: build two trails of dust once, so they turn together without flickering.
  function spiral(u,side){
    const angle=(1-u)*6.25, radius=.115*u*side;
    return [radius*Math.cos(angle),radius*Math.sin(angle)];
  }
  const motes=Array.from({length:840},(_,i)=>{
    const u=random(),[x,y]=spiral(u,i%2?1:-1);
    const scatter=()=>.021*(random()+random()+random()-1.5);
    return [x+scatter(),y+scatter(),u,random()];
  });
  function beacon(x,y,r,alpha){
    ctx.globalAlpha=alpha;
    ctx.drawImage(glow,x-3*r,y-3*r,6*r,6*r);
    ctx.beginPath();ctx.arc(x,y,r,0,tau);ctx.stroke();
    ctx.fillStyle="#fff8dc";
    ctx.beginPath();ctx.arc(x,y,r*.55,0,tau);ctx.fill();
  }
  function paint(time){
    const t=(time-born)/1000;
    if(t>3.94){endIntro();return}
    if(width!==innerWidth||height!==innerHeight){
      width=innerWidth;height=innerHeight;
      const ratio=Math.min(1.6,devicePixelRatio||1);
      canvas.width=Math.round(width*ratio);canvas.height=Math.round(height*ratio);
      ctx.setTransform(ratio,0,0,ratio,0,0);
    }
    const unit=Math.min(width,height),fade=ease((t-1.38)/1.03);
    ctx.clearRect(0,0,width,height);
    ctx.globalCompositeOperation="lighter";
    const turn=.58*t,zoom=1.13-.11*ease(t/1.8)+.1*ease((t-2.95)/.94);
    ctx.fillStyle="#dbf5ec";
    for(let i=0;i<count;i++){
      const [u,v,b,phi,hot]=dust[i];
      const x=u*1.58-.79+t*.049-.085;
      const a=5.5*x-turn+.97*v+.4;
      const fold=Math.sin(a),depth=v*Math.cos(a)+.21*Math.sin(x*7+turn)+b*.4;
      const proj=zoom/(1-.61*depth);
      const y= v*fold*.90+.17*Math.sin(6.7*x-turn)+b+.014*Math.cos(t+phi);
      const px=width*(.5+x*proj),py=height*(.50+y*proj-.21*x);
      if(px<0||px>width||py<0||py>height)continue;
      const r=Math.max(.44,(hot?1.68:.88)*proj*proj*(.92+.33*Math.sin(2.3*t+phi)));
      ctx.globalAlpha=Math.min(.97,(hot?.91:.57)*(.51+.45*Math.sin(phi+t*1.37)**2)*(1-.70*fade)*proj);
      if(r<1.04)ctx.fillRect(px,py,r,r);
      else ctx.drawImage(glow,px-2*r,py-2*r,4*r,4*r);
    }
    const narrow=width<height*.8,span=unit*(narrow ? 1.16 : 1);
    const radius=Math.max(2.9,unit*.0058),lightLevel=1-.32*fade;
    ctx.lineWidth=Math.max(.85,unit*.0013);
    constellations.forEach((shape,i)=>{
      const age=t-shape.delay;
      if(age<=0)return;
      const [x,y]=narrow?shape.narrow:shape.at;
      ctx.save();
      ctx.translate(width*x+unit*.014*Math.sin(t+i),height*y+unit*.018*Math.cos(.91*t+i*2));
      ctx.rotate(shape.tilt+.076*Math.sin(.92*t+2*i));
      ctx.strokeStyle=shape.color;
      const points=shape.stars.map(([x,y,size,beat],j)=>[
        span*(x+.002*Math.sin(t+j)),span*(y+.0025*Math.cos(t+j)),size,age-.168*beat
      ]);
      for(const [a,b] of shape.links){
        const [ax,ay]=points[a],[bx,by,,when]=points[b];
        const progress=ease((when+.168)/.225);
        if(!progress)continue;
        ctx.globalAlpha=lightLevel*.74*progress;
        ctx.beginPath();ctx.moveTo(ax,ay);
        ctx.lineTo(ax+(bx-ax)*progress,ay+(by-ay)*progress);ctx.stroke();
      }
      for(const [x,y,size,when] of points){
        if(when<-.05)continue;
        const intensity=lightLevel*ease((when+.05)/.21)*(.94+.06*Math.sin(when*4));
        beacon(x,y,radius*size,intensity);
      }
      ctx.restore();
    });

    // A moving front traces the spiral arms outwards to the companion galaxy.
    const sweep=ease((t-.85)/1.36);
    if(sweep>0){
      ctx.save();
      ctx.translate(width*(narrow ? .73 : .811)+unit*.014*Math.sin(.72*t),height*(narrow ? .764 : .672)+unit*.016*Math.cos(t));
      ctx.rotate(-.62+.13*t);ctx.scale(1,.84);
      ctx.strokeStyle=jade;ctx.fillStyle="#c4f1e7";
      for(const [x,y,u,weight] of motes){
        if(u>=sweep)continue;
        const r=(.55+weight*1.2)*Math.max(.78,unit/760);
        ctx.globalAlpha=lightLevel*ease((sweep-u)*8)*(.18+.71*weight);
        ctx.fillRect(span*x,span*y,r,r);
      }
      for(const side of [-1,1]){
        ctx.globalAlpha=lightLevel*.55;ctx.beginPath();
        for(let k=0;k<=64;k++){
          const [x,y]=spiral(sweep*k/64,side);
          ctx.lineTo(x*span,y*span);
        }
        ctx.stroke();
        for(const u of (side>0?[.35,.68,1]:[.48,.86])){
          const [x,y]=spiral(u,side);
          beacon(x*span,y*span,radius*(u===1 ? 1 : .55),lightLevel*ease((sweep-u+.09)*11));
        }
      }
      beacon(0,0,radius*1.28,lightLevel*ease(sweep*6));
      ctx.restore();
    }
    skyFrame=requestAnimationFrame(paint);
  }
  paint(born);
  timer=setTimeout(endIntro,4050);
}
function menu(value){
  document.body.classList.toggle("opened",value);
  $("#veil").hidden=!value;
  $("#menubtn").setAttribute("aria-expanded",String(value));
  $("#rail").inert=!value&&matchMedia("(max-width: 940px)").matches;
}
const renderers={overview:()=>overview(),works,evidence,graph:(mode,q)=>mode==="list"||mode==="list-focus"?graph(mode==="list"?"all":"focus",q):graphWorkspace(mode,q),decisions,evaluation,eco:ecosystem,report:reportView,"defense-case":id=>presentation(id)};
function render(){
  const [path,query]=location.hash.slice(1).split("?");
  const [target,id]=path.split("/");
  const last=route;document.body.classList.remove("searching");
  if(last&&last!=="defense-case")previous=last==="evidence"?"#evidence/"+(active||""):"#"+last+(key?"/"+key:"");
  route=Object.hasOwn(renderers,target)?target:"overview";key=id||"";
  if((route==="defense-case"&&!cases.length)||(route==="eco"&&!eco)||(route==="evaluation"&&!review&&!bench))route="overview";
  params=new URLSearchParams(query||"");
  menu(false);endIntro();disposeField();network?.dispose();network=null;
  if(rec.has(params.get("e")))volumeId=params.get("e");
  const stage=route==="defense-case";
  if(!stage&&document.fullscreenElement)document.exitFullscreen().catch(()=>{});
  document.body.classList.toggle("present",stage);
  document.body.classList.toggle("instant",keyboard);
  $$("[data-route]").forEach(a=>a.setAttribute("aria-current",String(route===a.dataset.route)));
  $("#crumb").innerHTML=`<span>学术影响核查</span><i>/</i><b>${pages[route]}</b>`;
  document.title=`${pages[route]} · ${S.name_zh} / CiteProbe`;
  main.className="view-"+route;
  main.innerHTML=renderers[route](key,params);
  if(route==="overview"&&R.length){initRack();updateVolume(rec.get(volumeId))}
  startFlower();
  if(route==="evidence"){
    const tab=params.get("tab");
    filterList(key,["trace","source"].includes(tab)?tab:"quote");
  }
  if(last&&moving&&!keyboard&&route!==last){
    main.animate([{opacity:.42,transform:"translateY(7px)"},{opacity:1,transform:"translateY(0)"}],{duration:280,easing:"cubic-bezier(.16,1,.3,1)"});
  }
  window.scrollTo(0,0);
  if(last)main.focus({preventScroll:true});
  startField();
}
function highlight(el){
  const c=el?.closest("[data-cat]"),box=$(".linked");
  if(box){
    const i=c?.dataset.cat,r=rec.get(c?.dataset.id);
    $$("[data-cat]",box).forEach(a=>a.classList.toggle("dim",!!c&&a.dataset.cat!==i));
    $("#cellinfo").innerHTML=r?`${ev(pid(r))} <b>${r.category_label}</b>　<span class="shortTitle">${esc(r.citing_title)}</span>`:c?`<b>${C[cats[i]]}</b>　${counts(R)[i]} 篇　·　点击分类查看相应证据`:initialInfo();
  }
  if(route==="graph"&&!network){
    const ids=el?.closest("[data-ids]")?.dataset.ids.split(" ");
    $$("[data-ids]").forEach(a=>{
      const yes=ids?.some(id=>a.dataset.ids.split(" ").includes(id));
      a.classList.toggle("dim",!!ids&&!yes);a.classList.toggle("linked-line",!!yes);
    });
  }
}
for(const event of ["pointerover","focusin"])main.addEventListener(event,e=>highlight(e.target));
for(const event of ["pointerleave","focusout"])main.addEventListener(event,()=>highlight());
document.addEventListener("pointerdown",()=>keyboard=false);
document.addEventListener("keydown",e=>{
  keyboard=true;
  if(!$("#intro").hidden){endIntro();if(e.key==="Escape")return}
  if(e.key==="Escape"){
    if(document.body.classList.contains("opened")){menu(false);$("#menubtn").focus()}
    else if(document.body.classList.contains("searching"))document.body.classList.remove("searching");
    else if(route==="defense-case"&&!document.fullscreenElement)location.hash=previous;
    return;
  }
  if(e.target.closest("input,select,textarea")||e.ctrlKey||e.metaKey||e.altKey)return;

  if(route==="overview"&&R.length&&!document.body.classList.contains("opened")){
    if(["ArrowRight","ArrowLeft","ArrowUp","ArrowDown"].includes(e.key)){
      if(e.target.closest("a,button")&&!e.target.closest(".volume-desk"))return;
      e.preventDefault();stepVolume(["ArrowRight","ArrowDown"].includes(e.key)?1:-1,["ArrowUp","ArrowDown"].includes(e.key));
      return;
    }
    if(e.key==="Enter"&&e.target.matches("main,body")){
      e.preventDefault();location.hash="evidence/"+volumeId;return;
    }
  }

  if(route==="defense-case"){
    if(["ArrowRight","ArrowLeft"].includes(e.key)){
      e.preventDefault();location.hash="defense-case/"+cases[(caseIdx+(e.key==="ArrowRight"?1:cases.length-1))%cases.length][0];
    }
  }else if(e.key==="/"){e.preventDefault();openSearch()}
});
function openSearch(){
  document.body.classList.add("searching");
  $("#query").focus();$("#query").select();
}
$(".skip").onclick=e=>{e.preventDefault();main.focus()};
$("#quick").onsubmit=e=>{
  e.preventDefault();
  const q=$("#query").value.trim();
  if(!$("#query").offsetWidth){openSearch();return}
  document.body.classList.remove("searching");
  location.hash="evidence/?q="+encodeURIComponent(q);
  $("#query").value="";
};
$("#query").onblur=()=>{if(!$("#query").value)document.body.classList.remove("searching")};
$("#menubtn").onclick=()=>menu($("#veil").hidden);
$("#veil").onclick=()=>menu(false);
$("#rail").addEventListener("click",e=>{if(e.target.closest("a,button"))menu(false)});
matchMedia("(max-width: 940px)").addEventListener("change",()=>menu(false));
$("#print").onclick=()=>window.print();
$("#replay").onclick=intro;
$("#intro").onclick=endIntro;
$("#motion").onclick=()=>setMotion(!moving);
media.addEventListener("change",()=>setMotion(!media.matches));
main.addEventListener("input",e=>{
  if(e.target.matches("#term,#work,#type,#by,#tier")){filterList();saveFilter()}
});
main.addEventListener("change",e=>{
  if(e.target.id==="gwork")location.hash="graph/"+(["focus","list","list-focus"].includes(key)?key:"all")+"?w="+e.target.value;
});
main.addEventListener("click",e=>{
  const el=e.target.closest("button,a,circle");
  if(!el)return;
  const d=el.dataset;

  if(d.step){stepVolume(Number(d.step));return}
  if(d.bank){
    const group=ofWork(d.bank),n=ofWork(rec.get(volumeId).target_work_id).indexOf(rec.get(volumeId));
    chooseVolume(pid(group[n]||group[0]));return;
  }
  if(d.index||d.volume){
    if(d.volume===volumeId)location.hash="evidence/"+volumeId;
    else chooseVolume(d.volume||d.index);
    return;
  }
  if(d.team){chooseVolume(volumeId,el.getAttribute("aria-pressed")==="true"?"":d.team);return}
  if(d.netId){chooseVolume(d.netId,$("#net-info [data-team][aria-pressed=true]")?.dataset.team||"");return}

  if(d.pick){showRecord(d.pick,"quote",true);saveFilter()}
  if(d.tab){showRecord(active,d.tab);saveFilter();$(`[data-tab="${d.tab}"]`).focus({preventScroll:true})}
  if(d.eid)location.hash="evidence/"+d.eid;
  if(el.id==="reset"||el.hasAttribute("data-clear")){
    history.replaceState(null,"","#evidence");render();
  }
  if(el.matches("circle[data-cat]"))location.hash=hashFor(cats[d.cat],route==="works"?W.find(w=>w.work_id===key)?.work_id||W[0].work_id:"");
  if(el.hasAttribute("data-print"))window.print();
  if(el.hasAttribute("data-motion"))setMotion(!moving);
  if(el.id==="full"){
    const op=document.fullscreenElement?document.exitFullscreen():document.documentElement.requestFullscreen();
    op.catch(()=>{el.textContent="请用 F11";el.className="quiet"});
  }
});
window.addEventListener("hashchange",render);
window.addEventListener("beforeprint",()=>{
  const current=caseIdx;
  $("#paper").innerHTML=overview(true)+graph("focus",new URLSearchParams())+cases.map(([id])=>presentation(id,true)).join("")+(review||bench?evaluation():"")+ecosystem()+reportView();
  caseIdx=current;
});
window.addEventListener("afterprint",()=>$("#paper").replaceChildren());
setMotion(moving);render();
if(!location.hash)intro();
