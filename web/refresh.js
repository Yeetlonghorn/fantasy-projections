// Header widget: last-updated time, Refresh button with % progress, and an out-of-date server warning.
(function () {
  const PAGE_VERSION = 10; // must match fp/pipeline.py VERSION
  const SPORT = window.fpSport || "nfl";
  const sp = document.querySelector("header .sp");
  if (!sp) return;
  const box = document.createElement("span");
  box.className = "refresh";
  box.innerHTML =
    '<span class="prog" id="prog" hidden><span class="bar"><i id="bar"></i></span><span id="pct"></span></span>' +
    '<span class="mut" id="upd"></span>' +
    '<button id="refresh" title="Re-scrape odds, injuries and salaries, then re-project">Refresh data</button>';
  sp.after(box);
  const warn = document.createElement("div");
  warn.className = "stale"; warn.hidden = true;
  warn.textContent = "The server is running an older version than this page. Close the start.bat window and run start.bat again.";
  document.querySelector("header").after(warn);

  const $ = id => box.querySelector("#" + id);
  let wasRunning = false;
  const fmt = iso => {
    if (!iso) return "never";
    const d = new Date(iso), m = Math.round((Date.now() - d) / 60000);
    const t = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    const ago = m < 1 ? "just now" : m < 60 ? m + " min ago" : Math.floor(m / 60) + " h " + (m % 60) + " min ago";
    return t + " (" + ago + ")";
  };
  async function poll() {
    let s;
    try { s = await (await fetch("/api/status?sport=" + SPORT, { cache: "no-store" })).json(); }
    catch (e) { $("upd").textContent = "Server offline"; return; }
    warn.hidden = (s.version || 0) >= PAGE_VERSION;
    if (s.running) {
      const p = s.progress || 0;
      $("prog").hidden = false; $("bar").style.width = p + "%";
      $("pct").textContent = p + "% · " + (s.step || "starting");
      $("upd").textContent = ""; $("refresh").disabled = true;
    } else {
      $("prog").hidden = true; $("refresh").disabled = false;
      $("upd").textContent = s.last_error ? "Update failed: " + s.last_error : "Last updated " + fmt(s.last_ok);
      if (wasRunning) location.reload();
    }
    wasRunning = s.running;
    setTimeout(poll, s.running ? 1000 : 15000);
  }
  $("refresh").onclick = async () => {
    await fetch("/api/refresh?sport=" + SPORT, { method: "POST" });
    wasRunning = true; $("prog").hidden = false; $("bar").style.width = "0%"; $("pct").textContent = "0% · starting";
    $("refresh").disabled = true; setTimeout(poll, 500);
  };
  window.fpPoll = poll;
  poll();
})();
