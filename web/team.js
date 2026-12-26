// My team: the Owner's ESPN team over the week (NFL). League, sync and the filter come from league.js; the points over
// time from GET /api/leagues/{id}/history, the lineups, the matchup and today's points from /week. Reads only, ESPN is never changed.
(function () {
  if (window.fpSport === "nba") return;
  const $ = id => document.getElementById(id), lg = window.fpLeague, HOUR = 36e5, DAY = 24 * HOUR;
  const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const f1 = v => v == null ? "–" : (+v).toFixed(1), flat = d => Math.abs(d) < 0.05, tone = d => d == null || flat(d) ? "" : d > 0 ? "up" : "dn";
  const sign = d => (flat(d) ? "" : d > 0 ? "+" : "−") + Math.abs(d).toFixed(1);
  const time = t => { const d = new Date(t); return d.toLocaleDateString([], { weekday: "short" }) + " " + d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }).toLowerCase(); };
  const RANGE = "fp.teamRange", SHOW = 40, TREND_RUNS = 60, H = 230;
  const get = k => { try { return localStorage.getItem(k); } catch (e) { return null; } };
  const st = { range: get(RANGE) === "week" ? "week" : "day", pos: "ALL", q: "", sort: "proj", dir: -1, show: SHOW, rows: [], was: {}, trend: {} };
  let wk = null, asked = 0, L = null, H0 = null, line = [];     // line: [{t, run, v: total or null, miss: [names]}]
  const json = async (url, what) => { let r; try { r = await fetch(url); } catch (e) { throw new Error("Could not reach the server."); }
    if (!r.ok) throw new Error("Could not load " + what + " (error " + r.status + ")."); return r.json(); };
  const q = () => `season=${wk.season}&week=${wk.week}`;

  // ---- the team's total at every projection run: the players who start on ESPN now, with their points at that run
  function totals() {
    const by = {}; L.players.forEach(p => { by[p.key] = p; });
    st.starters = L.rows.filter(r => r.current != null).map(r => by[r.current]).filter(p => p.points != null);
    const hist = st.starters.map(p => { const h = H0.points[p.player_id] || [];
      const last = h.reduce((a, v, i) => v == null ? a : i, -1);          // bye or ruled out: no projection from then on, which counts 0, as in today's total
      return H0.runs.map((r, i) => h[i] == null && p.why && i > last ? 0 : h[i] ?? null); });
    line = H0.runs.map((r, i) => { const miss = st.starters.filter((p, k) => hist[k][i] == null).map(p => p.name);
      return { t: new Date(r.created_at).getTime(), run: r.run_id, each: hist.map(h => h[i]), miss, v: miss.length ? null : hist.reduce((a, h) => a + h[i], 0) }; });
    const end = { t: line.length ? line[line.length - 1].t : Date.now(), run: lg.week.run_id, each: st.starters.map(p => p.points), miss: [], v: L.current_points };
    const run = line[line.length - 1], since = run && st.starters.some((p, k) => p.why && Math.abs((run.each[k] || 0) - p.points) >= 0.05);
    if (since) { end.t = Date.now(); end.now = true; line.push(end); }         // ruled out after the last update: that drop is a step of its own
    else if (run) line[line.length - 1] = end; else line = [end];
  }
  const at = p => p.now ? "Now" : time(p.t);
  // Where the change is counted from: the last run a day ago (or before the week's Monday), else the first one that has every starter.
  function base() {
    const end = line[line.length - 1], d = new Date(end.t); let from = end.t - DAY;
    if (st.range === "week") { d.setHours(0, 0, 0, 0); d.setDate(d.getDate() - ((d.getDay() + 6) % 7 || 7)); from = d.getTime(); }
    const whole = line.filter(p => p.v != null), before = whole.filter(p => p.t <= from);
    const b = before.length ? before[before.length - 1] : whole[0];
    const late = Date.now() - end.t > 6 * HOUR ? "to " + time(end.t) : "";
    st.since = b === end ? "" : st.range === "week" ? (before.length || new Date(b.t).getDay() === 1 ? "since Monday" : "since " + time(b.t))
      : before.length && from - b.t < 6 * HOUR ? (late ? "in the day " + late : "in the past day") : "since " + time(b.t);
    return b;
  }

  // ---- headline, chart, who moved it
  function top() {
    const b = base(), end = line[line.length - 1], d = end.v - b.v;
    st.base = b;
    $("head").textContent = b === end ? "Your team projects to " + end.v.toFixed(1) : flat(d) ? "Your team has not moved " + st.since : `Your team is ${d > 0 ? "up" : "down"} ${Math.abs(d).toFixed(1)} ${st.since}`;
    $("range").innerHTML = [["day", "Past day"], ["week", "Since Monday"]].map(([k, t]) => `<button data-k="${k}" aria-pressed="${k === st.range}" class="${k === st.range ? "on" : ""}">${t}</button>`).join("");
    $("range").querySelectorAll("button").forEach(x => x.onclick = () => { st.range = x.dataset.k; try { localStorage.setItem(RANGE, st.range); } catch (e) { } top(); list(); });
    chart(line.slice(line.indexOf(b)));
    const mv = st.starters.map((p, k) => ({ p, d: end.each[k] - b.each[k] })).sort((x, y) => y.d - x.d);
    const neg = Math.max(0, ...mv.map(m => -m.d)), pos = Math.max(0, ...mv.map(m => m.d)), all = neg + pos || 1, z = neg / all * 100;
    $("moved").innerHTML = b === end ? `<p class="mut">Nothing to compare with yet.</p>` : mv.map(m => { const w = Math.abs(m.d) / all * 100;
      return `<div class="${tone(m.d)}"><b title="${esc(m.p.name)}">${esc(m.p.name)}</b><i aria-hidden="true"><u style="width:${flat(m.d) ? 0 : w}%;left:${m.d < 0 ? z - w : z}%"></u><s style="left:${z}%"></s></i><strong>${sign(m.d)}</strong></div>`; }).join("");
  }
  function niceStep(span) { return [1, 2, 5, 10, 20, 25, 50, 100].find(s => span / s <= 5) || 200; }
  function jump(pts) {                                      // the biggest single move of the total, and who moved most in it
    let top = null;
    for (let i = 1; i < pts.length; i++) { const a = pts[i - 1], b = pts[i]; if (a.v == null || b.v == null) continue;
      const d = b.v - a.v; if (Math.abs(d) >= 0.5 && (!top || Math.abs(d) > Math.abs(top.d))) top = { a, b, d }; }
    if (!top) return null;
    const each = st.starters.map((p, k) => ({ p, d: top.b.each[k] - top.a.each[k] })).sort((x, y) => (y.d - x.d) * Math.sign(top.d));
    return { pt: top.b, text: `${at(top.b)}: ${each[0].p.name} ${sign(each[0].d)}` };
  }
  function chart(pts) {
    const box = $("chart"), known = pts.filter(p => p.v != null);
    const about = `<p>Total points in your league's scoring for the ${st.starters.length} players who start for you on ESPN now, at each update.` + (known.length > 1 ? " The dashed line is where they started." : "") + "</p>";
    const gaps = [...new Set(pts.flatMap(p => p.miss))], notes = (gaps.length ? `<p class="mut">The line breaks where a starter had no projection: ${esc(gaps.join(", "))}.</p>` : "") +
      (st.range === "week" && H0.without_points ? `<p class="mut">${H0.without_points} earlier update${H0.without_points === 1 ? "" : "s"} of this week ${H0.without_points === 1 ? "has" : "have"} no league points (made before league scoring was added), so the line starts after them.</p>` : "");
    if (known.length < 2) { box.innerHTML = `<p>The line starts with the next update: there is only one with points for all your starters so far.</p>${about}${notes}`; return; }
    const t0 = pts[0].t, t1 = pts[pts.length - 1].t, vs = known.map(p => p.v), step = niceStep(Math.max(4, Math.max(...vs) - Math.min(...vs)));
    const lo = Math.floor(Math.min(...vs) / step) * step, hi = Math.max(lo + step, Math.ceil(Math.max(...vs) / step) * step);
    const x = t => (t - t0) / (t1 - t0 || 1) * 1000, y = v => (hi - v) / (hi - lo) * (H - 2) + 1;
    const runs = []; let cur = null;                         // unbroken stretches
    pts.forEach(p => { if (p.v == null) cur = null; else { if (!cur) runs.push(cur = []); cur.push(p); } });
    const path = r => r.map((p, i) => (i ? "L" : "M") + x(p.t).toFixed(1) + " " + y(p.v).toFixed(1)).join("");
    let grid = "", ys = ""; for (let v = lo; v <= hi + 1e-9; v += step) { grid += `M0 ${y(v)}H1000`; ys += `<span class="tmy" style="top:${y(v)}px">${v}</span>`; }
    const small = document.documentElement.classList.contains("mobile"), hrs = (t1 - t0) / HOUR, every = [1, 2, 3, 6, 12, 24, 48].find(h => hrs / h <= (small ? 3 : 6)) || 72;
    let xs = ""; const d = new Date(t0); d.setMinutes(0, 0, 0); d.setHours(Math.floor(d.getHours() / every) * every);
    for (let i = 0; i < 200 && d.getTime() < t1; i++, d.setHours(d.getHours() + every)) { const w = x(d.getTime()) / 10; if (w < 4 || w > 96) continue;
      xs += `<span class="tmx" style="left:${w}%">${d.toLocaleDateString([], { weekday: "short" })}${every < 24 ? " " + d.toLocaleTimeString([], { hour: "numeric" }).toLowerCase() : ""}</span>`; }
    const e = pts[pts.length - 1], j = jump(pts), jx = j && x(j.pt.t) / 10, jy = j && y(j.pt.v), left = jx > 50;
    const words = $("head").textContent;
    box.innerHTML = `<div class="tmplot"><svg viewBox="0 0 1000 ${H}" preserveAspectRatio="none" role="img" aria-label="${esc(words)}"><path d="${grid}" stroke="var(--line)" fill="none"/>` +
      runs.map(r => `<path d="${path(r)}L${x(r[r.length - 1].t)} ${H}L${x(r[0].t)} ${H}Z" fill="var(--acc)" fill-opacity=".12"/>`).join("") +
      `<path d="M0 ${y(pts[0].v)}H1000" stroke="var(--fg)" stroke-width="1.5" stroke-dasharray="5 5"/>` + runs.map(r => `<path d="${path(r)}" stroke="var(--acc)" stroke-width="3" fill="none" stroke-linejoin="round"/>`).join("") + `</svg>` +
      ys + xs + `<span class="tmdot" style="left:100%;top:${y(e.v)}px"></span>` +
      (j ? `<span class="tmdot j" style="left:${jx}%;top:${jy}px"></span><span class="tmj" style="${left ? "right:" + (101.5 - jx) : "left:" + (jx + 1.5)}%;${jy > H - 44 ? `bottom:${H - jy + 8}px` : `top:${jy + 10}px`}">${esc(j.text)}</span>` : "") +
      `<span class="tmcur" hidden></span><span class="tmtip" hidden></span></div>` +
      `<div class="tmnote">${about}${notes}<details><summary>Every update as a table</summary><div class="scroll" style="max-height:40vh"><table class="fixed"><thead><tr><th class="l">Update</th><th>Total</th><th>Change</th></tr></thead><tbody>` +
      pts.slice().reverse().map((p, i, a) => { const b = a[i + 1]; return `<tr><td class="l">${at(p)}</td><td>${f1(p.v)}</td><td>${p.v == null || !b || b.v == null ? "–" : sign(p.v - b.v)}</td></tr>`; }).join("") + `</tbody></table></div></details></div>`;
    const plot = box.querySelector(".tmplot"), bar = plot.querySelector(".tmcur"), tip = plot.querySelector(".tmtip");
    plot.onpointermove = ev => { const r = plot.getBoundingClientRect(), t = t0 + (ev.clientX - r.left) / r.width * (t1 - t0);
      const p = pts.reduce((a, b) => Math.abs(b.t - t) < Math.abs(a.t - t) ? b : a), px = x(p.t) / 10;
      bar.hidden = tip.hidden = false; bar.style.left = px + "%"; tip.textContent = `${at(p)}: ${p.v == null ? "no projection for " + p.miss.join(", ") : p.v.toFixed(1)}`;
      tip.style.left = px > 55 ? "auto" : px + 1 + "%"; tip.style.right = px > 55 ? 101 - px + "%" : "auto"; };
    plot.onpointerleave = () => { bar.hidden = tip.hidden = true; };
  }

  // ---- ESPN lineup against the optimal one
  const WHY = { bye: "no game", out: "out", no_projection: "no projection", no_props: "no props, projected as not playing" };
  const inj = s => s ? `<span class="inj ${esc(s)}" title="${esc(s)}">${esc(s.slice(0, 4).toUpperCase())}</span>` : "";
  const who = p => !p ? '<span class="mut">Empty</span>' : `<span class="p"><b>${esc(p.name)}</b>${inj(p.injury)}<small>${esc(p.team || "")}${WHY[p.why] ? ", " + WHY[p.why] : ""}${p.started ? ' <span class="lock" title="Game started: stays where he is">🔒</span>' : ""}${lg.yaNote(p)}</small><strong>${f1(p.points)}</strong></span>`;

  // ---- this week's matchup: the chance to win, both ESPN lineups
  const pct = v => v > 0 && v < 0.01 ? "under 1%" : v < 1 && v > 0.99 ? "over 99%" : Math.round(v * 100) + "%";
  function versus() {
    const box = $("versus"), M = lg.week.matchup;
    box.hidden = !M;
    if (!M) return;
    if (M.why) { box.innerHTML = `<div class="mh">${M.why === "no_opponent" ? "You have no opponent this week." : "No matchup for this week in the last ESPN sync. Press Sync ESPN to read it."}</div>`; return; }
    const mine = {}, foes = {}; L.players.forEach(p => { mine[p.key] = p; }); M.players.forEach(p => { foes[p.key] = p; });
    const foe = esc(M.opponent.name), part = M.through > M.week, a = M.mine, b = M.theirs, small = document.documentElement.classList.contains("mobile");
    const starters = [...M.rows.map(r => mine[r.mine]), ...M.rows.map(r => foes[r.theirs])].filter(Boolean), names = ps => esc(ps.map(p => p.name).join(", "));
    const me = esc((lg.league.teams.find(t => t.team_id === lg.league.my_team_id) || {}).name || "You");
    const better = M.win_optimal == null ? null : M.win_optimal - M.win;
    const live = starters.filter(p => p.started && p.final == null && !p.why), none = starters.filter(p => p.why === "no_projection" && p.final == null), idle = M.rows.map(r => foes[r.theirs]).filter(p => p && p.final == null && p.why && p.why !== "no_projection");
    const empty = M.rows.filter(r => r.theirs == null).length;
    // as in ESPN's app: his points once his game is over, our projection from before kickoff under them
    const name = p => !small || p.position === "DST" ? p.name : p.name.replace(/^(\S)\S*\s+/, "$1. ");
    const tag = s => !s ? "" : small ? `<span class="inj ${esc(s)}" title="${esc(s)}">${esc({ Questionable: "Q", Doubtful: "D", Out: "O" }[s] || s.slice(0, 4).toUpperCase())}</span>` : inj(s);
    const game = p => { const g = p.game; if (!g) return "";
      return (g.home ? "" : "@") + esc(g.opp) + (g.score ? ` ${g.score[0]}-${g.score[1]} Final` : p.started ? ", started" : p.kickoff_utc ? " " + time(p.kickoff_utc) : ""); };
    const cell = p => { if (!p) return '<div class="mc"><div class="mn mut">Empty</div><div class="mp"><strong>–</strong><small>0.0</small></div></div>';
      const more = p.final != null ? "" : WHY[p.why] || lg.yaNote(p), g = game(p);
      return `<div class="mc"><div class="mn"><b>${esc(name(p))}</b> <i>${esc(p.team || "")}</i>${tag(p.injury)}${g ? `<small>${g}</small>` : ""}${more ? `<small>${more}</small>` : ""}</div>` +
        `<div class="mp"><strong title="Points scored">${f1(p.final)}</strong><small title="Our projection">${f1(p.points)}</small></div></div>`; };
    const side = (n, t) => `<div><h2>${n}</h2><strong>${f1(t.before + t.scored)}</strong>${M.over ? "" : `<small>${f1(t.total)} projected</small>`}</div>`;
    const notes = [
      part ? `Your matchup runs through week ${M.through}. Later weeks are not projected yet, so this is only the chance to lead after this week.` : "",
      a.before || b.before ? `Both totals include the points brought into this week: ${f1(a.before)} for you, ${f1(b.before)} for ${foe}.` : "",
      idle.length || empty ? `${foe} has ${[idle.length ? names(idle) + " starting at 0" : "", empty ? empty + " empty spot" + (empty > 1 ? "s" : "") : ""].filter(Boolean).join(" and ")}. Your chance drops if they fix that.` : "",
      live.length ? `Playing now or waiting for the next sync, so counted at the projection from before kickoff: ${names(live)}.` : "",
      none.length ? `No projection, so counted as 0: ${names(none)}.` : "",
      M.over ? "" : "Both lineups are as set on ESPN at the last sync. The chance comes from 5,000 simulated weeks. Not proven yet: it has not been checked against real matchups."].filter(Boolean);
    box.innerHTML = `<div class="mh"><div class="mt">${side(me, a)}${side(foe, b)}</div>` +
      (M.over ? `<div class="mo">${M.win === 0.5 ? `Level with ${foe}` : `${M.win > 0.5 ? "Ahead of" : "Behind"} ${foe}`}, ${a.total.toFixed(2)} to ${b.total.toFixed(2)}</div>`
        : `<div class="duel" role="img" aria-label="${part ? `Chance to lead after week ${M.week}` : "Win chance"}: you ${pct(M.win)}, ${foe} ${pct(1 - M.win)}"><i style="width:${M.win * 100}%"></i><u></u></div>` +
          `<div class="duels"><span>${pct(M.win)}</span><span>${part ? `Chance to lead after week ${M.week}` : "Win chance"}</span><span>${pct(1 - M.win)}</span></div>` +
          (better == null ? "" : `<div class="mo">${Math.abs(better) < 0.01 ? "Your optimal lineup has about the same chance." : `With your optimal lineup: <b>${pct(M.win_optimal)}</b>.`}</div>`)) + "</div>" +
      `<ul class="ml" aria-label="Both lineups">${M.rows.map(r => `<li>${cell(mine[r.mine])}<span class="ms">${esc(r.slot)}</span>${cell(foes[r.theirs])}</li>`).join("")}</ul>` +
      `<div class="vsn">${notes.map(t => `<p class="mut">${t}</p>`).join("")}</div>`;
  }
  function slots() {
    const by = {}; L.players.forEach(p => { by[p.key] = p; });
    const rows = L.rows.map(r => ({ slot: r.slot, a: by[r.current], b: by[r.optimal], d: (by[r.optimal] && by[r.optimal].points || 0) - (by[r.current] && by[r.current].points || 0) }));
    const big = Math.max(1, ...rows.map(r => Math.abs(r.d))), names = ks => ks.map(k => esc(by[k].name)).join(", ");
    const first = L.rows.map(r => by[r.current]).filter(p => p && !p.started && p.kickoff_utc).map(p => new Date(p.kickoff_utc).getTime()).filter(t => t > Date.now()).sort((a, b) => a - b)[0];
    const mins = first ? Math.round((first - Date.now()) / 6e4) : 0, moved = L.start.length || L.sit.length;
    $("slots").innerHTML = `<div class="vsh"><div><h2>${moved && !flat(L.gain) ? f1(L.gain) + " points short of the optimal lineup" : "Your ESPN lineup is already optimal"}</h2>` +
      `<div>${moved ? `${L.start.length ? `Start <b>${names(L.start)}</b>. ` : ""}${L.sit.length ? `Bench <b>${names(L.sit)}</b>. ` : ""}Change it in ESPN: this page only reads your league.` : "Nothing to change on ESPN."}</div></div>` +
      (first ? `<div><b>${mins >= 60 ? Math.floor(mins / 60) + "h " : ""}${mins % 60}m</b> to your first lock, ${time(first)}</div>` : "") + `</div>` +
      `<table class="vs fixed team"><thead><tr><th class="s">Slot</th><th class="y">ESPN lineup, ${f1(L.current_points)}</th><th class="g">${document.documentElement.classList.contains("mobile") ? "Gain" : "Points gained or given up"}</th><th>Optimal lineup, ${f1(L.optimal_points)}</th></tr></thead><tbody>` +
      rows.map(r => { const same = r.a === r.b, w = flat(r.d) ? 0 : Math.abs(r.d) / big * 30, side = r.d < 0 && w ? "right" : "left";
        return `<tr><td class="s">${esc(r.slot)}</td><td>${who(r.a)}</td><td><span class="gain ${w ? (r.d < 0 ? "dn" : "") : "eq"}">${w ? `<i style="width:${w}%;${side}:50%"></i>` : ""}<strong style="${side}:${52 + w}%">${same ? "Same" : w ? sign(r.d) : "Even"}</strong></span></td><td class="${same ? "same" : "new"}">${who(r.b)}</td></tr>`; }).join("") +
      `</tbody></table><div class="vsn">${lg.lineupNotes(L)}</div>`;
  }

  // ---- players: league points now, their change since the same run as the headline, and the week as a line
  const ORDER = ["QB", "RB", "WR", "TE", "DST", "K", "LB", "DB"], posOf = r => r.position === "DEF" ? "DST" : r.position;
  const wasOf = r => (st.was[st.base.run] || {})[r.player_id], chg = r => { const w = wasOf(r); return w == null || r.proj == null ? null : r.proj - w; };
  async function loadRows(n) {
    const pos = lg.league.positions, url = p => `/api/projections?${q()}&scoring=league&league_id=${lg.league.league_id}&position=${p}`;
    const got = await Promise.all(["ALL", ...["K", "LB", "DB"].filter(p => pos.includes(p))].map(p => json(url(p), "the player list")));
    if (n !== asked) return;
    const seen = new Set(); st.rows = got.flatMap(j => j.rows).filter(r => !seen.has(r.player_id) && seen.add(r.player_id));
    L.players.filter(p => p.why && seen.has(p.player_id)).forEach(p => Object.assign(st.rows.find(r => r.player_id === p.player_id), { proj: p.points, why: WHY[p.why] }));   // the same 0 as in his lineup
    L.players.filter(p => !seen.has(p.player_id)).forEach(p => st.rows.push({ player_id: p.player_id || "", mine: true, name: p.name, team: p.team, position: p.position,   // on the roster, but not projected
      proj: p.points, why: WHY[p.why] || "no projection", injury: p.injury ? { status: p.injury } : null }));
    list();
  }
  async function loadWas(run) {                              // everyone's points at the run the change is counted from
    if (st.was[run]) return;
    st.was[run] = {}; const n = asked;
    try { const j = await json(`/api/leagues/${lg.league.league_id}/history?${q()}&players=all&runs=${run}`, "the changes");
      if (n !== asked) return;
      Object.entries(j.points || {}).forEach(([p, v]) => { st.was[run][p] = v[0]; }); st.was[run].ready = true; list(); }
    catch (e) { if (n === asked) { delete st.was[run]; $("info").textContent = e.message; } }
  }
  let busy = false;
  async function loadTrends(ids) {                           // the lines of the rows on screen, one request at a time
    ids = ids.filter(i => i && !(i in st.trend)).slice(0, SHOW);
    if (busy || !ids.length || H0.runs.length < 2) return;
    busy = true; const n = asked, every = Math.ceil(H0.runs.length / TREND_RUNS), last = H0.runs.length - 1;
    const runs = H0.runs.filter((r, i) => (last - i) % every === 0).map(r => r.run_id);
    try { const j = await json(`/api/leagues/${lg.league.league_id}/history?${q()}&players=${ids.join(",")}&runs=${runs.join(",")}`, "the trend lines");
      if (n === asked) ids.forEach(i => { st.trend[i] = j.runs.map((r, k) => [new Date(r.created_at).getTime(), (j.points[i] || [])[k]]); }); }
    catch (e) { if (n === asked) ids.forEach(i => { st.trend[i] = []; }); }
    busy = false; if (n === asked || !$("team").hidden) list();
  }
  function spark(r) {
    const pts = (st.trend[r.player_id] || []).filter(p => p[0] >= st.base.t), vs = pts.map(p => p[1]).filter(v => v != null);
    if (vs.length < 2) return "";
    const lo = Math.min(...vs), span = Math.max(1, Math.max(...vs) - lo), t0 = pts[0][0], w = pts[pts.length - 1][0] - t0 || 1; let pen = false, d = "";
    pts.forEach(([t, v]) => { if (v == null) { pen = false; return; } d += (pen ? "L" : "M") + ((t - t0) / w * 120).toFixed(1) + " " + (28 - (v - lo) / span * 26).toFixed(1); pen = true; });
    return `<svg aria-hidden="true" class="${tone(chg(r))}" viewBox="0 0 120 30" preserveAspectRatio="none"><path d="${d}"/></svg>`;
  }
  function list() {
    if (!st.rows.length || !st.base) return;
    const ps = ORDER.filter(p => st.rows.some(r => posOf(r) === p)), flex = p => ["RB", "WR", "TE"].includes(p);
    const pills = ["ALL", ...ps.filter(p => p !== "DST" && p !== "K" && p !== "LB" && p !== "DB"), "FLEX", ...ps.filter(p => ["DST", "K", "LB", "DB"].includes(p))];
    $("pills").innerHTML = pills.map(p => `<button data-k="${p}" class="${p === st.pos ? "on" : ""}">${p}</button>`).join("");
    $("pills").querySelectorAll("button").forEach(b => b.onclick = () => { st.pos = b.dataset.k; st.show = SHOW; list(); });
    const heads = [["name", "Player", "l"], ["", st.base === line[0] || st.range === "week" ? "This week" : "Past day", "l a tr"], ["chg", "Change", ""], ["proj", "Proj", ""], ["", "Fantasy team", "l a hidem"]];
    $("thead").innerHTML = "<tr>" + heads.map(([k, t, c]) => `<th data-k="${k}" class="${c} ${k && k === st.sort ? "on" : ""}">${t}${k && k === st.sort ? (st.dir > 0 ? " ▲" : " ▼") : ""}</th>`).join("") + "</tr>";
    $("thead").querySelectorAll("th").forEach(h => { if (h.dataset.k) h.onclick = () => { const k = h.dataset.k; if (st.sort === k) st.dir *= -1; else { st.sort = k; st.dir = k === "name" ? 1 : -1; } list(); }; });
    const s = st.q.toLowerCase(), val = r => st.sort === "chg" ? chg(r) : r[st.sort];
    const rows = st.rows.filter(r => (r.mine ? !lg.filter || lg.filter === "mine" : lg.shows(r)) && (st.pos === "ALL" || (st.pos === "FLEX" ? flex(posOf(r)) : posOf(r) === st.pos)) && (!s || (r.name + " " + r.team).toLowerCase().includes(s)));
    rows.sort((a, b) => { const x = val(a), y = val(b); if (x == null || y == null) return (x == null) - (y == null); return (typeof x === "string" ? x.localeCompare(y) : x - y) * st.dir; });
    const shown = rows.slice(0, st.show), kind = r => r.mine ? "lg-mine" : lg.rowClass(r), mixed = new Set(rows.map(kind)).size > 1, ready = (st.was[st.base.run] || {}).ready;
    $("tbody").innerHTML = shown.map(r => { const d = chg(r), o = r.mine ? { kind: "mine" } : lg.status(r);
      return `<tr class="${mixed ? kind(r) : ""}"><td class="l"><b>${esc(r.name)}${r.injury ? inj(r.injury.status) : ""}</b><small>${esc(posOf(r))}, ${esc(r.team)}${r.opp ? " vs " + esc(r.opp) : ""}${r.why ? ", " + r.why : ""}${lg.yaNote(r)}</small></td><td class="tr">${spark(r)}</td>` +
        `<td class="chg ${tone(d)}">${d == null ? (ready ? "–" : "…") : sign(d)}</td><td class="proj">${f1(r.proj)}</td><td class="l own hidem">${!o ? "" : o.kind === "mine" ? "Yours" : o.waivers ? "On waivers" : o.kind === "available" ? "Available" : esc(o.team)}</td></tr>`; }).join("");
    $("info").textContent = `${rows.length} player${rows.length === 1 ? "" : "s"}`;
    $("msg").innerHTML = !rows.length ? "No players match. Clear the search or pick another position." : rows.length > st.show ? `<button id="more">Show ${Math.min(SHOW, rows.length - st.show)} more</button>` : "";
    if ($("more")) $("more").onclick = () => { st.show += SHOW; list(); };
    loadWas(st.base.run); loadTrends(shown.map(r => r.player_id));
  }

  // ---- loading and the states before there is a team to show
  function state(head, text, btn) {
    $("state").innerHTML = head ? `<div class="empty"><h2 class="big">${head}</h2>${text.map(t => `<p>${t}</p>`).join("")}${btn ? `<button class="primary" id="statego">${btn}</button>` : ""}</div>` : "";
    if (btn) $("statego").onclick = lg.connect;
  }
  async function load() {
    const n = ++asked;
    L = null; st.rows = []; st.was = {}; st.trend = {}; st.base = null; state();
    if (!lg.league) {
      $("team").hidden = true;
      $("lgbar").hidden = true; $("lgpanel").innerHTML = "";
      if (lg.failed) return state("Could not load your leagues", [esc(lg.failed) + " Check that the site is still running on the PC, then reload this page."]);
      return state("Connect your ESPN league to see your team", ["This page shows how your fantasy team's projected points move through the week, who moved them, and who to start and bench, in your league's own scoring.",
        lg.canConnect ? "You need the link or number of your league and your ESPN sign-in." : "Connecting works on the PC the site runs on, or on your phone at the site's Tailscale address (https://….ts.net). Open this page there and it will show a Connect button."], lg.canConnect ? "Connect ESPN league" : "");
    }
    if (!wk) $("team").hidden = true;
    if (!wk) return state("No projections yet", ["Press Refresh data at the top. Your team shows up here when the first projections are made."]);
    await lg.loadWeek(wk.season, wk.week);
    if (n !== asked) return;
    lg.draw("league"); L = lg.week && lg.week.current ? lg.week.lineup : null;
    if (!L) $("team").hidden = true;
    if (!L) return;                                          // league.js says why: no team chosen, another week, no points, error
    let h; try { h = await json(`/api/leagues/${lg.league.league_id}/history?${q()}`, "the week's points"); }
    catch (e) { h = { runs: [], points: {}, without_points: 0 }; $("lgpanel").innerHTML = `<div class="err">${esc(e.message)}</div>`; }
    if (n !== asked) return;
    const keep = h.runs.filter(r => r.run_id <= lg.week.run_id).length;   // a run finished in between belongs to the next load
    H0 = { runs: h.runs.slice(0, keep), points: h.points, without_points: h.without_points };
    totals(); $("team").hidden = false; versus(); top(); slots();
    loadRows(n).catch(e => { if (n === asked) $("msg").textContent = e.message; });
  }
  $("q").oninput = e => { st.q = e.target.value; st.show = SHOW; list(); };
  (async () => {
    try { wk = (await json("/api/weeks", "the weeks"))[0] || null; } catch (e) { return state("Could not reach the server", ["Check that the site is still running on the PC, then reload this page."]); }
    await lg.init({ changed: load, redraw: list, connected: load, isLatest: () => true, ownLineup: true });
    load();
  })();
})();
