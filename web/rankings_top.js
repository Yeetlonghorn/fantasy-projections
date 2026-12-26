// Rankings on a phone: position pills, then one row of buttons (search, week, scoring, players; NBA: search, game day, slate), then the table.
// Everything else goes under the table. The page's own controls are moved here, not copied, so app.js, league.js and refresh.js still drive
// them, and each one goes back to its place when the window is wide again. Loaded after those scripts.
(function () {
  const $ = id => document.getElementById(id), root = document.documentElement, nba = window.fpSport === "nba";
  const icon = p => `<svg width="22" height="22" viewBox="0 0 24 24" aria-hidden="true">${p}</svg>`;
  const SEARCH = icon('<circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5 21 21"/>'), CLOSE = icon('<path d="M5 5l14 14M19 5 5 19"/>');
  const PLAYERS = { "": "All players", mine: "My players", available: "Available", taken: "Taken" };
  const main = document.querySelector("main"), q = $(nba ? "nbaq" : "q");

  const top = document.createElement("div"), under = document.createElement("div");
  top.className = "rkt"; under.className = "rku";
  const chip = (attrs, select) => `<span class="chip" ${attrs}><b></b><i></i>${select || ""}</span>`;
  top.innerHTML = '<div class="rka updwarn" hidden></div><div class="rkp"></div>' +
    `<div class="rks" hidden><label>${SEARCH}</label><button aria-label="Close search">${CLOSE}</button></div>` +
    `<div class="rkf"><button aria-label="Search" aria-expanded="false">${SEARCH}</button>` +
    (nba ? chip('data-c="day"') + chip('data-c="slate"') :
      chip('data-c="week"') + chip('data-c="scoring"', '<select aria-label="Scoring"></select>') + chip('data-c="players" hidden', '<button aria-label="Players" aria-expanded="false"></button><div class="rkm" role="group" aria-label="Players to show" hidden>' +
        Object.keys(PLAYERS).map(k => `<button data-k="${k}">${PLAYERS[k]}</button>`).join("") + "</div>")) + "</div>";
  const at = s => top.querySelector(s), chipOf = c => at(`[data-c=${c}]`);
  const alertLine = at(".rka"), row = at(".rks"), open = at(".rkf>button");

  // [element, where it goes on a phone], in order; its place on a wide screen is kept by a marker
  const moves = (nba ? [[q, at(".rks label")], [$("gameday"), chipOf("day")], [$("nbaslate"), chipOf("slate")], [$("nbaimp"), under], [$("nbaimpfile"), under]] :
    [[$("pills"), at(".rkp")], [q, at(".rks label")], [$("week"), chipOf("week")], [$("games").closest("label"), under]])
    .concat([[document.querySelector("header .refresh"), under]], nba ? [] : [[$("lgbar"), under], [$("info"), under], [$("lgmiss"), under], [$("lgnotes"), under]])
    .map(([el, to]) => { const mark = document.createComment(""); el.before(mark); return { el, to, mark }; });
  let placed = false;
  function place() {
    const phone = root.classList.contains("mobile");
    if (phone === placed) return;
    placed = phone;
    if (phone) { main.prepend(top); main.append(under); }
    moves.forEach(m => phone ? m.to.append(m.el) : m.mark.after(m.el));
    if (!phone) { top.remove(); under.remove(); }
  }

  // ---- search: hidden until asked for; closing it clears it
  function search(on) {
    row.hidden = !on; open.setAttribute("aria-expanded", String(on));
    if (on) q.focus();
    else if (q.value) { q.value = ""; q.dispatchEvent(new Event("input")); }
  }
  open.onclick = () => search(row.hidden);
  at(".rks button").onclick = () => search(false);

  // ---- the buttons say what is chosen now
  const text = (c, t) => { const b = chipOf(c).querySelector("b"); if (b.textContent !== t) b.textContent = t; };
  const chosen = sel => sel.selectedOptions[0] ? sel.selectedOptions[0].textContent : "";
  function mirror(c, buttons, name) {   // a row of buttons elsewhere on the page, as a menu
    const sel = chipOf(c).querySelector("select"), on = buttons.find(b => b.classList.contains("on"));
    sel.replaceChildren(...buttons.map(b => new Option(name(b), b.dataset.k, false, b === on)));
    text(c, on ? name(on) : "");
  }
  function sync() {
    if (nba) {
      text("day", chosen($("gameday")).split(" · ")[0]);
      text("slate", chosen($("nbaslate")).split(" · ")[0] || "Slate");
      open.disabled = q.hidden;
    } else {
      text("week", chosen($("week")).replace(/^\d+ /, "") || "Week");
      mirror("scoring", [...$("tabs").children], b => b.textContent);
      const f = $("lgfilter"), players = chipOf("players");
      players.hidden = !f || f.hidden;
      if (f) {
        const on = [...f.children].filter(b => b.classList.contains("on")).map(b => b.dataset.k);
        menu.querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", String(on.includes(b.dataset.k))));
        text("players", on.length > 1 ? `${on.length} groups` : PLAYERS[on[0]]);
        players.classList.toggle("on", !on.includes(""));
      }
    }
    // the details are under the table on a phone, so a problem is also named on top
    const bad = moves.some(m => m.to === under && m.el.querySelector(".updwarn")), fresh = document.querySelector(".refresh .updnew");
    alertLine.hidden = !bad && !fresh;
    alertLine.textContent = bad ? "There is a problem with the data. Details are under the table." : fresh ? "New data is in. Reload the page to see it." : "";
  }
  // ---- the players menu stays open while several are ticked; a tap elsewhere or Escape closes it
  const menu = at(".rkm"), opener = at("[aria-label=Players]");
  const showMenu = on => { menu.hidden = !on; opener.setAttribute("aria-expanded", String(on)); };
  if (!nba) {
    chipOf("scoring").querySelector("select").onchange = e => $("tabs").querySelector(`[data-k="${e.target.value}"]`).click();
    opener.onclick = () => showMenu(menu.hidden);
    menu.onclick = e => { const b = e.target.closest("button"); if (b) { $("lgfilter").querySelector(`[data-k="${b.dataset.k}"]`).click(); b.focus(); } };
    document.addEventListener("click", e => { if (e.isTrusted && !chipOf("players").contains(e.target)) showMenu(false); });
    chipOf("players").addEventListener("keydown", e => { if (e.key === "Escape" && !menu.hidden) { showMenu(false); opener.focus(); } });
  }
  const watch = new MutationObserver(sync);
  (nba ? [$("gameday"), $("nbaslate"), $("nbadk"), q] : [$("week"), $("tabs"), $("lgbar")]).concat(document.querySelector(".refresh"))
    .forEach(el => watch.observe(el, { childList: true, subtree: true, attributes: true, attributeFilter: ["class", "hidden", "disabled"] }));
  (nba ? [$("gameday"), $("nbaslate")] : [$("week")]).forEach(s => s.addEventListener("change", sync));
  new MutationObserver(place).observe(root, { attributes: true, attributeFilter: ["class"] });
  place(); sync();
})();
