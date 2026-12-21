// Phone / touch detection, loaded in <head> so the layout is right before the first paint.
// html.mobile = narrow screen (any device under 760px wide) or a phone (touch screen, short side <= 500px).
// html.touch  = no mouse hover (phones, tablets): tapping something with a hover tip shows the tip.
(function () {
  const root = document.documentElement;
  const mq = q => window.matchMedia && window.matchMedia(q).matches;
  function detect() {
    const touch = mq("(hover: none) and (pointer: coarse)");
    const phone = touch && Math.min(screen.width, screen.height) <= 500;
    root.classList.toggle("touch", touch);
    root.classList.toggle("mobile", phone || mq("(max-width: 760px)"));
  }
  detect();
  window.addEventListener("resize", detect);
  window.addEventListener("orientationchange", detect);

  // Tap-to-show tips: hover tips (title="...") never appear on a touch screen.
  let tip = null;
  const hide = () => { if (tip) { tip.remove(); tip = null; } };
  document.addEventListener("click", e => {
    hide();
    if (!root.classList.contains("touch")) return;
    const el = e.target.closest && e.target.closest("[title]");
    // controls and sortable headers keep their normal tap action, no tip
    if (!el || !el.title || el.closest("button,a,select,input,label,th")) return;
    tip = document.createElement("div");
    tip.className = "taptip";
    tip.textContent = el.title;
    document.body.appendChild(tip);
    const r = el.getBoundingClientRect(), w = tip.offsetWidth, h = tip.offsetHeight;
    const left = Math.max(8, Math.min(r.left + r.width / 2 - w / 2, window.innerWidth - w - 8));
    const top = r.bottom + 6 + h < window.innerHeight ? r.bottom + 6 : Math.max(8, r.top - h - 6);
    tip.style.left = left + "px";
    tip.style.top = top + "px";
  });
  window.addEventListener("scroll", hide, true);
})();
