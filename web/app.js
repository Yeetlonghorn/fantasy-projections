const SCORINGS=[["std","Standard"],["half","Half PPR"],["ppr","PPR"],["dk","DraftKings"]];
const POS=["ALL","QB","RB","WR","TE","FLEX","DST","K","LB","DB","IDP"];
const NON_DK=["K","LB","DB","IDP"];  // DraftKings has no kickers / IDP
const NO_MKT=["K","LB","DB","IDP"];
const $=id=>document.getElementById(id);
const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const st={scoring:"ppr",pos:"ALL",week:null,rows:[],sort:"rank",dir:1,q:""};
const f1=v=>v==null?"":(+v).toFixed(1);
const STATS={QB:["pass_yds","pass_tds","pass_int","rush_yds"],RB:["rush_att","rush_yds","rush_tds","rec","rec_yds"],
 WR:["rec","rec_yds","rec_tds"],TE:["rec","rec_yds","rec_tds"],DST:[],
 ALL:["pass_yds","pass_tds","rush_yds","rush_tds","rec","rec_yds","rec_tds"],K:["fg_made","fg_made_0_39","fg_made_40_49","fg_made_50p","xp_made"],LB:["tackles"],DB:["tackles"],IDP:["tackles"],
 FLEX:["rush_att","rush_yds","rush_tds","rec","rec_yds","rec_tds"]};
const LBL={pass_yds:"Pass Yds",pass_tds:"Pass TD",pass_int:"INT",rush_att:"Rush Att",rush_yds:"Rush Yds",rush_tds:"Rush TD",rec:"Rec",rec_yds:"Rec Yds",rec_tds:"Rec TD",fg_made:"FG",fg_made_0_39:"0-39",fg_made_40_49:"40-49",fg_made_50p:"50+",xp_made:"XP",tackles:"Tackles"};

