const $=id=>document.getElementById(id);
const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const POS=["ALL","QB","RB","WR","TE","DST"];
const SLOTS_NFL=["QB","RB","RB","WR","WR","WR","TE","FLEX","DST"];
const S={pool:[],pos:"ALL",q:"",lock:new Set(),excl:new Set(),exp:{},slot:{},run:null,dg:null,sort:"proj",dir:-1,lus:[],lusDg:null,kicks:[],swap:null};
const val=p=>p.salary?p.proj/(p.salary/1000):0;
// pool columns Floor / Ceiling: header tips, and a sort that keeps players without a number last in both directions
const RTIP={p10:"Floor: a bad night (10th percentile of simulated DK points)",p90:"Ceiling: a great night (90th percentile of simulated DK points)"};
const n1=v=>v==null?"–":Number(v).toFixed(1);
const bySort=(f,dir)=>(a,b)=>{const x=f(a),y=f(b);if(x==null||y==null)return (x==null)-(y==null);
  return (typeof x==="string"?x.localeCompare(y):x-y)*dir};
// red ! = little of the projection came from market data (DST market share is only its INT points, so flag only 0)
const isLowMkt=p=>{const m=p.market_share;return m!=null&&m<(p.position==="DST"?1e-9:0.5)};
// "Leave out low-market players" setting (checkbox id box): red-! players are excluded unless locked
const lowOut=(p,lock,box)=>{const b=$(box);return !!(b&&b.checked)&&isLowMkt(p)&&!lock.has(p.dk_player_id)};
const lowMkt=p=>{if(!isLowMkt(p))return "";const m=p.market_share;
  return ` <span class="lowmkt" title="Low market share: ${Math.round(m*100)}% of the projection from betting markets">!</span>`};
