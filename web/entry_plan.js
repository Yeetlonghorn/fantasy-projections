// Entry plan under the Cash % panel (ADR 0033): how many times to play each built lineup. Loaded before cash.js;
// uses the optimizer page's esc() at call time. The server works it out on the nights behind the Cash % on screen, so
// changing a setting here never simulates again.
// entryPlan({el, sport, cash: () => the /api/cash answer, null while it is worked out, rerun: () => work out Cash % again, redraw})
//   -> {run(), count(i): entries of lineup i or null, clear()}
function entryPlan(o){
  const KEY="fp.entryPlan."+o.sport,NBA=o.sport==="nba";
  let P={multi:false,how:NBA?"choice":"bankroll",max:10,bankroll:"",stake:"balanced",give:50};
  try{P=Object.assign(P,JSON.parse(localStorage.getItem(KEY)||"null"))}catch(e){}
  if(NBA)P.how="choice";
  let R=null,err="",busy=false,seq=0,timer=null,retried=false,waiting=false,again=false;
  const way=()=>P.multi?P.how:"single";
  const save=()=>{try{localStorage.setItem(KEY,JSON.stringify(P))}catch(e){}};
  const usd=v=>"$"+Math.abs(v).toLocaleString([],{minimumFractionDigits:2,maximumFractionDigits:2});
  const money=v=>(v<0?"-":"+")+usd(v);
  const pct=v=>v>0&&v<.01?"<1%":v<1&&v>.99?">99%":Math.round(100*v)+"%";
  const lots=n=>n===1?"1 entry":`${n} entries`;
  const list=c=>c.map((n,i)=>[n,i]).filter(x=>x[0]).sort((a,b)=>b[0]-a[0]||a[1]-b[1]).map(([n,i])=>`<span class="epn">#${i+1} <b>×${n}</b></span>`).join(" ");

  o.el.innerHTML=`<h2>Entry plan</h2><div class="settings cashset epset"></div><div class="epout"></div>`;
  const set=o.el.querySelector(".epset"),out=o.el.querySelector(".epout");
  function controls(){
    const opt=(v,l,cur,dis)=>`<option value="${v}"${v===cur?" selected":""}${dis?" disabled":""}>${l}</option>`;
    set.innerHTML=`<label>Entries allowed<select data-e="multi">${opt("0","Single entry",P.multi?"1":"0")}${opt("1","Multi entry",P.multi?"1":"0")}</select></label>`+
      (!P.multi?"":`<label title="The most entries you will play, over all contests with this fee and payout">Most entries<input type="number" data-e="max" value="${esc(P.max)}" min="1" max="500" step="1"></label>`+
      `<label>Decide by<select data-e="how">${opt("bankroll",NBA?"My bankroll (not for NBA yet)":"My bankroll",P.how,NBA)}${opt("choice","My own choice",P.how)}</select></label>`+
      (P.how==="bankroll"?`<label title="The money you set aside for DraftKings">Bankroll ($)<input type="number" data-e="bankroll" value="${esc(P.bankroll)}" min="0" step="any" placeholder="Enter yours"></label>`+
        `<label title="How much of the growth rule's stake to use. Balanced leaves room for Cash % being too high.">Stake<select data-e="stake">${opt("cautious","Cautious (quarter)",P.stake)}${opt("balanced","Balanced (half)",P.stake)}${opt("aggressive","Aggressive (full)",P.stake)}</select></label>`
        :`<label class="epslide">Profit against swings<span class="eprange"><span>Most profit</span><input type="range" data-e="give" min="0" max="100" step="5" value="${esc(P.give)}" aria-label="From most profit to smallest swings"><span>Smallest swings</span></span></label>`));
    set.querySelectorAll("[data-e]").forEach(e=>{const k=e.dataset.e;
      const take=()=>{P[k]=k==="multi"?e.value==="1":k==="max"||k==="give"?+e.value:k==="bankroll"?(e.value===""?"":+e.value):e.value;save();
        if(k==="multi"||k==="how")controls()};
      e.onchange=()=>{take();run()};
      if(k==="give")e.oninput=()=>{take();clearTimeout(timer);timer=setTimeout(run,150)}});
  }
  const COLS=[["Entries",r=>r.entries],["Cost",r=>usd(r.cost)],["Expected profit",r=>money(r.profit),r=>r.profit<0?"down":"up"],
    ["Typical swing",r=>usd(r.swing),null,"Standard deviation of profit: how far a night usually lands from the expected profit"],
    ["Chance of losing money",r=>pct(r.lose)],["Chance every lineup misses",r=>pct(r.all_miss)]];
  function table(rows){   // rows = [label, numbers, is the plan]; on a phone the plans are the columns, so all of it fits
    const td=(c,x)=>`<td class="${c[2]?c[2](x[1]):""}${x[2]?" epon":""}">${c[1](x[1])}</td>`,th=c=>`<th${c[3]?` title="${c[3]}"`:""}>${c[0]}</th>`;
    return `<table class="eptab">`+(document.documentElement.classList.contains("mobile")
      ?`<thead><tr><th></th>${rows.map(x=>`<th>${x[0]}</th>`).join("")}</tr></thead><tbody>${COLS.map(c=>`<tr><td class="l"${c[3]?` title="${c[3]}"`:""}>${c[0]}</td>${rows.map(x=>td(c,x)).join("")}</tr>`).join("")}</tbody>`
      :`<thead><tr><th></th>${COLS.map(th).join("")}</tr></thead><tbody>${rows.map(x=>`<tr><td class="l${x[2]?" epon":""}">${x[0]}</td>${COLS.map(c=>td(c,x)).join("")}</tr>`).join("")}</tbody>`)+"</table>"}
  function result(){
    const best=R.best.counts.findIndex(n=>n),spread=R.even.counts.filter(n=>n).length,none=!!R.skip,n=R.plan.entries;
    let head,notes=[];
    if(R.skip==="break_even")head=`<b>Skip this contest.</b> No lineup's Cash % beats break-even, so every entry is expected to lose money.`;
    else if(R.skip==="bankroll")head=`<b>No entries.</b> Even one $${o.cash().contest.fee} entry is more than this bankroll and stake setting allow.`;
    else head=`<b>Play ${lots(n)}, ${usd(R.plan.cost)}:</b> ${list(R.counts)}`;
    if(R.way==="bankroll"&&!none&&n<P.max)notes.push(n===Math.floor(P.bankroll/o.cash().contest.fee+1e-9)?`${lots(n)} is all this bankroll can pay for.`:`${n} of your ${P.max} entries: with this bankroll and stake setting, more would add too much swing for the profit.`);
    if(R.way==="choice"){notes.push(`The slider allows giving up ${usd(R.limit)} of expected profit. This plan gives up ${usd(Math.max(0,R.best.profit-R.plan.profit))}.`);
      if(R.best.profit<=0)notes.unshift(`<span class="err">No lineup beats break-even, so every plan here is expected to lose money. Skipping the contest costs nothing.</span>`)}
    if(R.share>.1)notes.push(`<span class="tagw">⚠ ${lots(n)} is ${pct(R.share)} of the contest's ${o.cash().contest.entries}. Your entries don't compete with each other in these numbers, so above 10% they look better than they are. Spread over several contests this matters less.</span>`);
    if(R.best.entries>1)notes.push("Playing one lineup several times may need several contests with the same fee and payout, if a contest won't accept the same lineup again. DraftKings' rule on this was not checked.");
    if(R.left_out.length)notes.push(`Never entered, because a player is OUT or has no simulated numbers: ${R.left_out.map(i=>"#"+(i+1)).join(", ")}.`);
    if(NBA)notes.push("There is no bankroll plan for NBA yet: NBA Cash % beat a simple guess in only 2 of 6 past contests. Every number here rests on it.");
    notes.push("Counted over 4,000 simulated nights: Cash % gaps under about 1 point may be noise. Your own entries don't compete with each other. Not proven yet: no plan has been scored against real results.");
    const mine=["This plan",R.plan,true];
    const rows=R.way==="single"?[none?[`Best lineup, #${best+1}, if played`,R.best]:mine]
      :[mine,[`Best lineup only, #${best+1}`,R.best],[`Even split, ${spread} lineup${spread===1?"":"s"}`,R.even]];
    return `<div class="ephead">${head}</div><div class="eptw">${table(rows)}</div>`+
      (none&&R.way!=="single"?`<div class="mut">The other two show what ${lots(R.best.entries)} would have done.</div>`:"")+
      `<ul class="mut epnotes">${notes.map(x=>`<li>${x}</li>`).join("")}</ul>`;
  }
  function draw(){
    o.el.hidden=!o.cash()&&!busy;
    out.innerHTML=err?`<div class="err">${esc(err)}</div>`:R?result():busy?`<div class="mut">Working out the plan…</div>`:"";
  }
  function fail(msg){R=null;err=msg||"";busy=false;draw();o.redraw()}
  async function run(){
    clearTimeout(timer);
    const c=o.cash(),w=way();
    if(waiting){again=true;return}   // one request at a time, so the last plan saved is the one on screen
    if(!c||!c.cash_id){R=null;err="";busy=retried=false;draw();return}
    if(w!=="single"&&!(Number.isInteger(P.max)&&P.max>=1&&P.max<=500))return fail("Most entries must be a whole number from 1 to 500.");
    if(w==="bankroll"&&!(P.bankroll>0))return fail("Enter your bankroll to get a plan.");
    const my=++seq;busy=true;err="";draw();
    const body={sport:o.sport,cash_id:c.cash_id,way:w};
    if(w!=="single")body.max_entries=P.max;
    if(w==="bankroll"){body.bankroll=P.bankroll;body.stake=P.stake}
    if(w==="choice")body.give_up=P.give/100;
    waiting=true;
    try{const r=await fetch("/api/cash/plan",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
      if(my!==seq)return;
      if(r.status===409&&!retried){retried=true;o.rerun();return}   // new nights first; Cash % then asks for the plan again
      let j=null;try{j=await r.json()}catch(e){}
      if(my!==seq)return;
      retried=false;
      if(!r.ok)return fail("Entry plan: "+(j&&j.detail?(Array.isArray(j.detail)?j.detail.map(x=>x.msg).join("; "):j.detail):r.status));
      R=j;err="";busy=false;draw();o.redraw();
    }catch(e){if(my===seq)fail("Entry plan: could not reach the server.")}
    finally{waiting=false;if(again){again=false;run()}}
  }
  function count(i){return R&&!err?R.counts[i]??null:null}
  function clear(){clearTimeout(timer);seq++;R=null;err="";busy=false;draw()}
  controls();draw();
  return {run,count,clear};
}
