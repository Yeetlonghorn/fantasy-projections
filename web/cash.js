// Cash % panel for both optimizer pages (ADR 0029): the contest, then each built lineup's chance of cashing against
// the simulated field. The entry plan (entry_plan.js) sits under it. Loaded before optimizer.js; uses its $ / esc helpers at call time.
// "Entries allowed" picks the field it plays against (ADR 0040) and is the entry plan's setting too.
// cashBox({el, sport, state: () => ({dg, run, lus}), owned: i => total ownership or null, redraw})
//   -> {run(), line(i), own(i), order(n), clear(), contest(), words()}; changed() is called when the contest changes
function cashBox(o){
  const KEY="fp.cashContest."+o.sport;
  const PRESET={double_up:{label:"Double-up",share:0.435,x:2},fifty_fifty:{label:"50/50",share:0.5,x:1.8}};
  let C={type:"double_up",entries:100,paid:44,fee:3,prize:6};
  try{const s=JSON.parse(localStorage.getItem(KEY)||"null");if(s&&s.entries)C=Object.assign(C,s)}catch(e){}
  let R=null,err="",busy=false,sort="built",seq=0;
  o.el.innerHTML="<div></div><div class='ep'></div>";
  const el=o.el.firstChild;
  const PLAN=entryPlan({el:o.el.lastChild,sport:o.sport,cash:()=>busy?null:R,rerun:()=>run(),redraw:()=>o.redraw()});
  const pct=v=>Math.round(100*v)+"%";
  const money=v=>(v<0?"-$":"+$")+Math.abs(v).toFixed(2);
  const save=()=>{try{localStorage.setItem(KEY,JSON.stringify(C))}catch(e){}};
  function preset(){const p=PRESET[C.type];if(!p)return;C.paid=Math.max(1,Math.min(C.entries-1,Math.round(p.share*C.entries)));C.prize=+(p.x*C.fee).toFixed(2)}
  function draw(){
    const opts=Object.entries(PRESET).map(([k,p])=>`<option value="${k}"${C.type===k?" selected":""}>${p.label}</option>`).join("")+`<option value="custom"${C.type==="custom"?" selected":""}>Custom</option>`,M=PLAN.multi();
    const num=(k,l,step,t)=>`<label title="${t}">${l}<input type="number" data-c="${k}" value="${C[k]}" min="0" step="${step}"></label>`;
    let out="";
    if(busy)out=`<div class="mut">Working out Cash %…</div>`;
    else if(err)out=`<div class="err">${esc(err)}</div>`;
    else if(R){const n=R.lineups.length;
      out=`<div class="cashsum"><b>Cash % average ${pct(R.average)}</b> <span class="mut">(break-even ${pct(R.break_even)})</span> · `+
        `cashing of your ${n}: bad night <b>${R.nights.bad}</b>, typical <b>${R.nights.typical}</b>, good <b>${R.nights.good}</b></div>`+
        `<div class="mut">Against ${R.field.lineups} simulated ${R.field.contest==="double_up_multi"?"multi":"single"} entry field lineups${R.field.source==="saved"?" (the saved ownership simulation)":""}, in the same simulated games. Every player is assumed active; OUT scores 0.`+
        `${R.missing&&R.missing.length?` No simulated numbers for: ${esc(R.missing.join(", "))} (they score 0).`:""}</div>`}
    el.innerHTML=`<h2>Cash %</h2><div class="settings cashset"><label>Contest<select data-c="type">${opts}</select></label>`+
      `<label title="Whether each user may enter this contest once or several times. Multi entry fields crowd onto the popular players a little more.">Entries allowed<select data-c="multi"><option value="0"${M?"":" selected"}>Single entry</option><option value="1"${M?" selected":""}>Multi entry</option></select></label>`+
      num("entries","Entries",1,"How many entries the contest takes")+num("paid","Places paid",1,"How many entries get paid")+
      num("fee","Entry fee ($)",0.01,"Entry fee")+num("prize","Prize per paid place ($)",0.01,"What each paid place wins")+
      `<label>Order cards<select data-c="sort"><option value="built"${sort==="built"?" selected":""}>As built</option><option value="cash"${sort==="cash"?" selected":""}>Cash %</option><option value="own_hi"${sort==="own_hi"?" selected":""}>Total ownership, highest first</option><option value="own_lo"${sort==="own_lo"?" selected":""}>Total ownership, lowest first</option></select></label></div>`+out;
    el.querySelectorAll("[data-c]").forEach(e=>e.onchange=()=>{const k=e.dataset.c;
      if(k==="sort"){sort=e.value;o.redraw();return}
      if(k==="multi"){PLAN.setMulti(e.value==="1");draw();run();o.changed();return}
      if(k==="type"){C.type=e.value;preset()}
      else{C[k]=+e.value;if(k==="paid"||k==="prize")C.type="custom";else preset()}
      save();draw();run();o.changed()});
  }
  async function run(){
    const st=o.state();if(!st.lus||!st.lus.length||!st.dg||!st.run){R=null;err="";PLAN.clear();draw();return}
    const my=++seq;busy=true;err="";PLAN.clear();draw();o.redraw();   // the old plan leaves the cards at once
    try{const r=await fetch("/api/cash",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({sport:o.sport,draft_group_id:st.dg,run_id:st.run,
        lineups:st.lus.map(lu=>lu.players.map(p=>p.dk_player_id)),entries:C.entries,paid:C.paid,fee:C.fee,prize:C.prize,multi:PLAN.multi()})});
      if(my!==seq)return;
      if(!r.ok){let d=r.status;try{const j=await r.json();d=Array.isArray(j.detail)?j.detail.map(x=>x.msg).join("; "):j.detail||d}catch(e){}R=null;err="Cash %: "+d}
      else R=await r.json();
    }catch(e){if(my===seq){R=null;err="Cash %: could not reach the server."}}
    finally{if(my===seq){busy=false;draw();o.redraw();PLAN.run()}}
  }
  function line(i){const x=R&&R.lineups[i];if(!x)return "";
    const warn=(x.out.length?` <span class="err" title="Ruled OUT: scores 0">OUT: ${esc(x.out.join(", "))}</span>`:"")
      +((x.no_props||[]).length?` <span class="err" title="No book has a prop on him this close to kickoff: projected as not playing, scores 0">No props: ${esc(x.no_props.join(", "))}</span>`:"")
      +(x.tagged.length?` <span class="tagw" title="Injury-tagged: Cash % assumes he plays">⚠ ${esc(x.tagged.join(", "))}</span>`:"");
    const n=PLAN.count(i),plan=n==null?"":`<div class="cashl">${n?`<span class="epcard">Play ×${n}</span>`:`<span class="mut">Not in the entry plan</span>`}</div>`;
    return plan+`<div class="cashl"><b>Cash ${pct(x.cash)}</b> <span class="mut">break-even ${pct(R.break_even)}</span> · <span class="${x.profit>=0?"up":"down"}">${money(x.profit)}</span> <span class="mut">expected</span>${warn}</div>`}
  function order(n){const ix=[...Array(n).keys()];
    if(sort==="cash"&&R&&R.lineups.length===n)ix.sort((a,b)=>R.lineups[b].cash-R.lineups[a].cash||a-b);
    if(sort==="own_hi"||sort==="own_lo"){const w=ix.map(o.owned),d=sort==="own_hi"?-1:1;
      ix.sort((a,b)=>(w[a]==null)-(w[b]==null)||(w[a]==null?0:d*(w[a]-w[b]))||a-b)}
    return ix}
  const own=i=>R&&R.lineups[i]?{own:R.lineups[i].ownership,contest:R.field.contest}:null;   // total ownership in the field it was played against
  function clear(){seq++;R=null;err="";busy=false;PLAN.clear();draw()}
  const contest=()=>({entries:C.entries,paid:C.paid,fee:C.fee,prize:C.prize,multi:PLAN.multi()});
  const words=()=>`${C.type==="custom"?"your own contest":PRESET[C.type].label}, ${PLAN.multi()?"multi":"single"} entry, ${C.entries.toLocaleString()} entries, ${C.paid.toLocaleString()} paid, $${C.fee} to win $${C.prize}`;
  draw();
  return {run,line,own,order,clear,contest,words};
}
// The "Optimize for" setting of both optimizer pages (ADR 0049). pre: id prefix; cash: () => its cashBox
//   -> {on(), body(): what the request needs, built(answer), draw()}
function evGoal(o){
  const id=k=>$(o.pre+k);let made=null;       // made = the contest the cards on screen were built for, null = by projection
  const on=()=>id("goal").value==="ev";
  function draw(){const ev=on(),r=id("randomness");r.disabled=ev;r.title=ev?"Not used when building for EV":"";
    id("evnote").hidden=!ev;
    if(ev)id("evnote").innerHTML=`EV is the expected profit per entry in the contest set under Cash % below: <b>${esc(o.cash().words())}</b>. It does not cover GPPs. Randomness is not used. Not proven yet: on past contests it built nearly the same lineups as Projection with Randomness at 0.`+
      (made&&made!==JSON.stringify(o.cash().contest())?` <span class="err">The contest has changed since these lineups were built. Press Optimize again.</span>`:"")}
  id("goal").addEventListener("change",draw);
  return {on,draw,body:()=>on()?{optimize_for:"ev",contest:o.cash().contest()}:{},
    built:b=>{made=b.optimize_for==="ev"?JSON.stringify(b.contest):null;draw()}};
}
