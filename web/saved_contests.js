// The contest picker in Settings on both optimizer pages: contests are entered once, saved on the server, and chosen
// before Optimize. EV, Cash % and the entry plan all use the chosen one. Loaded before optimizer.js; uses esc at call time.
// savedContests({el, sport, changed}) -> {load(), contest(): {entries, paid, fee, prize, multi} or null, words(), missing()}
//   missing(): null, or the plain reason there is no contest to build for (opens the form when none is saved)
function savedContests(o){
  const KEY="fp.contest."+o.sport;                                  // the chosen id on this device, "none" = without a contest
  const PRESET={double_up:{label:"Double-up",share:0.435,x:2},fifty_fifty:{label:"50/50",share:0.5,x:1.8}};
  const read=k=>{try{return localStorage.getItem(k)}catch(e){return null}},json=k=>{try{return JSON.parse(read(k)||"null")}catch(e){return null}};
  let list=[],loaded=false,pick=null,F=null,err="",sure=false,busy=false;     // F = the contest in the open form
  const kind=c=>PRESET[c.type]?PRESET[c.type].label:"Custom";
  const chosen=()=>list.find(c=>c.id===pick)||null;
  const words=()=>{const c=chosen();return c?`${kind(c)}, ${c.multi?"multi":"single"} entry, ${c.entries.toLocaleString()} entries, ${c.paid.toLocaleString()} paid, $${c.fee} to win $${c.prize}`:""};
  const label=c=>c.name||`$${c.fee} ${kind(c)}, ${c.entries.toLocaleString()} entries, ${c.multi?"multi":"single"} entry`;
  const contest=()=>{const c=chosen();return c?{entries:c.entries,paid:c.paid,fee:c.fee,prize:c.prize,multi:c.multi}:null};
  function choose(id){pick=id;try{localStorage.setItem(KEY,id==null?"none":String(id))}catch(e){}}
  async function call(url,opt){
    err="";
    try{const r=await fetch(url,opt);if(r.ok)return await r.json();
      let d=null;try{d=(await r.json()).detail}catch(e){}
      err=Array.isArray(d)?d.map(x=>`${x.loc[x.loc.length-1]}: ${x.msg}`).join("; "):d||`Could not save or load contests (${r.status}).`}
    catch(e){err="Could not reach the server."}
    return null}
  function blank(){                                                 // before contests were saved, this device kept one: offer it once
    const old=list.length?null:json("fp.cashContest."+o.sport),plan=json("fp.entryPlan."+o.sport);
    return Object.assign({id:null,name:"",type:"double_up",entries:"",paid:"",fee:"",prize:"",multi:false},
      old&&old.entries?{type:old.type,entries:old.entries,paid:old.paid,fee:old.fee,prize:old.prize,multi:!!(plan&&plan.multi)}:{})}
  function preset(){const p=PRESET[F.type];if(!p)return;
    F.paid=F.entries>=2?Math.max(1,Math.min(F.entries-1,Math.round(p.share*F.entries))):"";F.prize=F.fee>0?+(p.x*F.fee).toFixed(2):""}
  function form(){
    const opt=(v,l,on)=>`<option value="${v}"${on?" selected":""}>${l}</option>`;
    const num=(k,l,step)=>`<label>${l}<input type="number" inputmode="decimal" data-f="${k}" value="${esc(F[k])}" min="0" step="${step}"></label>`;
    return `<form class="ctform" novalidate><b>${F.id?"Edit contest":"Add a contest"}</b><div class="settings">`+
      `<label class="wide">Name (optional)<input data-f="name" maxlength="60" value="${esc(F.name)}"></label>`+
      `<label>Contest<select data-f="type">${Object.entries(PRESET).map(([k,p])=>opt(k,p.label,F.type===k)).join("")}${opt("custom","Custom",F.type==="custom")}</select></label>`+
      `<label title="Whether each user may enter this contest once or several times. Multi entry fields crowd onto the popular players a little more.">Entries allowed<select data-f="multi">${opt("0","Single entry",!F.multi)}${opt("1","Multi entry",F.multi)}</select></label>`+
      num("entries","Entries",1)+num("fee","Entry fee ($)","any")+num("paid","Places paid",1)+num("prize","Prize per paid place ($)","any")+
      `</div><div class="mut">Places paid and the prize are filled in from the entries and fee. Check them on DraftKings.</div>`+
      `<div class="ctbtn"><button class="ctsave"${busy?" disabled":""}>Save contest</button> <button type="button" data-a="cancel">Cancel</button>${F.id?` <button type="button" data-a="del">${sure?"Sure?":"Delete"}</button>`:""}</div></form>`}
  function draw(){
    const c=chosen();
    o.el.innerHTML=`<div class="ctrow">${list.length?`<label>Contest<select data-pick>${list.map(x=>`<option value="${x.id}"${x.id===pick?" selected":""}>${esc(label(x))}</option>`).join("")}<option value=""${c?"":" selected"}>No contest</option></select></label>`
        :`<span class="mut">${loaded?"No contest saved yet.":"Loading contests…"}</span>`}`+
      (F||!loaded?"":`<button type="button" data-a="add">Add contest</button>${c?'<button type="button" data-a="edit">Edit</button>':""}`)+"</div>"+
      (F?form():`<div class="mut">${c?esc(words()):"Cash % and Optimize for EV need a contest."}</div>`)+`<div class="err">${esc(err)}</div>`;
    const q=s=>o.el.querySelector(s),act=(a,f)=>{const b=q(`[data-a=${a}]`);if(b)b.onclick=f},p=q("[data-pick]");
    if(p)p.onchange=()=>{choose(p.value?+p.value:null);F=null;err="";draw();o.changed()};
    act("add",()=>open(blank()));act("edit",()=>open(Object.assign({},c)));act("cancel",()=>{F=null;err="";draw()});
    act("del",async()=>{if(!sure){sure=true;draw();return}                    // second press deletes
      const id=F.id;if(await call("/api/saved_contests/"+id,{method:"DELETE"})){list=list.filter(x=>x.id!==id);F=null;if(pick===id)choose(null);draw();o.changed()}else draw()});
    if(!F)return;
    o.el.querySelectorAll("[data-f]").forEach(e=>e.oninput=()=>{const k=e.dataset.f;   // the other boxes are filled in place, so typing keeps its focus
      F[k]=k==="name"||k==="type"?e.value:k==="multi"?e.value==="1":e.value===""?"":+e.value;
      if(k==="paid"||k==="prize")F.type="custom";else if(k==="type"||k==="entries"||k==="fee")preset();
      ["type","paid","prize"].forEach(x=>{if(x!==k)q(`[data-f=${x}]`).value=F[x]})});
    q("form").onsubmit=async e=>{e.preventDefault();if(busy)return;busy=true;q(".ctsave").disabled=true;
      const j=await call("/api/saved_contests",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(
        Object.assign({},F,{sport:o.sport,entries:+F.entries,paid:+F.paid,fee:+F.fee,prize:+F.prize}))});
      busy=false;
      if(j){const i=list.findIndex(x=>x.id===j.id);if(i<0)list.push(j);else list[i]=j;choose(j.id);F=null}
      draw();if(j)o.changed()};
  }
  function open(c){F=c;err="";sure=false;draw()}
  async function load(){
    const j=await call("/api/saved_contests?sport="+o.sport);
    loaded=true;if(j){list=j;const was=read(KEY);
      pick=was==="none"?null:(list.find(c=>String(c.id)===was)||list[list.length-1]||{id:null}).id}
    draw();o.changed()}
  function missing(){
    if(F)return "Save or cancel the contest you are entering first.";
    if(chosen())return null;
    if(!loaded)return "Contests are still loading. Try again in a moment.";
    if(!list.length)open(blank());
    return list.length?"Choose a contest first. EV is worked out for one contest.":"Save a contest first. EV is worked out for one contest."}
  draw();
  return {load,contest,words,missing};
}
