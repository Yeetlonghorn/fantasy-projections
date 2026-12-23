// "How close are we?" on the Backtest page: /api/scorecard (ADR 0033)
(function () {
  const root = document.getElementById("score");
  if (!root) return;
  const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const CLS = { Met: "met", Pro: "pro", Solid: "solid", "Not yet": "not" };
  const chip = l => '<span class="lvl ' + (CLS[l] || "none") + '">' + esc(l) + '</span>';
  const small = s => s ? '<small>' + s + '</small>' : "";

  function bar(m) {
    if (m.info) return small("For information, it has no levels.");
    if (!m.limits) return small("No levels. It has to be above 0, range included.");
    const fill = m.progress == null ? "" : '<i style="width:' + (100 * m.progress).toFixed(1) + '%"></i>';
    return '<div class="pbar">' + fill + '<u style="left:33.3%"></u><u style="left:66.7%"></u><u style="left:calc(100% - 2px)"></u></div>' +
      '<div class="pmarks">' + ["Solid", "Pro", "Met"].map((l, i) => '<span>' + l + '<br>' + esc(m.limits[i]) + '</span>').join("") + '</div>' +
      small(m.next && (/^The/.test(m.next) ? "" : "Next: ") + esc(m.next));
  }
  let setOn = "";
  function line(m) {
    const level = m.level || (m.beats == null ? "Not enough data" : m.beats ? "Beats it" : "Not yet");
    const parts = m.parts.length ? '<details><summary class="mut small">Each one</summary><small>' + m.parts.map(p =>
      esc(p.label) + ' ' + esc(p.text) + ' (n ' + p.n + ')' + (p.worst ? ', worst' : '')).join('<br>') + '</small></details>' : "";
    return '<div class="sline"><div>' + esc(m.label) + small(m.target && "Should be " + esc(m.target)) + parts + '</div>' +
      '<div><b>' + esc(m.text || "-") + '</b>' + small(m.range_text && "95% range " + esc(m.range_text)) +
      small(m.tuning && "Tuning contests: " + esc(m.tuning) + " (doesn't count)") +
      small(m.last && "Last 10 slates: " + esc(m.last)) + small(m.simple && esc(m.simple.label) + ": " + esc(m.simple.text)) + '</div>' +
      '<div>' + (m.info ? "" : chip(level)) + small(m.slates + (m.level === "Not enough data" ? " of " + m.min_slates : "") + " slates" + (m.n ? ", n " + m.n : "")) + small(m.set_on !== setOn && "Level set " + esc(m.set_on)) + '</div><div>' + bar(m) + '</div></div>';
  }
  function tenths(t) {
    const top = Math.max(20, ...t.bars) * 1.12;
    return '<div class="tenth"><h4>' + esc(t.title) + ' (n ' + t.n + ')</h4><div class="tplot" role="img" aria-label="Share of real scores in each tenth of the spread: ' +
      t.bars.map(b => b + '%').join(", ") + '">' + t.bars.map((b, i) => '<div style="height:' + (100 * b / top).toFixed(1) + '%" title="' + (10 * i) + '% to ' + (10 * i + 10) +
      '% of the spread: ' + b + '% of real scores, should be 10%"><span>' + b.toFixed(0) + '</span></div>').join("") + '<hr style="bottom:' + (1000 / top).toFixed(1) + '%"></div>' +
      '<div class="tx">' + t.bars.map((b, i) => '<span>' + (i === 0 ? "worst" : i === 9 ? "best" : i + 1) + '</span>').join("") + '</div></div>';
  }
  function area(a) {
    let h = '<div class="panel"><h3>' + esc(a.title) + ' ' + chip(a.level) + (a.no_data ? '<span class="mut small">' + a.no_data + ' without enough data</span>' : "") + '</h3>';
    if (a.tenths.length) h += '<p class="mut small">Each real score is placed on the player\'s simulated spread, from his worst tenth to his best. Every bar should end at the dashed line, 10%.</p><div class="tenths">' + a.tenths.map(tenths).join("") + '</div>';
    let section = "";
    a.measures.forEach(m => {
      if (m.section !== section) { section = m.section; h += '<h4>' + esc(section) + '</h4>'; }
      h += line(m);
    });
    return h + '</div>';
  }
  // every uploaded contest, with the reason when it doesn't count
  function contests(list) {
    if (!list.length) return "";
    const v = (c, k, u) => c.values[k] == null ? "-" : c.values[k].toFixed(1) + u;
    return '<div class="panel"><details><summary>Uploaded contests (' + list.length + ')</summary><div style="overflow-x:auto"><table class="ctab small"><tr><th>Contest</th><th>Entries</th><th>Counts?</th>' +
      '<th>Cash % error from ownership</th><th>Field strength gap</th><th>Miss, 10%+ owned</th><th>Error score vs guessing</th></tr>' + list.map(c =>
      '<tr><td>' + esc(c.name || "?") + small(esc(c.date)) + '</td><td>' + esc(c.entries) + '</td><td>' + esc(c.why || "Yes") + small(c.read != null && c.read < c.entries && "Read " + c.read + " of " + c.entries + " lineups") +
      small(c.no_projection.length && "No projection for " + c.no_projection.map(p => esc(p[0]) + " (" + p[1] + "% owned)").join(", ")) + '</td><td>' +
      v(c, "own.cash_err", " points") + '</td><td>' + v(c, "own.strength", " points") + '</td><td>' + v(c, "own.popular", " points") + '</td><td>' +
      (c.values["cash.better"] == null ? "-" : Math.abs(c.values["cash.better"]).toFixed(1) + "% " + (c.values["cash.better"] >= 0 ? "better" : "worse")) + '</td></tr>').join("") + '</table></div></details></div>';
  }
  async function load() {
    let d;
    try {
      const r = await fetch("/api/scorecard?sport=" + window.fpSport);
      if (!r.ok) throw new Error(r.status);
      d = await r.json();
    } catch (e) { root.innerHTML = '<div class="msg">Could not load the scorecard (server older or offline).</div>'; return; }
    setOn = (d.areas[0] && d.areas[0].measures[0] || {}).set_on;
    let h = '<h2>How close are we?</h2>';
    const any = d.slates || d.contests.length;
    if (!any) h += '<div class="msg">' + (d.running ? "Finished slates are being scored. Come back in a few minutes." : "Nothing scored yet. Upload contest results on the Contests page to score ownership and Cash %.") + '</div>';
    else h += '<p class="mut explain">' + (d.slates ? d.slates + (d.sport === "nba" ? ' game days, ' : ' weeks, ') + esc(d.first) + ' to ' + esc(d.last) + '. ' : "") +
      d.contest_slates + ' contest slates that count' + (d.running ? '. More being scored now' : "") +
      '. Solid: good enough to rely on, with known weak spots. Pro: what a serious paid service should reach. Met: the strict final standard, only when the whole 95% range is inside it. ' +
      'A card shows its lowest level. Levels set ' + esc(setOn) + '. ' + (d.sport === "nba" ? 'Days through 2026-12-22 were re-run on the prices from before each tip-off, with the method in use when they were scored. ' :
        'Each game counts with its last projections from before kickoff. Props off means our own numbers with every player prop hidden, team totals kept. Rushing yards and touchdowns per carry and catches per target are not here: no book we read prices carries or targets, so there is no market number to compare with. ') +
      'Ownership and Cash % are scored when you upload a double-up\'s results: 50 or more entries, only numbers saved before lock. The first 10 uploads were used to tune the ownership settings, so they never count.</p>' + d.areas.map(area).join("") + contests(d.contests);
    root.innerHTML = h;
  }
  load();
})();