// no book has a prop on him close to kickoff (ADR 0047): never picked unless locked
const noProps=p=>!!p.no_props;
const noPropsChip=p=>noProps(p)?` <span class="inj warn" title="No book has a prop on him this close to kickoff, so he is projected as not playing: 0 points. If a price appears, the next refresh projects him again. Not picked for lineups unless you lock him.">NO PROPS</span>`:"";
// ---- slot locks + locked-lineup board (also used by nba_optimizer.js)
// Fit the locked players into the lineup's slots: slot-locked ones in their slot, the rest wherever they fit
// (own position before FLEX/UTIL). Returns one player (or null) per slot, or null when they fit no lineup.
function fitLocks(slots,players,elig,fixed){
  const out=slots.map(()=>null),free=[];
  for(const p of players){const s=fixed[p.dk_player_id];
    if(!s){free.push(p);continue}
    const k=slots.findIndex((x,i)=>x===s&&!out[i]);if(k<0)return null;out[k]=p}
  const walk=j=>{if(j===free.length)return true;const e=elig(free[j]);
    for(let i=0;i<slots.length;i++)if(!out[i]&&e.includes(slots[i])){out[i]=free[j];if(walk(j+1))return true;out[i]=null}
    return false};
  return walk(0)?out:null;
}
const slotSel=(id,opts,cur)=>opts.length>1?` <select class="slot" data-s="${id}" title="Lock him in this slot (Any = wherever he fits best)"><option value="">Any</option>${opts.map(o=>`<option${o===cur?" selected":""}>${o}</option>`).join("")}</select>`:"";
// el: board element; St: page state (pool, lock, slot); elig(p) -> slots he can play; badge(p) -> position chip html
function lockBoard(el,slots,St,elig,badge,onChange){
  const ps=St.pool.filter(p=>St.lock.has(p.dk_player_id));
  if(!ps.length){el.innerHTML='<div class="mut">No locked players yet. Press Lock in the pool; the box next to it pins him in one slot.</div>';return}
  const fit=fitLocks(slots,ps,elig,St.slot);
  const sal=ps.reduce((a,p)=>a+p.salary,0),pts=ps.reduce((a,p)=>a+p.proj,0),open=slots.length-ps.length,left=50000-sal;
  const row=(s,p)=>p?`<tr><td class="mut">${s}</td><td class="l">${badge(p)} ${esc(p.name)}${St.slot[p.dk_player_id]?"":' <span class="mut" title="Locked in any slot: shown where he fits">(any)</span>'}</td><td class="mut">${esc(p.team)}</td><td>$${p.salary.toLocaleString()}</td><td>${p.proj.toFixed(1)}</td><td><button class="tg" data-u="${p.dk_player_id}" title="Unlock">✕</button></td></tr>`
    :`<tr><td class="mut">${s}</td><td class="l mut">—</td><td></td><td></td><td></td><td></td></tr>`;
  const warn=!fit?`<div class="err">These locks do not fit one lineup (too many for the slots). Unlock someone or change a slot.</div>`
    :left<0?`<div class="err">Locked players are over the $50,000 cap.</div>`:"";
  el.innerHTML=warn+`<table>${fit?slots.map((s,i)=>row(s,fit[i])).join(""):ps.map(p=>row(St.slot[p.dk_player_id]||"?",p)).join("")}</table>`+
    `<div class="mut" style="margin-top:4px">${ps.length}/${slots.length} locked · $${sal.toLocaleString()} used · $${left.toLocaleString()} left`+
    `${open>0?` · $${Math.floor(left/open).toLocaleString()} per open spot`:""} · ${pts.toFixed(1)} pts</div>`;
  el.querySelectorAll("[data-u]").forEach(b=>b.onclick=()=>{const id=+b.dataset.u;St.lock.delete(id);delete St.slot[id];onChange()});
}
const nflSlots=p=>["RB","WR","TE"].includes(p.position)?[p.position,"FLEX"]:[p.position];
const col={name:p=>p.name,position:p=>p.position,team:p=>p.team,salary:p=>p.salary,proj:p=>p.proj,value:val,p10:p=>p.p10,p90:p=>p.p90,own:p=>OWN.val(p)};
// ---- saved work (localStorage): settings for all slates; locks, excludes, max % and swap time per slate
const LS=(k,v)=>{try{if(v===undefined)return localStorage.getItem(k);localStorage.setItem(k,v)}catch(e){}return null};
const OPK=dg=>"fp.nflOpt."+dg,SETK="fp.nflOptSettings";
const SET=["goal","n","min_unique","qb_stack","bring_back","randomness","min_salary","max_exposure","no_opp_dst","no_low_mkt"];
function saveOpt(){if(!S.dg)return;
  LS(OPK(S.dg),JSON.stringify({lock:[...S.lock],excl:[...S.excl],exp:S.exp,slot:S.slot,swap:S.swapSet?S.swap:null}))}
function restoreOpt(){S.lock=new Set();S.excl=new Set();S.exp={};S.slot={};S.swapSet=false;
  let o=null;try{o=JSON.parse(LS(OPK(S.dg))||"null")}catch(e){}
  if(!o)return;
  const ids=new Set(S.pool.map(p=>p.dk_player_id));
  (o.lock||[]).forEach(i=>{if(ids.has(i))S.lock.add(i)});
  (o.excl||[]).forEach(i=>{if(ids.has(i)&&!S.lock.has(i))S.excl.add(i)});
  Object.entries(o.exp||{}).forEach(([k,v])=>{if(ids.has(+k))S.exp[k]=v});
  Object.entries(o.slot||{}).forEach(([k,v])=>{if(S.lock.has(+k))S.slot[k]=v});
  if(o.swap&&S.kicks.some(k=>k.kickoff_utc===o.swap)){S.swap=o.swap;S.swapSet=true}
}
function saveSettings(){const o={};SET.forEach(k=>{const e=$(k);o[k]=e.type==="checkbox"?e.checked:e.value});LS(SETK,JSON.stringify(o))}
function restoreSettings(){let o=null;try{o=JSON.parse(LS(SETK)||"null")}catch(e){}
  if(o)SET.forEach(k=>{const e=$(k),v=o[k];if(v==null||v==="")return;if(e.type==="checkbox")e.checked=!!v;else e.value=v});
  SET.forEach(k=>{$(k).onchange=saveSettings;$(k).oninput=saveSettings})}

