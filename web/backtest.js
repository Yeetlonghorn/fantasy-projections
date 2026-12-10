// NBA daily backtest page: /api/nba/backtest
(function () {
  if (window.fpSport !== "nba") return;
  const root = document.getElementById("root");
  const API = "/api/nba/backtest?variant=live";
  const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const num = v => v != null && isFinite(v);
  const f1 = v => num(v) ? Number(v).toFixed(1) : "-";
  const sg = v => num(v) ? (v > 0 ? "+" : v < 0 ? "-" : "") + Math.abs(v).toFixed(1) : "-";
  const pc = v => num(v) ? Math.round(v * 100) + "%" : "-";
  const spc = v => num(v) ? (v > 0 ? "+" : v < 0 ? "-" : "") + Math.abs(Math.round(v * 100)) + "%" : "-";
  let selDay = null, rowSort = { k: "act_dk", d: -1 };
  let dayRows = [];

  async function get(url) {
    const r = await fetch(url);
    if (!r.ok) throw new Error(r.status);
    return r.json();
  }
  function fail() { root.innerHTML = '<div class="msg">Could not load the backtest (server older or offline).</div>'; }

  function overall(d) {
    const o = d.overall || {};
    const c = [];
    c.push('<div class="panel"><h2>DK points</h2><p>MAE <b>' + f1(o.dk_mae) + '</b> &middot; bias <b>' + sg(o.dk_bias) + '</b> &middot; RMSE <b>' + f1(o.dk_rmse) + '</b></p>' +
      '<p class="mut small">Bias = projected minus actual.</p></div>');
    if (o.base_n) c.push('<div class="panel"><h2>Versus the DK average</h2><p>Our MAE <b>' + f1(o.dk_mae_same) + '</b> vs DK\'s <b>' + f1(o.dk_mae_base) + '</b> on the same ' + o.base_n + ' players &middot; skill <b>' + spc(o.skill) + '</b></p>' +
      '<p class="mut small">Skill +12% = 12% smaller error than DK\'s own average.</p></div>');
    let fc = '<p>Actual between Floor and Ceiling: <b>' + pc(o.coverage) + '</b> (target 80%)' + (num(o.coverage_n) ? ' <span class="mut">n ' + o.coverage_n + '</span>' : '') + '</p>' +
      '<p>Below Floor <b>' + pc(o.below_floor) + '</b> &middot; above Ceiling <b>' + pc(o.above_ceiling) + '</b> &middot; below Median <b>' + pc(o.below_p50) + '</b> (target 50%)</p>';
    if (d.overall && o.coverage_band) fc += '<p class="mut small">range ' + pc(o.coverage_band[0]) + "-" + pc(o.coverage_band[1]) + " over " + d.days_scored + " days</p>";
    c.push('<div class="panel"><h2>Floor - Ceiling</h2>' + fc + '</div>');
    c.push('<div class="panel"><h2>Minutes</h2><p>MAE <b>' + f1(o.minutes_mae) + '</b> &middot; bias <b>' + sg(o.minutes_bias) + '</b> &middot; RMSE <b>' + f1(o.minutes_rmse) + '</b></p>' +
      '<p>Within the minutes band: <b>' + pc(o.minutes_coverage) + '</b></p></div>');
    const cnt = [];
    const add = (v, t) => { if (v != null) cnt.push('<b>' + v + '</b> ' + t); };
    add(o.n, "players scored"); add(o.dnp, o.dnp === 1 ? "DNP projected to play" : "DNPs projected to play"); add(o.out_played, "OUT who played");
    add(o.unprojected, "played without a projection"); add(o.unmatched_box, "unmatched box-score players"); add(o.unresolved, "unresolved");
    c.push('<div class="panel"><h2>Counts</h2><p>' + cnt.join(" &middot; ") + '</p></div>');
    return '<div class="bcards">' + c.join("") + '</div>' +
      (d.settings_changed ? '<div class="mut" style="margin-bottom:10px">Settings changed between days: the days mix settings.</div>' : "");
  }

  function splitTable(title, obj, first) {
    const keys = Object.keys(obj || {});
    if (!keys.length) return "";
    let h = '<div><h3>' + title + '</h3><table><thead><tr><th class="l">' + first + '</th><th>n</th><th>Minutes MAE</th><th>Minutes bias</th><th>DK MAE</th><th>DK bias</th><th>Coverage</th></tr></thead><tbody>';
    keys.forEach(k => {
      const m = obj[k];
      h += '<tr><td class="l">' + esc(k) + '</td><td>' + (m.n == null ? "-" : m.n) + '</td><td>' + f1(m.minutes_mae) + '</td><td>' + sg(m.minutes_bias) + '</td><td>' + f1(m.dk_mae) + '</td><td>' + sg(m.dk_bias) + '</td><td>' + pc(m.coverage) + '</td></tr>';
    });
    return h + '</tbody></table></div>';
  }

  function daysTable(days) {
    let h = '<h3>Game days</h3><div class="scroll"><table id="days"><thead><tr><th class="l">Game day</th><th>Games scored</th><th>Players</th><th>DK MAE</th><th>DK bias</th><th>Coverage</th><th>Minutes MAE</th><th>Minutes bias</th><th>Skill</th></tr></thead><tbody>';
    days.forEach(x => {
      const m = x.metrics || {};
      const extra = [];
      if (x.games_skipped > 0) extra.push(x.games_skipped + " skipped");
      if (x.games_pending > 0) extra.push(x.games_pending + " pending");
      h += '<tr data-day="' + esc(x.game_day) + '"' + (x.game_day === selDay ? ' class="sel"' : "") + '><td class="l">' + esc(x.game_day) + '</td><td>' + x.games_scored +
        (extra.length ? ' <span class="mut small">' + extra.join(" / ") + '</span>' : "") + '</td><td>' + (m.n == null ? "-" : m.n) + '</td><td>' + f1(m.dk_mae) + '</td><td>' + sg(m.dk_bias) +
        '</td><td>' + pc(m.coverage) + '</td><td>' + f1(m.minutes_mae) + '</td><td>' + sg(m.minutes_bias) + '</td><td>' + spc(m.skill) + '</td></tr>';
    });
    return h + '</tbody></table></div><div id="dayrows"></div>';
  }

  function rowsHtml() {
    const cols = [["name", "Player", 1], ["team", "Team", 1], ["minutes_source", "Source", 1], ["status", "Status", 1], ["proj_minutes", "Proj min"], ["act_minutes", "Act min"],
      ["proj_dk", "Proj DK"], ["p10", "Floor"], ["p90", "Ceiling"], ["act_dk", "Act DK"], ["base_dk", "DK avg"]];
    const k = rowSort.k, d = rowSort.d;
    const rows = dayRows.slice().sort((a, b) => {
      const x = a[k], y = b[k];
      if (x == null && y == null) return 0;
      if (x == null) return 1; if (y == null) return -1;
      return (x < y ? -1 : x > y ? 1 : 0) * d;
    });
    let h = '<h3>' + esc(selDay) + ' &middot; ' + rows.length + ' players</h3><div class="scroll"><table id="rows"><thead><tr>' +
      cols.map(c => '<th data-k="' + c[0] + '" class="' + (c[2] ? "l " : "") + (c[0] === k ? "on" : "") + '">' + c[1] + '</th>').join("") + '<th class="l">Note</th></tr></thead><tbody>';
    rows.forEach(r => {
      const out = num(r.act_dk) && num(r.p10) && num(r.p90) && (r.act_dk < r.p10 || r.act_dk > r.p90);
      let note = "";
      if (r.run_id == null) note = "no projection";
      else if (r.resolved === "unresolved") note = "unresolved (left out)";
      else if (r.resolved === "name") note = "matched by name";
      h += '<tr><td class="l">' + esc(r.name) + '</td><td class="l">' + esc(r.team) + '</td><td class="l">' + esc(r.minutes_source) + '</td><td class="l">' + esc(r.status) + '</td><td>' + f1(r.proj_minutes) +
        '</td><td>' + (!r.played && r.run_id != null ? "DNP" : f1(r.act_minutes)) + '</td><td>' + f1(r.proj_dk) + '</td><td>' + f1(r.p10) + '</td><td>' + f1(r.p90) +
        '</td><td' + (out ? ' class="out-of-band" title="Outside Floor-Ceiling"' : "") + '>' + f1(r.act_dk) + '</td><td>' + f1(r.base_dk) + '</td><td class="l mut small">' + note + '</td></tr>';
    });
    return h + '</tbody></table></div>';
  }
  function showRows() {
    const el = document.getElementById("dayrows");
    el.innerHTML = rowsHtml();
    el.querySelectorAll("th[data-k]").forEach(t => t.onclick = () => {
      const k = t.dataset.k;
      rowSort = { k, d: rowSort.k === k ? -rowSort.d : (t.classList.contains("l") ? 1 : -1) };
      showRows();
    });
  }
  async function openDay(day, tr) {
    selDay = day;
    document.querySelectorAll("#days tbody tr").forEach(r => r.classList.toggle("sel", r === tr));
    const el = document.getElementById("dayrows");
    el.innerHTML = '<div class="mut">Loading...</div>';
    try {
      const d = await get(API + "&game_day=" + encodeURIComponent(day));
      if (day !== selDay) return;
      dayRows = d.rows || [];
      showRows();
    } catch (e) { if (day !== selDay) return; el.innerHTML = '<div class="msg">Could not load the backtest (server older or offline).</div>'; }
  }

  async function init() {
    let d;
    try { d = await get(API); } catch (e) { return fail(); }
    let h = "";
    if (!d.proven && d.label) h += '<div class="banner">' + esc(d.label) + '</div>';
    h += '<p class="explain">Each finished game day is scored with the projections frozen before tip-off, against the box scores.' +
      (d.proven ? "" : " Fewer than " + (d.proven_days || 10) + " game days is too few to judge the projections: treat these numbers as not proven yet.") + '</p>';
    if (!d.days_scored) {
      h += '<div class="msg">No game day scored yet. A game day is scored after its games are final and the next refresh loads the box scores. Market data (and so frozen projections) only exists from 2026-12-10 on, so the first scored day is 2026-12-10.</div>';
      root.innerHTML = h; return;
    }
    h += '<h3 style="margin-top:0">Overall, all ' + d.days_scored + ' scored days pooled</h3>';
    h += overall(d);
    const sp = d.splits || {};
    h += '<div class="splits">' + splitTable("By minutes source", sp.minutes_source, "Source") + splitTable("By projected minutes", sp.minutes_bucket, "Projected minutes") + '</div>';
    h += daysTable(d.days || []);
    root.innerHTML = h;
    root.querySelectorAll("#days tbody tr").forEach(tr => tr.onclick = () => openDay(tr.dataset.day, tr));
  }
  init();
})();
