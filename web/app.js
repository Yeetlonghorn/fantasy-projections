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
  let pl=[],plSet={},psort="mean",pdir=-1;
  const STATS=["pts","reb","ast","fg3m","stl","blk","tov"];
  const COLS=[["name","Player","l"],["team","Team","l"],["opp","Opp","l"],["tip_utc","Tip","l"],["injury_status","Status","l"],["minutes","Minutes","r"],["pts","PTS","r"],["reb","REB","r"],["ast","AST","r"],["fg3m","3PM","r"],["stl","STL","r"],["blk","BLK","r"],["tov","TOV","r"],["mean","DK points","r"],["market_share","Market share","r"]];
  const hide=s=>!s||["act","active"].includes(String(s).toLowerCase())?"":s;
  const f1=v=>v==null?"–":Number(v).toFixed(1);
  const tipFmt=t=>t&&!isNaN(new Date(t))?new Date(t).toLocaleTimeString([],{hour:"numeric",minute:"2-digit"}):"TBD";
  const DKT="DraftKings Classic points from the stats shown; double-double/triple-double bonus comes with the simulation";
  const drawPl=()=>{
    const q=$("nbaq").value.trim().toLowerCase();
    let rows=pl.filter(r=>!q||(r.name||"").toLowerCase().includes(q)||(r.team||"").toLowerCase().includes(q));
    const k=psort,nul=v=>v==null||v==="";
    rows=rows.map((r,i)=>[r,i]).sort((a,b)=>{const x=a[0][k],y=b[0][k];
      if(nul(x)||nul(y)){if(nul(x)&&nul(y)){if(k==="mean"){const mx=a[0].minutes,my=b[0].minutes;if(!nul(mx)&&!nul(my)&&mx!==my)return my-mx;if(nul(mx)!==nul(my))return nul(mx)?1:-1}return a[1]-b[1]}return nul(x)?1:-1}
      return (typeof x==="number"?x-y:String(x).localeCompare(String(y)))*pdir||a[1]-b[1]}).map(a=>a[0]);
    if(!pl.length){$("nbaptable").innerHTML="";return}
    const tipMin=`Recent minutes: average of the last ${plSet.recent_games} games played. Implied minutes from props come later.`;
    const cell=(r,s)=>{const v=r[s];if(v==null)return `<td>–</td>`;
      const src=(r.sources||{})[s];
      if(src==="fill")return `<td class="mut" title="No prop: per-minute rate × recent minutes">${f1(v)}</td>`;
      if(src==="market"){const n=(r.n_books||{})[s];return `<td title="Prop consensus, ${n==null?"?":n} book${n===1?"":"s"}">${f1(v)}</td>`}
      return `<td>${f1(v)}</td>`};
    $("nbaptable").innerHTML=`<table><thead><tr>`+COLS.map(c=>`<th class="${c[2]==="l"?"l":""}${psort===c[0]?" on":""}" data-k="${c[0]}"${c[0]==="minutes"?` title="${esc(tipMin)}"`:c[0]==="mean"?` title="${esc(DKT)}"`:""}>${c[1]}${psort===c[0]?(pdir>0?" ▲":" ▼"):""}</th>`).join("")+`</tr></thead><tbody>`+
      (rows.length?rows.map(r=>`<tr><td class="l">${esc(r.name)}${r.position?` <span class="mut sm">${esc(r.position)}</span>`:""}</td><td class="l">${esc(r.team)}</td><td class="l">${esc(r.opp)}</td><td class="l">${esc(tipFmt(r.tip_utc))}</td><td class="l">${esc(hide(r.injury_status))}</td><td title="${esc(r.minutes==null?"No games played yet":"Average of the last "+r.minutes_games+" games played")}">${f1(r.minutes)}</td>`+STATS.map(s=>cell(r,s)).join("")+`<td title="${esc(DKT)}">${f1(r.mean)}</td><td>${r.market_share==null?"–":Math.round(r.market_share*100)+"%"}</td></tr>`).join(""):`<tr><td class="l mut" colspan="${COLS.length}">No match.</td></tr>`)+"</tbody></table>";
    $("nbaptable").querySelectorAll("th").forEach(h=>h.onclick=()=>{const k=h.dataset.k;if(psort===k)pdir=-pdir;else{psort=k;pdir=COLS.find(c=>c[0]===k)[2]==="r"?-1:1}drawPl()});
  };
  $("nbaq").oninput=drawPl;
  const spread=g=>{const x=g.spread_home;if(x==null)return "–";const a=Math.abs(x).toFixed(1);return x<0?g.home_team+" -"+a:x>0?g.away_team+" -"+a:"PK"};
  const srcT={team_total:"from team total",spread_total:"from spread + total"};
  const implied=g=>g.away_implied==null||g.home_implied==null?"–":`<span title="${esc(srcT[g.away_implied_source]||"")}">${esc(g.away_team)} ${f1(g.away_implied)}</span> · <span title="${esc(srcT[g.home_implied_source]||"")}">${esc(g.home_team)} ${f1(g.home_implied)}</span>`;
  try{
    const days=await (await fetch("/api/nba/game_days")).json();
    if(!days.length){sel.innerHTML="<option>None yet</option>";sel.disabled=true;
      m.textContent="No NBA game days yet. The NBA schedule, odds and projections are still being built; this page fills in once they arrive.";return}
    sel.innerHTML=days.map(d=>`<option value="${esc(d.game_day)}">${new Date(d.game_day+"T12:00:00").toLocaleDateString([],{weekday:"short",month:"short",day:"numeric"})} · ${d.games} game${d.games===1?"":"s"}</option>`).join("");
    const di=days.findIndex(d=>d.default);sel.selectedIndex=di>=0?di:0;
    const go=async()=>{try{
      const gd=encodeURIComponent(sel.value);
      const gr=await fetch("/api/nba/games?game_day="+gd);
      if(!gr.ok)throw new Error(gr.status);
      const gs=(await gr.json()).games||[];
      $("nbagames").innerHTML=gs.length?`<table><tr><th class="l">Tip</th><th class="l">Game</th><th class="l">Status</th><th class="l">Spread</th><th>Total</th><th class="l">Implied</th></tr>`+gs.map(g=>{
        const sc=g.away_score==null||g.home_score==null?"":" "+g.away_score+"-"+g.home_score;
        const stt={scheduled:"Scheduled",in_progress:"Live"+sc,final:"Final"+sc,postponed:"Postponed",canceled:"Canceled"}[g.status]||g.status;
        return `<tr><td class="l">${esc(tipFmt(g.tip_utc))}</td><td class="l">${esc(g.away_team)} @ ${esc(g.home_team)}</td><td class="l">${esc(stt)}</td><td class="l">${esc(spread(g))}</td><td>${f1(g.total)}</td><td class="l">${implied(g)}</td></tr>`}).join("")+"</table>":"No games on this day.";
      const pr=await fetch("/api/nba/players?game_day="+gd);
      if(!pr.ok)throw new Error(pr.status);
      const pj=await pr.json();
      const qr=await fetch("/api/nba/projections?game_day="+gd);
      const j=qr.ok?await qr.json():{rows:[],unmatched:[]};
      const histNote="No box-score history yet, so Minutes is empty. It fills in after the one-time history download (python -m fp.ingest.nba_backfill, a few hours) or as games finish.";
      const by={};(j.rows||[]).forEach(p=>{by[p.player_id]=p});
      pl=(pj.rows||[]).map(r=>{const p=by[r.player_id];
        if(!p)return r;
        const o=Object.assign({},r);STATS.concat(["mean","market_share","sources","n_books"]).forEach(k=>{o[k]=p[k]});return o});
      plSet=pj.settings||{};
      $("nbaq").hidden=!pl.length;
      drawPl();
      if(!pl.length){m.textContent="No players for this game day yet. Refresh loads the NBA rosters.";return}
      const noHist=pl.every(r=>r.minutes==null);
      if(!qr.ok){m.title="";m.textContent="Could not load NBA projections (error "+qr.status+")."+(noHist?" "+histNote:"");return}
      if(j.rows&&j.rows.length){
        const when=j.created_at&&!isNaN(new Date(j.created_at))?new Date(j.created_at).toLocaleString([],{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"}):"";
        const um=j.unmatched||[];
        m.textContent=j.rows.length+" players with props projected"+(when?" · updated "+when:"");
        if(um.length){m.textContent+=" · "+um.length+" prop names not matched";
          m.title=um.slice(0,30).map(u=>u.name+" ("+(u.team||"?")+")").join(", ")+(um.length>30?", …":"")}
        else m.title="";
        if(noHist)m.textContent+=". "+histNote;
      }else{m.title="";m.textContent=noHist?histNote:"No NBA projections for this game day yet."}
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