function pillUi(){$("pills").innerHTML=POS.map(p=>`<button data-k="${p}" class="${p===S.pos?"on":""}">${p}</button>`).join("");
 $("pills").querySelectorAll("button").forEach(b=>b.onclick=()=>{S.pos=b.dataset.k;pillUi();render()})}
// ---- swap time (late swap): players in games that kick off before it are left out unless locked
const koMs=t=>new Date(t).getTime();
const koFmt=t=>t&&!isNaN(new Date(t))?new Date(t).toLocaleString([],{weekday:"short",hour:"numeric",minute:"2-digit"}):"TBD";
const early=p=>!!(S.swap&&p.kickoff_utc&&koMs(p.kickoff_utc)<koMs(S.swap));
function kicks(pool){const by={};  // distinct kickoff times, sorted, with their games
  pool.forEach(p=>{if(!p.kickoff_utc)return;const k=by[p.kickoff_utc]||(by[p.kickoff_utc]={kickoff_utc:p.kickoff_utc,games:{}});
    const g=p.game_id||[p.team,p.opp].sort().join("/");if(!k.games[g]&&p.team&&p.opp&&p.position!=="DST")k.games[g]=p.team+"/"+p.opp});
  return Object.values(by).sort((a,b)=>koMs(a.kickoff_utc)-koMs(b.kickoff_utc)).map(k=>({kickoff_utc:k.kickoff_utc,games:Object.values(k.games)}))}
function defSwap(){const t=S.kicks;if(!t.length)return null;const now=Date.now();
  return (t.find(x=>koMs(x.kickoff_utc)>now)||t[t.length-1]).kickoff_utc}
function swapUi(){const t=S.kicks,sel=$("swaptime");
  sel.disabled=!t.length;
  sel.innerHTML=t.length?t.map((x,i)=>`<option value="${esc(x.kickoff_utc)}"${x.kickoff_utc===S.swap?" selected":""}>${esc(koFmt(x.kickoff_utc))}${i===0?" (whole slate)":""} · ${esc(x.games.join(", "))}</option>`).join(""):"<option>No kickoff times</option>";
  const n=S.pool.filter(early).length,lk=S.pool.filter(p=>early(p)&&S.lock.has(p.dk_player_id)).length;
  $("swapinfo").hidden=!n;
  $("swapinfo").textContent=n?`Late swap: ${n} players in games before ${koFmt(S.swap)} are left out unless locked (${lk} locked). Lock the ones already in your lineup.`:""}
$("swaptime").onchange=e=>{S.swap=e.target.value;S.swapSet=true;saveOpt();render()};
const LL=window.fpSport==="nba"?null:lockedLineups({sport:"nfl",S,pre:"",startKey:"kickoff_utc",fmt:koFmt,next:defSwap,
  badge:p=>`<span class="pos ${p.position}">${p.position}</span>`,chips:()=>"",changed:()=>{saveOpt();render()},open:(ps,t)=>FAST.open(ps,t),listed:()=>FAST.listed()});
const FAST=window.fpSport==="nba"?null:fastLineup({sport:"nfl",S,pre:"",slots:p=>nflSlots(p),startKey:"kickoff_utc",early,low:p=>lowOut(p,S.lock,"no_low_mkt"),chips:p=>noProps(p)?noPropsChip(p):lowMkt(p),LL,
  settings:()=>({minSalary:+$("min_salary").value||0,stack:+$("qb_stack").value,bring:+$("bring_back").value,noOppDst:$("no_opp_dst").checked,ev:$("goal").value==="ev"}),changed:()=>{saveOpt();render()}});
