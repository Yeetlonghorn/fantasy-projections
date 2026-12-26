// NBA DK Classic optimizer page. Loaded after optimizer.js (which returns early for NBA); uses its $ and esc helpers.
(function(){
if(window.fpSport!=="nba")return;
const POS=["ALL","PG","SG","SF","PF","C"];
const NSLOTS=["PG","SG","SF","PF","C","G","F","UTIL"];
const S={tips:[],pool:[],left:[],pos:"ALL",q:"",lock:new Set(),excl:new Set(),exp:{},slot:{},swap:null,run:null,gd:null,dg:null,slate:null,sort:"proj",dir:-1,lus:[],es:null};
const LS=(k,v)=>{try{if(v===undefined)return localStorage.getItem(k);localStorage.setItem(k,v)}catch(e){}return null};
const SLK=d=>"fp.nbaSlate."+d,OPK=g=>"fp.nbaOpt."+g,SETK="fp.nbaOptSettings";
const SET=["ngoal","nn","nmin_unique","nrandomness","nmin_salary","nmax_exposure","nno_low_mkt"];
const val=p=>p.salary?p.proj/(p.salary/1000):0;
const rp=p=>Array.isArray(p.roster_positions)?p.roster_positions:String(p.roster_positions||p.position||"").split(/[\/,]/).map(x=>x.trim());
const nbaSlots=p=>NSLOTS.filter(s=>rp(p).includes(s));
const p1=p=>String(p.position||"").split("/")[0];
const col={name:p=>p.name,team:p=>p.team,salary:p=>p.salary,proj:p=>p.proj,value:val,p10:p=>p.p10,p90:p=>p.p90,own:p=>OWN.val(p)};
const posBadge=pos=>`<span class="pos ${esc(String(pos||"").split("/")[0])}">${esc(pos)}</span>`;
const notice=t=>{const n=$("nnotice");n.textContent=t||"";n.hidden=!t};
const errText=async r=>{try{const j=await r.json(),d=j.detail;
  if(Array.isArray(d))return d.map(x=>{const l=Array.isArray(x.loc)?x.loc[x.loc.length-1]:"";return (l!==""&&l!=null?l+": ":"")+(x.msg||JSON.stringify(x))}).join("; ");
  return d||r.status}catch(e){return r.status}};

// ---- saved work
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
  if(o.swap&&(S.tips||[]).some(t=>t.tip_utc===o.swap)){S.swap=o.swap;S.swapSet=true}
}
function saveSettings(){const o={};SET.forEach(k=>{const e=$(k);o[k]=e.type==="checkbox"?e.checked:e.value});LS(SETK,JSON.stringify(o))}
function restoreSettings(){let o=null;try{o=JSON.parse(LS(SETK)||"null")}catch(e){}
  if(o)SET.forEach(k=>{const e=$(k),v=o[k];if(v==null||v==="")return;if(e.type==="checkbox")e.checked=!!v;else e.value=v});
  SET.forEach(k=>{$(k).onchange=saveSettings;$(k).oninput=saveSettings})}

// ---- pool table
function pillUi(){$("npills").innerHTML=POS.map(p=>`<button data-k="${p}" class="${p===S.pos?"on":""}">${p}</button>`).join("");
  $("npills").querySelectorAll("button").forEach(b=>b.onclick=()=>{S.pos=b.dataset.k;pillUi();render()})}
// ---- swap time (late swap): players in games that tip before it are left out unless locked
const tipMs=t=>new Date(t).getTime();
const early=p=>!!(S.swap&&p.tip_utc&&tipMs(p.tip_utc)<tipMs(S.swap));
function defSwap(){const t=S.tips||[];if(!t.length)return null;const now=Date.now();
  return (t.find(x=>tipMs(x.tip_utc)>now)||t[t.length-1]).tip_utc}
function games(t){const seen={},out=[];
  S.pool.concat(S.left||[]).forEach(p=>{if(t.game_ids.includes(p.game_id)&&!seen[p.game_id]&&p.team&&p.opp){seen[p.game_id]=1;out.push(p.team+"/"+p.opp)}});
  return out.join(", ")}
function swapUi(){const t=S.tips||[],sel=$("nswaptime");
  sel.disabled=!t.length;
  sel.innerHTML=t.length?t.map((x,i)=>`<option value="${esc(x.tip_utc)}"${x.tip_utc===S.swap?" selected":""}>${esc(tipFmt(x.tip_utc))}${i===0?" (whole slate)":""} · ${esc(games(x))}</option>`).join(""):"<option>No tip-off times</option>";
  const n=S.pool.filter(early).length,lk=S.pool.filter(p=>early(p)&&S.lock.has(p.dk_player_id)).length;
  $("nswapinfo").hidden=!n;
  $("nswapinfo").textContent=n?`Late swap: ${n} players in games before ${tipFmt(S.swap)} are left out unless locked (${lk} locked). Lock the ones already in your lineup.`:""}
$("nswaptime").onchange=e=>{S.swap=e.target.value;S.swapSet=true;saveOpt();swapUi();render()};
function leftUi(){const L=S.left||[];$("nleft").hidden=!L.length;if(!L.length)return;
  const out=L.filter(x=>/out/i.test(x.reason||"")).length,rest=L.length-out;
  $("nleft").textContent=`${L.length} left out: ${out} OUT, ${rest} without a projection`;
  $("nleft").title=L.map(x=>`${x.name} (${x.team}, $${(x.salary||0).toLocaleString()}): ${x.reason}`).join("\n")}
// ---- status chips: one-letter injury tag (full word on hover) and the starter S chip
const INJ={OUT:["O","Out"],DOUBT:["D","Doubtful"],QUES:["Q","Questionable"],GTD:["G","Game-time decision"],DTD:["D","Day-to-day"],PROB:["P","Probable"]};
const injChip=p=>{if(!p.status)return "";const [l,w]=INJ[p.status]||[String(p.status).charAt(0),p.status];
  const c=p.status==="PROB"?"":" Out"; // red except Probable
  return `<span class="inj${c}" title="${esc(w)} (${esc(p.status)})${p.play_share==null?"":". "+esc(cutTip(p))}">${esc(l)}${p.play_share==null?"":" "+pc(p)}</span>`};
// ---- a Questionable player until the news is in: p.proj is already his part (ADR 0046), so every total here uses it
const pc=p=>Math.round(p.play_share*100)+"%";
const cutTip=p=>`${pc(p)} to play: counts ${p.proj.toFixed(1)} of his ${p.full_proj.toFixed(1)} DK points in lineups, totals and Value`;
function cutUi(){const c=S.pool.filter(p=>p.play_share!=null);$("ncut").hidden=!c.length;if(!c.length)return;
  $("ncut").textContent=`${c.length} Questionable, game-time or day-to-day player${c.length===1?" counts":"s count"} at ${pc(c[0])} of ${c.length===1?"his":"their"} points in lineups, totals and Value on this page. A player counts in full again once RotoWire confirms him as a starter or his tag is gone.`;
  $("ncut").title=c.map(p=>`${p.name} (${p.team}): ${p.proj.toFixed(1)} of ${p.full_proj.toFixed(1)}`).join("\n")}
let LT=null,LTpool=null; // teams whose RotoWire lineup is posted (cached per pool)
const startChip=p=>{if(LTpool!==S.pool){LTpool=S.pool;LT=new Set(S.pool.filter(x=>x.starter).map(x=>x.team))}const lt=LT;
  return p.starter?`<span class="st${p.starter==="confirmed"?" on":""}" title="${p.starter==="confirmed"?"Confirmed starter":"Expected starter"} (RotoWire lineups)">S</span>`
    :p.status!=="OUT"&&lt.has(p.team)?`<span class="st no" title="Not in the starting five (RotoWire lineups)">S</span>`:""};
function render(){
  const heads=[["name","Player","l"],["team","Team","l"],["salary","Salary"],["proj","Proj"],["value","Value"],["p10","Floor"],["p90","Ceiling"],["own","Own %"]];
  $("nthead").innerHTML="<tr>"+heads.map(([k,l,c])=>`<th data-k="${k}"${RTIP[k]?` title="${RTIP[k]}"`:""} class="${c||""} ${S.sort===k?"on":""}">${l}${S.sort===k?(S.dir>0?" ▲":" ▼"):""}</th>`).join("")+'<th>Max %</th><th>Lock</th><th>Excl</th><th>Yours</th></tr>';
  document.querySelectorAll("#nthead th[data-k]").forEach(th=>th.onclick=()=>{const k=th.dataset.k;
    if(S.sort===k)S.dir*=-1;else{S.sort=k;S.dir=k==="name"||k==="team"?1:-1}render()});
  const q=S.q.toLowerCase();
  swapUi();cutUi();
  const rows=S.pool.filter(p=>(S.pos==="ALL"||rp(p).includes(S.pos))&&(!q||(p.name+" "+p.team).toLowerCase().includes(q)));
  const f=col[S.sort];
  rows.sort(bySort(f,S.dir));
  $("ntbody").innerHTML=rows.map(p=>{const id=p.dk_player_id,L=S.lock.has(id),E=early(p)&&!L,M=lowOut(p,S.lock,"nno_low_mkt"),X=S.excl.has(id)||E||M;
    const st=injChip(p),sc=startChip(p);
    const fz=p.frozen?`<span class="tipd" title="Tipped off: projection frozen, numbers will not change">🔒</span>`:"";
    return `<tr class="${L?"locked":""} ${X?"excluded":""}"${E?' title="Game tips before the swap time: left out unless locked"':M?' title="Low market share: left out by the setting unless locked"':""}><td class="l">${posBadge(p.position)} ${esc(p.name)}${st}${fz}${sc}${lowMkt(p)}</td>
    <td class="l">${esc(p.team)}</td><td>$${p.salary.toLocaleString()}</td><td class="proj"${p.play_share==null?"":` title="${esc(cutTip(p))}"`}>${p.proj.toFixed(1)}</td><td>${val(p).toFixed(2)}</td><td>${n1(p.p10)}</td><td>${n1(p.p90)}</td><td>${OWN.text(p)}</td>
    <td><input class="ex" type="number" min="0" max="100" placeholder="100" data-id="${id}" value="${S.exp[id]??""}"></td>
    <td class="nw"><button class="tg lock ${L?"on":""}" data-l="${id}">Lock</button>${L?slotSel(id,nbaSlots(p),S.slot[id]):""}</td><td><button class="tg excl ${S.excl.has(id)?"on":""}" data-x="${id}">Excl</button></td><td>${FAST.poolBtn(id)}</td></tr>`}).join("");
  $("npinfo").textContent=`(${rows.length}/${S.pool.length})`;
  document.querySelectorAll("#ntbody [data-l]").forEach(b=>b.onclick=()=>{const id=+b.dataset.l;S.lock.has(id)?(S.lock.delete(id),delete S.slot[id]):(S.lock.add(id),S.excl.delete(id));saveOpt();render()});
  document.querySelectorAll("#ntbody [data-x]").forEach(b=>b.onclick=()=>{const id=+b.dataset.x;S.excl.has(id)?S.excl.delete(id):(S.excl.add(id),S.lock.delete(id),delete S.slot[id]);saveOpt();render()});
  document.querySelectorAll("#ntbody select.slot").forEach(e=>e.onchange=()=>{const id=e.dataset.s;if(e.value)S.slot[id]=e.value;else delete S.slot[id];saveOpt();render()});
  lockBoard($("nlockboard"),NSLOTS,S,nbaSlots,p=>posBadge(p.position),()=>{saveOpt();render()});
  document.querySelectorAll("#ntbody input.ex").forEach(i=>i.onchange=()=>{const v=i.value===""?null:Math.max(0,Math.min(100,+i.value));
    if(v==null)delete S.exp[i.dataset.id];else S.exp[i.dataset.id]=v;saveOpt();FAST.draw()});
  FAST.wire($("ntbody"));FAST.draw();
}

const LL=lockedLineups({sport:"nba",S,pre:"n",startKey:"tip_utc",fmt:t=>tipFmt(t),next:defSwap,
  badge:p=>posBadge(p.position),chips:injChip,changed:()=>{saveOpt();render()},open:(ps,t)=>FAST.open(ps,t),listed:()=>FAST.listed()});
const FAST=fastLineup({sport:"nba",S,pre:"n",slots:nbaSlots,startKey:"tip_utc",early,low:p=>lowOut(p,S.lock,"nno_low_mkt"),chips:p=>injChip(p)+startChip(p)+lowMkt(p),LL,
  settings:()=>({minSalary:+$("nmin_salary").value||0,ev:$("ngoal").value==="ev"}),changed:()=>{saveOpt();render()}});

// ---- optimize
function body(){
  const g=id=>+$(id).value,ex={};
  for(const [k,v] of Object.entries(S.exp))ex[k]=v/100;
  return {game_day:S.gd,draft_group_id:S.dg,run_id:S.run,n:g("nn"),locks:[...S.lock],excludes:[...new Set([...S.excl,...S.pool.filter(p=>lowOut(p,S.lock,"nno_low_mkt")).map(p=>p.dk_player_id)])],swap_utc:S.swap,
    exposures:ex,max_exposure:g("nmax_exposure")/100,min_unique:g("nmin_unique"),randomness:g("nrandomness"),min_salary:g("nmin_salary"),
    slot_locks:Object.fromEntries(Object.entries(S.slot).filter(([k])=>S.lock.has(+k))),...GOAL.body()};
}
const post=(url,b)=>fetch(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(b)});
$("ngo").onclick=async()=>{
  if(!S.dg)return;
  const b=body();
  $("nerr").textContent="";$("nstatus").textContent=GOAL.on()?"Optimizing for EV…":"Optimizing…";$("ngo").disabled=true;
  try{const r=await post("/api/nba/optimize",b);
    if(!r.ok){$("nerr").textContent=await errText(r);$("nstatus").textContent="";return}
    const j=await r.json();S.lusDg=S.dg;
    $("nstatus").textContent=j.requested!=null&&j.n<j.requested?`Only ${j.n} of ${j.requested} lineups: the locks, exposure and min-unique settings allow no more.`:`${j.n} lineups${j.ev?", built for EV":""}`;GOAL.built(b);$("ncsv").disabled=false;show(j);
  }catch(e){$("nerr").textContent="Could not reach the server.";$("nstatus").textContent=""}
  finally{$("ngo").disabled=false}
};
$("ncsv").onclick=()=>{ // built from the lineups on screen, so the file always matches the cards
  if(!S.lus.length)return;
  const txt="PG,SG,SF,PF,C,G,F,UTIL\n"+S.lus.map(lu=>lu.players.map(p=>p.dk_player_id).join(",")).join("\n")+"\n";
  const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([txt],{type:"text/csv"}));a.download=`dk_nba_lineups_${S.lusDg}.csv`;a.click();
};
const OWN=ownershipBox({el:$("nownbar"),sport:"nba",dg:()=>S.run?S.dg:null,redraw:()=>{render();if(S.lus.length)cards()}});
const CASH=cashBox({el:$("ncash"),sport:"nba",state:()=>({dg:S.lusDg,run:S.run,lus:S.lus}),owned:i=>OWN.total(S.lus[i],CASH.own(i)),redraw:()=>cards(),changed:()=>GOAL.draw()});
const GOAL=evGoal({pre:"n",cash:()=>CASH});
function show(j){
  $("nexpo").innerHTML=j.exposure.map(e=>`<tr><td class="l">${posBadge(e.position)} ${esc(e.name)}</td><td class="l">${esc(e.team)}</td><td>$${e.salary.toLocaleString()}</td><td>${e.proj.toFixed(1)}</td><td>${e.count}</td><td>${e.pct}</td></tr>`).join("");
  S.lus=j.lineups;
  cards();CASH.run();
}
function cards(){
  $("ncards").innerHTML=CASH.order(S.lus.length).map(i=>[S.lus[i],i]).map(([lu,i])=>`<div class="card"><div class="h"><span style="flex:none">#${i+1} ${LL.btn(i)}</span><span style="text-align:right">${lu.proj.toFixed(1)} pts · $${lu.salary.toLocaleString()}</span></div>${CASH.line(i)}${OWN.line(lu,CASH.own(i))}<table>`+
    lu.players.map(p=>`<tr><td class="mut">${esc(p.slot)}</td><td class="l" title="${esc(p.name)}"><div class="nm"><span class="n">${esc(p.name)}</span>${injChip(p)}${startChip(p)}${lowMkt(p)}</div></td><td class="mut">${esc(p.team)}</td><td>$${p.salary.toLocaleString()}</td><td>${p.proj.toFixed(1)}</td></tr>`).join("")+"</table></div>").join("");
  LL.marks();
}
function clearResults(){S.lus=[];CASH.clear();$("ncards").innerHTML="";$("nexpo").innerHTML="";$("ncsv").disabled=true;$("nstatus").textContent=""}

