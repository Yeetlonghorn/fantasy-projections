// Contests page: upload DK entry history + full contest results; profit/loss for NFL and NBA together,
// with filters and delete/restore (ADR 0026).
(function () {
  const $ = id => document.getElementById(id);
  const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
  const money = v => v == null ? "" : (v < 0 ? "-$" : "$") + Math.abs(v).toLocaleString(undefined, {minimumFractionDigits: 2, maximumFractionDigits: 2});
  const pl = v => v == null ? "" : `<span class="${v > 0 ? "pos-v" : v < 0 ? "neg-v" : ""}">${v > 0 ? "+" : ""}${money(v)}</span>`;
  const pct = v => v == null ? "" : (v * 100).toFixed(1) + "%";
  const say = (t, err) => { $("msg").textContent = t; $("msg").className = err ? "err" : "mut"; };
  const plural = n => `${n} contest${n === 1 ? "" : "s"}`;
  const post = (url, ids) => api(url, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({ids})});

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
      const q = new URLSearchParams({file_name: f.name});
      if (["nfl", "nba"].includes($("fsport").value)) q.set("sport", $("fsport").value);  // only used when the file doesn't show its sport
      if ($("ckey").value.trim() && files.length === 1) q.set("contest_key", $("ckey").value.trim());
      try {
        const j = await api("/api/contests/results?" + q, {method: "POST", headers: {"Content-Type": "text/csv"}, body: await f.text()});
        done.push(`${j.sport.toUpperCase()} contest ${j.contest_key}: ${j.entries.toLocaleString()} entries, ${j.mine} yours${j.replaced ? " (replaced earlier upload)" : ""}${j.deleted ? " (you deleted this contest; restore it below to see it)" : ""}`);
      } catch (e) { done.push(`${f.name}: ${e.message}`); say(done.join(" · "), true); $("resfile").value = ""; load(); return; }
    }
    say("Saved. " + done.join(" · "));
    $("resfile").value = "";
    load();
  };

  // ---------------------------------------------------------------- chart: cumulative profit
  function chart(series) {
    if (series.length < 2) return "";
    return `<div class="panel" id="chart"><h2>Profit over time (running total by contest)</h2><svg id="cs"></svg><div id="tip" hidden></div></div>`;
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

  // ---------------------------------------------------------------- filters
  const FILTERS = {fsport: "sport", ftype: "game_type", ffrom: "date_from", fto: "date_to", fres: "has_results", fq: "search"};
  const filtered = () => Object.keys(FILTERS).some(id => id !== "fsport" && $(id).value.trim());
  let typing;
  Object.keys(FILTERS).forEach(id => {
    if (id === "fq") $(id).oninput = () => { clearTimeout(typing); typing = setTimeout(load, 250); };
    else $(id).onchange = () => load();
  });
  $("fclear").onclick = () => { Object.keys(FILTERS).forEach(id => { $(id).value = id === "fsport" ? "nfl,nba" : ""; }); load(); };
  function fillOptions(s) {
    const set = (id, opts) => {
      const cur = $(id).value;
      if (cur && !opts.some(o => o[0] === cur)) opts.push([cur, cur]);  // keep the chosen filter even when nothing is left in it
      $(id).innerHTML = opts.map(o => `<option value="${esc(o[0])}">${esc(o[1])}</option>`).join("");
      $(id).value = cur;
    };
    const more = Object.keys(s.all_sports).filter(k => k !== "nfl" && k !== "nba");
    set("fsport", [["nfl,nba", "NFL + NBA"], ["nfl", "NFL"], ["nba", "NBA"], ...more.map(k => [k, k.toUpperCase()]),
      ...(more.length ? [["all", "All sports"]] : [])]);
    set("ftype", [["", "All types"], ...s.game_types.map(t => [t, t])]);
  }

  // ---------------------------------------------------------------- delete / restore
  async function remove(ids) {
    try {
      const j = await post("/api/contests/delete", ids);
      await load();
      say(`Deleted ${plural(j.deleted)}. `);
      const b = document.createElement("button");
      b.id = "undo"; b.textContent = "Undo";
      b.onclick = () => bring(ids);
      $("msg").append(b);
    } catch (e) { say(e.message, true); }
  }
  async function bring(ids) {
    try {
      const j = await post("/api/contests/restore", ids);
      await load();
      say(`Restored ${plural(j.restored)}.`);
    } catch (e) { say(e.message, true); }
  }
  const box = c => `<td><input type="checkbox" class="pick" value="${esc(c.id)}" aria-label="Select contest"></td>`;
  const boxHead = `<th><input type="checkbox" class="pickall" aria-label="Select all contests in this list"></th>`;
  function wirePicks() {
    const picks = [...document.querySelectorAll(".pick")], btn = $("delsel");
    if (!btn) return;
    const upd = () => {
      const n = picks.filter(p => p.checked).length;
      btn.disabled = !n;
      btn.textContent = n ? `Delete ${plural(n)}` : "Delete selected";
      document.querySelectorAll(".pickall").forEach(a => {
        const mine = [...a.closest("table").querySelectorAll(".pick")], k = mine.filter(p => p.checked).length;
        a.checked = k === mine.length; a.indeterminate = k > 0 && k < mine.length;
      });
    };
    picks.forEach(p => p.onchange = upd);
    document.querySelectorAll(".pick").forEach(p => p.closest("td").onclick = ev => ev.stopPropagation());  // ticking a row must not open it
    document.querySelectorAll(".pickall").forEach(a => a.onchange = () => {
      a.closest("table").querySelectorAll(".pick").forEach(p => { p.checked = a.checked; }); upd();
    });
    btn.onclick = () => { btn.disabled = true; remove(picks.filter(p => p.checked).map(p => p.value)); };
  }

  // ---------------------------------------------------------------- actual EV (ADR 0034)
  const EV_TIP = "What your entries were worth before the games: your lineups played against every lineup really entered in the contest, thousands of times, with our last projections before each game. The actual scores are not used.";
  const evTodo = s => s.contests.filter(c => c.has_results && c.ev == null && !c.ev_problem);
  const evCell = c => c.ev != null ? pl(c.ev)
    : !c.has_results ? `<span class="mut" title="Upload this contest's full results first.">–</span>`
    : c.needs_payouts ? `<span class="addpay" title="${esc(c.ev_problem)}">add payouts</span>`
    : `<span class="mut" title="${esc(c.ev_problem || evFailed[c.contest_key] || "Not worked out yet.")}">–</span>`;
  // Single or multi entry: from the contest's name, else from who entered twice in the full results
  function entryCell(l) {
    if (!l) return `<span class="mut" title="Not in the contest's name. Upload its full results to find out.">–</span>`;
    const most = l.most ? ` The most lineups one user entered: ${l.most}.` : "";
    if (l.guess) return `<span class="mut" title="A guess: the name doesn't say, and nobody entered twice.">Single?</span>`;
    return l.limit === 1 ? `<span title="From the contest's name.">Single</span>`
      : l.limit ? `<span title="From the contest's name.${most}">Multi, max ${l.limit}</span>`
      : `<span title="The name doesn't give a limit.${most}">Multi (${l.most} seen)</span>`;
  }
  const evFailed = {};
  let evBusy = false;
  async function workOutEv(todo) {
    if (evBusy) return;
    evBusy = true;
    const bad = [];
    for (let i = 0; i < todo.length; i++) {
      const b = $("evbtn");
      if (b) { b.disabled = true; b.textContent = `Working out ${i + 1} of ${todo.length}...`; }
      try { await api(`/api/contests/${encodeURIComponent(todo[i].contest_key)}/ev`, {method: "POST"}); delete evFailed[todo[i].contest_key]; }
      catch (e) { evFailed[todo[i].contest_key] = e.message; bad.push(`${todo[i].name} (${(todo[i].date || "").slice(0, 10)}): ${e.message}`); }
    }
    evBusy = false;
    await load();
    say(`Actual EV worked out for ${plural(todo.length - bad.length)}.` + (bad.length ? " Not possible for " + bad.join(" · ") : ""), bad.length > 0);
  }

  // Payouts typed in by the Owner: DraftKings' files only have the prize pool and the places paid.
  const ord = n => n.toLocaleString("en-US") + (n % 100 >= 11 && n % 100 <= 13 ? "th" : ["th", "st", "nd", "rd"][n % 10] || "th");
  const payText = rows => rows.map(([a, b, d]) => `${a === b ? ord(a) : `${ord(a)} - ${ord(b)}`} $${d.toLocaleString("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2})}`).join("\n");
  function payForm(c) {
    if (!c.has_results || !(c.needs_payouts || c.payouts)) return "";
    const rows = c.payouts || c.payouts_like;
    return `<details class="pay" ${c.payouts ? "" : "open"}><summary>${c.payouts ? "Payouts you added" : "Add this contest's payouts to get its actual EV"}</summary>` +
      `<p class="mut">DraftKings' files don't say what each place pays. Copy the payouts from the contest's details on DraftKings, one line per place or range of places. Write a ticket as its dollar value.` +
      (c.places_paid && c.prize_pool ? ` They must cover ${c.places_paid.toLocaleString()} places and add up to ${money(c.prize_pool)}.` : "") +
      (!c.payouts && c.payouts_like ? " Filled in from your last contest with the same name, prize pool and places paid. Check them before you save." : "") + "</p>" +
      `<textarea rows="${Math.min(12, Math.max(5, rows ? rows.length + 1 : 5))}" aria-label="Payouts" placeholder="1st $100&#10;2nd $50&#10;3rd - 5th $20">${rows ? esc(payText(rows)) : ""}</textarea>` +
      `<p><button class="primary paysave">Save and work out actual EV</button>${c.payouts ? ` <button class="paydel">Remove payouts</button>` : ""} <span class="paymsg" role="status"></span></p></details>`;
  }
  function wirePay(cell, c) {
    const save = cell.querySelector(".paysave"), del = cell.querySelector(".paydel"), msg = cell.querySelector(".paymsg");
    if (!save) return;
    const url = `/api/contests/${encodeURIComponent(c.contest_key)}`;
    const run = async text => {      // no text = take the payouts away
      const label = save.textContent;
      save.disabled = true;
      if (del) del.disabled = true;
      msg.textContent = "";
      try {
        await api(url + "/payouts", {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify({text})});
      } catch (e) {
        msg.textContent = e.message;
        save.disabled = false;
        if (del) del.disabled = false;
        return;
      }
      delete evFailed[c.contest_key];
      if (text) {
        save.textContent = "Working out...";
        try { await api(url + "/ev", {method: "POST"}); } catch (e) { evFailed[c.contest_key] = e.message; }
        save.textContent = label;
      }
      await load();
      const bad = evFailed[c.contest_key];
      say(!text ? "Payouts removed." : bad ? `Payouts saved, but no actual EV: ${bad}` : `Payouts saved and actual EV worked out for ${c.name}.`, !!bad);
      const tr = [...document.querySelectorAll("#list tr.clk")].find(r => r.dataset.k === c.contest_key);
      if (tr) toggle(tr);
    };
    save.onclick = () => {
      const text = cell.querySelector("textarea").value.trim();
      if (text) run(text); else msg.textContent = "Type the payouts first.";
    };
    if (del) del.onclick = () => run("");
  }

  let loads = 0, showDeleted = false;
  async function load() {
    const q = new URLSearchParams(), me = ++loads;
    Object.entries(FILTERS).forEach(([id, k]) => { const v = $(id).value.trim(); if (v) q.set(k, v); });
    let s;
    try { s = await api("/api/contests?" + q); } catch (e) { say(e.message, true); return; }
    if (me !== loads) return;  // a newer filter choice is already on its way
    if (document.activeElement !== $("user")) $("user").value = s.username || "";
    fillOptions(s);
    const t = s.totals, sport = $("fsport").value;
    let h = "";
    if (!t.entries && !s.results_only.length) {
      h = Object.keys(s.all_sports).length || filtered() ? `<p class="msg">No contests match these filters.</p>`
        : `<p class="msg">No contests ${s.deleted.length ? "left" : "saved yet"}. Upload your entry history to see profit/loss.</p>`;
    } else {
      const shown = sport === "all" ? null : sport.split(",");
      const others = shown && !filtered() ? Object.entries(s.all_sports).filter(([k]) => !shown.includes(k))
        .map(([k, v]) => `${esc(k.toUpperCase())} ${pl(v.profit)} on ${v.entries} entries`).join(" · ") : "";
      h += `<div class="tiles">${tile(filtered() ? "Profit (filtered)" : "Profit", pl(t.profit))}${tile("ROI", pct(t.roi))}${tile("Entry fees", money(t.fees))}` +
        `${tile("Won (incl. tickets)", money(t.winnings))}${tile("Contests / entries", `${t.contests} / ${t.entries}`)}${tile("Entries that cashed", pct(t.cash_rate))}</div>`;
      const evLine = (e, what) => `<b>Actual EV ${pl(e.ev)}</b> over ${plural(e.contests)}${what} (${money(e.fees)} in fees). Real profit in the same contests: ${pl(e.profit)}.`;
      if (s.ev) h += `<p title="${EV_TIP}">` + (s.ev.flat ? evLine(s.ev.flat, s.ev.typed ? " where every paid place wins the same" : "") + " " : "") +
        (s.ev.typed ? `${s.ev.flat ? "<br>" : ""}${evLine(s.ev.typed, " with payouts you added")} <span class="mut">Not proven: these depend on rare big wins, so trust them less.</span><br>` : "") +
        `<span class="mut">Actual EV relies on our own projections, so it is too high when they rate your players too high.${Object.values(s.ev.slates).some(n => n < 10) ? ` Not proven yet: ${Object.entries(s.ev.slates).map(([k, n]) => `${k.toUpperCase()} ${n}`).join(", ")} of the 10 slates needed per sport.` : ""}</span></p>`;
      if (t.tickets) h += `<p class="mut small">Won includes ${money(t.tickets)} in tickets.</p>`;
      if (others) h += `<p class="mut">Not shown: ${others}</p>`;
      h += chart(s.series);
      h += `<div class="grid2">${group("By sport", s.by_sport.map(r => ({...r, key: r.key.toUpperCase()})))}${group("By contest type", s.by_game_type)}${group("By month", s.by_month)}</div>`;
      h += `<div class="acts"><h3>Contests (click one with results for your lineups and the field)</h3><button id="delsel" disabled>Delete selected</button>` +
        (evTodo(s).length ? `<button id="evbtn" title="${EV_TIP}" ${evBusy ? "disabled" : ""}>Work out actual EV (${plural(evTodo(s).length)})</button>` : "") + `</div>`;
      if (t.entries) {
        h += `<table id="list"><thead><tr>${boxHead}<th class="l">Date</th><th class="l">Sport</th><th class="l">Contest</th><th class="l">Type</th><th class="l">Entry</th><th>Field</th><th>Your entries</th><th>Best place</th><th>Fees</th><th>Won</th><th>Profit</th><th title="${EV_TIP}">Actual EV</th><th class="l">Full results</th></tr></thead><tbody>` +
          s.contests.map(c => `<tr class="${c.has_results ? "clk" : ""}" data-k="${esc(c.contest_key || "")}">${box(c)}<td class="l">${esc((c.date || "").slice(0, 16))}</td><td class="l">${esc(c.sport.toUpperCase())}</td><td class="l">${esc(c.name)}</td><td class="l">${esc(c.game_type)}</td><td class="l">${entryCell(c.entry_limit)}</td><td>${c.field ? c.field.toLocaleString() : ""}</td><td>${c.entries}</td><td>${c.best_place || ""}</td><td>${money(c.fees)}</td><td>${money(c.winnings)}</td><td>${pl(c.profit)}</td><td>${evCell(c)}</td><td class="l">${c.has_results ? '<span class="ok">saved</span>' : '<span class="mut">not uploaded</span>'}</td></tr>`).join("") +
          "</tbody></table>";
      }
      if (s.results_only.length) {
        h += `<h3>Full results saved, but not in your entry history yet (no profit/loss until you upload the history)</h3><table id="list2"><thead><tr>${boxHead}<th class="l">Contest ID</th><th class="l">Sport</th><th class="l">File</th><th class="l">Entry</th><th>Field</th><th>Your entries</th><th>Best place</th></tr></thead><tbody>` +
          s.results_only.map(c => `<tr class="clk" data-k="${esc(c.contest_key)}">${box(c)}<td class="l">${esc(c.contest_key)}</td><td class="l">${esc(c.sport.toUpperCase())}</td><td class="l">${esc(c.file_name)}</td><td class="l">${entryCell(c.entry_limit)}</td><td>${(c.field || 0).toLocaleString()}</td><td>${c.mine}</td><td>${c.best_place || ""}</td></tr>`).join("") +
          "</tbody></table>";
      }
    }
    if (s.deleted.length) {
      const sum = s.deleted.reduce((a, d) => a + (d.profit || 0), 0);
      h += `<details id="gone" ${showDeleted ? "open" : ""}><summary class="mut">${plural(s.deleted.length)} deleted, not counted above (${pl(sum)})</summary>` +
        `<table><thead><tr><th class="l">Date</th><th class="l">Sport</th><th class="l">Contest</th><th>Your entries</th><th>Profit</th><th></th></tr></thead><tbody>` +
        s.deleted.map(d => `<tr><td class="l">${esc((d.date || "").slice(0, 16))}</td><td class="l">${esc((d.sport || "").toUpperCase())}</td><td class="l">${esc(d.name || d.id)}</td><td>${d.entries}</td><td>${pl(d.profit)}</td><td><button class="back" data-id="${esc(d.id)}">Restore</button></td></tr>`).join("") +
        "</tbody></table></details>";
    }
    $("body").innerHTML = h;
    lastSeries = s.series;
    drawChart(s.series);
    document.querySelectorAll("#list tr.clk, #list2 tr.clk").forEach(tr => tr.onclick = () => toggle(tr));
    wirePicks();
    if ($("evbtn")) $("evbtn").onclick = () => workOutEv(evTodo(s));
    if ($("gone")) $("gone").ontoggle = () => { showDeleted = $("gone").open; };
    document.querySelectorAll(".back").forEach(b => b.onclick = () => bring([b.dataset.id]));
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
      wirePay(sub.firstChild, c);
    } catch (e) { sub.firstChild.textContent = e.message; }
  }

  function detail(c) {
    let h = `<p>Field <b>${(c.field || 0).toLocaleString()}</b> · winning score <b>${c.winning_score ?? ""}</b> · average <b>${c.avg_score ?? ""}</b>` +
      (c.min_cash_score != null ? ` · lowest score that cashed <b>${c.min_cash_score}</b> (${c.places_paid} places paid)` : "") + "</p>";
    if (!c.mine.length) h += `<p class="mut">None of your entries found in this file${c.pl ? "" : " (save your username above, or upload your entry history)"}.</p>`;
    if (c.ev && c.mine.some(m => m.ev)) {
      h += `<p class="mut">Actual EV: your lineup against the ${(c.ev.field - 1).toLocaleString()} other lineups really entered, in simulated games from our last projections before each game. ` +
        (c.ev.break_even ? `Break-even is cashing ${pct(c.ev.break_even)} of the time (${money(c.ev.prize)} per paid place).`
          : `Uses the payouts you added and ${c.ev.nights.toLocaleString()} simulated nights. The ± is how far the EV can be off from the luck of those nights alone.`) +
        (c.ev.missing.length ? ` Counted as 0 points (ruled out, or no projection): ${c.ev.missing.map(p => `${esc(p.name)} ${p.own}% owned`).join(", ")}.` : "") +
        (c.ev.rebuilt ? " These projections are from before simulated numbers were saved, so those were simulated again from the saved averages." : "") + "</p>";
    }
    h += payForm(c);
    c.mine.forEach(m => {
      h += `<p><b>${esc(m.entry_name)}</b> · place ${m.rank} (top ${m.top_pct}%) · ${m.points} pts` +
        (m.winnings != null ? ` · won ${money(m.winnings)}` : "") + (m.total_own != null ? ` · total ownership ${m.total_own}%` : "") +
        (m.ev ? ` · <span title="${EV_TIP}">actual EV <b>${pl(m.ev.ev)}</b>${c.ev.typed ? ` (± ${money(2 * m.ev.error)})` : ""}, cashes ${pct(m.ev.cash)}</span>` : "") + "</p>";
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
