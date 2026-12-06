// Shared header widget: last-updated time + Refresh button. Reloads the page when a refresh finishes.
(function () {
  const sp = document.querySelector("header .sp");
  if (!sp) return;
  const box = document.createElement("span");
  box.className = "refresh";
  box.innerHTML = '<span class="mut" id="upd"></span> <button id="refresh" title="Pull latest odds, injuries and salaries, then re-project">Refresh data</button>';
  sp.after(box);
  const upd = box.querySelector("#upd"), btn = box.querySelector("#refresh");
  let wasRunning = false;
  const ago = iso => {
    if (!iso) return "never";
    const m = Math.round((Date.now() - new Date(iso)) / 60000);
    return m < 1 ? "just now" : m < 60 ? m + " min ago" : Math.round(m / 60) + " h ago";
  };
  async function poll() {
    try {
      const s = await (await fetch("/api/status")).json();
      if (s.running) { upd.textContent = "Updating…"; btn.disabled = true; }
      else {
        btn.disabled = false;
        upd.textContent = s.last_error ? "Update failed: " + s.last_error : "Updated " + ago(s.last_ok);
        if (wasRunning) location.reload();
      }
      wasRunning = s.running;
    } catch (e) { upd.textContent = "Server offline"; }
  }
  btn.onclick = async () => { await fetch("/api/refresh", { method: "POST" }); wasRunning = true; poll(); };
  poll(); setInterval(poll, 5000);
})();
