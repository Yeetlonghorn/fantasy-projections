// Signing in to ESPN from the phone: pictures of ESPN's page in a browser on the PC, taps and typing sent back (fp/league/signin.py).
(function () {
  const $ = id => document.getElementById(id), API = "/api/leagues/signin";
  let token = null, n = 0, size = { width: 390, height: 740 };
  $("league").value = new URLSearchParams(location.search).get("league") || "";

  async function call(path, method, body) {
    let r;
    try { r = await fetch(API + path, { method, headers: { "Content-Type": "application/json", "X-Sign-In": token || "" }, body: body && JSON.stringify(body) }); }
    catch (e) { throw Object.assign(new Error("Could not reach the PC. Is Tailscale on?"), { retry: true }); }
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : "Error " + r.status);
    return j;
  }
  const say = (text, bad) => { $("msg").textContent = text; $("msg").className = bad ? "err" : ""; };
  function over(text, bad) {
    token = null; $("text").value = ""; $("pic").removeAttribute("src");
    $("live").hidden = true; $("start").hidden = false; $("go").disabled = false; say(text, bad);
  }

  $("start").onsubmit = async e => {
    e.preventDefault(); $("go").disabled = true; say("Opening ESPN on the PC…");
    try { token = (await call("", "POST", { league: $("league").value })).token; n = 0; look(token); }
    catch (err) { over(err.message, true); }
  };

  async function look(mine) {
    while (token === mine) {
      try {
        const s = await call("?n=" + n, "GET");
        if (token !== mine) return;
        if (s.state === "failed") return over(s.message, true);
        if (s.state === "done") {
          try { localStorage.setItem("fp.league", s.league_id); localStorage.setItem("fp.rankTab", "league"); } catch (e) { }
          say("Connected. Opening your team…"); return location.assign("team.html");
        }
        if (s.state === "connecting") { $("live").hidden = true; say("ESPN accepted the sign-in. Reading your league…"); }
        if (s.state === "open") {
          size = s; n = s.n; $("start").hidden = true; $("live").hidden = false; say("");
          if (s.picture) $("pic").src = "data:image/jpeg;base64," + s.picture;
          const type = s.typing === "password" ? "password" : "text";
          if ($("text").type !== type) { $("text").value = ""; $("text").type = type; }
          $("text").placeholder = type === "password" ? "Type the password here" : "Type here";
          $("hint").textContent = s.typing ? `Type for the selected ${type === "password" ? "password " : ""}field, then press Put in.` : "Tap a field in the picture first.";
        }
      } catch (err) { if (!err.retry) return over(err.message, true); say(err.message, true); }
      await new Promise(r => setTimeout(r, 500));
    }
  }
  const send = async body => { try { await call("/input", "POST", body); } catch (e) { say(e.message, true); } };
  $("pic").onclick = e => {
    const b = $("pic").getBoundingClientRect(), at = (v, max) => Math.min(max, Math.max(0, v * max));
    send({ kind: "tap", x: at((e.clientX - b.left) / b.width, size.width), y: at((e.clientY - b.top) / b.height, size.height) });
  };
  $("typer").onsubmit = e => { e.preventDefault(); const text = $("text").value; $("text").value = ""; $("text").blur(); send({ kind: "text", text }); };
  document.querySelectorAll("[data-dy]").forEach(b => b.onclick = () => send({ kind: "scroll", dy: +b.dataset.dy }));
  $("stop").onclick = () => { call("", "DELETE").catch(() => { }); over("Cancelled."); };
})();