// ---- loading
async function loadPool(){
  clearResults();$("nerr").textContent="";
  S.pool=[];S.left=[];S.run=null;S.tips=[];S.swap=null;OWN.load();
  if(!S.dg){render();leftUi();LL.load();return}
  const dg=S.dg,gd=S.gd;
  const r=await fetch(`/api/nba/pool?game_day=${encodeURIComponent(gd)}&draft_group_id=${dg}`);
  if(dg!==S.dg||gd!==S.gd)return; // a newer slate was chosen meanwhile
  if(!r.ok){notice((await errText(r))+" Press Refresh to build projections.");render();leftUi();LL.load();return}
  const j=await r.json();
  S.run=j.run_id;S.pool=j.rows||[];S.left=j.left_out||[];S.tips=j.tips||[];S.swap=defSwap();
  notice([S.slate&&S.slate.locked?"This slate has started: DraftKings no longer takes new lineups for it. Lineups built here are for reference only.":"",S.blocked||""].filter(Boolean).join(" "));
  restoreOpt();leftUi();render();LL.load();OWN.load();
}
const tipFmt=t=>t&&!isNaN(new Date(t))?new Date(t).toLocaleTimeString([],{hour:"numeric",minute:"2-digit"}):"TBD";
let SLATES=[];
async function loadSlates(){
  S.dg=null;S.slate=null;
  const gd0=S.gd;
  const r=await fetch("/api/nba/slates?game_day="+encodeURIComponent(gd0));
  if(gd0!==S.gd)return; // a newer game day was chosen meanwhile
  const j=r.ok?await r.json():{slates:[],blocked:null};
  SLATES=j.slates||[];
  S.blocked=SLATES.length&&j.blocked?"DraftKings blocked the last download; these are the salaries saved earlier. If a slate is missing, use Import DK salaries.":"";
  if(!SLATES.length){$("nslate").innerHTML='<option disabled selected>No DK slates</option>';$("nslate").disabled=true;
    notice((j.blocked?j.blocked+" ":"")+"No DraftKings slates for this game day. DraftKings may be blocking automatic downloads: open your contest on draftkings.com, click 'Export to CSV' (salary file), then use Import DK salaries.");
    return loadPool()}
  $("nslate").disabled=false;
  $("nslate").innerHTML=SLATES.map(s=>`<option value="${s.draft_group_id}">${esc(s.label)} · ${s.games} game${s.games===1?"":"s"} · ${esc(tipFmt(s.start_utc))}${s.locked?" · started":""}</option>`).join("");
  const want=LS(SLK(S.gd)),d=SLATES.find(s=>s.default);
  const pick=SLATES.find(s=>String(s.draft_group_id)===want)||d||SLATES[0];
  $("nslate").value=String(pick.draft_group_id);S.dg=pick.draft_group_id;S.slate=pick;notice("");
  return loadPool();
}
$("nslate").onchange=()=>{S.dg=+$("nslate").value;S.slate=SLATES.find(s=>s.draft_group_id===S.dg);LS(SLK(S.gd),String(S.dg));loadPool().catch(()=>{$("nerr").textContent="Could not reach the server."})};
$("ngameday").onchange=()=>{S.gd=$("ngameday").value;loadSlates().catch(()=>{$("nerr").textContent="Could not reach the server."})};
$("nq").oninput=e=>{S.q=e.target.value;render()};
$("nclear").onclick=()=>{S.lock.clear();S.excl.clear();S.exp={};S.slot={};saveOpt();render()};
$("nimp").onclick=()=>$("nimpfile").click();
$("nimpfile").onchange=async()=>{
  const f=$("nimpfile").files[0];if(!f)return;
  const b=$("nimp");$("nerr").textContent="";b.disabled=true;b.textContent="Importing…";
  try{
    const r=await fetch("/api/nba/slates/import?label="+encodeURIComponent(f.name.replace(/\.csv$/i,"")),{method:"POST",headers:{"Content-Type":"text/csv"},body:await f.text()});
    if(!r.ok){$("nerr").textContent="Import failed: "+await errText(r);return}
    const j=await r.json();LS(SLK(j.game_day),String(j.draft_group_id));
    const i=[].findIndex.call($("ngameday").options,o=>o.value===j.game_day);
    if(i<0){$("nerr").textContent=`Imported ${j.label} (${j.rows} players) for ${j.game_day}, which is not in the Game day list yet.`;return}
    $("ngameday").selectedIndex=i;S.gd=j.game_day;await loadSlates();
    $("nstatus").textContent=`Imported ${j.label} — ${j.rows} players`;
  }catch(e){$("nerr").textContent="Import failed: "+e}
  finally{b.disabled=false;b.textContent="Import DK salaries (CSV)";$("nimpfile").value=""}
};
(async()=>{
  restoreSettings();GOAL.draw();$("ngoal").addEventListener("change",FAST.draw);$("nno_low_mkt").addEventListener("change",render);$("nmin_salary").addEventListener("change",FAST.draw);pillUi();
  try{
    const days=await (await fetch("/api/nba/game_days")).json();
    if(!days.length){$("ngameday").innerHTML="<option>None yet</option>";$("ngameday").disabled=true;
      notice("No NBA game days yet. The NBA schedule, odds and projections are still being built.");return}
    $("ngameday").innerHTML=days.map(d=>`<option value="${esc(d.game_day)}">${new Date(d.game_day+"T12:00:00").toLocaleDateString([],{weekday:"short",month:"short",day:"numeric"})} · ${d.games} game${d.games===1?"":"s"}</option>`).join("");
    const di=days.findIndex(d=>d.default);$("ngameday").selectedIndex=di>=0?di:0;
    S.gd=$("ngameday").value;await loadSlates();
  }catch(e){$("nerr").textContent="Could not reach the server."}
})();
})();
