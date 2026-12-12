// BackToIt look and light/dark switch. Loaded in <head> so the saved choice applies
// before the page paints (no flash). Same-origin script: no inline code, no eval.
// Choices are kept in this browser only (localStorage); nothing is sent anywhere.
(function () {
  "use strict";
  var root = document.documentElement;
  var LOOK = "backtoit:look";
  var MODE = "backtoit:mode";
  var LOOKS = ["glass", "classic"];
  var MODES = ["auto", "light", "dark"];

  function read(key, allowed, fallback) {
    try {
      var v = localStorage.getItem(key);
      return allowed.indexOf(v) >= 0 ? v : fallback;
    } catch (e) {
      return fallback;
    }
  }

  function paint(look, mode) {
    root.setAttribute("data-look", look);
    if (mode === "auto") root.removeAttribute("data-mode");
    else root.setAttribute("data-mode", mode);
  }

  var state = { look: read(LOOK, LOOKS, "glass"), mode: read(MODE, MODES, "auto") };
  paint(state.look, state.mode);

  function mark() {
    var buttons = document.querySelectorAll(".look-switch button");
    for (var i = 0; i < buttons.length; i++) {
      var b = buttons[i];
      var on = b.dataset.mode ? b.dataset.mode === state.mode : b.dataset.look === state.look;
      b.setAttribute("aria-pressed", on ? "true" : "false");
    }
  }

  // The new look spreads out in a circle from the tap, where the browser can.
  function change(next, ev) {
    var apply = function () {
      state = next;
      paint(state.look, state.mode);
      mark();
    };
    var still = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!document.startViewTransition || still) {
      apply();
      return;
    }
    var x = ev && ev.clientX ? ev.clientX : innerWidth / 2;
    var y = ev && ev.clientY ? ev.clientY : 0;
    var r = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
    var t = document.startViewTransition(apply);
    t.ready.then(function () {
      root.animate(
        { clipPath: ["circle(0px at " + x + "px " + y + "px)", "circle(" + r + "px at " + x + "px " + y + "px)"] },
        { duration: 560, easing: "cubic-bezier(0.2, 0.7, 0.2, 1)", pseudoElement: "::view-transition-new(root)" }
      );
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    mark();
    var buttons = document.querySelectorAll(".look-switch button");
    for (var i = 0; i < buttons.length; i++) {
      buttons[i].addEventListener("click", function (ev) {
        var b = ev.currentTarget;
        var next = { look: state.look, mode: state.mode };
        if (b.dataset.mode && MODES.indexOf(b.dataset.mode) >= 0) next.mode = b.dataset.mode;
        if (b.dataset.look && LOOKS.indexOf(b.dataset.look) >= 0) next.look = b.dataset.look;
        if (next.look === state.look && next.mode === state.mode) return;
        try {
          localStorage.setItem(LOOK, next.look);
          localStorage.setItem(MODE, next.mode);
        } catch (e) {}
        change(next, ev);
      });
    }
  });
})();
