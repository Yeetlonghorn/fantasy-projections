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
    <td class="l">${esc(r.team)}</td><td class="l mut">${esc(r.opp)}</td><td class="proj">${f1(r.proj)}</td><td class="mut">${f1(r.p10)}</td><td class="mut">${f1(r.p90)}</td>${stats}${NO_MKT.includes(st.pos)?"":`<td>${ms}</td>`}${dk}</tr>`}).join("");
  $("msg").textContent=st.rows.length?(rows.length?"":"No matches."):"No projections for this week yet.";
  $("info").textContent=st.run?`run #${st.run} · ${rows.length} players`:"";
}
async function load(){
  if(!st.week)return;
  $("msg").textContent="Loading…";
  const [s,w]=st.week.split("-");
  const r=await fetch(`/api/projections?season=${s}&week=${w}&scoring=${st.scoring}&position=${st.pos}`);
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
async function init(){
  const ws=await (await fetch("/api/weeks")).json();
  $("week").innerHTML=ws.map(w=>`<option value="${w.season}-${w.week}">${w.season} Week ${w.week}</option>`).join("");
  st.week=ws.length?$("week").value:null;
  $("week").onchange=()=>{st.week=$("week").value;load()};
  $("q").oninput=e=>{st.q=e.target.value;render()};
  ui();head();if(st.week)load();else $("msg").textContent="No projection runs yet.";
}
init();
