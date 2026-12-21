// Contests page: upload DK entry history + full contest results; profit/loss per sport (ADR 0026).
(function () {
  const SPORT = window.fpSport || "nfl";
  const $ = id => document.getElementById(id);
  const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
  const money = v => v == null ? "" : (v < 0 ? "-$" : "$") + Math.abs(v).toLocaleString(undefined, {minimumFractionDigits: 2, maximumFractionDigits: 2});
  const pl = v => v == null ? "" : `<span class="${v > 0 ? "pos-v" : v < 0 ? "neg-v" : ""}">${v > 0 ? "+" : ""}${money(v)}</span>`;
  const pct = v => v == null ? "" : (v * 100).toFixed(1) + "%";
  const say = (t, err) => { $("msg").textContent = t; $("msg").className = err ? "err" : "mut"; };

  async function api(url, opt) {
    const r = await fetch(url, opt);
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.detail || `server error ${r.status}`);
    return j;
  }

  // ---------------------------------------------------------------- uploads
  $("usersave").onclick = async () => {
    try {
      const j = await api("/api/contests/settings", {method: "PUT", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({username: $("user").value})});
      say(j.username ? `Username saved: ${j.username}` : "Username cleared.");
      load();
    } catch (e) { say(e.message, true); }
  };
  $("histbtn").onclick = () => $("histfile").click();
  $("resbtn").onclick = () => $("resfile").click();
  $("histfile").onchange = async () => {
    const f = $("histfile").files[0];
    if (!f) return;
    say(`Uploading ${f.name}...`);
    try {
      const j = await api("/api/contests/history", {method: "POST", headers: {"Content-Type": "text/csv"}, body: await f.text()});
      const sp = Object.entries(j.sports).map(([k, v]) => `${k.toUpperCase()} ${v}`).join(", ");
      say(`Entry history saved: ${j.entries} entries (${j.new} new, ${j.updated} already saved). ${sp}`);
      load();
    } catch (e) { say(e.message, true); }
    $("histfile").value = "";
  };
  $("resfile").onchange = async () => {
    const files = [...$("resfile").files];
    const done = [];
    for (const f of files) {
      say(`Uploading ${f.name}...`);
      const q = new URLSearchParams({file_name: f.name, sport: SPORT});
      if ($("ckey").value.trim() && files.length === 1) q.set("contest_key", $("ckey").value.trim());
      try {
        const j = await api("/api/contests/results?" + q, {method: "POST", headers: {"Content-Type": "text/csv"}, body: await f.text()});
        done.push(`${j.sport.toUpperCase()} contest ${j.contest_key}: ${j.entries.toLocaleString()} entries, ${j.mine} yours${j.replaced ? " (replaced earlier upload)" : ""}`);
      } catch (e) { done.push(`${f.name}: ${e.message}`); say(done.join(" · "), true); $("resfile").value = ""; load(); return; }
    }
    say("Saved. " + done.join(" · "));
    $("resfile").value = "";
    load();
  };

  // ---------------------------------------------------------------- chart: cumulative profit
  function chart(series) {
    if (series.length < 2) return "";
    return `<div class="panel" id="chart"><h2>Profit over time (${SPORT.toUpperCase()}, running total by contest)</h2><svg id="cs"></svg><div id="tip" hidden></div></div>`;
  }
  function drawChart(series) {
    const svg = $("cs");
    if (!svg) return;
    const W = svg.clientWidth || 800, H = 220, L = 64, R = 12, T = 10, B = 24;
    const ys = series.map(p => p.profit), lo = Math.min(0, ...ys), hi = Math.max(0, ...ys);
    const span = (hi - lo) || 1;
    const x = i => L + (W - L - R) * i / (series.length - 1);
    const y = v => T + (H - T - B) * (hi - v) / span;
    const ticks = [lo, (lo + hi) / 2, hi];
    let g = ticks.map(t => `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}" stroke="var(--line)"/>` +
      `<text x="${L - 6}" y="${y(t) + 4}" fill="var(--mut)" font-size="11" text-anchor="end">${money(Math.round(t))}</text>`).join("");
    g += `<line x1="${L}" x2="${W - R}" y1="${y(0)}" y2="${y(0)}" stroke="var(--mut)"/>`;
    const d = series.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.profit).toFixed(1)}`).join("");
    g += `<path d="${d}" fill="none" stroke="var(--acc)" stroke-width="2" stroke-linejoin="round"/>`;
    const n = series.length - 1;
    g += `<text x="${L}" y="${H - 6}" fill="var(--mut)" font-size="11">${esc(series[0].date)}</text>` +
      `<text x="${W - R}" y="${H - 6}" fill="var(--mut)" font-size="11" text-anchor="end">${esc(series[n].date)}</text>`;
    g += `<line id="cx" y1="${T}" y2="${H - B}" stroke="var(--mut)" visibility="hidden"/><circle id="cd" r="4" fill="var(--acc)" stroke="var(--panel)" stroke-width="2" visibility="hidden"/>` +
      `<rect x="${L}" y="0" width="${W - L - R}" height="${H}" fill="transparent" id="ch"/>`;
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.innerHTML = g;
    const tip = $("tip"), cx = $("cx"), cd = $("cd");
    $("ch").onmousemove = ev => {
      const r = svg.getBoundingClientRect();
      const i = Math.max(0, Math.min(n, Math.round((ev.clientX - r.left - L) / (W - L - R) * n)));
      const px = x(i), py = y(series[i].profit);
      cx.setAttribute("x1", px); cx.setAttribute("x2", px); cx.setAttribute("visibility", "visible");
      cd.setAttribute("cx", px); cd.setAttribute("cy", py); cd.setAttribute("visibility", "visible");
      tip.hidden = false;
      tip.innerHTML = `${esc(series[i].date)} · total ${pl(series[i].profit)}`;
      tip.style.left = Math.min(px + 10, W - 180) + "px"; tip.style.top = (py + 20) + "px";
    };
    $("ch").onmouseleave = () => { tip.hidden = true; cx.setAttribute("visibility", "hidden"); cd.setAttribute("visibility", "hidden"); };
  }

  // ---------------------------------------------------------------- summary
  const tile = (k, v) => `<div class="tile"><div class="v">${v}</div><div class="k">${k}</div></div>`;
  function group(title, rows) {
    if (!rows.length) return "";
    return `<table><caption class="mut" style="text-align:left">${title}</caption><thead><tr><th class="l"></th><th>Entries</th><th>Fees</th><th>Won</th><th>Profit</th><th>ROI</th><th>Cashed</th></tr></thead><tbody>` +
      rows.map(r => `<tr><td class="l">${esc(r.key)}</td><td>${r.entries}</td><td>${money(r.fees)}</td><td>${money(r.winnings)}</td><td>${pl(r.profit)}</td><td>${pct(r.roi)}</td><td>${pct(r.cash_rate)}</td></tr>`).join("") +
      "</tbody></table>";
  }

  async function load() {
    let s;
    try { s = await api(`/api/contests?sport=${SPORT}`); } catch (e) { say(e.message, true); return; }
    if (document.activeElement !== $("user")) $("user").value = s.username || "";
    const t = s.totals, SP = SPORT.toUpperCase();
    let h = "";
    if (!t.entries && !s.results_only.length) {
      h = `<p class="msg">No ${SP} contests saved yet. Upload your entry history to see profit/loss.</p>`;
    } else {
      const others = Object.entries(s.all_sports).filter(([k]) => k !== SPORT)
        .map(([k, v]) => `${k.toUpperCase()} ${pl(v.profit)} on ${v.entries} entries`).join(" · ");
      h += `<div class="tiles">${tile(`${SP} profit`, pl(t.profit))}${tile("ROI", pct(t.roi))}${tile("Entry fees", money(t.fees))}` +
        `${tile("Won (incl. tickets)", money(t.winnings))}${tile("Contests / entries", `${t.contests} / ${t.entries}`)}${tile("Entries that cashed", pct(t.cash_rate))}</div>`;
      if (t.tickets) h += `<p class="mut small">Won includes ${money(t.tickets)} in tickets.</p>`;
      if (others) h += `<p class="mut">Other sports: ${others}</p>`;
      h += chart(s.series);
      h += `<div class="grid2">${group("By contest type", s.by_game_type)}${group("By month", s.by_month)}</div>`;
      if (t.entries) {
        h += `<h3>Contests (click one with results for your lineups and the field)</h3><table id="list"><thead><tr><th class="l">Date</th><th class="l">Contest</th><th class="l">Type</th><th>Field</th><th>Your entries</th><th>Best place</th><th>Fees</th><th>Won</th><th>Profit</th><th class="l">Full results</th></tr></thead><tbody>` +
          s.contests.map(c => `<tr class="${c.has_results ? "clk" : ""}" data-k="${esc(c.contest_key || "")}"><td class="l">${esc((c.date || "").slice(0, 16))}</td><td class="l">${esc(c.name)}</td><td class="l">${esc(c.game_type)}</td><td>${c.field ? c.field.toLocaleString() : ""}</td><td>${c.entries}</td><td>${c.best_place || ""}</td><td>${money(c.fees)}</td><td>${money(c.winnings)}</td><td>${pl(c.profit)}</td><td class="l">${c.has_results ? '<span class="ok">saved</span>' : '<span class="mut">not uploaded</span>'}</td></tr>`).join("") +
          "</tbody></table>";
      }
      if (s.results_only.length) {
        h += `<h3>Full results saved, but not in your entry history yet (no profit/loss until you upload the history)</h3><table id="list2"><thead><tr><th class="l">Contest ID</th><th class="l">File</th><th>Field</th><th>Your entries</th><th>Best place</th></tr></thead><tbody>` +
          s.results_only.map(c => `<tr class="clk" data-k="${esc(c.contest_key)}"><td class="l">${esc(c.contest_key)}</td><td class="l">${esc(c.file_name)}</td><td>${(c.field || 0).toLocaleString()}</td><td>${c.mine}</td><td>${c.best_place || ""}</td></tr>`).join("") +
          "</tbody></table>";
      }
    }
    $("body").innerHTML = h;
    lastSeries = s.series;
    drawChart(s.series);
    document.querySelectorAll("#list tr.clk, #list2 tr.clk").forEach(tr => tr.onclick = () => toggle(tr));
  }

  async function toggle(tr) {
    const nx = tr.nextElementSibling;
    if (nx && nx.classList.contains("sub")) { nx.remove(); return; }
    const cols = tr.children.length;
    const sub = document.createElement("tr");
    sub.className = "sub";
    sub.innerHTML = `<td colspan="${cols}">Loading...</td>`;
    tr.after(sub);
    try {
      const c = await api(`/api/contests/${encodeURIComponent(tr.dataset.k)}`);
      sub.firstChild.innerHTML = detail(c);
    } catch (e) { sub.firstChild.textContent = e.message; }
  }

  function detail(c) {
    let h = `<p>Field <b>${(c.field || 0).toLocaleString()}</b> · winning score <b>${c.winning_score ?? ""}</b> · average <b>${c.avg_score ?? ""}</b>` +
      (c.min_cash_score != null ? ` · lowest score that cashed <b>${c.min_cash_score}</b> (${c.places_paid} places paid)` : "") + "</p>";
    if (!c.mine.length) h += `<p class="mut">None of your entries found in this file${c.pl ? "" : " (save your username above, or upload your entry history)"}.</p>`;
    c.mine.forEach(m => {
      h += `<p><b>${esc(m.entry_name)}</b> · place ${m.rank} (top ${m.top_pct}%) · ${m.points} pts` +
        (m.winnings != null ? ` · won ${money(m.winnings)}` : "") + (m.total_own != null ? ` · total ownership ${m.total_own}%` : "") + "</p>";
      h += `<table class="lu"><thead><tr><th class="l">Slot</th><th class="l">Player</th><th>Owned</th><th>DK pts</th></tr></thead><tbody>` +
        m.lineup.map(p => `<tr><td class="l">${esc(p.slot)}</td><td class="l">${esc(p.name)}</td><td>${p.pct_drafted == null ? "" : p.pct_drafted.toFixed(1) + "%"}</td><td>${p.fpts ?? ""}</td></tr>`).join("") +
        "</tbody></table>";
    });
    if (c.top_owned.length) {
      h += `<p class="mut">Most owned in the field: ` + c.top_owned.slice(0, 10).map(p => `${esc(p.name)} ${p.pct_drafted == null ? "" : p.pct_drafted.toFixed(1) + "%"} (${p.fpts ?? "?"} pts)`).join(", ") + "</p>";
    }
    return h;
  }

  let lastSeries = [];
  load();
  window.addEventListener("resize", () => drawChart(lastSeries));
})();
