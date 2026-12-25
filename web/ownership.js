// Projected ownership per contest type for both optimizer pages (ADR 0030, 0035). Loaded before optimizer.js; uses its esc helper.
// ownershipBox({el, sport, dg: () => draft group on screen, redraw}) -> {load(), val(p), text(p), total(lu, other), line(lu, other)}
// other = {own, contest}: the lineup's total from Cash %'s field, used only for that contest type while this slate has no saved numbers
function ownershipBox(o){
  const POLL_MS=3000;
  const KEY="fp.ownContest."+o.sport,DU="double_up";
  let V=null,dg=null,err="",seq=0,types=[],type=DU;                                // types: [{id,label}], sent by the server
  try{type=localStorage.getItem(KEY)||DU}catch(e){}
  const label=()=>(types.find(t=>t.id===type)||{label:type}).label;
  const has=p=>!!V&&V.own[p.dk_player_id]!=null;
  const val=p=>has(p)?V.own[p.dk_player_id]:-1;                                   // for sorting: no number last
  const text=p=>has(p)?V.own[p.dk_player_id].toFixed(1):"–";
  const none=()=>!V||!V.created_at;
  const total=(lu,other)=>none()?(other&&other.contest===type?other.own:null):lu.players.reduce((a,p)=>a+(has(p)?V.own[p.dk_player_id]:0),0);
  function line(lu,other){const t=total(lu,other);if(t==null)return "";
    const no=none()?[]:lu.players.filter(p=>!has(p)).map(p=>p.name);
    return `<div class="cashl"><b>Total ownership ${Math.round(t)}%</b>${type!==DU?` <span class="mut">${esc(label())}${V&&V.guess?", guess":""}</span>`:""}${no.length?` <span class="mut">without ${esc(no.join(", "))} (no number)</span>`:""}</div>`}
  const when=iso=>{const d=new Date(iso),same=d.toDateString()===new Date().toDateString();
    return d.toLocaleString([],same?{hour:"numeric",minute:"2-digit"}:{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"})};
  function draw(){
    let t="",btn="";
    if(V){
      t=V.reason||(V.created_at?`updated ${when(V.created_at)}`:V.running?"":"not calculated yet");
      if(V.running)t+=(t?" · ":"")+"calculating…";
      else if(V.can_update)btn=`<button data-own>${V.created_at?"Update ownership":"Calculate ownership"}</button>`;
      if(V.created_at&&V.can_update&&!V.running)t+=" · newer projections since";
      if(V.problem&&!V.running)err=V.problem}
    const menu=types.length?`<label class="mut" title="Own % = the share of this kind of contest's field projected to draft him.">Ownership for <select data-owntype>${types.map(x=>`<option value="${esc(x.id)}"${x.id===type?" selected":""}>${esc(x.label)}</option>`).join("")}</select></label> `:"";
    const why=type==="double_up_multi"?"We have no results from this sport's multi entry double-ups yet, so these are the single entry settings. Upload full results on the Contests page so it can be measured."
      :"We have no results from this kind of contest yet. The guess: the double-up field, but entrants disagree more, so ownership is spread over more players. It does not know about stacks. Upload full GPP results on the Contests page so it can be measured.";
    const guess=V&&V.guess?` <span class="tagw" title="${esc(why)}">Guess, not measured yet</span>`:"";
    o.el.innerHTML=V||err||(dg&&menu)?`${menu}<span class="mut">${esc(t)}</span>${guess} ${btn}${err?` <span class="err">${esc(err)}</span>`:""}`:"";
    const s=o.el.querySelector("[data-owntype]");if(s)s.onchange=()=>{type=s.value;try{localStorage.setItem(KEY,type)}catch(e){}load();o.redraw()};
    const b=o.el.querySelector("[data-own]");if(b)b.onclick=()=>ask(true);
  }
  async function ask(calculate){
    const my=++seq,g=dg;
    if(!g)return;
    err="";if(calculate){V=Object.assign({},V,{running:true,problem:null});draw()}
    let v=null,e="";
    try{
      const r=await (calculate?fetch("/api/ownership",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({sport:o.sport,draft_group_id:g,contest:type})})
        :fetch(`/api/ownership?sport=${o.sport}&draft_group_id=${g}&contest=${encodeURIComponent(type)}`,{cache:"no-store"}));
      if(r.status===422&&!calculate&&type!==DU){type=DU;return load()}               // a remembered type the server no longer has
      if(r.ok)v=await r.json();else{try{e=(await r.json()).detail}catch(x){}e=typeof e==="string"&&e?e:"Could not load ownership."}
    }catch(x){e="Could not reach the server."}
    if(my!==seq)return;                                                            // another slate was chosen meanwhile
    err=e;
    const news=v&&v.created_at!==(V&&V.created_at);
    if(v){V=v;types=v.contests||types}else if(V)V.running=false;
    draw();
    if(news)o.redraw();
    if(V&&V.running)setTimeout(()=>{if(my===seq)ask(false)},POLL_MS);
  }
  function load(){seq++;dg=o.dg();V=null;err="";draw();return ask(false)}
  return {load,val,text,total,line};
}
