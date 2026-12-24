// Column alignment for every table on the page (class "fixed" = the table sets its own): a column whose widest value
// fits under its header is centered under it; a column with a value wider
// than its header is left-aligned. Re-runs whenever a table is redrawn or
// shown (sport switch, tabs, hidden toggles) and on resize.
(function () {
  const rng = document.createRange();
  const w = el => { rng.selectNodeContents(el); return rng.getBoundingClientRect().width; };

  function alignTable(t) {
    const head = t.tHead && t.tHead.rows[t.tHead.rows.length - 1];
    if (!head || !t.offsetParent) return;
    const cols = [];  // per column: header cell, header width, body cells, widest body
    let i = 0;
    for (const th of head.cells) {
      if (th.colSpan === 1) cols[i] = { th, hw: w(th), cells: [], max: 0 };
      i += th.colSpan;
    }
    for (const body of t.tBodies) for (const tr of body.rows) {
      let j = 0;
      for (const td of tr.cells) {
        const c = td.colSpan === 1 && cols[j];
        if (c) { c.cells.push(td); c.max = Math.max(c.max, w(td)); }
        j += td.colSpan;
      }
    }
    for (const c of cols) if (c) {
      const a = c.max <= c.hw + 0.5 ? "center" : "left";
      c.th.style.textAlign = a;
      for (const td of c.cells) td.style.textAlign = a;
    }
  }

  let queued = false;
  function run() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; document.querySelectorAll("table:not(.fixed)").forEach(alignTable); });
  }
  new MutationObserver(run).observe(document.documentElement, {
    childList: true, subtree: true, attributes: true, attributeFilter: ["hidden", "class", "data-sport"],
  });
  window.addEventListener("resize", run);
  document.addEventListener("click", run);
  run();
})();
