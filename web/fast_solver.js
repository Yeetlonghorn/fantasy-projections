// The best single DraftKings lineup, worked out in the browser in milliseconds. Same rules and same answer as
// POST /api/optimize and /api/nba/optimize with n=1 and randomness=0 (tests/test_fast_solver.py compares them).
// No page code in here: fast_lineup.js draws the section.
//
// How: without the team rules the best lineup is a knapsack over salary, solved exactly. When its answer breaks a rule
// (4 per team, 2 games, no DST against own offense, stack, bring-back), the ways out are split into cases that cover every
// legal lineup, and the case with the highest total goes first. The first answer that breaks nothing is the best one.
//
// player: {id, pos, slots: [slot names he can fill], team, opp, game, salary, proj, start, name}
// opts: {locks: Set of ids, slot: {id: slot}, minSalary, stack, bring, noOppDst, games: how many the whole slate has};
// excluded players are not in the list
window.fpFast = (function () {
  const CAP = 50000, MAX_TEAM = 4, NONE = -1e15, BUDGET_MS = 1500;
  const SLOTS = { nfl: ["QB", "RB", "RB", "WR", "WR", "WR", "TE", "FLEX", "DST"], nba: ["PG", "SG", "SF", "PF", "C", "G", "F", "UTIL"] };
  const NFL = [["QB", 1, false], ["RB", 2, true], ["WR", 3, true], ["TE", 1, true], ["DST", 1, false]];
  const isOff = p => p.pos !== "DST", isSkill = p => p.pos === "RB" || p.pos === "WR" || p.pos === "TE", isMate = p => p.pos === "WR" || p.pos === "TE";
  const gcd = (a, b) => { while (b) [a, b] = [b, a % b]; return a; };
  const sum = (a, f) => a.reduce((x, y) => x + f(y), 0);

  // ---- players in slots: one per slot index, fixed {id: slot} stay there. null when they do not fit.
  function seat(slots, players, fixed) {
    const out = slots.map(() => null), free = [];
    for (const p of players) {
      const s = (fixed || {})[p.id];
      if (!s) { free.push(p); continue; }
      const k = slots.findIndex((x, i) => x === s && !out[i]);
      if (k < 0) return null;
      out[k] = p;
    }
    const walk = j => {
      if (j === free.length) return true;
      for (let i = 0; i < slots.length; i++) if (!out[i] && free[j].slots.includes(slots[i])) {
        out[i] = free[j]; if (walk(j + 1)) return true; out[i] = null;
      }
      return false;
    };
    return walk(0) ? out : null;
  }

  // ---- slot order for late swap, as the server's: the latest games in FLEX / UTIL, then G and F
  function order(sport, players, fixed) {
    fixed = fixed || {};
    if (sport === "nfl") {
      const by = pos => players.filter(p => p.pos === pos), extra = by("RB").length === 3 ? "RB" : by("WR").length === 4 ? "WR" : "TE";
      let cand = by(extra).filter(p => fixed[p.id] !== extra);
      if (!cand.length) cand = by(extra);
      cand.sort((a, b) => (a.start || "") < (b.start || "") ? -1 : (a.start || "") > (b.start || "") ? 1 : b.proj - a.proj);
      const flex = players.find(p => fixed[p.id] === "FLEX") || cand[cand.length - 1];
      const own = pos => by(pos).filter(p => p !== flex).sort((a, b) => b.proj - a.proj);
      return [...own("QB"), ...own("RB"), ...own("WR"), ...own("TE"), flex, ...own("DST")];
    }
    const S = SLOTS.nba, n = players.length, rank = [];
    players.map((p, i) => i).sort((a, b) => { const p = players[a], q = players[b], x = p.start || "", y = q.start || "";
      return x < y ? -1 : x > y ? 1 : q.proj - p.proj || (p.name < q.name ? -1 : 1); }).forEach((i, r) => { rank[i] = r; });
    const taken = {}; players.forEach((p, i) => { if (fixed[p.id]) taken[fixed[p.id]] = i; });
    let best = null, bestKey = null;
    const cur = [], used = new Set();
    const walk = k => {
      if (k === S.length) {
        const g = rank[cur[5]], f = rank[cur[6]], key = [rank[cur[7]], Math.max(g, f), Math.min(g, f), ...cur.slice(0, 5).map(i => -rank[i])];
        const d = bestKey ? key.findIndex((x, i) => x !== bestKey[i]) : 0;
        if (d >= 0 && (!bestKey || key[d] > bestKey[d])) { best = cur.slice(); bestKey = key; }
        return;
      }
      for (let i = 0; i < n; i++) {
        if (used.has(i) || !players[i].slots.includes(S[k]) || (fixed[players[i].id] || S[k]) !== S[k] || (S[k] in taken && taken[S[k]] !== i)) continue;
        cur[k] = i; used.add(i); walk(k + 1); used.delete(i);
      }
    };
    walk(0);
    return best && best.map(i => players[i]);
  }

  // ---- the rules a full lineup breaks, in words. games: how many the slate has
  function problems(sport, lu, opts, games) {
    const out = [], cost = sum(lu, p => p.salary);
    if (cost > CAP) out.push("it costs $" + cost.toLocaleString("en-US") + ", over the $50,000 cap");
    if (opts.minSalary && cost < opts.minSalary) out.push("it costs less than your minimum of $" + (+opts.minSalary).toLocaleString("en-US"));
    if (games > 1 && new Set(lu.map(p => p.game)).size < 2) out.push("all players are from one game");
    if (sport !== "nfl") return out;
    const by = {}; lu.filter(isOff).forEach(p => { by[p.team] = (by[p.team] || 0) + 1; });
    Object.keys(by).filter(t => by[t] > MAX_TEAM).forEach(t => out.push(by[t] + " " + t + " players on offense (this site builds with at most " + MAX_TEAM + ")"));
    const qb = lu.find(p => p.pos === "QB"), d = lu.find(p => p.pos === "DST");
    if (opts.noOppDst && d && lu.some(p => isOff(p) && p.team === d.opp)) out.push(d.name + " plays against someone in it");
    if (opts.stack && qb && lu.filter(p => isMate(p) && p.team === qb.team).length < opts.stack) out.push("it does not have your QB stack");
    if (opts.bring && qb && lu.filter(p => isSkill(p) && p.team === qb.opp).length < opts.bring) out.push("it does not have your bring-back");
    return out;
  }

  // A player with at least `room` others who cost no more and project no less is never needed: one of them is always free.
  // same: with a minimum salary only others at the very same salary count, because spending less may then be worse.
  // covers(p, q): q can stand in for p (NBA: every slot of his; NFL stacks: the same help to the stack).
  function prune(cand, room, same, covers) {
    const c = cand.slice().sort((a, b) => b.proj - a.proj || a.u - b.u), out = [];
    c.forEach((p, i) => {
      let n = 0;
      for (let j = 0; j < i && n < room; j++) { const q = c[j]; if ((same ? q.u === p.u : q.u <= p.u) && (!covers || covers(p, q))) n++; }
      if (n < room) out.push(p);
    });
    return out;
  }
  function pickTop(v, from) { let w = -1; for (let i = Math.max(0, from); i < v.length; i++) if (v[i] > NONE / 2 && (w < 0 || v[i] > v[w])) w = i; return w; }

  // ---- NFL knapsack: position by position, twice (FLEX still open / used). need: {stack, bring, kind(p)} once the QB is
  // known: how many teammates (kind 1) and opponents (kind 2) are in so far is then part of the state, up to what is needed.
  function relaxNfl(ps, inc, W, minW, flexPos, need) {
    const same = minW > 0, B = need ? need.bring + 1 : 1, T = need ? (need.stack + 1) * B : 1;
    const kind = need ? need.kind : () => 0, start = () => new Float64Array(W + 1).fill(NONE), empty = () => Array(T).fill(null);
    const plus = (t, k) => k === 1 ? Math.min(Math.floor(t / B) + 1, need.stack) * B + t % B : k === 2 ? t - t % B + Math.min(t % B + 1, need.bring) : t;
    let t0 = 0; inc.forEach(p => { t0 = plus(t0, kind(p)); });
    const steps = []; let cur = [empty(), empty()];           // cur[flex used][t][w]: best total at exactly w; null = not reachable
    cur[0][t0] = start(); cur[0][t0][0] = 0;
    for (const [pos, base, canFlex] of NFL) {
      const have = inc.filter(p => p.pos === pos).length, max = base + (canFlex ? 1 : 0);
      if (have > max) return null;
      const k0 = base - have, k1 = canFlex ? max - have : -1, room = Math.max(k0, k1);
      const all = room > 0 ? ps.filter(p => p.pos === pos) : [];
      if (need) all.forEach(p => { p.kind = kind(p); });
      const cand = room > 0 ? prune(all, room, same, need && ((p, q) => !p.kind || p.kind === q.kind)) : [];
      const run = (from, count) => {                          // layers[c][t][w]: with c more of this position
        const layers = [from], took = [];
        for (let c = 1; c <= count; c++) layers.push(empty());
        for (const p of cand) {
          const marks = []; took.push(marks);
          for (let c = count; c > 0; c--) {
            const mark = marks[c] = empty();
            for (let t = 0; t < T; t++) {
              const a = layers[c - 1][t];
              if (!a) continue;
              const to = need ? plus(t, p.kind) : 0, b = layers[c][to] || (layers[c][to] = start()), m = mark[to] || (mark[to] = new Uint8Array(W + 1));
              for (let w = p.u; w <= W; w++) { const v = a[w - p.u] + p.proj; if (v > b[w] && v > NONE / 2) { b[w] = v; m[w] = t + 1; } }
            }
          }
        }
        return { layers, took };
      };
      const open = run(cur[0], room), used = k0 >= 0 ? run(cur[1], k0) : null;
      const must = flexPos === pos, next = [k0 >= 0 && !must ? open.layers[k0] : empty(), empty()], src = empty();
      for (let t = 0; t < T; t++) {
        const a = k1 >= 0 ? open.layers[k1][t] : null, b = used && !must ? used.layers[k0][t] : null;
        if (!a && !b) continue;
        const n = next[1][t] = start(), s = src[t] = new Uint8Array(W + 1);
        for (let w = 0; w <= W; w++) { const x = a ? a[w] : NONE, y = b ? b[w] : NONE; n[w] = Math.max(x, y); s[w] = x >= y ? 0 : 1; }
      }
      steps.push({ cand, open, used, k0, k1, src });
      cur = next;
    }
    const end = cur[1][T - 1];
    let w = end ? pickTop(end, minW) : -1, f = 1, t = T - 1;
    if (w < 0) return null;
    const add = [];
    for (let s = steps.length - 1; s >= 0; s--) {
      const st = steps[s], fromOpen = f === 0 || st.src[t][w] === 0, r = fromOpen ? st.open : st.used;
      let c = f === 1 && fromOpen ? st.k1 : st.k0;
      if (f === 1 && fromOpen) f = 0;
      for (let i = st.cand.length - 1; i >= 0 && c > 0; i--) { const m = r.took[i][c][t]; if (m && m[w]) { add.push(st.cand[i]); t = m[w] - 1; w -= st.cand[i].u; c--; } }
    }
    return { add };
  }

  // ---- NBA: any player can fill several slots, so the state is the set of filled slots (one bit each)
  const FULL = 255, bits = new Uint8Array(256);
  for (let m = 1; m < 256; m++) bits[m] = bits[m >> 1] + (m & 1);
  const grow = (masks, mask) => {          // the slot sets reachable after one more player
    const out = new Set();
    masks.forEach(m => { for (let b = 1; b < 256; b <<= 1) if (mask & b && !(m & b)) out.add(m | b); });
    return out;
  };
  // A price per salary unit turns the cap into a plain ranking; its total is never below the best lineup's. Players who
  // cannot reach a lineup already found, even at that bound, are left out before the exact step.
  function narrow(ps, first, W, open) {
    let lo = 0, hi = 0, low = NONE, best = null;
    ps.forEach(p => { hi = Math.max(hi, p.proj / p.u); });
    hi *= 2;
    const greedy = price => {
      const c = ps.map(p => [p.proj - price * p.u, p]).sort((a, b) => b[0] - a[0] || a[1].u - b[1].u), team = [];
      let masks = first;
      for (const x of c) { if (team.length === open) break; const g = grow(masks, x[1].mask); if (g.size) { masks = g; team.push(x); } }
      return team.length === open ? team : null;
    };
    for (let i = 0; i < 28; i++) {
      const price = i ? (lo + hi) / 2 : 0, team = greedy(price);
      if (!team) return null;
      const cost = sum(team, x => x[1].u), total = price * W + sum(team, x => x[0]);
      if (!best || total < best.total) best = { total, price, team };
      if (cost <= W) { hi = price; low = Math.max(low, sum(team, x => x[1].proj)); if (!i) break; } else lo = price;
    }
    if (low <= NONE / 2) return ps;
    const spare = best.team.map((x, k) => {      // the slots that open up when this one leaves
      let masks = first, free = 0;
      best.team.forEach((y, j) => { if (j !== k) masks = grow(masks, y[1].mask); });
      masks.forEach(m => { free |= FULL & ~m; });
      return [x[0], free];
    });
    const inTeam = new Set(best.team.map(x => x[1]));
    return ps.filter(p => {
      if (inTeam.has(p)) return true;
      let out = Infinity;
      for (const [worth, free] of spare) if (free & p.mask && worth < out) out = worth;
      return best.total + p.proj - best.price * p.u - out >= low - 1e-6;
    });
  }
  function relaxNba(ps, inc, W, minW, slot) {
    let first = new Set([0]);
    const bit = {}; SLOTS.nba.forEach((s, i) => { bit[s] = 1 << i; });
    const fixed = p => slot[p.id] ? bit[slot[p.id]] || 0 : p.mask;
    for (const p of inc.slice().sort((a, b) => bits[fixed(a)] - bits[fixed(b)])) first = grow(first, fixed(p));
    const open = 8 - inc.length;
    if (!first.size || open < 0) return null;
    if (!open) return minW > 0 ? null : { add: [] };
    let cand = prune(ps, open, minW > 0, (p, q) => (p.mask & ~q.mask) === 0);
    if (minW <= 0) { cand = narrow(cand, first, W, open); if (!cand) return null; }
    const N = W + 1, val = new Float64Array(256 * N).fill(NONE), took = [];
    let live = new Uint8Array(256);
    first.forEach(m => { val[m * N] = 0; live[m] = 1; });
    for (const p of cand) {
      const t = new Uint8Array(256 * N); took.push(t);
      for (let m = 254; m >= 0; m--) {
        if (!live[m]) continue;
        const a = m * N;
        for (let s = 0; s < 8; s++) {
          const b = 1 << s;
          if (!(p.mask & b) || m & b) continue;
          const to = (m | b) * N;
          live[m | b] = 1;
          for (let w = p.u; w < N; w++) { const v = val[a + w - p.u] + p.proj; if (v > val[to + w] && v > NONE / 2) { val[to + w] = v; t[to + w] = s + 1; } }
        }
      }
    }
    let w = pickTop(val.subarray(FULL * N, 256 * N), minW), m = FULL;
    if (w < 0) return null;
    const add = [];
    for (let i = cand.length - 1; i >= 0 && add.length < open; i--) { const s = took[i][m * N + w]; if (s) { add.push(cand[i]); m ^= 1 << (s - 1); w -= cand[i].u; } }
    return { add };
  }

  // ---- the search. -> {players, proj} | {why} when no lineup is possible | {late: true} when it takes too long
  function solve(sport, players, opts) {
    const t0 = performance.now(), locks = opts.locks || new Set(), slot = opts.slot || {}, nfl = sport === "nfl";
    const unit = players.reduce((g, p) => gcd(g, p.salary), CAP) || 1;
    const bit = {}; SLOTS.nba.forEach((s, i) => { bit[s] = 1 << i; });
    const ps = players.map(p => ({ ...p, u: p.salary / unit, mask: nfl ? 0 : p.slots.reduce((m, s) => m | (bit[s] || 0), 0), src: p })).filter(p => nfl || p.mask);
    const inPool = new Set(ps.map(p => p.game)).size, games = opts.games || inPool, NO = { why: "No lineup fits your locks, excludes and settings." };
    const root = ps.filter(p => locks.has(p.id) || slot[p.id]);
    if (!seat(SLOTS[sport], root, slot)) return { why: "Your locked players do not fit one lineup." };
    if (games > 1 && inPool < 2) return NO;
    const deep = nfl && (opts.stack || opts.bring), flex = root.filter(p => slot[p.id] === "FLEX").map(p => p.pos)[0];

    // tight = the stack and bring-back are counted too (needs the QB in inc); without it the total is only a bound
    function node(inc, exc, tight) {
      const has = new Set(inc), left = CAP / unit - sum(inc, p => p.u);
      if (left < 0 || inc.some(p => exc.has(p))) return null;
      let pool = ps.filter(p => !has.has(p) && !exc.has(p));
      if (nfl) {                                              // what the players already in it rule out
        const by = {}; inc.filter(isOff).forEach(p => { by[p.team] = (by[p.team] || 0) + 1; });
        if (Object.values(by).some(n => n > MAX_TEAM)) return null;
        const d = opts.noOppDst && inc.find(p => p.pos === "DST");
        if (d && by[d.opp]) return null;
        pool = pool.filter(p => !(isOff(p) && (by[p.team] || 0) >= MAX_TEAM) && !(d && isOff(p) && p.team === d.opp));
      }
      const qb = tight && inc.find(p => p.pos === "QB");
      const kin = qb && { stack: +opts.stack || 0, bring: +opts.bring || 0,
        kind: p => opts.stack && isMate(p) && p.team === qb.team ? 1 : opts.bring && isSkill(p) && p.team === qb.opp ? 2 : 0 };
      const go = min => nfl ? relaxNfl(pool, inc, left, min, flex, kin) : relaxNba(pool, inc, left, min, slot);
      const need = Math.ceil((opts.minSalary || 0) / unit) - (CAP / unit - left);
      let r = go(0);
      if (r && need > 0 && sum(r.add, p => p.u) < need) r = go(need);
      if (!r) return null;
      const lu = inc.concat(r.add);
      return { inc, exc, tight, lu, v: sum(lu, p => p.proj) };
    }
    // cases that together hold every legal lineup of this one's part of the search
    function split(n) {
      const has = new Set(n.inc), child = (inc, exc) => node(n.inc.concat(inc), new Set([...n.exc, ...exc]), n.tight);
      const notAll = group => { const g = group.filter(p => !has.has(p)); return g.map((p, i) => child(g.slice(0, i), [p])); };
      if (deep && !n.tight) return has.has(n.lu.find(p => p.pos === "QB")) ? [node(n.inc, n.exc, true)]
        : ps.filter(p => p.pos === "QB").map(p => node(n.inc.concat(p), n.exc));      // one case per QB
      if (nfl) {
        const by = {}; n.lu.filter(isOff).forEach(p => { (by[p.team] = by[p.team] || []).push(p); });
        const crowd = Object.values(by).find(g => g.length > MAX_TEAM);
        if (crowd) return notAll(crowd);
        const d = n.lu.find(p => p.pos === "DST");
        if (opts.noOppDst && by[d.opp]) return has.has(d) ? [] : [child([], [d]), child([d], ps.filter(p => isOff(p) && p.team === d.opp))];
      }
      if (games > 1 && new Set(n.lu.map(p => p.game)).size < 2) return notAll(n.lu);
      return null;                                            // breaks nothing
    }
    const todo = [node(root, new Set())].filter(Boolean);
    while (todo.length) {
      let k = 0; for (let i = 1; i < todo.length; i++) if (todo[i].v > todo[k].v) k = i;
      const n = todo.splice(k, 1)[0], kids = split(n);
      if (!kids) return { players: n.lu.map(p => p.src), proj: n.v };
      todo.push(...kids.filter(Boolean));
      if (performance.now() - t0 > BUDGET_MS) return { late: true };
    }
    return NO;
  }

  // ---- the one swap that adds the most points and leaves a lineup that breaks no rule. lu: the full lineup
  function bestSwap(sport, lu, pool, opts) {
    const locks = opts.locks || new Set(), room = CAP - sum(lu, p => p.salary), inLu = new Set(lu.map(p => p.id)), games = opts.games || new Set(pool.map(p => p.game)).size;
    let top = null;
    for (const o of lu) {
      if (locks.has(o.id) || (opts.stay && opts.stay(o))) continue;
      const rest = lu.filter(x => x !== o);
      for (const p of pool) {
        const g = p.proj - (o.proj || 0);
        if (g < 0.05 || (top && g <= top.gain) || inLu.has(p.id) || p.salary - o.salary > room) continue;
        const now = rest.concat(p);
        if (seat(SLOTS[sport], now, opts.slot) && !problems(sport, now, opts, games).length) top = { out: o, in: p, gain: g };
      }
    }
    return top;
  }
  return { SLOTS, CAP, seat, order, problems, solve, bestSwap };
})();
