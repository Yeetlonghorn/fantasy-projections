// The Owner's ESPN leagues on NFL Rankings and My team: league picker, My league scoring tab, who is on which fantasy team, and the
// optimal lineup. app.js and team.js ask window.fpLeague; without a connected league every part of it stays out of the page.
window.fpLeague = (function () {
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const f1 = v => v == null ? "–" : (+v).toFixed(1);
  const TAB = "fp.rankTab", LEAGUE = "fp.league", FILTERS = [["", "All"], ["mine", "Mine"], ["available", "Available"], ["taken", "Taken"]];
  const YA = "yards allowed not included", YA_TIP = "Your league scores a defense's yards allowed. We don't project them, so they are not in these points and two close defenses may be in the wrong order.";
  const get = k => { try { return localStorage.getItem(k); } catch (e) { return null; } };
  const put = (k, v) => { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch (e) { } };
  let list = [], canConnect = false, canSignIn = false, failed = "", id = null, week = null, filter = "", hooks = {}, asked = 0;
  const cur = () => list.find(l => l.league_id === id) || null;
  const when = iso => { const d = new Date(iso), t = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    return d.toDateString() === new Date().toDateString() ? t : d.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" }) + " " + t; };
  const call = async (path, method, body) => {
    let r;
    try { r = await fetch("/api/leagues" + path, { method, headers: body ? { "Content-Type": "application/json" } : {}, body: body && JSON.stringify(body) }); }
    catch (e) { throw new Error("Could not reach the server."); }
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : "Error " + r.status);
    return j;
  };

  async function reload() {
    try { const j = await call("", "GET"); list = j.leagues; canConnect = j.can_connect; canSignIn = j.can_sign_in; failed = ""; } catch (e) { list = []; canConnect = canSignIn = false; failed = e.message; }
    const want = get(LEAGUE);
    id = (list.find(l => l.league_id === want) || list[0] || {}).league_id || null;
  }
  // hooks: {changed(): league or its data changed, redraw and load; redraw(): only the filter changed;
  // ownLineup: the page draws the lineups itself, so the panel only says why there are none}
  async function init(h) { hooks = h; if (h.ownLineup) filter = "mine"; await reload(); bar(); }
  // Opens on My league the first time a league is there, then on the tab used last.
  const startTab = known => { const t = get(TAB); return !id ? null : t && (t === "league" || known.includes(t)) ? t : "league"; };
  const useTab = t => { if (id) put(TAB, t); };

  async function loadWeek(season, wk) {
    const n = ++asked, l = cur();
    week = null;
    if (l) {
      let w = null;
      try { w = await call(`/${l.league_id}/week?season=${season}&week=${wk}`, "GET"); } catch (e) { w = { current: false, error: e.message, unscored: [] }; }
      if (n !== asked) return;
      week = w;
    }
  }

  // ---- table rows
  const on = () => !!(week && week.current && cur());
  function status(r) {
    if (!on()) return null;
    const o = week.owners[r.player_id];
    return !o ? { kind: "available" } : o.status === "waivers" ? { kind: "available", waivers: true } : { kind: o.status, team: o.team };
  }
  const shows = r => !on() || !filter || status(r).kind === filter;
  const rowClass = r => { const s = status(r); return s ? "lg-" + s.kind : ""; };
  function tag(r, scoring) {
    const s = status(r);
    return (scoring === "league" ? yaNote(r) : "") +
      (!s ? "" : s.waivers ? '<span class="lgw" title="On waivers">W</span>' : s.kind === "taken" ? `<span class="lgt" title="On ${esc(s.team)}">${esc(s.team)}</span>` : "");
  }

  // ---- the bar: picker, filter, sync
  function bar() {
    const el = $("lgbar"), l = cur();
    if (!l) {
      el.hidden = !canConnect && !canSignIn;
      el.innerHTML = el.hidden ? "" : '<button id="lgconnect">Connect ESPN league</button>';
      if (!el.hidden) $("lgconnect").onclick = connect;
      return;
    }
    el.hidden = false;
    el.innerHTML = (list.length > 1 ? `<label class="mut">League <select id="lgpick">${list.map(x => `<option value="${x.league_id}"${x.league_id === id ? " selected" : ""}>${esc(x.name)}</option>`).join("")}</select></label>` : `<b>${esc(l.name)}</b>`) +
      `<span class="pills" id="lgfilter"${on() ? "" : " hidden"}>${FILTERS.map(([k, t]) => `<button data-k="${k}" class="${k === filter ? "on" : ""}">${t}</button>`).join("")}</span>` +
      `<button id="lgsync" title="Read rosters, lineups and scoring rules from ESPN again">Sync ESPN</button>` +
      (canConnect ? '<button id="lgconnect">Leagues…</button>' : "") +
      (l.last_error ? `<span class="updwarn">ESPN sync failed: ${esc(l.last_error)} Showing the rosters of ${esc(when(l.synced_at))}.${canSignIn && /sign-in/.test(l.last_error) ? ` <a href="espn-signin.html?league=${l.league_id}">Sign in to ESPN again</a>` : ""}</span>` : `<span class="mut">Synced ${esc(when(l.synced_at))}</span>`);
    if ($("lgfilterat")) $("lgfilterat").replaceChildren($("lgfilter"));     // My team has it above the player list
    if ($("lgpick")) $("lgpick").onchange = e => { id = e.target.value; put(LEAGUE, id); bar(); hooks.changed(); };
    $("lgfilter").querySelectorAll("button").forEach(b => b.onclick = () => { filter = b.dataset.k; bar(); hooks.redraw(); });
    if ($("lgconnect")) $("lgconnect").onclick = dialog;
    $("lgsync").onclick = async e => {
      const b = e.target; b.disabled = true; b.textContent = "Syncing…";
      try { await call(`/${id}/sync`, "POST"); await reload(); bar(); hooks.changed(); }
      catch (err) { b.disabled = false; b.textContent = "Sync ESPN"; $("lgbar").insertAdjacentHTML("beforeend", `<span class="updwarn">${esc(err.message)}</span>`); }
    };
  }

  // ---- lineup panel and the notes about what the points leave out
  const WHY = { bye: "no game", out: "", no_projection: "no projection", no_props: "no props, projected as not playing" };
  const yaNote = p => (p.position === "DST" || p.position === "DEF") && week && week.yards_allowed ? `<span class="lgt" title="${YA_TIP}">${YA}</span>` : "";
  function cell(p) {
    if (!p) return '<td class="l mut">empty</td><td></td>';
    const inj = p.injury ? `<span class="inj ${esc(p.injury)}">${esc(p.injury.slice(0, 4).toUpperCase())}</span>` : "";
    const ya = yaNote(p);
    return `<td class="l">${esc(p.name)} <small class="mut">${esc(p.team || "")}</small>${inj}${WHY[p.why] ? `<span class="lgt">${WHY[p.why]}</span>` : ""}${ya}${p.started ? '<span class="lock" title="Game started: stays where he is">🔒</span>' : ""}</td><td>${f1(p.points)}</td>`;
  }
  function panel() {
    const box = $("lgpanel"), l = cur();
    if (!on()) {
      const was = l && week && !week.error && hooks.isLatest && hooks.isLatest();
      box.innerHTML = l && week && week.error ? `<div class="err">${esc(week.error)}</div>` : was ? `<div class="mut lgnote">The rosters are for week ${l.week}. Sync ESPN to see this week's.</div>` : "";
      return;
    }
    const L = week.lineup;
    if (!L) {
      box.innerHTML = l.my_team_id != null && !week.league_points ? '<div class="mut lgnote">No lineup yet: this week has no league points. Refresh data adds them for games that have not started.</div>' :
        l.my_team_id != null ? '<div class="mut lgnote">Your fantasy team has no players on ESPN.</div>' :
        `<div class="lgnote">Which team is yours? ${canConnect ? teamPicker(l) : "Choose it in a browser on the PC."}</div>`;
      wireTeams(box);
      return;
    }
    if (hooks.ownLineup) { box.innerHTML = ""; return; }
    const by = {}; L.players.forEach(p => { by[p.key] = p; });
    const names = ks => ks.map(k => esc(by[k].name)).join(", ");
    const open = box.querySelector("details") ? box.querySelector("details").open : !document.documentElement.classList.contains("mobile");
    const moved = L.start.length || L.sit.length;
    box.innerHTML = `<details class="panel lgp"${open ? " open" : ""}><summary><b>Optimal lineup ${f1(L.optimal_points)}</b> <span class="mut">projected points · your ESPN lineup ${f1(L.current_points)}</span> ${moved ? `<b class="up">+${f1(L.gain)}</b>` : '<span class="up">your ESPN lineup is already optimal</span>'}</summary>` +
      (moved ? `<div class="lgswap">${L.start.length ? `Start <b class="up">${names(L.start)}</b>` : ""}${L.start.length && L.sit.length ? " · " : ""}${L.sit.length ? `Bench <b>${names(L.sit)}</b>` : ""}</div>` : "") +
      `<div class="lgtw"><table><thead><tr><th class="l">Slot</th><th class="l">ESPN lineup</th><th>Proj</th><th class="l">Optimal lineup</th><th>Proj</th></tr></thead><tbody>` +
      L.rows.map(r => `<tr class="${r.current === r.optimal ? "" : "lgchg"}"><td class="l mut">${esc(r.slot)}</td>${cell(by[r.current])}${cell(by[r.optimal])}</tr>`).join("") +
      `<tr class="lgtot"><td class="l">Total</td><td></td><td>${f1(L.current_points)}</td><td></td><td>${f1(L.optimal_points)}</td></tr></tbody></table></div>` +
      lineupNotes(L) + "</details>";
  }
  function lineupNotes(L) {
    const none = L.players.filter(p => p.why === "no_projection" && p.slot !== 21).map(p => p.name), um = week.unmatched;
    return (none.length ? `<div class="mut lgnote">No projection, so left in place and not in the totals: ${esc(none.join(", "))}.</div>` : "") +
      (um.length ? `<div class="mut lgnote">On a fantasy team but not found in our player list (${um.length}): ${esc(um.map(u => `${u.name} (${u.position}, ${u.team})`).join(", "))}. If one of them is in the table below, he wrongly shows as available.</div>` : "");
  }
  function notes(scoring) {
    const box = $("lgnotes"), u = scoring === "league" && week ? week.unscored : [], was = box.querySelector("details");
    box.innerHTML = u.length ? `<details class="lgscore"${was && was.open ? " open" : ""}><summary>Scoring</summary><div>Your league also scores these, which we don't project, so they are not in the points: ${u.map(x => `${esc(x.rule)} (${x.points > 0 ? "+" : ""}${+x.points}, ${esc(x.positions.join("/"))})`).join(", ")}.</div></details>` : "";
  }
  function draw(scoring) { bar(); panel(); notes(scoring); }

  // ---- connect: on the PC a dialog, on the Owner's other devices ESPN's sign-in page (espn-signin.html)
  const connect = () => canConnect ? dialog() : location.assign("espn-signin.html");
  const teamPicker = l => `<select data-team="${l.league_id}"><option value="">Choose your team</option>${l.teams.map(t => `<option value="${t.team_id}"${t.team_id === l.my_team_id ? " selected" : ""}>${esc(t.name)}</option>`).join("")}</select>`;
  function wireTeams(root) {
    root.querySelectorAll("select[data-team]").forEach(s => s.onchange = async () => {
      if (!s.value) return;
      try { await call(`/${s.dataset.team}/team`, "PUT", { team_id: +s.value }); await reload(); bar(); hooks.changed(); }
      catch (e) { s.insertAdjacentHTML("afterend", `<span class="err">${esc(e.message)}</span>`); }
    });
  }
  function dialog() {
    const d = $("lgdialog");
    d.innerHTML = `<form method="dialog"><h2>ESPN leagues</h2>` +
      list.map(l => `<div class="lgrow"><b>${esc(l.name)}</b>${teamPicker(l)}<button type="button" data-del="${l.league_id}">Remove</button></div>`).join("") +
      `<h3>${list.length ? "Connect another league, or renew the sign-in" : "Connect a league"}</h3>
      <label>League link or number<input id="lglink" autocomplete="off" placeholder="https://fantasy.espn.com/football/team?leagueId=…"></label>
      <label>espn_s2<input id="lgs2" type="password" autocomplete="off"></label>
      <label>SWID<input id="lgswid" type="password" autocomplete="off"></label>
      <p><a href="espn-signin.html">Sign in to ESPN instead</a>, and the site fetches the two cookies itself.</p>
      <p class="mut">Private leagues need these two cookies. In a browser signed in to fantasy.espn.com press F12, open Application (Firefox: Storage), then Cookies, then the ESPN site, and copy the values of espn_s2 and SWID. Leave both empty for a public league, or when they are already saved. Once a private league accepts them, they stay in a file on this PC and are never shown again. We only read from ESPN.</p>
      <div class="err" id="lgerr"></div>
      <div class="lgbtns"><button type="button" id="lgcancel">Close</button><button type="button" class="primary" id="lggo">Connect</button></div></form>`;
    wireTeams(d);
    $("lgcancel").onclick = () => { d.innerHTML = ""; d.close(); };
    d.querySelectorAll("[data-del]").forEach(b => b.onclick = async () => {
      if (b.textContent === "Remove") { b.textContent = "Really remove?"; return; }
      try { await call("/" + b.dataset.del, "DELETE"); await reload(); bar(); hooks.changed(); dialog(); } catch (e) { $("lgerr").textContent = e.message; }
    });
    const go = async () => {
      const b = $("lggo"); b.disabled = true; b.textContent = "Connecting…"; $("lgerr").textContent = "";
      try {
        const j = await call("/connect", "POST", { league: $("lglink").value, espn_s2: $("lgs2").value, swid: $("lgswid").value });
        put(LEAGUE, j.league_id); put(TAB, "league");
        await reload(); d.innerHTML = ""; d.close(); bar(); hooks.connected();
      } catch (e) { $("lgerr").textContent = e.message; b.disabled = false; b.textContent = "Connect"; }
    };
    $("lggo").onclick = go;
    d.querySelector("form").onsubmit = e => { e.preventDefault(); go(); };
    if (!d.open) d.showModal();
  }

  return { init, startTab, useTab, loadWeek, shows, rowClass, tag, status, draw, lineupNotes, yaNote, connect, get league() { return cur(); }, get week() { return week; }, get canConnect() { return canConnect || canSignIn; }, get failed() { return failed; }, get filter() { return filter; } };
})();
