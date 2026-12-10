// NBA late swap planner (Optimizer page, NBA mode). Loaded after nba_optimizer.js; reads its state via window.fpNbaOpt.
// Rebuilds on the "fp:nbapool" event that nba_optimizer.js loadPool() fires after every pool load (ok, empty or error).
(function(){
if(window.fpSport!=="nba"||!window.fpNbaOpt)return;
const S=window.fpNbaOpt,box=$("nswap"),SL=["PG","SG","SF","PF","C","G","F","UTIL"],CAP=50000;
const LSK=()=>"fp.nbaSwap."+S.dg;
const store=(v)=>{try{if(v===undefined)return localStorage.getItem(LSK());localStorage.setItem(LSK(),v)}catch(e){}return null};
const errText=async r=>{try{const j=await r.json();return typeof j.detail==="string"?j.detail:JSON.stringify(j.detail||r.status)}catch(e){return String(r.status)}};
const _f=window.fetch.bind(window);
const rps=p=>Array.isArray(p.roster_positions)?p.roster_positions:String(p.roster_positions||p.position||"").split(/[\/,]/).map(x=>x.trim());
const f1=v=>v==null?"–":Number(v).toFixed(1);
const money=v=>(v<0?"-":"")+"$"+Math.abs(Math.round(v)).toLocaleString();
const tfmt=t=>new Date(t).toLocaleTimeString([],{hour:"numeric",minute:"2-digit"});
let tips=null,players=[],byId={},lineup={},keep=new Set(),swapUtc=null,result=null,msg="";
const label=p=>`${p.name} (${p.team}, ${money(p.salary||0)})${p.left?(/out/i.test(p.reason||"")?" (OUT)":" (no projection)"):""}`;
function load(){
  players=[];byId={};
  S.pool.forEach(p=>players.push(p));
  (S.left||[]).forEach(p=>players.push(Object.assign({},p,{left:true})));
  players.forEach(p=>byId[p.dk_player_id]=p);
  lineup={};keep=new Set();swapUtc=null;result=null;msg="";
  let o=null;try{o=JSON.parse(store()||"null")}catch(e){}
  if(o){Object.entries(o.lineup||{}).forEach(([k,v])=>{if(SL.includes(k)&&byId[v]&&rps(byId[v]).includes(k)&&!Object.values(lineup).includes(v))lineup[k]=v});
    (o.keep||[]).forEach(v=>{if(Object.values(lineup).includes(v))keep.add(v)});
    if(o.swap_utc&&(tips||[]).some(t=>t.tip_utc===o.swap_utc))swapUtc=o.swap_utc}
  if(!swapUtc)swapUtc=defTip();
  draw();
}
function defTip(){const t=tips||[];if(!t.length)return null;const now=Date.now();
  return (t.find(x=>new Date(x.tip_utc).getTime()>now)||t[t.length-1]).tip_utc}
function save(){store(JSON.stringify({lineup,keep:[...keep],swap_utc:swapUtc}))}
function games(t){ // "BOS/NYK, LAL/DEN" from the teams of players in those games
  const seen={},out=[];
  players.forEach(p=>{if(t.game_ids.includes(p.game_id)&&!seen[p.game_id]&&p.team&&p.opp){seen[p.game_id]=1;out.push(p.team+"/"+p.opp)}});
  return out.join(", ")}
function used(){return Object.values(lineup)}
function opts(slot){const u=new Set(used());
  return players.filter(p=>rps(p).includes(slot)&&!u.has(p.dk_player_id)).sort((a,b)=>(b.proj||0)-(a.proj||0)||a.name.localeCompare(b.name))
    .map(p=>`<option value="${esc(label(p))}">`).join("")}
function place(slot,txt){
  txt=txt.trim();$("nswerr")&&($("nswerr").textContent="");
  if(!txt){keep.delete(lineup[slot]);delete lineup[slot];return ""}
  const low=txt.toLowerCase();
  let m=players.filter(p=>label(p).toLowerCase()===low);
  if(!m.length)m=players.filter(p=>p.name.toLowerCase()===low);
  if(!m.length)return `No player matches "${txt}".`;
  const p=m.find(x=>rps(x).includes(slot));
  if(!p)return `${m[0].name} can't play ${slot}.`;
  const at=Object.keys(lineup).find(k=>lineup[k]===p.dk_player_id&&k!==slot);
  if(at)return `${p.name} is already in ${at}.`;
  keep.delete(lineup[slot]);lineup[slot]=p.dk_player_id;return ""}
const exTxt=()=>{const nt=[...S.teamsOff].sort();return S.excl.size||nt.length?`Uses the player pool's excludes: ${S.excl.size} player${S.excl.size===1?"":"s"}`+(nt.length?`; teams: ${nt.join(", ")}`:""):"No excludes"};
function draw(){
  if(!S.dg||!S.run){box.innerHTML='<h2>Late swap</h2><div class="mut">Pick a slate first.</div>';return}
  const head='<h2>Late swap</h2><div class="mut">Planning tool: players in games that tip before the swap time stay; the rest of the lineup is re-optimized. Keep = never swap this player out. Make the swaps on DraftKings yourself.</div>';
  if(!(tips||[]).length){box.innerHTML=head+'<div class="mut" style="margin-top:6px">No tip-off times for this slate.</div>';return}
  const sal=used().reduce((a,i)=>a+(byId[i].salary||0),0),rem=CAP-sal,full=SL.every(k=>lineup[k]);
  box.innerHTML=head+'<div class="slots">'+SL.map(k=>{const p=byId[lineup[k]];
    return `<span class="mut">${k}</span><input data-s="${k}" list="nsw_${k}" placeholder="Type a player" value="${p?esc(label(p)):""}" autocomplete="off"><datalist id="nsw_${k}">${opts(k)}</datalist><span class="sk"><button data-c="${k}" title="Clear ${k}" ${p?"":"disabled"}>×</button> <label class="mut" title="Never swap this player out"><input type="checkbox" data-k="${k}" ${p?"":"disabled"} ${p&&keep.has(p.dk_player_id)?"checked":""}> Keep</label></span>`}).join("")+'</div>'
    +`<div class="${rem<0?"over":""}" id="nswsal">Salary used ${money(sal)} · Remaining ${money(rem)}</div>`
    +`<div class="mut" id="nswex" style="margin-top:4px">${exTxt()}</div><div class="bar" style="margin-top:8px"><label>Swap time <select id="nswtime">${tips.map(t=>`<option value="${esc(t.tip_utc)}"${t.tip_utc===swapUtc?" selected":""}>${esc(tfmt(t.tip_utc))} · ${esc(games(t))}</option>`).join("")}</select></label>
    <button class="primary" id="nswgo" ${full?"":"disabled"}>Plan late swap</button> <button id="nswclr">Clear lineup</button></div>
    <div class="err" id="nswerr">${esc(msg)}</div><div id="nswres">${result?resHtml(result):""}</div>`;
  box.querySelectorAll("input[data-s]").forEach(i=>i.onchange=()=>{const k=i.dataset.s,old=lineup[k];
    const e=place(k,i.value);if(e&&old!=null)lineup[k]=old;msg=e;result=null;save();draw()});
  box.querySelectorAll("input[data-k]").forEach(c=>c.onchange=()=>{const id=lineup[c.dataset.k];c.checked?keep.add(id):keep.delete(id);result=null;save();draw()});
  box.querySelectorAll("button[data-c]").forEach(b=>b.onclick=()=>{keep.delete(lineup[b.dataset.c]);delete lineup[b.dataset.c];msg="";result=null;save();draw()});
  $("nswclr").onclick=()=>{lineup={};keep=new Set();msg="";result=null;save();draw()};
  $("nswtime").onchange=e=>{swapUtc=e.target.value;result=null;save();draw()};
  $("nswgo").onclick=plan;
}
async function plan(){
  const b=$("nswgo");b.disabled=true;b.textContent="Planning…";msg="";$("nswerr").textContent="";
  try{
    const r=await _f("/api/nba/late_swap",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({game_day:S.gd,draft_group_id:S.dg,run_id:S.run,lineup,swap_utc:swapUtc,locks:[...keep].filter(i=>Object.values(lineup).includes(i)),excludes:[...S.excl],exclude_teams:[...S.teamsOff]})});
    if(!r.ok){msg=await errText(r);result=null}else result=await r.json();
  }catch(e){msg="Could not reach the server.";result=null}
  draw()}
function resHtml(j){
  let h="";
  if(j.clock_ahead&&(j.started||[]).length)h+=`<div class="notice" style="margin:8px 0">The swap time is earlier than the real clock. These games have already tipped, so DraftKings won't let you swap their players: ${esc(j.started.map(s=>(games({game_ids:[s.game_id]})||s.game_id)+" "+tfmt(s.tip_utc)).join(", "))}.</div>`;
  const sw=j.swaps||[];
  if(!sw.length)h+='<p>No better swap found: keep this lineup.</p>';
  else h+='<table><thead><tr><th class="l">Slot</th><th class="l">Out</th><th class="l">In</th><th>Gain</th></tr></thead><tbody>'+sw.map(s=>{
    const o=s.out,n=s.in;
    return `<tr><td class="l">${esc(s.slot)}</td><td class="l">${esc(o.name)}${o.moved_to?` <span class="mut">(moves to ${esc(o.moved_to)})</span>`:""} <span class="mut">${esc(o.team)} · ${money(o.salary)} · ${f1(o.proj)}${o.reason?" · "+esc(o.reason):""}</span></td><td class="l">${esc(n.name)}${n.moved_from?` <span class="mut">(from ${esc(n.moved_from)})</span>`:""} <span class="mut">${esc(n.team)} · ${money(n.salary)} · ${f1(n.proj)}</span></td><td class="gain">${s.gain>=0?"+":""}${f1(s.gain)}</td></tr>`}).join("")+"</tbody></table>";
  h+=`<div>Projected ${f1(j.proj_before)} → ${f1(j.proj_after)} (${j.gain>=0?"+":""}${f1(j.gain)}) · Salary ${money(j.salary_before)} → ${money(j.salary_after)}</div>`;
  h+='<table><thead><tr><th class="l">Slot</th><th class="l">Player</th><th class="l">Team</th><th>Salary</th><th>Proj</th></tr></thead><tbody>'+(j.lineup||[]).map(p=>
    `<tr><td class="l mut">${esc(p.slot)}</td><td class="l">${esc(p.name)}${p.kept?'<span class="lk" title="In a game that tips before the swap time">locked</span>':""}${p.status?` <span class="inj${p.status==="OUT"?" Out":""}">${esc(p.status)}</span>`:""}</td><td class="l">${esc(p.team)}</td><td>${money(p.salary)}</td><td>${f1(p.proj)}</td></tr>`).join("")+"</tbody></table>";
  return h}
document.addEventListener("fp:nbapool",()=>{
  tips=S.tips||[];
  if(!S.run){players=[];byId={};lineup={};result=null;msg="";draw();return}
  load();
});
draw();
})();