function render(){
  swapUi();
  const heads=[["name","Player","l"],["team","Team","l"],["salary","Salary"],["proj","Proj"],["value","Value"],["p10","Floor"],["p90","Ceiling"],["own","Own %"]];
  $("thead").innerHTML="<tr>"+heads.map(([k,l,c])=>`<th data-k="${k}"${RTIP[k]?` title="${RTIP[k]}"`:""} class="${c||""} ${S.sort===k?"on":""}">${l}${S.sort===k?(S.dir>0?" ▲":" ▼"):""}</th>`).join("")+'<th>Max %</th><th>Lock</th><th>Excl</th><th>Yours</th></tr>';
  document.querySelectorAll("#thead th[data-k]").forEach(th=>th.onclick=()=>{const k=th.dataset.k;
    if(S.sort===k)S.dir*=-1;else{S.sort=k;S.dir=k==="name"||k==="team"?1:-1}render()});
  const q=S.q.toLowerCase();
  const rows=S.pool.filter(p=>(S.pos==="ALL"||p.position===S.pos)&&(!q||(p.name+" "+p.team).toLowerCase().includes(q)));
  const f=col[S.sort];
  rows.sort(bySort(f,S.dir));
  $("tbody").innerHTML=rows.map(p=>{const id=p.dk_player_id,L=S.lock.has(id),E=early(p)&&!L,M=lowOut(p,S.lock,"no_low_mkt"),N=noProps(p)&&!L,X=S.excl.has(id)||E||M||N;
    return `<tr class="${L?"locked":""} ${X?"excluded":""}"${E?' title="Game kicks off before the swap time: left out unless locked"':M?' title="Low market share: left out by the setting unless locked"':N?' title="No props: projected as not playing, left out unless locked"':""}><td class="l"><span class="pos ${p.position}">${p.position}</span> ${esc(p.name)}${noProps(p)?noPropsChip(p):lowMkt(p)}</td>
    <td class="l">${esc(p.team)}</td><td>$${p.salary.toLocaleString()}</td><td class="proj">${p.proj.toFixed(1)}</td><td>${val(p).toFixed(2)}</td><td>${n1(p.p10)}</td><td>${n1(p.p90)}</td><td>${OWN.text(p)}</td>
    <td><input class="ex" type="number" min="0" max="100" placeholder="100" data-id="${id}" value="${S.exp[id]??""}"></td>
    <td class="nw"><button class="tg lock ${L?"on":""}" data-l="${id}">Lock</button>${L?slotSel(id,nflSlots(p),S.slot[id]):""}</td><td><button class="tg excl ${S.excl.has(id)?"on":""}" data-x="${id}">Excl</button></td><td>${FAST.poolBtn(id)}</td></tr>`}).join("");
  $("pinfo").textContent=`(${rows.length}/${S.pool.length})`;
  document.querySelectorAll("#tbody [data-l]").forEach(b=>b.onclick=()=>{const id=+b.dataset.l;S.lock.has(id)?(S.lock.delete(id),delete S.slot[id]):(S.lock.add(id),S.excl.delete(id));saveOpt();render()});
  document.querySelectorAll("#tbody [data-x]").forEach(b=>b.onclick=()=>{const id=+b.dataset.x;S.excl.has(id)?S.excl.delete(id):(S.excl.add(id),S.lock.delete(id),delete S.slot[id]);saveOpt();render()});
  document.querySelectorAll("#tbody select.slot").forEach(e=>e.onchange=()=>{const id=e.dataset.s;if(e.value)S.slot[id]=e.value;else delete S.slot[id];saveOpt();render()});
  lockBoard($("lockboard"),SLOTS_NFL,S,nflSlots,p=>`<span class="pos ${p.position}">${p.position}</span>`,()=>{saveOpt();render()});
  document.querySelectorAll("input.ex").forEach(i=>i.onchange=()=>{const v=i.value===""?null:Math.max(0,Math.min(100,+i.value));
    if(v==null)delete S.exp[i.dataset.id];else S.exp[i.dataset.id]=v;saveOpt();FAST.draw()});
  FAST.wire($("tbody"));FAST.draw();
}
function body(){
  const g=id=>+$(id).value, ex={};
  for(const [k,v] of Object.entries(S.exp))ex[k]=v/100;
  return {run_id:S.run,draft_group_id:S.dg,n:g("n"),locks:[...S.lock],excludes:[...new Set([...S.excl,...S.pool.filter(p=>lowOut(p,S.lock,"no_low_mkt")).map(p=>p.dk_player_id)])],exposures:ex,
    max_exposure:g("max_exposure")/100,min_unique:g("min_unique"),qb_stack:g("qb_stack"),min_salary:g("min_salary"),bring_back:g("bring_back"),
    randomness:g("randomness"),no_opp_dst:$("no_opp_dst").checked,swap_utc:S.swap,
    slot_locks:Object.fromEntries(Object.entries(S.slot).filter(([k])=>S.lock.has(+k))),...GOAL.body()};
}
async function post(url,b){return fetch(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(b)})}
async function errText(r){try{const j=await r.json();return j.detail||r.status}catch{return r.status}}
$("go").onclick=async()=>{
  const b=body();
  $("err").textContent="";$("status").textContent=GOAL.on()?"Optimizing for EV…":"Optimizing…";$("go").disabled=true;
  try{const r=await post("/api/optimize",b);
    if(!r.ok){$("err").textContent=await errText(r);$("status").textContent="";return}
    const j=await r.json();S.lus=j.lineups||[];S.lusDg=S.dg;$("status").textContent=`${j.n} lineups${j.ev?", built for EV":""}`;GOAL.built(b);$("csv").disabled=!S.lus.length;show(j);
  }finally{$("go").disabled=false}
};
$("csv").onclick=()=>{ // built from the lineups on screen, so the file always matches the cards (randomness included)
  if(!S.lus.length)return;
  const txt="QB,RB,RB,WR,WR,WR,TE,FLEX,DST\n"+S.lus.map(lu=>lu.players.map(p=>p.dk_player_id).join(",")).join("\n")+"\n";
  const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([txt],{type:"text/csv"}));a.download=`dk_lineups_${S.lusDg}.csv`;a.click();
};
const OWN=window.fpSport==="nba"?null:ownershipBox({el:$("ownbar"),sport:"nfl",dg:()=>S.run?S.dg:null,redraw:()=>{render();if(S.lus.length)cards()}});
const CASH=window.fpSport==="nba"?null:cashBox({el:$("cash"),sport:"nfl",state:()=>({dg:S.lusDg,run:S.run,lus:S.lus}),owned:i=>OWN.total(S.lus[i],CASH.own(i)),redraw:()=>cards(),changed:()=>GOAL.draw()});
const GOAL=window.fpSport==="nba"?null:evGoal({pre:"",cash:()=>CASH});
function show(j){
  $("expo").innerHTML=j.exposure.map(e=>`<tr><td class="l"><span class="pos ${e.position}">${e.position}</span> ${esc(e.name)}</td><td class="l">${esc(e.team)}</td><td>$${e.salary.toLocaleString()}</td><td>${e.proj.toFixed(1)}</td><td>${e.count}</td><td>${e.pct}</td></tr>`).join("");
  S.lus=j.lineups;
  cards();CASH.run();
}
function cards(){
  $("cards").innerHTML=CASH.order(S.lus.length).map(i=>[S.lus[i],i]).map(([lu,i])=>`<div class="card"><div class="h"><span style="flex:none">#${i+1} ${LL.btn(i)}</span><span style="text-align:right">${lu.proj.toFixed(1)} pts · $${lu.salary.toLocaleString()}</span></div>${CASH.line(i)}${OWN.line(lu,CASH.own(i))}<table>`+
    lu.players.map(p=>`<tr><td class="mut">${p.slot}</td><td class="l" title="${esc(p.name)}"><div class="nm"><span class="n">${esc(p.name)}</span>${lowMkt(p)}</div></td><td class="mut">${esc(p.team)}</td><td>$${p.salary.toLocaleString()}</td><td>${p.proj.toFixed(1)}</td></tr>`).join("")+"</table></div>").join("");
  LL.marks();
}
async function loadPool(){
  S.lock.clear();S.excl.clear();S.exp={};S.slot={};$("cards").innerHTML="";$("expo").innerHTML="";$("csv").disabled=true;S.lus=[];CASH.clear();
  if(!S.run||!S.dg){S.pool=[];S.kicks=[];S.swap=null;render();LL.load();OWN.load();$("err").textContent=S.dg?"No run for this week.":"";return}
  $("err").textContent="";
  const dg=S.dg,run=S.run;
  const pool=await (await fetch(`/api/pool?run_id=${run}&draft_group_id=${dg}`)).json();
  if(dg!==S.dg||run!==S.run)return; // a newer slate/week was chosen meanwhile
  S.pool=pool;S.kicks=kicks(pool);S.swap=defSwap();restoreOpt();render();LL.load();OWN.load();
}
async function loadWeek(){
  const [s,w]=$("week").value.split("-");
  S.run=WEEKS.find(x=>x.season==s&&x.week==w)?.run_id;
  const sl=await (await fetch(`/api/slates?season=${s}&week=${w}`)).json();
  $("notice").hidden=sl.length>0;
  if(!sl.length)$("notice").textContent="No DraftKings slates loaded. DraftKings may be blocking automatic downloads — open your contest on draftkings.com, click 'Export to CSV' (salary file), then use Import DK salaries.";
  $("slate").innerHTML=sl.map(x=>`<option value="${x.draft_group_id}">${esc(x.label||x.games+" games")} · ${x.games} games · ${x.players} players${x.finished?" · started":""}</option>`).join("");
  const key=`slate-${s}-${w}`,saved=+localStorage.getItem(key);
  const pick=sl.find(x=>x.draft_group_id===saved)||sl.find(x=>x.default)||sl[0];
  if(pick)$("slate").value=String(pick.draft_group_id);
  S.dg=pick?pick.draft_group_id:null;loadPool();
}
let WEEKS=[];
$("imp").onclick=()=>$("impfile").click();
$("impfile").onchange=async()=>{
  const f=$("impfile").files[0];if(!f)return;
  $("err").textContent="";$("imp").disabled=true;$("imp").textContent="Importing…";
  try{
    const [s,w]=$("week").value.split("-");
    const r=await fetch(`/api/slates/import?season=${s}&week=${w}&label=${encodeURIComponent(f.name.replace(/\.csv$/i,""))}`,
      {method:"POST",headers:{"Content-Type":"text/csv"},body:await f.text()});
    if(!r.ok){$("err").textContent="Import failed: "+await errText(r);return}
    const j=await r.json();
    try{localStorage.setItem(`slate-${s}-${w}`,j.draft_group_id);
      sessionStorage.setItem("impmsg",`Imported ${j.label||f.name} — ${j.rows} players`)}catch(e){}
    if(j.reprojecting){ // refresh.js reloads the page when the projection run finishes
      $("err").textContent="";$("status").textContent=`Imported ${j.label||f.name} — ${j.rows} players. Projecting…`;
      if(window.fpPoll)window.fpPoll(true);
    }else location.reload();
  }catch(e){$("err").textContent="Import failed: "+e}
  finally{$("imp").disabled=false;$("imp").textContent="Import DK salaries (CSV)";$("impfile").value=""}
};
{const m=sessionStorage.getItem("impmsg");if(m){sessionStorage.removeItem("impmsg");$("status").textContent=m}}
(async()=>{
  if(window.fpSport==="nba")return;
  WEEKS=await (await fetch("/api/weeks")).json();
  $("week").innerHTML=WEEKS.map(w=>`<option value="${w.season}-${w.week}">${w.season} Week ${w.week}</option>`).join("");
  $("week").onchange=loadWeek;$("slate").onchange=()=>{S.dg=+$("slate").value;
    try{localStorage.setItem("slate-"+$("week").value,S.dg)}catch(e){}loadPool()};
  $("q").oninput=e=>{S.q=e.target.value;render()};
  $("clear").onclick=()=>{S.lock.clear();S.excl.clear();S.exp={};S.slot={};saveOpt();render()};
  restoreSettings();GOAL.draw();$("goal").addEventListener("change",FAST.draw);$("no_low_mkt").addEventListener("change",render);["min_salary","qb_stack","bring_back","no_opp_dst"].forEach(k=>$(k).addEventListener("change",FAST.draw));pillUi();if(WEEKS.length)loadWeek();else $("err").textContent="No projection runs yet.";
})();
