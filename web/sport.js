(function () {
  const s = localStorage.getItem("fp.sport") === "nba" ? "nba" : "nfl";
  window.fpSport = s;
  document.documentElement.dataset.sport = s;
  const h1 = document.querySelector("header h1");
  if (!h1) return;
  const box = document.createElement("span");
  box.className = "sport";
  box.innerHTML = '<button data-s="nfl">NFL</button><button data-s="nba">NBA</button>';
  box.querySelectorAll("button").forEach(b => {
    if (b.dataset.s === s) b.className = "on";
    b.onclick = () => {
      if (b.dataset.s === s) return;
      localStorage.setItem("fp.sport", b.dataset.s);
      location.reload();
    };
  });
  h1.after(box);
})();
