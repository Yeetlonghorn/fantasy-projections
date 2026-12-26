// Cash % panel for both optimizer pages (ADR 0029): each built lineup's chance of cashing against the simulated field, in
// the contest chosen in Settings (saved_contests.js). The entry plan (entry_plan.js) sits under it. Hidden until lineups
// are built. Loaded before optimizer.js; uses its $ / esc helpers at call time.
// cashBox({el, sport, contests: the savedContests, state: () => ({dg, run, lus}), owned: i => total ownership or null, redraw})
//   -> {run(), line(i), own(i), order(n), clear(), changed(): the contest changed}
function cashBox(o){
  let R=null,err="",busy=false,sort="built",seq=0;
  o.el.innerHTML="<div></div><div class='ep'></div>";
  const el=o.el.firstChild;
  const PLAN=entryPlan({el:o.el.lastChild,sport:o.sport,multi:()=>!!(o.contests.contest()||{}).multi,cash:()=>busy?null:R,rerun:()=>run(),redraw:()=>o.redraw()});
  const pct=v=>Math.round(100*v)+"%";
  const money=v=>(v<0?"-$":"+$")+Math.abs(v).toFixed(2);
  function draw(){
    o.el.hidden=!(o.state().lus||[]).length;
    let out="";
    if(!o.contests.contest())out=`<div class="mut">Choose or add a contest in Settings to see each lineup's Cash % and the entry plan.</div>`;
    else if(busy)out=`<div class="mut">Working out Cash %…</div>`;
    else if(err)out=`<div class="err">${esc(err)}</div>`;
    else if(R){const n=R.lineups.length;
      out=`<div class="cashsum"><b>Cash % average ${pct(R.average)}</b> <span class="mut">(break-even ${pct(R.break_even)})</span> · `+
        `cashing of your ${n}: bad night <b>${R.nights.bad}</b>, typical <b>${R.nights.typical}</b>, good <b>${R.nights.good}</b></div>`+
        `<div class="mut">Against ${R.field.lineups} simulated ${R.field.contest==="double_up_multi"?"multi":"single"} entry field lineups${R.field.source==="saved"?" (the saved ownership simulation)":""}, in the same simulated games. Every player is assumed active; OUT scores 0.`+
        `${R.missing&&R.missing.length?` No simulated numbers for: ${esc(R.missing.join(", "))} (they score 0).`:""}</div>`}
    el.innerHTML=`<h2>Cash %</h2>${o.contests.contest()?`<div class="cashsum">${esc(o.contests.words())}</div>`:""}<div class="settings cashset">`+
      `<label>Order cards<select data-c="sort"><option value="built"${sort==="built"?" selected":""}>As built</option><option value="cash"${sort==="cash"?" selected":""}>Cash %</option><option value="own_hi"${sort==="own_hi"?" selected":""}>Total ownership, highest first</option><option value="own_lo"${sort==="own_lo"?" selected":""}>Total ownership, lowest first</option></select></label></div>`+out;
    el.querySelector("[data-c]").onchange=e=>{sort=e.target.value;o.redraw()};
  }
  async function run(){
    const st=o.state();if(!st.lus||!st.lus.length||!st.dg||!st.run){R=null;err="";PLAN.clear();draw();return}
    const C=o.contests.contest();if(!C){clear();o.redraw();return}
    const my=++seq;busy=true;err="";PLAN.clear();draw();o.redraw();   // the old plan leaves the cards at once
    try{const r=await fetch("/api/cash",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({sport:o.sport,draft_group_id:st.dg,run_id:st.run,
        lineups:st.lus.map(lu=>lu.players.map(p=>p.dk_player_id)),entries:C.entries,paid:C.paid,fee:C.fee,prize:C.prize,multi:C.multi})});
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
  const changed=()=>{PLAN.contest();run()};
  draw();
  return {run,line,own,order,clear,changed};
}
// The "Optimize for" setting of both optimizer pages (ADR 0049). pre: id prefix; contests: its savedContests
//   -> {on(), problem(): why it cannot build for EV or null, body(): what the request needs, built(answer), draw()}
function evGoal(o){
  const id=k=>$(o.pre+k),C=o.contests;let made=null;       // made = the contest the cards on screen were built for, null = by projection
  const on=()=>id("goal").value==="ev";
  function draw(){const ev=on(),r=id("randomness");r.disabled=ev;r.title=ev?"Not used when building for EV":"";
    id("evnote").hidden=!ev;
    if(ev)id("evnote").innerHTML=`EV is the expected profit per entry in the contest chosen above. It does not cover GPPs. Randomness is not used. Not proven yet: on past contests it built nearly the same lineups as Projection with Randomness at 0.`+
      (made&&made!==JSON.stringify(C.contest())?` <span class="err">The contest has changed since these lineups were built. Press Optimize again.</span>`:"")}
  id("goal").addEventListener("change",draw);
  return {on,draw,problem:()=>on()?C.missing():null,body:()=>on()?{optimize_for:"ev",contest:C.contest()}:{},
    built:b=>{made=b.optimize_for==="ev"?JSON.stringify(b.contest):null;draw()}};
}