function head(){
  const cols=[["rank","Rank","l"],["name","Player","l"],["team","Team","l"],["opp","Opp","l"],["proj","Proj"],["p10","Floor"],["p90","Ceiling"]];
  STATS[st.pos].forEach(s=>cols.push(["s_"+s,LBL[s]]));
  if(!NO_MKT.includes(st.pos))cols.push(["market_share","Market %"]);
  if(st.scoring==="dk")cols.push(["salary","Salary"],["value","Value"]);
  st.cols=cols;
  $("thead").innerHTML="<tr>"+cols.map(([k,l,c])=>`<th data-k="${k}" class="${c||""} ${st.sort===k?"on":""}">${l}${st.sort===k?(st.dir>0?" ▲":" ▼"):""}</th>`).join("")+"</tr>";
  document.querySelectorAll("th").forEach(th=>th.onclick=()=>{const k=th.dataset.k;
    if(st.sort===k)st.dir*=-1;else{st.sort=k;st.dir=["rank","name","team","opp"].includes(k)?1:-1}render()});
}
function val(r,k){return k.startsWith("s_")?(r.stats[k.slice(2)]??-1):r[k]}
function render(){
  head();
  const q=st.q.toLowerCase();
  let rows=st.rows.filter(r=>!q||(r.name+" "+r.team+" "+r.position).toLowerCase().includes(q));
  rows.sort((a,b)=>{let x=val(a,st.sort),y=val(b,st.sort);
    if(x==null)x=-1e9;if(y==null)y=-1e9;
    return (typeof x==="string"?x.localeCompare(y):x-y)*st.dir});
  $("tbody").innerHTML=rows.map(r=>{
    const inj=r.injury?`<span class="inj ${esc(r.injury.status)}" title="${esc(r.injury.detail)}">${esc((r.injury.status||"").slice(0,4).toUpperCase())}</span>`:"";
    const stats=STATS[st.pos].map(s=>`<td class="mut">${r.stats[s]==null?"":(s.includes("yds")||s==="rush_att"?Math.round(r.stats[s]):f1(r.stats[s]))}</td>`).join("");
    const ms=r.market_share==null?"":`<span class="mkt" title="${Math.round(r.market_share*100)}% from market data"><i style="width:${r.market_share*100}%"></i></span> <span class="mut">${Math.round(r.market_share*100)}</span>`;
    const dk=st.scoring==="dk"?`<td>${r.salary?"$"+r.salary.toLocaleString():""}</td><td>${r.value?r.value.toFixed(2):""}</td>`:"";
    return `<tr><td class="l mut">${r.rank} <small>${r.pos_rank||""}</small></td><td class="l"><span class="pos ${r.position==="DEF"?"DST":r.position}">${esc(r.position)}</span> ${esc(r.name)}${inj}</td>
    <td class="l">${esc(r.team)}</td><td class="l mut">${esc(r.opp)}</td><td class="proj">${f1(r.proj)}${r.frozen_run_id!=null?' <span class="lock" title="Frozen at kickoff">🔒</span>':""}</td><td class="mut">${f1(r.p10)}</td><td class="mut">${f1(r.p90)}</td>${stats}${NO_MKT.includes(st.pos)?"":`<td>${ms}</td>`}${dk}</tr>`}).join("");
  $("msg").textContent=st.rows.length?(rows.length?"":"No matches."):"No projections for this week yet.";
  $("info").textContent=st.run?`run #${st.run} · ${rows.length} players`:"";
}
const GKEY="fp.gamesWindow";
async function loadGames(){
  const [s,w]=st.week.split("-");
  let gs=[];
  try{gs=await (await fetch(`/api/games?season=${s}&week=${w}`)).json()}catch(e){}
  const seen=new Map();  // window -> earliest kickoff, in kickoff order
  gs.filter(g=>g.kickoff_utc&&g.window).forEach(g=>{if(!seen.has(g.window))seen.set(g.window,g.kickoff_utc)});
  const tm=iso=>new Date(iso).toLocaleTimeString([],{hour:"numeric",minute:"2-digit"});
  $("games").innerHTML='<option value="">All games</option>'+[...seen].map(([w,ko])=>`<option value="${esc(w)}" data-ko="${esc(ko)}">${esc(w)} &amp; later (${tm(ko)})</option>`).join("");
  const saved=localStorage.getItem(GKEY);
  $("games").value=seen.has(saved)?saved:"";
  setFrom();
}
function setFrom(){
  const o=$("games").selectedOptions[0];
  st.from=o&&o.dataset.ko?o.dataset.ko:"";
  localStorage.setItem(GKEY,$("games").value);
}
async function load(){
  if(!st.week)return;
  $("msg").textContent="Loading…";
  const [s,w]=st.week.split("-");
  const r=await fetch(`/api/projections?season=${s}&week=${w}&scoring=${st.scoring}&position=${st.pos}${st.from?`&from_kickoff=${encodeURIComponent(st.from)}`:""}`);
  if(!r.ok){$("msg").textContent=(r.status===404||r.status===400)?"This position needs the latest server. Close the start.bat window and run start.bat again.":"Error "+r.status;return}
  const j=await r.json();st.rows=j.rows;st.run=j.run_id;render();
}
function ui(){
  $("tabs").innerHTML=SCORINGS.map(([k,l])=>`<button data-k="${k}" class="${k===st.scoring?"on":""}">${l}</button>`).join("");
  const pos=POS.filter(p=>!(st.scoring==="dk"&&NON_DK.includes(p)));
  $("pills").innerHTML=pos.map(p=>`<button data-k="${p}" class="${p===st.pos?"on":""}">${p}</button>`).join("");
  $("tabs").querySelectorAll("button").forEach(b=>b.onclick=()=>{st.scoring=b.dataset.k;if(st.scoring==="dk"&&NON_DK.includes(st.pos))st.pos="ALL";if(st.scoring!=="dk"&&["salary","value"].includes(st.sort))st.sort="rank",st.dir=1;ui();load()});
  $("pills").querySelectorAll("button").forEach(b=>b.onclick=()=>{st.pos=b.dataset.k;ui();load()});
}
async function initNba(){
  const m=$("nbamsg"),sel=$("gameday");
  let pl=[],plSet={},psort=null,pdir=1;
  const COLS=[["name","Player","l"],["team","Team","l"],["opp","Opp","l"],["tip_utc","Tip","l"],["injury_status","Status","l"],["minutes","Minutes","r"]];
  const hide=s=>!s||s==="Active"?"":s;
  const drawPl=()=>{
    const q=$("nbaq").value.trim().toLowerCase();
    let rows=pl.filter(r=>!q||(r.name||"").toLowerCase().includes(q)||(r.team||"").toLowerCase().includes(q));
    if(psort){const k=psort,nul=v=>v==null||v==="";
      rows=rows.map((r,i)=>[r,i]).sort((a,b)=>{const x=a[0][k],y=b[0][k];
        if(nul(x)||nul(y))return nul(x)&&nul(y)?a[1]-b[1]:nul(x)?1:-1;
        return (typeof x==="number"?x-y:String(x).localeCompare(String(y)))*pdir||a[1]-b[1]}).map(a=>a[0])}
    if(!pl.length){$("nbaptable").innerHTML="";return}
    const tip=t=>t&&!isNaN(new Date(t))?new Date(t).toLocaleTimeString([],{hour:"numeric",minute:"2-digit"}):"TBD";
    const tipMin=`Recent minutes: average of the last ${plSet.recent_games} games played. Implied minutes from props come later.`;
    $("nbaptable").innerHTML=`<table><thead><tr>`+COLS.map(c=>`<th class="${c[2]==="l"?"l":""}${psort===c[0]?" on":""}" data-k="${c[0]}"${c[0]==="minutes"?` title="${esc(tipMin)}"`:""}>${c[1]}${psort===c[0]?(pdir>0?" ▲":" ▼"):""}</th>`).join("")+`</tr></thead><tbody>`+
      (rows.length?rows.map(r=>`<tr><td class="l">${esc(r.name)}${r.position?` <span class="mut sm">${esc(r.position)}</span>`:""}</td><td class="l">${esc(r.team)}</td><td class="l">${esc(r.opp)}</td><td class="l">${esc(tip(r.tip_utc))}</td><td class="l">${esc(hide(r.injury_status))}</td><td title="${esc(r.minutes==null?"No games played yet":"Average of the last "+r.minutes_games+" games played")}">${r.minutes==null?"–":esc(Number(r.minutes).toFixed(1))}</td></tr>`).join(""):`<tr><td class="l mut" colspan="6">No match.</td></tr>`)+"</tbody></table>";
    $("nbaptable").querySelectorAll("th").forEach(h=>h.onclick=()=>{const k=h.dataset.k;if(psort===k)pdir=-pdir;else{psort=k;pdir=k==="minutes"?-1:1}drawPl()});
  };
  $("nbaq").oninput=drawPl;
  try{
    const days=await (await fetch("/api/nba/game_days")).json();
    if(!days.length){sel.innerHTML="<option>None yet</option>";sel.disabled=true;
      m.textContent="No NBA game days yet. The NBA schedule, odds and projections are still being built; this page fills in once they arrive.";return}
    sel.innerHTML=days.map(d=>`<option value="${esc(d.game_day)}">${new Date(d.game_day+"T12:00:00").toLocaleDateString([],{weekday:"short",month:"short",day:"numeric"})} · ${d.games} game${d.games===1?"":"s"}</option>`).join("");
    const di=days.findIndex(d=>d.default);sel.selectedIndex=di>=0?di:0;
    const go=async()=>{try{
      const gr=await fetch("/api/nba/games?game_day="+encodeURIComponent(sel.value));
      if(!gr.ok)throw new Error(gr.status);
      const gs=(await gr.json()).games||[];
      $("nbagames").innerHTML=gs.length?`<table><tr><th class="l">Tip</th><th class="l">Game</th><th class="l">Status</th></tr>`+gs.map(g=>{
        const sc=g.away_score==null||g.home_score==null?"":" "+g.away_score+"-"+g.home_score;
        const stt={scheduled:"Scheduled",in_progress:"Live"+sc,final:"Final"+sc,postponed:"Postponed",canceled:"Canceled"}[g.status]||g.status;
        return `<tr><td class="l">${esc(g.tip_utc&&!isNaN(new Date(g.tip_utc))?new Date(g.tip_utc).toLocaleTimeString([],{hour:"numeric",minute:"2-digit"}):"TBD")}</td><td class="l">${esc(g.away_team)} @ ${esc(g.home_team)}</td><td class="l">${esc(stt)}</td></tr>`}).join("")+"</table>":"No games on this day.";
      const pr=await fetch("/api/nba/players?game_day="+encodeURIComponent(sel.value));
      if(!pr.ok)throw new Error(pr.status);
      const pj=await pr.json();
      pl=pj.rows||[];plSet=pj.settings||{};
      $("nbaq").hidden=!pl.length;
      drawPl();
      if(!pl.length){m.textContent="No players for this game day yet. Refresh loads the NBA rosters.";return}
      if(pl.every(r=>r.minutes==null)){m.textContent="No box-score history yet, so Minutes is empty. It fills in after the one-time history download (python -m fp.ingest.nba_backfill, a few hours) or as games finish.";return}
      const j=await (await fetch("/api/nba/projections?game_day="+encodeURIComponent(sel.value))).json();
      m.textContent=j.rows&&j.rows.length?j.rows.length+" players projected; the NBA table comes in a later update.":"No NBA projections for this game day yet.";
    }catch(e){$("nbagames").innerHTML="";$("nbaptable").innerHTML="";$("nbaq").hidden=true;m.textContent="Could not reach the server."}};
    sel.onchange=go;go();
  }catch(e){m.textContent="Could not reach the server."}
}
async function init(){
  if(window.fpSport==="nba"){return initNba()}
  const ws=await (await fetch("/api/weeks")).json();
  $("week").innerHTML=ws.map(w=>`<option value="${w.season}-${w.week}">${w.season} Week ${w.week}</option>`).join("");
  st.week=ws.length?$("week").value:null;
  $("week").onchange=async()=>{st.week=$("week").value;await loadGames();load()};
  $("games").onchange=()=>{setFrom();load()};
  $("q").oninput=e=>{st.q=e.target.value;render()};
  ui();head();if(st.week){await loadGames();load()}else $("msg").textContent="No projection runs yet.";
}
init();
