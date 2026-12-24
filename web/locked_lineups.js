// Locked lineups (NFL and NBA optimizers): lock a built lineup to save it on the server, late swap from it later.
// Loaded before optimizer.js; uses its $, esc, LS and lowMkt helpers when called.
// o: {sport, S (page state), pre (element id prefix), startKey, fmt(utc), next() -> next start time,
//     badge(p), chips(p), changed() -> save + redraw the page, open(players, words) -> show as your lineup, listed() -> list loaded}
function lockedLineups(o){
  const {S,pre}=o,el=id=>$(pre+id),ms=t=>new Date(t).getTime();
  const keyOf=ps=>ps.map(p=>p.slot+":"+p.dk_player_id).sort().join(",");
  const TAB="fp.lockTab";
  let list=[],dg=null,sure=null;
  const err=t=>{el("llerr").textContent=t||""};
  const msg=t=>{el("llmsg").textContent=t||"";el("llmsg").hidden=!t};
  async function call(url,opt){
    try{const r=await fetch(url,opt);if(r.ok)return await r.json();
      let d=r.status;try{d=(await r.json()).detail||d}catch(e){}
      err(typeof d==="string"?d:"Could not save or load locked lineups ("+r.status+").")}
    catch(e){err("Could not reach the server.")}
    return null}
  function tab(t){LS(TAB,t);
    el("lltabs").querySelectorAll("button").forEach(b=>b.classList.toggle("on",b.dataset.t===t));
    el("lockboard").hidden=t!=="players";el("lllist").hidden=t!=="lineups"}
  el("lltabs").querySelectorAll("button").forEach(b=>b.onclick=()=>{tab(b.dataset.t);if(b.dataset.t==="lineups")load()});

  async function load(){
    const g=S.dg;if(g!==dg){dg=g;list=[];sure=null;msg("");err("");draw()}
    if(!g)return;
    const j=await call(`/api/locked_lineups?sport=${o.sport}&draft_group_id=${g}`);
    if(j&&g===S.dg){list=j;draw();if(o.listed)o.listed()}
  }
  const same=lu=>list.find(x=>keyOf(x.players)===keyOf(lu.players)),saved=lu=>S.lusDg===dg?same(lu):null;
  const post=(lu,g)=>call("/api/locked_lineups",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({sport:o.sport,draft_group_id:g,
    players:lu.players.map(p=>({dk_player_id:p.dk_player_id,slot:p.slot,proj:p.proj}))})});
  async function toggle(lu){
    err("");const have=saved(lu);
    const j=have?await call("/api/locked_lineups/"+have.id,{method:"DELETE"}):await post(lu,S.lusDg);
    if(!j)return;
    if(!have)tab("lineups");
    await load();
  }
  // the lineup at the top of the page (fast_lineup.js), always of the slate on screen
  async function keep(lu){err("");const j=await post(lu,S.dg);if(!j)return false;tab("lineups");await load();return true}
  // today's numbers for a saved player: his pool row, else his left-out row (NBA: OUT / no projection), else as saved
  function now(p){
    const q=S.pool.find(x=>x.dk_player_id===p.dk_player_id);if(q)return {...p,...q,slot:p.slot,inPool:true};
    const l=(S.left||[]).find(x=>x.dk_player_id===p.dk_player_id);
    return {...p,...(l||{}),slot:p.slot,proj:null,inPool:false,why:l?l.reason:"not in the player pool"}}
  const start=p=>p[o.startKey]||p.start_utc;
  const startedBy=(p,t)=>{const s=start(p);return !!s&&ms(s)<t};

  function swap(x){
    err("");msg("");
    const nx=o.next();
    if(!nx||ms(nx)<=Date.now()){err("Every game on this slate has started: nothing left to swap.");return}
    const at=S.swap&&ms(S.swap)>ms(nx)?S.swap:nx; // a later swap time picked by hand stays
    const ps=x.players.map(now),held=ps.filter(p=>startedBy(p,ms(at)));
    if(held.length===ps.length){err("Every player in this lineup is in a game that starts before the swap time: nothing left to swap.");return}
    const gone=held.filter(p=>!p.inPool);
    if(gone.length){err(`${gone.map(p=>`${p.name} (${p.why})`).join(", ")}: his game starts before the swap time but he has no projection, so the optimizer cannot keep him. Swap this one by hand.`);return}
    S.swap=at;S.lock.clear();S.slot={};
    held.forEach(p=>{S.lock.add(p.dk_player_id);S.slot[p.dk_player_id]=p.slot;S.excl.delete(p.dk_player_id)});
    tab("players");o.changed();
    const n=list.indexOf(x)+1,open=ps.length-held.length;
    msg(`Late swap of locked lineup ${n}: ${held.length?`${held.length} started player${held.length===1?"":"s"} locked in place, `:"no game has started yet, "}${open} spot${open===1?"":"s"} open from ${o.fmt(at)}. Press Optimize, then lock the lineup you choose.`);
  }

  function draw(){
    el("llcount").textContent=list.length?` (${list.length})`:"";
    const t=Date.now();
    el("lllist").innerHTML=list.length?list.map((x,i)=>{
      const ps=x.players.map(now),miss=ps.filter(p=>!p.inPool).length,pts=ps.reduce((a,p)=>a+(p.proj||0),0);
      return `<div class="ll"><div class="h"><b>${i+1}</b><span title="Projection now; ${x.proj.toFixed(1)} when locked">${pts.toFixed(1)} pts</span><span>$${x.salary.toLocaleString()}</span><span class="sp"></span>
      <button data-op="${x.id}" title="Show it as your lineup at the top of the page">Open</button><button data-sw="${x.id}" title="Lock the players whose games have started in their slots and leave the rest open for the optimizer">Late swap</button><button data-rm="${x.id}">${sure===x.id?"Sure?":"Remove"}</button></div>
      ${miss?`<div class="err">${miss} player${miss===1?" has":"s have"} no projection now.</div>`:""}<table>`+
      ps.map(p=>{const go=startedBy(p,t);return `<tr class="${go?"go":""}"><td class="mut">${esc(p.slot)}</td><td class="l" title="${esc(p.name)}"><div class="nm">${o.badge(p)}<span class="n">${esc(p.name)}</span>${p.inPool?o.chips(p)+lowMkt(p):`<span class="miss">${esc(p.why)}</span>`}</div></td><td class="mut">${esc(p.team)}</td><td class="mut">${go?'<span title="Game started: he can no longer be swapped">🔒</span>':esc(o.fmt(start(p)))}</td><td>${p.proj==null?"–":p.proj.toFixed(1)}</td></tr>`}).join("")+"</table></div>"}).join("")
      :'<div class="mut">No locked lineups on this slate yet. Press Lock on a lineup below to save it here.</div>';
    el("lllist").querySelectorAll("[data-sw]").forEach(b=>b.onclick=()=>swap(list.find(x=>x.id===+b.dataset.sw)));
    el("lllist").querySelectorAll("[data-op]").forEach(b=>b.onclick=()=>{const x=list.find(y=>y.id===+b.dataset.op);o.open(x.players,`Opened locked lineup ${list.indexOf(x)+1}.`)});
    el("lllist").querySelectorAll("[data-rm]").forEach(b=>b.onclick=async()=>{const id=+b.dataset.rm;
      if(sure!==id){sure=id;draw();return} // second press removes
      sure=null;err("");if(await call("/api/locked_lineups/"+id,{method:"DELETE"}))await load();else draw()});
    marks();
  }
  // Lock buttons on the lineup cards (data-lk = index into S.lus)
  const btn=i=>`<button class="tg lock" data-lk="${i}"></button> <button class="tg" data-op="${i}" title="Show it as your lineup at the top of the page">Open</button>`;
  function marks(){el("cards").querySelectorAll("[data-lk]").forEach(b=>{const lu=S.lus[+b.dataset.lk];if(!lu)return;
    const on=!!saved(lu);b.classList.toggle("on",on);b.textContent=on?"Locked":"Lock";
    b.title=on?"Saved in Locked lineups. Press to remove it.":"Save this lineup in Locked lineups, to late swap from it later";
    b.onclick=async()=>{b.disabled=true;await toggle(lu);b.disabled=false}})}
  el("cards").addEventListener("click",e=>{const b=e.target.closest("[data-op]");if(b)o.open(S.lus[+b.dataset.op].players,`Opened lineup #${+b.dataset.op+1}.`)});
  tab(LS(TAB)==="lineups"?"lineups":"players");
  return {load,btn,marks,draw,keep,saved:same,get list(){return S.dg===dg?list:[]}};
}
