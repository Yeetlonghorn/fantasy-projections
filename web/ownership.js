// Projected double-up ownership for both optimizer pages (ADR 0030). Loaded before optimizer.js; uses its esc helper.
// ownershipBox({el, sport, dg: () => draft group on screen, redraw}) -> {load(), val(p), text(p), total(lu, other), line(lu, other)}
// other = the lineup's total from Cash %'s field, used only while this slate has no saved numbers
function ownershipBox(o){
  const POLL_MS=3000;
  let V=null,dg=null,err="",seq=0;
  const has=p=>!!V&&V.own[p.dk_player_id]!=null;
  const val=p=>has(p)?V.own[p.dk_player_id]:-1;                                   // for sorting: no number last
  const text=p=>has(p)?V.own[p.dk_player_id].toFixed(1):"–";
  const none=()=>!V||!V.created_at;
  const total=(lu,other)=>none()?(other==null?null:other):lu.players.reduce((a,p)=>a+(has(p)?V.own[p.dk_player_id]:0),0);
  function line(lu,other){const t=total(lu,other);if(t==null)return "";
    const no=none()?[]:lu.players.filter(p=>!has(p)).map(p=>p.name);
    return `<div class="cashl"><b>Total ownership ${Math.round(t)}%</b>${no.length?` <span class="mut">without ${esc(no.join(", "))} (no number)</span>`:""}</div>`}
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
    o.el.innerHTML=V||err?`<span class="mut" title="Own % = the share of a double-up's field projected to draft him. Not for GPPs.">Double-up ownership${t?": "+esc(t):""}</span> ${btn}${err?` <span class="err">${esc(err)}</span>`:""}`:"";
    const b=o.el.querySelector("[data-own]");if(b)b.onclick=()=>ask(true);
  }
  async function ask(calculate){
    const my=++seq,g=dg;
    if(!g)return;
    err="";if(calculate){V=Object.assign({},V,{running:true,problem:null});draw()}
    let v=null,e="";
    try{
      const r=await (calculate?fetch("/api/ownership",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({sport:o.sport,draft_group_id:g})})
        :fetch(`/api/ownership?sport=${o.sport}&draft_group_id=${g}`,{cache:"no-store"}));
      if(r.ok)v=await r.json();else{try{e=(await r.json()).detail}catch(x){}e=typeof e==="string"&&e?e:"Could not load ownership."}
    }catch(x){e="Could not reach the server."}
    if(my!==seq)return;                                                            // another slate was chosen meanwhile
    err=e;
    const news=v&&v.created_at!==(V&&V.created_at);
    if(v)V=v;else if(V)V.running=false;
    draw();
    if(news)o.redraw();
    if(V&&V.running)setTimeout(()=>{if(my===seq)ask(false)},POLL_MS);
  }
  function load(){seq++;dg=o.dg();V=null;err="";draw();return ask(false)}
  return {load,val,text,total,line};
}
