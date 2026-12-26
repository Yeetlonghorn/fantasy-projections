const SCORINGS=[["std","Standard"],["half","Half PPR"],["ppr","PPR"],["dk","DraftKings"]];
const POS=["ALL","QB","RB","WR","TE","FLEX","DST","K","LB","DB","IDP"];
const NON_DK=["K","LB","DB","IDP"];  // DraftKings has no kickers / IDP
const NO_MKT=["K","LB","DB","IDP"];
const lg=window.fpLeague;  // the Owner's ESPN leagues (league.js)
const $=id=>document.getElementById(id);
// NBA team flag text joins its parts with "; ": name each part by its check. "points fit ..." (ADR 0019), "points under / over the ..." (ADR 0044) and
// "points scale ..." (older runs) = the team-total check; "<name> fitted to N min (warning above W)" = a player
// the points fit pushed over the minutes warning; anything else = the 240-minute fill.
const flagText=f=>String(f).split("; ").map(x=>(x.indexOf("points ")===0?"Points check: ":
  / fitted to [\d.]+ min \(warning above /.test(x)?"Minutes warning: ":"Minutes check: ")+x).join("\n");
const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const st={scoring:"ppr",pos:"ALL",week:null,rows:[],sort:"rank",dir:1,q:""};
const f1=v=>v==null?"":(+v).toFixed(1);
const NO_PROPS="No book has a prop on him this close to kickoff, so he is projected as not playing: 0 points. If a price appears, the next refresh projects him again.";  // ADR 0047
const STATS={QB:["pass_yds","pass_tds","pass_int","rush_yds"],RB:["rush_att","rush_yds","rush_tds","rec","rec_yds"],
 WR:["rec","rec_yds","rec_tds"],TE:["rec","rec_yds","rec_tds"],DST:[],
 ALL:["pass_yds","pass_tds","rush_yds","rush_tds","rec","rec_yds","rec_tds"],K:["fg_made","fg_made_0_39","fg_made_40_49","fg_made_50p","xp_made"],LB:["tackles"],DB:["tackles"],IDP:["tackles"],
 FLEX:["rush_att","rush_yds","rush_tds","rec","rec_yds","rec_tds"]};
const LBL={pass_yds:"Pass Yds",pass_tds:"Pass TD",pass_int:"INT",rush_att:"Rush Att",rush_yds:"Rush Yds",rush_tds:"Rush TD",rec:"Rec",rec_yds:"Rec Yds",rec_tds:"Rec TD",fg_made:"FG",fg_made_0_39:"0-39",fg_made_40_49:"40-49",fg_made_50p:"50+",xp_made:"XP",tackles:"Tackles"};

function head(){
  const cols=[["rank",'<span class="long">Rank</span><span class="short">#</span>',"l"],["name","Player","l"],["team","Team","l"],["opp","Opp","l"],["proj","Proj","pl"],["p10","Floor"],["p90","Ceiling"]];
  STATS[st.pos].forEach(s=>cols.push(["s_"+s,LBL[s]]));
  if(st.scoring==="dk")cols.push(["salary","Salary"],["value","Value"]);
  if(!NO_MKT.includes(st.pos))cols.push(["market_share","Market"]);
  st.cols=cols;
  $("thead").innerHTML="<tr>"+cols.map(([k,l,c])=>`<th data-k="${k}" class="${c||""} ${st.sort===k?"on":""}">${l}${st.sort===k?(st.dir>0?" ▲":" ▼"):""}</th>`).join("")+"</tr>";
  document.querySelectorAll("th").forEach(th=>th.onclick=()=>{const k=th.dataset.k;
    if(st.sort===k)st.dir*=-1;else{st.sort=k;st.dir=["rank","name","team","opp"].includes(k)?1:-1}render()});
}
function val(r,k){return k.startsWith("s_")?(r.stats[k.slice(2)]??-1):r[k]}
function render(){
  head();
  const q=st.q.toLowerCase();
  let rows=st.rows.filter(r=>lg.shows(r)&&(!q||(r.name+" "+r.team+" "+r.position).toLowerCase().includes(q)));
  rows.sort((a,b)=>{let x=val(a,st.sort),y=val(b,st.sort);
    if(x==null)x=-1e9;if(y==null)y=-1e9;
    return (typeof x==="string"?x.localeCompare(y):x-y)*st.dir});
  $("tbody").innerHTML=rows.map(r=>{
    const np=r.no_props?`<span class="inj warn" title="${NO_PROPS}">NO PROPS</span>`:"";
    const inj=r.injury?`<span class="inj ${esc(r.injury.status)}" title="${esc((r.injury.detail||"")+(r.injury.carried_out&&!r.no_props?" · Out last week, no news yet: projected as if he plays":""))}">${esc((r.injury.status||"").slice(0,4).toUpperCase())}</span>`:"";
    const stats=STATS[st.pos].map(s=>{const v=r.stats[s];if(v==null)return "<td></td>";
      const t=s.includes("yds")||s==="rush_att"?Math.round(v):f1(v);
      if((r.sources||{})[s]==="market"){const n=(r.n_books||{})[s];return `<td title="Prop consensus, ${n==null?"?":n} book${n===1?"":"s"}">${t}</td>`}
      return `<td class="mut" title="${r.no_props?NO_PROPS:"No prop: usage model fill-in"}">${t}</td>`}).join("");
    const ms=r.market_share==null?"–":Math.round(r.market_share*100)+"%";
    const dk=st.scoring==="dk"?`<td>${r.salary?"$"+r.salary.toLocaleString():""}</td><td>${r.value?r.value.toFixed(2):""}</td>`:"";
    const lc=lg.rowClass(r);
    return `<tr${lc?` class="${lc}"`:""}><td class="l mut">${r.rank} <small>${r.pos_rank||""}</small></td><td class="l"><span class="pos ${r.position==="DEF"?"DST":r.position}">${esc(r.position)}</span> ${esc(r.name)}${inj}${np}${lg.tag(r,st.scoring)}</td>
    <td class="l">${esc(r.team)}</td><td class="l mut">${esc(r.opp)}</td><td class="proj pl">${f1(r.proj)}${r.frozen_run_id!=null?'<span class="lock" title="Frozen at kickoff">🔒</span>':""}</td><td class="mut">${f1(r.p10)}</td><td class="mut">${f1(r.p90)}</td>${stats}${dk}${NO_MKT.includes(st.pos)?"":`<td>${ms}</td>`}</tr>`}).join("");
  $("msg").textContent=st.rows.length?(rows.length?"":"No matches."):st.scoring==="league"&&st.run?"No league points for this week: its projections were made before league scoring was added. Refresh data adds them for games that have not started.":"No projections for this week yet.";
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
  const n=st.asked=(st.asked||0)+1;
  const [s,w]=st.week.split("-");
  const [r]=await Promise.all([fetch(`/api/projections?season=${s}&week=${w}&scoring=${st.scoring}${st.scoring==="league"?`&league_id=${lg.league.league_id}`:""}&position=${st.pos}${st.from?`&from_kickoff=${encodeURIComponent(st.from)}`:""}`),lg.loadWeek(s,w)]);
  if(n!==st.asked)return;  // a newer choice is already loading
  if(!r.ok){$("msg").textContent=st.scoring==="league"&&r.status===404?"This league is no longer connected here. Reload the page.":(r.status===404||r.status===400)?"This position needs the latest server. Close the start.bat window and run start.bat again.":"Error "+r.status;return}
  const j=await r.json();st.rows=j.rows;st.run=j.run_id;render();lg.draw(st.scoring);
}
// the league tab offers only the positions the league starts
const inLeague=p=>({ALL:["QB","RB","WR","TE","DST"],FLEX:["RB","WR","TE"],IDP:["LB","DB"]}[p]||[p]).some(x=>lg.league.positions.includes(x));
function ui(){
  if(st.scoring==="league"&&!lg.league)st.scoring="ppr";
  $("tabs").innerHTML=(lg.league?[["league","My league"],...SCORINGS]:SCORINGS).map(([k,l])=>`<button data-k="${k}" class="${k===st.scoring?"on":""}">${l}</button>`).join("");
  const pos=POS.filter(p=>!(st.scoring==="dk"&&NON_DK.includes(p))&&(st.scoring!=="league"||inLeague(p)));
  if(!pos.includes(st.pos))st.pos="ALL";
  $("pills").innerHTML=pos.map(p=>`<button data-k="${p}" class="${p===st.pos?"on":""}">${p}</button>`).join("");
  $("tabs").querySelectorAll("button").forEach(b=>b.onclick=()=>{st.scoring=b.dataset.k;lg.useTab(st.scoring);if(st.scoring==="dk"&&NON_DK.includes(st.pos))st.pos="ALL";if(st.scoring!=="dk"&&["salary","value"].includes(st.sort))st.sort="rank",st.dir=1;ui();load()});
  $("pills").querySelectorAll("button").forEach(b=>b.onclick=()=>{st.pos=b.dataset.k;ui();load()});
}
async function initNba(){
  const m=$("nbamsg"),sel=$("gameday");
  let pl=[],plSet={},psort="mean",pdir=-1,sal=null,slates=[],dkSuf="",dkTitle0="",tm={};
  const dk=$("nbadk"),ss=$("nbaslate"),LSK=d=>"fp.nbaSlate."+d;
  const errT=async r=>{try{const j=await r.json();return j.detail||r.status}catch(e){return r.status}};
  const STATS=["pts","reb","ast","fg3m","stl","blk","tov"];
  const COLS=[["name","Player","l"],["team","Team","l"],["opp","Opp","l"],["tip_utc","Tip","l"],["status","Status","l"],["minutes","Minutes","r"],["play_chance","Play %","r"],["minutes_if_plays","If plays","r"],["pts","PTS","r"],["reb","REB","r"],["ast","AST","r"],["fg3m","3PM","r"],["stl","STL","r"],["blk","BLK","r"],["tov","TOV","r"],["mean","DK points","r"],["p10","Floor","r"],["p50","Median","r"],["p90","Ceiling","r"],["salary","Salary","r"],["value","Value","r"],["market_share","Market","r"]];
  const STL={OUT:"OUT",DOUBT:"Doubtful",QUES:"Questionable",PROB:"Probable"};
  const isOut=r=>r.minutes_source==="out"||r.status==="OUT";
  // red S: the team's RotoWire lineup is posted (some teammate has a starter tag) and this player is not in it; not shown for OUT
  const benched=r=>!r.starter&&!isOut(r)&&pl.some(x=>x.team===r.team&&x.starter);
  const stTip=r=>{const inj=r._run?(r.status?STL[r.status]||r.status:"no tag"):r.injury||"no tag",sp=r.starter==="confirmed"?" · confirmed starter":r.starter==="expected"?" · expected starter":benched(r)?" · not in the starting five":"";
    if(r.status_source==="rotowire")return "RotoWire lineups: "+inj+sp;
    if(r.status_source==="sleeper")return "Sleeper injury status: "+(r._run?STL[r.status]||r.status:r.injury||r.status);
    return "No injury news"+sp};
  // Status column: OUT, or the starter S chip. Other injury tags (DOUBT, QUES, GTD, DTD, PROB) show as a chip after the position.
  const stCell=r=>{if(isOut(r))return `<td class="l" title="${esc(stTip(r)+(r.status==="DOUBT"?" · Doubtful counts as OUT: 0 minutes":""))}"><span class="out">${r.status==="DOUBT"?"DOUBT":"OUT"}</span></td>`;
    const sc=r.starter?`<span class="st${r.starter==="confirmed"?" on":""}">S</span>`:benched(r)?`<span class="st no">S</span>`:"";
    return `<td class="l" title="${esc(stTip(r))}">${sc}</td>`};
  const stSort=r=>isOut(r)?0:r.starter==="confirmed"?1:r.starter==="expected"?2:benched(r)?3:null;
  const injChip=r=>!r.status||isOut(r)?"":` <span class="inj${r.status==="DOUBT"?" Doubtful":""}" title="${esc(stTip(r))}">${esc(r.status)}</span>`;
  const pulledChip=r=>{if(!r.props_pulled_at)return "";const d=new Date(r.props_pulled_at),w=isNaN(d)?r.props_pulled_at:d.toLocaleString([],{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"});
    return ` <span class="inj warn" title="${esc("Props pulled: this player's props disappeared at "+w+". Projection unchanged (warning only).")}">Props</span>`};
  // ADR 0023: a player's own minutes flags (spot starter's raised fill baseline, past 1.5x it), in hover words.
  const minFlags=r=>!r.minutes_flag||isOut(r)?[]:r.minutes_flag.split("; ").map(t=>/^Spot starter/.test(t)?r.name+": "+t:"Minutes check: "+r.name+" at "+t);
  const f1=v=>v==null?"–":Number(v).toFixed(1);
  const tipFmt=t=>t&&!isNaN(new Date(t))?new Date(t).toLocaleTimeString([],{hour:"numeric",minute:"2-digit"}):"TBD";
  const PTIP={p10:"10th percentile of simulated DK points (a bad night). For a player tagged Questionable, GTD, DTD or Probable, Floor, Median and Ceiling include his chance of sitting; DK points do not. For a player without props they also include the chance he never enters the game (Play %), so under 50% his Median is 0",p50:"50th percentile (a typical night)",p90:"90th percentile (a great night)"};
  const dkTip=r=>DKT+(r.bonus>0.05?" · includes +"+r.bonus.toFixed(1)+" expected DD/TD bonus":"");
  // ADR 0046: until the news is in, the optimizer counts part of a Questionable player's points. DK points stay the full number.
  const cut=r=>r.optimizer_points==null?"":` <span class="mut sm" title="${esc(`The optimizer counts ${f1(r.optimizer_points)} of his ${f1(r.mean)} DK points until RotoWire confirms him as a starter or his tag is gone. Value uses the same number.`)}">${Math.round(r.play_share*100)}% to play: ${f1(r.optimizer_points)}</span>`;
  const DKT="DraftKings Classic points: average of 5,000 simulated games (each a whole box score: 240 minutes a team, and every stat adds up), including the expected double-double/triple-double bonus";
  const drawPl=()=>{
    const q=$("nbaq").value.trim().toLowerCase();
    let rows=(sal?pl.filter(r=>sal.has(r.game_id)):pl).filter(r=>!q||(r.name||"").toLowerCase().includes(q)||(r.team||"").toLowerCase().includes(q));
    const k=psort,nul=v=>v==null||v==="";
    rows=rows.map((r,i)=>[r,i]).sort((a,b)=>{const x=k==="status"?stSort(a[0]):a[0][k],y=k==="status"?stSort(b[0]):b[0][k];
      if(nul(x)||nul(y)){if(nul(x)&&nul(y)){if(k==="mean"){const mx=a[0].minutes,my=b[0].minutes;if(!nul(mx)&&!nul(my)&&mx!==my)return my-mx;if(nul(mx)!==nul(my))return nul(mx)?1:-1}return a[1]-b[1]}return nul(x)?1:-1}
      return (typeof x==="number"?x-y:String(x).localeCompare(String(y)))*pdir||a[1]-b[1]}).map(a=>a[0]);
    if(!pl.length){$("nbaptable").innerHTML="";return}
    const tipMin="Projected minutes. Players with props: the minutes their props imply. Others: the minutes the prop players leave of 240 (plus expected overtime), split by what each usually plays with the same teammates available: recent games and games with the same players out count most, position a little. While fewer than 5 of a team's players have props, a model fitted on every player's past games splits them instead. Without props, Minutes = chance to play × minutes if he plays. Hover a cell for details. OUT players get 0.";
    const tipChance="Chance that a player without props enters the game at all, if he is active. Players with props show –.",tipIf="Minutes of a player without props if he enters the game. Players with props show –: their Minutes already are that.";
    const chanceTip=r=>r.play_chance==null?"":`${Math.round(r.play_chance*100)}% chance to enter the game × ${f1(r.minutes_if_plays)} min if he does = ${f1(r.minutes)} projected minutes`+(r.status?" · his "+(STL[r.status]||r.status)+" tag is not in this chance; Floor, Median and Ceiling include both":"");
    const minTip=r=>{const s=r.minutes_source;
      if(isOut(r))return "OUT: 0 minutes; his teammates without props share them";
      if(!s)return r.minutes==null?"No games played yet":"Average of the last "+r.minutes_games+" games played";
      const X=f1(r.minutes),R=f1(r.recent_minutes);
      if(s==="props"||s==="props-position"||s==="props-thin")return `Projected ${X} min: implied by props ${f1(r.implied_minutes)} min`+(r.combo_minutes==null?"":` (combos: ${f1(r.combo_minutes)} min)`)+(r.recent_minutes==null?"":` · recent minutes ${R} (not blended in)`)+(s==="props-position"?" · implied from position-average rates (no box-score history): rough":"")+(s==="props-thin"?" · few box-score minutes behind the rates, so they lean on the position average: rough":"");
      if(s==="recent")return `Projected ${X} min: recent minutes (props did not imply minutes)`;
      const t=tm[r.team]||{};
      return `No props: recent minutes ${R} (games he played of the team's last 10, divided by at least 5). Gets a share of the ${f1(t.target_minutes!=null&&t.market_minutes!=null?Math.max(0,t.target_minutes-t.market_minutes):null)} minutes the prop players leave, by what he usually plays with today's players available (while fewer than 5 of the team's players have props: by a model fitted on every player's past games)`+(t.out_minutes>0?` (the team has ${f1(t.out_minutes)} OUT minutes)`:"")+(r.play_chance==null?"":". "+chanceTip(r))};
    // One yellow "!" after the team: the team's flags (on every row of the team), except a "<name> fitted to N min
    // (warning above W)" part, which shows on that player's row only; plus this player's own minutes flags.
    const FIT=/^(.*) fitted to [\d.]+ min \(warning above /;
    const teamFlags=(t,r)=>!t||!t.flag?[]:String(t.flag).split("; ").filter(x=>{const f=FIT.exec(x);return !f||f[1]===r.name}).map(flagText);
    const teamCell=r=>{const t=tm[r.team],w=teamFlags(t,r).concat(minFlags(r));return esc(r.team)+(w.length?` <span class="inj flag" title="${esc(w.join("\n"))}">!</span>`:"")};
    const cell=(r,s)=>{const v=r[s];if(v==null)return `<td>–</td>`;
      const src=(r.sources||{})[s];
      if(src==="fill"){const t=tm[r.team]||{},k=t.props_locked&&r.minutes_source==="fill"&&(s==="pts"||s==="fg3m")?t.points_scale:null;   // ADR 0044
        return `<td class="mut" title="No prop: per-minute rate × projected minutes${k==null?"":` × ${k.toFixed(2)}, the factor that makes the team's points equal its team total`}">${f1(v)}</td>`}
      if(src==="market"){const n=(r.n_books||{})[s];return `<td title="Prop consensus, ${n==null?"?":n} book${n===1?"":"s"}">${f1(v)}</td>`}
      return `<td>${f1(v)}</td>`};
    $("nbaptable").innerHTML=`<table><thead><tr>`+COLS.map(c=>`<th class="${c[2]==="l"?"l":""}${psort===c[0]?" on":""}" data-k="${c[0]}"${!sal&&(c[0]==="salary"||c[0]==="value")?` title="Pick a slate to see salaries"`:c[0]==="minutes"?` title="${esc(tipMin)}"`:c[0]==="play_chance"?` title="${esc(tipChance)}"`:c[0]==="minutes_if_plays"?` title="${esc(tipIf)}"`:c[0]==="mean"?` title="${esc(DKT)}"`:PTIP[c[0]]?` title="${esc(PTIP[c[0]])}"`:""}>${c[1]}${psort===c[0]?(pdir>0?" ▲":" ▼"):""}</th>`).join("")+`</tr></thead><tbody>`+
      (rows.length?rows.map(r=>`<tr${isOut(r)?' class="mut"':""}><td class="l">${esc(r.name)}${sal&&r.dkpos?` <span class="mut sm" title="DK roster slots: ${esc(r.dkslots)}">${esc(r.dkpos)}</span>`:r.position?` <span class="mut sm">${esc(r.position)}</span>`:""}${injChip(r)}${pulledChip(r)}</td><td class="l">${teamCell(r)}</td><td class="l">${esc(r.opp)}</td><td class="l">${esc(tipFmt(r.tip_utc))}</td>${stCell(r)}<td title="${esc(minTip(r))}">${f1(isOut(r)?0:r.minutes)}</td>${r.play_chance==null?"<td class=\"mut\">–</td><td class=\"mut\">–</td>":`<td title="${esc(chanceTip(r))}">${Math.round(r.play_chance*100)}%</td><td title="${esc(chanceTip(r))}">${f1(r.minutes_if_plays)}</td>`}`+STATS.map(s=>cell(r,s)).join("")+`<td title="${esc(dkTip(r))}">${f1(r.mean)}${cut(r)}${r.frozen_run_id!=null?` <span class="lock" title="Frozen at tip-off (numbers from run ${esc(r.frozen_run_id)})">🔒</span>`:""}</td><td>${f1(r.p10)}</td><td>${f1(r.p50)}</td><td>${f1(r.p90)}</td><td>${sal&&r.salary!=null?"$"+r.salary.toLocaleString("en-US"):"–"}</td><td>${sal&&r.value!=null?r.value.toFixed(2):"–"}</td><td>${r.market_share==null?"–":Math.round(r.market_share*100)+"%"}</td></tr>`).join(""):`<tr><td class="l mut" colspan="${COLS.length}">No match.</td></tr>`)+"</tbody></table>";
    $("nbaptable").querySelectorAll("th").forEach(h=>h.onclick=()=>{const k=h.dataset.k;if(psort===k)pdir=-pdir;else{psort=k;pdir=COLS.find(c=>c[0]===k)[2]==="r"?-1:1}drawPl()});
  };
  $("nbaq").oninput=drawPl;
  const noDk="No DraftKings salaries for this game day yet. Refresh downloads them; if DraftKings blocks the download, export the salary CSV from a DraftKings NBA contest and use Import DK salaries.";
  const dkMsg=()=>{ // append the unmatched-DK-names note to the message line (replacing an earlier one)
    if(dkSuf&&m.textContent.endsWith(dkSuf)){m.textContent=m.textContent.slice(0,-dkSuf.length);m.title=dkTitle0}
    dkSuf="";dkTitle0=m.title;
    if(sal&&sal.um.length){dkSuf=" · "+sal.um.length+" DK names not matched";m.textContent+=dkSuf;
      const t=sal.um.slice(0,30).map(u=>u.name+" ("+(u.team||"?")+")").join(", ")+(sal.um.length>30?", …":"");
      m.title=(m.title?m.title+"\n":"")+"DK: "+t}};
  const applySlate=async(gd)=>{
    sal=null;pl.forEach(r=>{r.salary=r.value=r.dkpos=r.dkslots=null});
    const v=ss.value;
    if(v&&v!=="all"&&!ss.options[ss.selectedIndex].disabled){
      const r=await fetch("/api/nba/salaries?game_day="+gd+"&draft_group_id="+encodeURIComponent(v));
      if(!r.ok){try{localStorage.removeItem(LSK(sel.value))}catch(e){}
        ss.value="all";dk.textContent="Could not load salaries for this slate (error "+r.status+").";dk.hidden=false;
        drawPl();dkMsg();return}
      {const j=await r.json(),by={};
        j.rows.forEach(x=>{if(x.player_id)by[x.player_id]=x});
        pl.forEach(p=>{const x=by[p.player_id];if(!x)return;p.salary=x.salary;p.dkpos=x.position;p.dkslots=x.roster_positions;
          const v=p.optimizer_points??p.mean;p.value=v!=null&&x.salary>0?v/(x.salary/1000):null});
        sal=new Set(j.game_ids);sal.um=j.unmatched||[]}
    }
    drawPl();dkMsg()};
  const loadSlates=async(gd)=>{
    const r=await fetch("/api/nba/slates?game_day="+gd);
    const j=r.ok?await r.json():{slates:[],blocked:null};
    slates=j.slates||[];
    if(!slates.length){ss.innerHTML='<option disabled selected>No DK slates</option>';ss.disabled=true;
      dk.textContent=j.blocked||noDk;dk.hidden=false;return applySlate(gd)}
    ss.disabled=false;
    // a block on the last refresh: these are the salaries saved earlier, so say so (a new slate may be missing)
    if(j.blocked){dk.textContent="DraftKings blocked the last download; these are the salaries saved earlier. If a slate is missing, use Import DK salaries.";dk.hidden=false}
    else{dk.hidden=true;dk.textContent=""}
    ss.innerHTML=slates.map(s=>`<option value="${s.draft_group_id}">${esc(s.label)} · ${s.games} game${s.games===1?"":"s"} · ${esc(tipFmt(s.start_utc))}${s.locked?" · started":""}</option>`).join("")+'<option value="all">All games</option>';
    let want=null;try{want=localStorage.getItem(LSK(sel.value))}catch(e){}
    const d=slates.find(s=>s.default);
    const ok=want&&[].some.call(ss.options,o=>o.value===want);
    ss.value=ok?want:d?String(d.draft_group_id):"all";
    return applySlate(gd)};
  ss.onchange=async()=>{try{localStorage.setItem(LSK(sel.value),ss.value)}catch(e){}
    try{await applySlate(encodeURIComponent(sel.value))}catch(e){m.textContent="Could not reach the server."}};
  $("nbaimp").onclick=()=>$("nbaimpfile").click();
  $("nbaimpfile").onchange=async()=>{
    const f=$("nbaimpfile").files[0];if(!f)return;
    const b=$("nbaimp");b.disabled=true;b.textContent="Importing…";
    try{
      const r=await fetch("/api/nba/slates/import?label="+encodeURIComponent(f.name.replace(/\.csv$/i,"")),
        {method:"POST",headers:{"Content-Type":"text/csv"},body:await f.text()});
      if(!r.ok){dk.textContent="Import failed: "+await errT(r);dk.hidden=false;return}
      const j=await r.json();
      try{localStorage.setItem(LSK(j.game_day),String(j.draft_group_id))}catch(e){}
      const i=[].findIndex.call(sel.options,o=>o.value===j.game_day);
      if(i<0){const wd=new Date(j.game_day+"T12:00:00").toLocaleDateString([],{weekday:"short",month:"short",day:"numeric"});
        dk.textContent=`Imported ${j.label} — ${j.rows} players for ${wd}. That day isn't in the Game day list yet; it appears once the schedule includes it.`;dk.hidden=false;return}
      sel.selectedIndex=i;
      await sel.onchange();
      dk.textContent=`Imported ${j.label} — ${j.rows} players`+(j.kept?" (slate already started: kept the earlier salaries)":"");dk.hidden=false;
    }catch(e){dk.textContent="Import failed: "+e;dk.hidden=false}
    finally{b.disabled=false;b.textContent="Import DK salaries (CSV)";$("nbaimpfile").value=""}};
  try{
    const days=await (await fetch("/api/nba/game_days")).json();
    if(!days.length){sel.innerHTML="<option>None yet</option>";sel.disabled=true;
      m.textContent="No NBA game days yet. The NBA schedule, odds and projections are still being built; this page fills in once they arrive.";return}
    sel.innerHTML=days.map(d=>`<option value="${esc(d.game_day)}">${new Date(d.game_day+"T12:00:00").toLocaleDateString([],{weekday:"short",month:"short",day:"numeric"})} · ${d.games} game${d.games===1?"":"s"}</option>`).join("");
    const di=days.findIndex(d=>d.default);sel.selectedIndex=di>=0?di:0;
    const go=async()=>{try{
      const gd=encodeURIComponent(sel.value);
      const pr=await fetch("/api/nba/players?game_day="+gd);
      if(!pr.ok)throw new Error(pr.status);
      const pj=await pr.json();
      const qr=await fetch("/api/nba/projections?game_day="+gd);
      const j=qr.ok?await qr.json():{rows:[],unmatched:[]};
      const histNote="No box-score history yet, so Minutes is empty. It fills in after the one-time history download (python -m fp.ingest.nba_backfill, a few hours) or as games finish.";
      const by={};(j.rows||[]).forEach(p=>{by[p.player_id]=p});
      pl=(pj.rows||[]).map(r=>{const p=by[r.player_id];
        if(!p)return r;
        const o=Object.assign({},r);STATS.concat(["mean","market_share","sources","n_books","minutes","implied_minutes","recent_minutes","combo_minutes","minutes_source","status","status_source","starter","props_pulled_at","minutes_flag","play_chance","minutes_if_plays","play_share","optimizer_points","p10","p50","p90","sd","bonus","frozen_run_id"]).forEach(k=>{o[k]=p[k]});o._run=true;return o});
      plSet=pj.settings||{};tm={};(j.teams||[]).forEach(t=>{tm[t.team]=t});
      $("nbaq").hidden=!pl.length;
      await loadSlates(gd);
      if(!pl.length){m.textContent="No players for this game day yet. Refresh loads the NBA rosters.";return}
      const noHist=pl.every(r=>r.minutes==null);
      if(!qr.ok){m.title="";m.textContent="Could not load NBA projections (error "+qr.status+")."+(noHist?" "+histNote:"");return}
      if(j.rows&&j.rows.length){
        const when=j.created_at&&!isNaN(new Date(j.created_at))?new Date(j.created_at).toLocaleString([],{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"}):"";
        const um=j.unmatched||[];
        const np=j.rows.filter(x=>x.minutes_source!=="fill"&&x.minutes_source!=="out").length,no=j.rows.filter(x=>x.minutes_source==="out").length,npp=j.rows.filter(x=>x.props_pulled_at).length;
        const nq=j.rows.filter(x=>x.optimizer_points!=null);
        const nfz=j.rows.filter(x=>x.frozen_run_id!=null).length;
        const fl=(j.teams||[]).filter(t=>t.flag);
        const future=sel.value>new Intl.DateTimeFormat("en-CA",{timeZone:"America/New_York"}).format(new Date());   // later than today (ET)
        m.textContent=j.rows.length+" players projected ("+np+" with props)"+(no?" · "+no+" OUT (0 minutes)":"")+(npp?" · "+npp+" with props pulled":"")+(nq.length?" · "+nq.length+" Questionable: the optimizer and Value count "+Math.round(nq[0].play_share*100)+"% of their points":"")+(future?" · Lineups not posted yet: RotoWire's lineups for later days are for subscribers, so injuries come from Sleeper and there are no starters until game day":!j.rows.some(x=>x.status_source)||j.rows.some(x=>x.status_source==="rotowire")?"":" · RotoWire lineups not loaded for this day: statuses from Sleeper")+(nfz?" · "+nfz+" frozen at tip-off":"")+(when?" · updated "+when:"");
        const tt=[];
        if(um.length){m.textContent+=" · "+um.length+" prop names not matched";
          tt.push(um.slice(0,30).map(u=>u.name+" ("+(u.team||"?")+")").join(", ")+(um.length>30?", …":""))}
        if(fl.length){m.textContent+=" · "+fl.length+" team"+(fl.length===1?"":"s")+" flagged (minutes or points check)";
          tt.push(fl.map(t=>t.team+": "+flagText(t.flag)).join("\n"))}
        m.title=tt.join("\n");
        if(noHist)m.textContent+=" "+histNote;
      }else{m.title="";m.textContent=noHist?histNote:"No NBA projections for this game day yet."}
      dkSuf="";dkMsg();
    }catch(e){$("nbaptable").innerHTML="";$("nbaq").hidden=true;m.textContent="Could not reach the server."}};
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
  await lg.init({changed:()=>{ui();load()},redraw:render,connected:()=>{st.scoring="league";ui();load()},isLatest:()=>$("week").selectedIndex===0});
  st.scoring=lg.startTab(SCORINGS.map(x=>x[0]))||st.scoring;
  ui();head();if(st.week){await loadGames();load()}else $("msg").textContent="No projection runs yet.";
}
init();
