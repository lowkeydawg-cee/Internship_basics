/* Light, dark or automatic theme. Runs before the page paints so there is no flash.
   The choice stays in this browser only (localStorage); nothing is sent anywhere. */
(function () {
  "use strict";
  var KEY = "backtoit-theme";
  var root = document.documentElement;
  function read() {
    try { var v = localStorage.getItem(KEY); return v === "light" || v === "dark" ? v : "auto"; }
    catch (e) { return "auto"; }
  }
  function apply(choice) {
    if (choice === "auto") { root.removeAttribute("data-theme"); } else { root.setAttribute("data-theme", choice); }
  }
  apply(read());

  document.addEventListener("DOMContentLoaded", function () {
    var box = document.getElementById("theme-switch");
    if (!box) { return; }
    var buttons = Array.prototype.slice.call(box.querySelectorAll("button[data-theme-choice]"));
    function paint(choice) {
      buttons.forEach(function (b) {
        b.setAttribute("aria-pressed", b.getAttribute("data-theme-choice") === choice ? "true" : "false");
      });
    }
    buttons.forEach(function (b) {
      b.addEventListener("click", function () {
        var choice = b.getAttribute("data-theme-choice");
        try { if (choice === "auto") { localStorage.removeItem(KEY); } else { localStorage.setItem(KEY, choice); } }
        catch (e) { /* private mode: the choice lasts for this page only */ }
        apply(choice);
        paint(choice);
      });
    });
    paint(read());
    box.classList.add("ready");
  });
})();
