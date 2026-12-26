// The section at the top of the DK Optimizer (NFL and NBA): your lineup against the best one, slot by slot.
// fast_solver.js works the best lineup out in the browser. This file keeps your lineup (saved per slate) and draws it.
// Loaded before optimizer.js; uses its $, esc, LS and early helpers when called.
// o: {sport, S (page state), pre (element id prefix), slots(p) -> slots he can fill, startKey, early(p), low(p),
//     chips(p), LL (lockedLineups), settings() -> {minSalary, stack, bring, noOppDst},
//     changed() -> save + redraw the page}
function fastLineup(o) {
  const { S, pre, LL } = o, F = window.fpFast, SLOTS = F.SLOTS[o.sport], nfl = o.sport === "nfl", el = $(pre + "fast");
  const KEY = dg => "fp.fast." + o.sport + "." + dg, STEPS = 50;
  const money = n => "$" + n.toLocaleString("en-US"), plural = (n, w) => n + " " + w + (n === 1 ? "" : "s");
  const sign = d => (d > 0.049 ? "+" : d < -0.049 ? "−" : "") + Math.abs(d).toFixed(1);
  const total = a => a.reduce((x, p) => x + (p && p.proj || 0), 0), names = a => a.map(p => esc(p.name)).join(", ");
  // mine: one dk_player_id or null per slot; known: their names, for one who leaves the pool; hist: steps Undo takes back
  let dg = null, mine = SLOTS.map(() => null), known = {}, own = false, hist = [], say = "", pool = null, by = new Map(), games = 0, memo = {}, live = false;

  function readPool() {
    if (pool === S.pool) return;
    pool = S.pool; memo = {};
    by = new Map(pool.map(p => [p.dk_player_id, { id: p.dk_player_id, pos: p.position, slots: o.slots(p), team: p.team, opp: p.opp,
      game: p.game_id || [p.team, p.opp].sort().join("@"), salary: p.salary, proj: p.proj, start: p[o.startKey], name: p.name, row: p }]));
    games = new Set([...by.values()].map(p => p.game)).size;
  }
  const isBegun = p => !!p.start && new Date(p.start).getTime() <= Date.now();
  const kept = id => S.lock.has(id), zero = id => S.exp[id] != null && +S.exp[id] === 0;
  // why the page's settings leave him out ("" = they do not); a locked player always stays in
  const outWhy = p => kept(p.id) ? "" : S.excl.has(p.id) ? "excluded" : zero(p.id) ? "Max % is 0" : o.early(p.row) ? "his game starts before the swap time" : p.row.no_props ? "no props: projected as not playing" : o.low(p.row) ? "low-market players are left out" : live && isBegun(p) ? "his game has started" : "";
  // A player of yours whose game has started keeps the slot he is in: DraftKings does not let him move.
  const held = slot => { mine.forEach((i, k) => { if (by.has(i) && isBegun(by.get(i)) && !slot[i]) slot[i] = SLOTS[k]; }); return slot; };
  function opts() {
    const slot = Object.fromEntries(Object.entries(S.slot).filter(([i]) => kept(+i) && by.has(+i))), all = held({ ...slot });
    return { ...o.settings(), locks: new Set([...S.lock].filter(i => by.has(i))), games, stay: isBegun, seats: all,   // seats: for moving your own players around
      slot: Object.fromEntries(Object.entries(all).filter(([i]) => kept(+i))) };
  }
  function best(op, free) {
    const key = JSON.stringify([[...op.locks], op.slot, op.minSalary, op.stack, op.bring, op.noOppDst]) + free.map(p => p.id).join();
    const odd = free.filter(p => kept(p.id) && zero(p.id));     // the server builds nothing from these either
    if (odd.length) return { why: odd.map(p => p.name).join(", ") + ": locked, but Max % is 0." };
    if (memo.key !== key) memo = { key, r: F.solve(o.sport, free, op) };
    return memo.r;
  }

  // ---- your lineup
  function load() {
    dg = S.dg; hist = []; say = ""; own = false; known = {}; mine = SLOTS.map(() => null);
    let j = null; try { j = JSON.parse(LS(KEY(dg)) || "null"); } catch (e) { }
    if (j && Array.isArray(j.ids) && j.ids.length === SLOTS.length) { mine = j.ids; known = j.names || {}; own = true; }
    fromLocked();
  }
  // Until you change it, your lineup is the newest locked lineup of the slate.
  function fromLocked() {
    if (own) return;
    mine = SLOTS.map(() => null); say = "";
    if (!LL.list.length) return;
    const x = LL.list.reduce((a, b) => b.id > a.id ? b : a);
    seatAs(x.players); say = "Your lineup is locked lineup " + (LL.list.indexOf(x) + 1) + " of this slate.";
  }
  function seatAs(players) {                    // players with their slot -> mine
    mine = SLOTS.map(() => null);
    players.forEach(p => { const k = SLOTS.findIndex((s, i) => s === p.slot && mine[i] == null); if (k >= 0) { mine[k] = p.dk_player_id; known[p.dk_player_id] = p.name; } });
  }
  function save() { own = true; mine.forEach(i => { if (by.has(i)) known[i] = by.get(i).name; });
    LS(KEY(dg), JSON.stringify({ ids: mine, names: Object.fromEntries(mine.filter(i => i != null).map(i => [i, known[i]])) })); }
  const step = keep => { hist.push({ mine: mine.slice(), keep }); if (hist.length > STEPS) hist.shift(); };
  function set(next, words) { step(); mine = next; say = words; save(); }

  function take(ps) {
    const op = opts(), was = mine.slice(), next = F.order(o.sport, ps, op.slot).map(p => p.id);
    const n = next.filter(i => !was.includes(i)).length;
    set(next, was.every(i => i == null) ? "This is the best lineup now." : plural(n, "player") + " changed.");
  }
  function undo() {
    const h = hist.pop(); if (!h) return;
    mine = h.mine; say = "Took back the last step."; save();
    (h.keep || []).forEach(k => { if (k.on) S.lock.add(k.id); else S.lock.delete(k.id); if (k.slot) S.slot[k.id] = k.slot; else delete S.slot[k.id]; if (k.excl) S.excl.add(k.id); });
    o.changed();
  }
  // Keep = the page's Lock. A player whose game has started is held in his slot, because DraftKings does not let him move.
  function keep(list) {
    step(list.map(id => ({ id, on: kept(id), slot: S.slot[id], excl: S.excl.has(id) })));
    const on = !list.every(kept);
    list.forEach(id => { const k = mine.indexOf(id);
      if (on) { S.lock.add(id); S.excl.delete(id); if (k >= 0 && (isBegun(by.get(id)) || o.early(by.get(id).row))) S.slot[id] = SLOTS[k]; } else { S.lock.delete(id); delete S.slot[id]; } });
    say = names(list.map(i => by.get(i))) + (on ? " kept." : " no longer kept."); save(); o.changed();
  }
  function toggle(id) {                         // Add / Remove in the pool
    const p = by.get(id), at = mine.indexOf(id), next = mine.slice();
    if (at >= 0) { next[at] = null; set(next, esc(p.name) + " removed."); return o.changed(); }
    const can = i => p.slots.includes(SLOTS[i]);
    let k = SLOTS.findIndex((s, i) => next[i] == null && can(i));
    if (k < 0 && next.includes(null) && next.every(i => i == null || by.has(i))) {      // an open spot he fits once the others move up
      const now = next.filter(i => i != null).map(i => by.get(i)), seats = F.seat(SLOTS, now.concat(p), opts().seats);
      if (seats) { set(seats.map(x => x ? x.id : null), esc(p.name) + " added."); return o.changed(); }
    }
    let gone = "";
    if (k < 0) {                                // full: he takes the place of the lowest projection he can replace
      const c = SLOTS.map((s, i) => i).filter(i => can(i) && !(by.has(next[i]) && (kept(next[i]) || isBegun(by.get(next[i])))));
      if (!c.length) { say = "No open spot for " + esc(p.name) + ": everyone he could replace is kept or has started."; return draw(); }
      const v = i => by.has(next[i]) ? by.get(next[i]).proj : -1;
      k = c.reduce((a, b) => v(b) < v(a) ? b : a); gone = " for " + esc(known[next[k]] || (by.get(next[k]) || {}).name || "a player who left the pool");
    }
    next[k] = id; set(next, esc(p.name) + " added" + gone + "."); o.changed();
  }
  function swapIn(sw) {
    const next = mine.slice(), k = next.indexOf(sw.out.id);
    if (sw.in.slots.includes(SLOTS[k])) next[k] = sw.in.id;
    else { const seats = F.seat(SLOTS, next.map(i => i === sw.out.id ? sw.in : by.get(i)), opts().seats); seats.forEach((p, i) => { next[i] = p.id; }); }
    set(next, esc(sw.in.name) + " in for " + esc(sw.out.name) + "."); o.changed();
  }
  function open(players, words) { set(SLOTS.map(() => null), ""); seatAs(players); say = words; save(); o.changed(); el.scrollIntoView({ block: "start" }); }

  // The best lineup on your lineup's lines: a player in both stays on his line, the rest go where they are allowed.
  function align(ps, slot) {
    const stay = ps.filter(p => { const s = SLOTS[mine.indexOf(p.id)]; return s && p.slots.includes(s) && (slot[p.id] || s) === s; });
    for (const move of [null, ...stay]) {                    // move: the one shared player who has to change lines (a TE from FLEX to TE, say)
      const out = SLOTS.map((s, i) => stay.find(p => p !== move && p.id === mine[i]) || null), free = ps.filter(p => !out.includes(p));
      const walk = j => { if (j === free.length) return true;
        for (let i = 0; i < SLOTS.length; i++) if (!out[i] && free[j].slots.includes(SLOTS[i]) && (slot[free[j].id] || SLOTS[i]) === SLOTS[i]) { out[i] = free[j]; if (walk(j + 1)) return true; out[i] = null; }
        return false; };
      if (walk(0)) return out;
    }
    return F.order(o.sport, ps, slot);
  }

  // ---- drawing
  const ICON = on => `<svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24"><path d="M5 11h14v9H5z"/><path fill="none" d="${on ? "M8 11V8a4 4 0 0 1 8 0v3" : "M8 11V8a4 4 0 0 1 7.6-1.8"}"/></svg>`;
  const who = p => `<span class="p"><b>${esc(p.name)}</b>${o.chips(p.row)}<small>${esc(p.team)} ${money(p.salary)}</small><strong>${p.proj.toFixed(1)}</strong></span>`;
  function gain(d, big) {
    const w = Math.abs(d) / big * 30, same = Math.abs(d) < 0.05;
    return `<span class="gain ${same ? "eq" : d < 0 ? "dn" : ""}">${same ? "" : `<i style="width:${w}%;${d < 0 ? "right" : "left"}:50%"></i>`}<strong style="${d < 0 && !same ? "right" : "left"}:${50 + (same ? 0 : w) + 2}%">${same ? "Even" : sign(d)}</strong></span>`;
  }
  function draw() {
    live = [...by.values()].some(p => !isBegun(p));
    const had = document.activeElement && el.contains(document.activeElement) ? document.activeElement.dataset.f : null;
    if (S.dg !== dg) load();
    readPool();
    if (!S.dg || !pool.length) { el.hidden = true; return; }
    el.hidden = false;
    const op = opts(), free = pool.map(p => by.get(p.dk_player_id)).filter(p => !outWhy(p)), r = best(op, free);
    const lu = mine.map(i => i == null ? null : by.get(i) || null), have = lu.filter(Boolean), n = mine.filter(i => i != null).length;
    const ghosts = mine.filter(i => i != null && !by.has(i)), full = have.length === SLOTS.length;
    const top = r.players ? align(r.players, op.slot) : SLOTS.map(() => null), pts = total(have), bestPts = r.players ? total(r.players) : null;
    const same = !!r.players && full && r.players.every(p => mine.includes(p.id)), gap = r.players ? bestPts - pts : 0;
    const bad = full ? F.problems(o.sport, have, op, games) : [], cost = have.reduce((a, p) => a + p.salary, 0), openN = SLOTS.length - n;
    const head = cost > F.CAP ? "Your lineup is " + money(cost - F.CAP) + " over the cap" : r.late ? "The best lineup takes too long to find here" : !r.players ? "No best lineup" : same || (full && Math.abs(gap) < 0.05 && !bad.length) ? "This is the best lineup, " + bestPts.toFixed(1)
      : !n ? "The best lineup scores " + bestPts.toFixed(1) : gap > 0 ? gap.toFixed(1) + " points short of the best lineup" : "Your lineup is " + (-gap).toFixed(1) + " above the best lineup your settings allow";
    const line = say || (n ? "Every change here is instant and can be undone." : "Take the best lineup, or build yours with Add in the player pool.");

    // things to know before you trust it
    const notes = [];
    const stay = have.filter(p => !kept(p.id) && (isBegun(p) || o.early(p.row)));
    if (r.late) notes.push(`<div class="err">These settings have too many combinations to finish in the browser. Press Optimize below for the full build.</div>`);
    else if (r.why) notes.push(`<div class="err">${esc(r.why)}</div>`);
    if (stay.length) notes.push(`<div class="err">${names(stay)}: ${stay.length === 1 ? "his game starts" : "their games start"} before the swap time or ${stay.length === 1 ? "has" : "have"} started. Keep ${stay.length === 1 ? "him" : "them"}, or the best lineup leaves ${stay.length === 1 ? "him" : "them"} out. <button data-f="stay">Keep ${stay.length === 1 ? "him" : "all " + stay.length}</button></div>`);
    if (ghosts.length) notes.push(`<div class="err">No projection now, so not counted: ${ghosts.map(i => esc(known[i] || "player " + i)).join(", ")}.</div>`);
    if (bad.length) notes.push(`<div class="err">Your lineup as it is: ${bad.map(esc).join("; ")}.</div>`);
    const off = have.filter(p => outWhy(p) && !stay.includes(p));
    if (off.length) notes.push(`<p>In your lineup but left out by this page's settings: ${off.map(p => esc(p.name) + " (" + outWhy(p) + ")").join(", ")}.</p>`);
    const on = [op.minSalary && "minimum salary", op.stack && "QB stack", op.bring && "bring-back", op.noOppDst && "no DST vs own offense"].filter(Boolean);
    const begun = [...by.values()].filter(p => outWhy(p) === "his game has started").length;
    const cap = Object.entries(S.exp).filter(([i, v]) => +v > 0 && +v < 100 && by.has(+i)).length;
    notes.push(`<p class="mut">Whole slate: ${plural(free.length, "player")} after your locks, excludes, swap time and low-market setting${begun ? ", without " + plural(begun, "player") + " whose game has started" : ""}${on.length ? ", with your " + on.join(", ") : ""}. Randomness, Min unique${cap ? ", Max % (set on " + plural(cap, "player") + ")" : ""} and Max exposure are for building many lineups and are not used here.${op.ev ? " Best here always means the most projected points, not EV." : ""}</p>`);

    const canSwap = full && r.players && !same && !bad.filter(x => /cap/.test(x)).length, sw = canSwap ? F.bestSwap(o.sport, have, free, { ...op, slot: op.seats }) : null;
    const big = Math.max(1, ...SLOTS.map((s, i) => Math.abs((top[i] ? top[i].proj : 0) - (lu[i] ? lu[i].proj : 0))));
    const saved = full && LL.saved({ players: lineup() });
    el.innerHTML = `<div class="vsh"><div><h2>${head}</h2><div aria-live="polite">${line}</div></div><div class="vsb">` +
      `<button data-f="undo"${hist.length ? "" : " disabled"}>Undo</button><button data-f="clear"${n ? "" : " disabled"}>Empty</button>` +
      `<button data-f="lock"${full && !saved ? "" : " disabled"} title="Save it in Locked lineups, to late swap from it later">${saved ? "Lineup locked" : "Lock this lineup"}</button>` +
      `<button class="primary" data-f="take"${r.players && !same ? "" : " disabled"}>Take the best lineup</button></div></div>` +
      `<table class="vs fixed"><thead><tr><th class="s">Slot</th><th class="y">Yours${n ? ", " + pts.toFixed(1) : ""}</th><th class="k">Keep</th><th class="g">${document.documentElement.classList.contains("mobile") ? "Gain" : "Points gained or given up"}</th><th>Best lineup${bestPts == null ? "" : ", " + bestPts.toFixed(1)}</th></tr></thead><tbody>` +
      SLOTS.map((s, i) => { const p = lu[i], q = top[i], id = mine[i], eq = p && q && p.id === q.id;
        return `<tr><td class="s">${s}</td><td>${p ? who(p) : id != null ? `<span class="p"><b>${esc(known[id] || "")}</b><small>no projection</small><strong>–</strong></span>` : '<span class="mut">Open</span>'}</td>` +
          `<td class="k">${p ? `<button class="keep ${kept(p.id) ? "on" : ""}" data-f="k${p.id}" aria-pressed="${kept(p.id)}" aria-label="Keep ${esc(p.name)}" title="${kept(p.id) ? "Kept: press to let him go" : "Keep him in the best lineup (same as Lock in the pool)"}">${ICON(kept(p.id))}</button>` : ""}</td>` +
          `<td>${eq ? '<span class="gain eq"><strong style="left:52%">Same</strong></span>' : q ? gain(q.proj - (p ? p.proj : 0), big) : ""}</td><td class="${eq ? "same" : "new"}">${q ? who(q) : ""}</td></tr>`; }).join("") +
      `</tbody></table>` +
      `<div class="mut" style="margin-top:8px">Yours: ${money(cost)} used, ${money(Math.abs(F.CAP - cost))} ${cost > F.CAP ? "over" : "left"}${openN ? ", " + plural(openN, "open spot") : ""}${r.players ? ". Best: " + money(r.players.reduce((a, p) => a + p.salary, 0)) + " used" : ""}.</div>` +
      (sw ? `<div class="vsw"><span>Only time for one move? <b>${esc(sw.in.name)}</b> for <b>${esc(sw.out.name)}</b> adds the most.</span><button class="swap" data-f="swap">Make that swap, ${sign(sw.gain)}</button></div>`
        : canSwap && gap > 0.05 ? '<div class="vsw">No single swap adds points within the cap, the rules and your settings.</div>' : "") +
      `<div class="vsn">${notes.join("")}</div>`;
    const act = { undo, clear: () => { set(SLOTS.map(() => null), "Emptied."); o.changed(); }, take: () => { take(r.players); o.changed(); }, swap: () => swapIn(sw), stay: () => keep(stay.map(p => p.id)),
      lock: async e => { e.target.disabled = true; if (await LL.keep({ players: lineup() })) say = "Saved in Locked lineups."; draw(); } };
    el.querySelectorAll("[data-f]").forEach(b => { const k = b.dataset.f; b.onclick = act[k] || (() => keep([+k.slice(1)])); });
    if (had) { const b = el.querySelector(`[data-f="${had}"]`); if (b && !b.disabled) b.focus({ preventScroll: true }); }
  }
  const lineup = () => mine.map((i, k) => ({ dk_player_id: i, slot: SLOTS[k], proj: by.get(i).proj, name: by.get(i).name }));

  // ---- buttons elsewhere on the page
  const poolBtn = id => { if (S.dg !== dg) load(); const inn = mine.includes(id); return `<button class="tg mine ${inn ? "on" : ""}" data-fa="${id}" title="${inn ? "Take him out of your lineup at the top" : "Put him in your lineup at the top"}">${inn ? "Remove" : "Add"}</button>`; };
  const wire = root => root.querySelectorAll("[data-fa]").forEach(b => b.onclick = () => toggle(+b.dataset.fa));
  function listed() { if (S.dg === dg && !own) { fromLocked(); if (pool && pool.length) o.changed(); } else if (S.dg === dg && !el.hidden) draw(); }
  return { draw, poolBtn, wire, open, listed };
}
