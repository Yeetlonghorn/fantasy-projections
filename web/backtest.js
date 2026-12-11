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
      root.innerHTML = h; extras(); return;
    }
    h += '<h3 style="margin-top:0">Overall, all ' + d.days_scored + ' scored days pooled</h3>';
    h += overall(d);
    const sp = d.splits || {};
    h += '<div class="splits">' + splitTable("By minutes source", sp.minutes_source, "Source") + splitTable("By projected minutes", sp.minutes_bucket, "Projected minutes") + '</div>';
    h += daysTable(d.days || []);
    root.innerHTML = h;
    root.querySelectorAll("#days tbody tr").forEach(tr => tr.onclick = () => openDay(tr.dataset.day, tr));
    extras();
  }

  // ---- other settings re-run (compare) and per-minute rate fit (tuning) ----
  const sgz = v => num(v) && Math.abs(v) < 0.05 ? "0.0" : sg(v);
  const sgb = v => num(v) && Math.abs(v) < 0.05 ? "0.0" : sg(v);
  const sg2 = v => num(v) ? (v > 0 ? "+" : v < 0 ? "-" : "") + Math.abs(v).toFixed(2) : "-";
  const f2 = v => num(v) ? Number(v).toFixed(2) : "-";
  const dash = v => v == null || v === "" ? "-" : esc(v);
  const arrow = (a, b, fmt) => fmt(a) + " &rarr; " + fmt(b);
  const dcls = v => num(v) ? (v < 0 ? "good" : v > 0 ? "bad" : "") : "";
  function section(id, title) {
    const d = document.createElement("div");
    d.id = id; d.className = "bsec";
    d.innerHTML = '<h2>' + title + '</h2><div class="mut">Loading...</div>';
    root.appendChild(d);
    return d;
  }
  function extras() {
    const c = section("compare", "Other settings, re-run");
    get("/api/nba/backtest/compare").then(d => renderCompare(c, d)).catch(() => {
      c.innerHTML = '<h2>Other settings, re-run</h2><div class="msg">Could not load the re-runs (server older or offline).</div>';
    });
    const t = section("tuning", "Per-minute rates on past box scores");
    get("/api/nba/backtest/tuning").then(d => renderTuning(t, d)).catch(() => {
      t.innerHTML = '<h2>Per-minute rates on past box scores</h2><div class="msg">Could not load the rate fit (server older or offline).</div>';
    });
    const iw = section("iweights", "Implied-minutes stat weights on past props");
    get("/api/nba/backtest/implied-weights").then(d => renderImpliedWeights(iw, d)).catch(() => {
      iw.innerHTML = '<h2>Implied-minutes stat weights on past props</h2><div class="msg">Could not load the stat weights (server older or offline).</div>';
    });
  }
  const STAT_LABEL = { pts: "PTS", reb: "REB", ast: "AST", fg3m: "3PM", stl: "STL", blk: "BLK", tov: "TOV" };
  function renderImpliedWeights(el, d) {
    let h = '<h2>Implied-minutes stat weights on past props</h2>';
    const r = d && d.results;
    if (!d || !d.tuned_at || !r) { el.innerHTML = h + '<div class="msg">Not run yet. It runs once a day with the NBA refresh.</div>'; return; }
    const stats = r.stats || Object.keys(STAT_LABEL);
    let when = d.tuned_at;
    const dt = new Date(d.tuned_at);
    if (!isNaN(dt)) when = dt.toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
    h += '<p class="explain">Each prop implies minutes (its line over the player\'s per-minute rate). These weights decide how much each stat counts. Scored against the minutes players actually played; lower error is better. The site\'s weights never change on their own.</p>';
    h += '<p class="mut">Updated ' + esc(when) + ' &middot; ' + dash(r.rows) + ' player-games over ' + dash(r.days) + ' of ' + dash(r.min_days) + ' game days needed' +
      (r.first_day ? ' (' + esc(r.first_day) + ' to ' + esc(r.last_day) + ')' : '') + (r.days_waiting ? ' &middot; ' + r.days_waiting + ' more days to add' : '') + '</p>';
    if (r.recommendation) h += '<p><b>' + esc(r.recommendation) + '</b></p>';
    const wv = x => num(x) ? String(+Number(x).toFixed(2)).replace(/^0\./, ".") : "-";
    h += '<div class="scroll"><table id="iwt"><thead><tr><th class="l">Weights</th>' + stats.map(s => '<th>' + (STAT_LABEL[s] || esc(s)) + '</th>').join("") +
      '<th>Minutes error</th><th>vs current</th><th>Bias</th></tr></thead><tbody>';
    const cands = (r.candidates || []).slice().sort((a, b) => (num(a.minutes_mae) ? a.minutes_mae : 1e9) - (num(b.minutes_mae) ? b.minutes_mae : 1e9));
    cands.forEach(c => {
      const p = c.paired || {};
      const vsc = c.current ? "-" : (num(p.diff) ? sg2(p.diff) + (num(p.se) ? " &plusmn; " + Number(p.se).toFixed(2) : "") : "-");
      h += '<tr><td class="l">' + esc(c.name) + '</td>' + stats.map(s => '<td>' + wv((c.weights || {})[s]) + '</td>').join("") +
        '<td>' + f2(c.minutes_mae) + '</td><td class="' + (c.current ? "" : dcls(p.diff)) + '">' + vsc + '</td><td>' + sg2(c.minutes_bias) + '</td></tr>';
    });
    h += '</tbody></table></div>';
    const ps = r.per_stat || [];
    if (ps.length) {
      h += '<table id="iwstat" class="subt"><caption>Each stat alone: minutes implied by that prop vs minutes played</caption><thead><tr><th class="l">Stat</th><th>Rows</th><th>Minutes error</th><th>Bias</th></tr></thead><tbody>';
      ps.forEach(x => { h += '<tr><td class="l">' + (STAT_LABEL[x.stat] || esc(x.stat)) + '</td><td>' + dash(x.rows) + '</td><td>' + f2(x.minutes_mae) + '</td><td>' + sg2(x.minutes_bias) + '</td></tr>'; });
      h += '</tbody></table>';
    }
    if ((r.caveats || []).length) h += '<ul class="mut small">' + r.caveats.map(x => '<li>' + esc(x) + '</li>').join("") + '</ul>';
    el.innerHTML = h;
  }
  function renderCompare(el, d) {
    const vs = (d.variants || []);
    let h = '<h2>Other settings, re-run</h2>';
    if (!vs.some(v => v.days_scored > 0)) {
      el.innerHTML = h + '<div class="msg">No re-runs yet. They start the morning after the first scored game day.</div>'; return;
    }
    h += '<p class="explain">Past game days re-run with the same stored props and injury news but one setting changed, compared player by player with a re-run under the site\'s own settings. Lower error is better. The site\'s settings never change on their own.</p>';
    const rep = d.reproduction || {}, days = rep.days || [];
    const bad = days.filter(x => x.mismatch_vs_live > 0).map(x => x.game_day);
    const lost = days.reduce((a, x) => a + (x.not_reproducible_games || 0), 0);
    let line;
    if (!rep.total_mismatch && days.length) line = "Check: the re-run matches what the site showed on every scored day.";
    else line = "Check: " + (rep.total_mismatch || 0) + " player rows differ from what the site showed (days: " + (bad.join(", ") || "-") + ").";
    if (lost > 0) line += " " + lost + " games left out: what the site had before tip changed later (odds updated, or box scores stored after the run).";
    h += '<p class="mut small">' + esc(line) + '</p>';
    h += '<div class="scroll"><table id="cmp"><thead><tr><th class="l">Variant</th><th>Days</th><th>Players</th><th>DK error (same settings &rarr; this)</th><th>Difference</th><th>Days better</th><th>Minutes error</th><th>Floor-Ceiling</th><th class="l">Proven?</th></tr></thead><tbody>';
    vs.forEach((v, i) => {
      const p = v.paired || {};
      const band = p.diff_band ? " (range " + sgb(p.diff_band[0]) + " to " + sgb(p.diff_band[1]) + ")" : "";
      h += '<tr data-i="' + i + '" class="clk"><td class="l">' + esc(v.label || v.variant) + '</td><td>' + (v.days_scored == null ? "-" : v.days_scored) + '</td><td>' + (p.n == null ? "-" : p.n) +
        '</td><td>' + arrow(p.dk_mae_base, p.dk_mae_variant, f1) + '</td><td class="' + dcls(p.dk_mae_diff) + '">' + sgz(p.dk_mae_diff) + esc(band) +
        '</td><td>' + (p.days_better == null ? "-" : p.days_better) + ' of ' + (v.days_scored == null ? "-" : v.days_scored) +
        '</td><td>' + arrow(p.minutes_mae_base, p.minutes_mae_variant, f1) + '</td><td>' + arrow(p.coverage_base, p.coverage_variant, pc) +
        '</td><td class="l">' + (v.label_proven ? '<span class="banner small-banner">' + esc(v.label_proven) + '</span>' : "proven") + '</td></tr>';
    });
    el.innerHTML = h + '</tbody></table></div>';
    el.querySelectorAll("#cmp tbody tr.clk").forEach(tr => tr.onclick = () => {
      const nx = tr.nextElementSibling;
      if (nx && nx.classList.contains("sub")) { nx.remove(); return; }
      const v = vs[+tr.dataset.i];
      let s = '<tr class="sub"><td colspan="9"><table class="subt"><thead><tr><th class="l">Game day</th><th>Players</th><th>DK error (same &rarr; this)</th><th>Difference</th></tr></thead><tbody>';
      (v.days || []).forEach(x => {
        s += '<tr><td class="l">' + esc(x.game_day) + '</td><td>' + (x.n == null ? "-" : x.n) + '</td><td>' + arrow(x.dk_mae_base, x.dk_mae_variant, f1) +
          '</td><td class="' + dcls(x.dk_mae_diff) + '">' + sgz(x.dk_mae_diff) + '</td></tr>';
      });
      tr.insertAdjacentHTML("afterend", s + '</tbody></table></td></tr>');
    });
  }
  function renderTuning(el, d) {
    const title = '<h2>Per-minute rates on past box scores</h2>';
    const r = d && d.results;
    if (!d || !d.tuned_at || !r || !r.setups) { el.innerHTML = title + '<div class="msg">Not run yet. It runs once a day with the NBA refresh.</div>'; return; }
    let h = title;
    let when = d.tuned_at;
    const dt = new Date(d.tuned_at);
    if (!isNaN(dt)) when = dt.toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
    h += '<p class="explain">Each player\'s stats predicted as his per-minute rate times the minutes he actually played, rates from games before that day only. ' +
      'Each season is scored by settings fitted on the other seasons. Lower error is better. The site\'s settings never change on their own.</p>';
    h += '<p class="mut">Updated ' + esc(when) + ' &middot; ' + dash(r.rows) + ' player-games over ' + dash(r.days) + ' game days (seasons ' + esc((r.seasons || []).join(", ")) + ')</p>';
    if (r.recommendation) h += '<p><b>' + esc(r.recommendation) + '</b></p>';
    const sgn = (v, d) => !num(v) ? "-" : Math.abs(v) < 0.5 * Math.pow(10, -d) ? (0).toFixed(d) : (v > 0 ? "+" : "-") + Math.abs(v).toFixed(d);
    const sg3 = v => sgn(v, 3);
    const tiny = v => num(v) && Math.abs(v) < 0.0005 ? 0 : v;
    const seasons = (r.seasons || []).map(String);
    h += '<div class="scroll"><table id="tune"><thead><tr><th class="l">Setup</th><th>DK error</th><th>vs site</th>' +
      seasons.map(s => '<th>' + esc(s) + '</th>').join("") + '<th>Best in resamples</th></tr></thead><tbody>';
    r.setups.forEach(x => {
      const p = x.paired || {};
      const vs = x.name === "current" ? "-" : sg3(p.diff) + (num(p.se) ? " &plusmn; " + Number(p.se).toFixed(3) : "");
      h += '<tr' + (x.name === "per_stat_recency" ? ' class="best"' : "") + '><td class="l">' + esc(x.label) + '</td><td>' + (num(x.dk_mae) ? Number(x.dk_mae).toFixed(3) : "-") +
        '</td><td class="' + (x.name === "current" ? "" : dcls(tiny(p.diff))) + '">' + vs + '</td>' +
        seasons.map(s => { const b = (x.by_season || {})[s] || {}; return '<td class="' + (x.name === "current" ? "" : dcls(tiny(b.diff))) + '">' + (x.name === "current" ? "-" : sg3(b.diff)) + '</td>'; }).join("") +
        '<td>' + (num(x.bootstrap_best) ? Math.round(100 * x.bootstrap_best) + "%" : "-") + '</td></tr>';
    });
    h += '</tbody></table></div>';
    h += '<p class="mut small">Season columns: change in DK error vs the site\'s settings in that season. Best in resamples: share of ' + dash(r.bootstrap) + ' random resamples of players where the setup had the lowest error.</p>';
    const hl = v => v == null ? "none" : String(+Number(v).toFixed(0)) + " g";
    const pv = p => p ? hl(p.half_life) + " / " + String(+Number(p.season_decay).toFixed(2)) + " / " + String(+Number(p.shrinkage).toFixed(0)) : "-";
    const ps = r.per_stat || [];
    if (ps.length) {
      h += '<table id="tunestat" class="subt"><caption>Per stat: recency half-life (games) / season decay / shrinkage (minutes)</caption><thead><tr><th class="l">Stat</th><th>Site</th><th>Fitted</th><th>Deviance, fitted vs site</th></tr></thead><tbody>';
      ps.forEach(x => {
        const z = num(x.diff) && num(x.se) && x.se > 0 ? " (z " + (x.diff / x.se).toFixed(1) + ")" : "";
        const same = pv(x.current) === pv(x.fitted);
        h += '<tr><td class="l">' + (STAT_LABEL[x.stat] || esc(x.stat)) + '</td><td>' + pv(x.current) + '</td><td' + (same ? "" : ' class="best"') + '>' + pv(x.fitted) +
          '</td><td class="' + dcls(x.diff) + '">' + (num(x.diff) ? sgn(x.diff, 4) + esc(z) : "-") + '</td></tr>';
      });
      h += '</tbody></table>';
    }
    const rn = r.recent_n || [];
    if (rn.length) {
      h += '<table id="recent" class="subt"><caption>' + esc(r.recent_label || "Minutes by recent games averaged") + '</caption><thead><tr><th>Games averaged</th><th>Minutes error</th><th>Rows</th></tr></thead><tbody>';
      rn.forEach(x => { h += '<tr><td>' + dash(x.n) + '</td><td>' + f2(x.minutes_mae) + '</td><td>' + dash(x.rows) + '</td></tr>'; });
      h += '</tbody></table>';
    }
    if ((r.caveats || []).length) h += '<ul class="mut small">' + r.caveats.map(x => '<li>' + esc(x) + '</li>').join("") + '</ul>';
    el.innerHTML = h;
  }
  init();
})();
