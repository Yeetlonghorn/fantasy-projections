// Shared quiz widget. Markup:
//  Multiple choice: <div class="q" data-type="mc" data-answer="1" data-why="..."><p class="prompt">..</p>
//                    <button class="opt">..</button>... </div>   (data-answer = 0-based index of the right option)
//  Numeric:         <div class="q" data-type="num" data-answer="40" data-tol="0.5" data-why="..."><p class="prompt">..</p></div>
// Feedback is immediate; a wrong numeric answer can be retried, the explanation shows once right (or after 3 tries).
(function () {
  function fb(q) { var d = q.querySelector(".fb"); if (!d) { d = document.createElement("div"); d.className = "fb"; q.appendChild(d); } return d; }
  document.querySelectorAll(".q").forEach(function (q) {
    var why = q.dataset.why || "";
    if (q.dataset.type === "mc") {
      var opts = q.querySelectorAll("button.opt"), ans = +q.dataset.answer;
      opts.forEach(function (b, i) {
        b.addEventListener("click", function () {
          if (q.dataset.done) return;
          var d = fb(q);
          if (i === ans) { b.classList.add("right"); d.className = "fb right"; d.textContent = "Right. " + why; q.dataset.done = 1; }
          else { b.classList.add("wrong"); d.className = "fb wrong"; d.textContent = "Not that one. Try again."; }
        });
      });
    } else if (q.dataset.type === "num") {
      var row = document.createElement("div"), inp = document.createElement("input"), btn = document.createElement("button");
      inp.type = "text"; inp.inputMode = "decimal"; inp.placeholder = "minutes"; btn.className = "check"; btn.textContent = "Check";
      row.appendChild(inp); row.appendChild(btn); q.appendChild(row);
      var tries = 0, target = +q.dataset.answer, tol = +(q.dataset.tol || 0.5);
      function check() {
        var v = parseFloat(inp.value), d = fb(q); tries++;
        if (isNaN(v)) { d.className = "fb wrong"; d.textContent = "Type a number."; return; }
        if (Math.abs(v - target) <= tol) { d.className = "fb right"; d.textContent = "Right: " + target + ". " + why; }
        else if (tries >= 3) { d.className = "fb wrong"; d.textContent = "The answer is " + target + ". " + why; }
        else { d.className = "fb wrong"; d.textContent = (v > target ? "Too high." : "Too low.") + " Try again."; }
      }
      btn.addEventListener("click", check); inp.addEventListener("keydown", function (e) { if (e.key === "Enter") check(); });
    }
  });
})();
