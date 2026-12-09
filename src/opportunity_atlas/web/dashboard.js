// BackToIt dashboard: filtering, sorting, shortlist and CV drop zone.
// Runs only in this browser. It sends nothing anywhere: no fetch, no forms are
// submitted by script, and the shortlist is kept in this browser's localStorage.
// Page text is never inserted as HTML (textContent only).
(function () {
  "use strict";

  var STAR_KEY = "atlas.shortlist";

  function $(sel, root) { return (root || document).querySelector(sel); }
  function $all(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }

  // ---- CV drop zone ---------------------------------------------------------
  function setupDropzone() {
    var form = $("#cv-form");
    var zone = $("#dropzone");
    var input = $("#cv-file");
    var label = $("#dz-file");
    var submit = $("#cv-submit");
    if (!form || !zone || !input || !label) { return; }
    var maxBytes = parseInt(form.getAttribute("data-max-bytes") || "0", 10);
    var accept = (form.getAttribute("data-accept") || "").toLowerCase().split(",");

    function describe() {
      var f = input.files && input.files[0];
      zone.classList.remove("bad", "ready");
      if (!f) { label.textContent = ""; if (submit) { submit.disabled = false; } return; }
      var dot = f.name.lastIndexOf(".");
      var ext = dot >= 0 ? f.name.slice(dot).toLowerCase() : "";
      var kb = Math.max(1, Math.round(f.size / 1024));
      if (accept.indexOf(ext) < 0) {
        zone.classList.add("bad");
        label.textContent = f.name + " can't be read. Use " + accept.join(", ") + ".";
        if (submit) { submit.disabled = true; }
      } else if (maxBytes && f.size > maxBytes) {
        zone.classList.add("bad");
        label.textContent = f.name + " is " + kb + " KB, larger than the limit.";
        if (submit) { submit.disabled = true; }
      } else {
        zone.classList.add("ready");
        label.textContent = "Ready: " + f.name + " (" + kb + " KB). Press “Read my CV”.";
        if (submit) { submit.disabled = false; }
      }
    }

    ["dragenter", "dragover"].forEach(function (t) {
      zone.addEventListener(t, function (e) { e.preventDefault(); zone.classList.add("over"); });
    });
    ["dragleave", "dragend"].forEach(function (t) {
      zone.addEventListener(t, function () { zone.classList.remove("over"); });
    });
    zone.addEventListener("drop", function (e) {
      e.preventDefault();
      zone.classList.remove("over");
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
        input.files = e.dataTransfer.files;
        describe();
      }
    });
    input.addEventListener("change", describe);
  }

  // ---- Results: filters, sort, shortlist -----------------------------------
  function loadStars() {
    try {
      var v = JSON.parse(window.localStorage.getItem(STAR_KEY) || "[]");
      return Array.isArray(v) ? v.filter(function (x) { return typeof x === "string"; }) : [];
    } catch (e) { return []; }
  }
  function saveStars(list) {
    try { window.localStorage.setItem(STAR_KEY, JSON.stringify(list)); } catch (e) { /* private mode */ }
  }

  function setupResults() {
    var list = $("#result-list");
    var toolbar = $("#toolbar");
    if (!list || !toolbar) { return; }
    var cards = $all("article.result", list);
    var q = $("#q");
    var sort = $("#sort");
    var shown = $("#shown");
    var empty = $("#empty");
    var starCount = $("#star-count");
    var expand = $("#expand-all");
    var stars = loadStars();

    toolbar.hidden = false;
    var nojs = $("#nojs-filters");
    if (nojs) { nojs.hidden = true; }

    var state = { verif: {}, elig: {}, soon: false, starred: false, closed: false, intl: false };
    $all(".chip", toolbar).forEach(function (c) {
      var f = c.getAttribute("data-f");
      if ((f === "closed" || f === "intl") && c.getAttribute("aria-pressed") === "true") { state[f] = true; }
    });

    var VERIF_RANK = { verified: 0, partial: 1, conflict: 2, unknown: 3, closed: 4, rejected: 5 };

    function num(v, fallback) { var n = parseInt(v, 10); return isNaN(n) ? fallback : n; }
    function anyOn(obj) { for (var k in obj) { if (obj[k]) { return true; } } return false; }

    function matches(card) {
      var d = card.dataset;
      if (!state.closed && d.open !== "yes") { return false; }
      if (!state.intl && d.feed !== "yes") { return false; }
      if (anyOn(state.verif) && !state.verif[d.verif]) { return false; }
      if (anyOn(state.elig) && !state.elig[d.elig]) { return false; }
      if (state.soon) {
        var days = num(d.days, -1);
        if (days < 0 || days > 14) { return false; }
      }
      if (state.starred && stars.indexOf(d.id) < 0) { return false; }
      var text = (q && q.value || "").trim().toLowerCase();
      if (text) {
        var words = text.split(/\s+/);
        for (var i = 0; i < words.length; i++) {
          if (d.text.indexOf(words[i]) < 0) { return false; }
        }
      }
      return true;
    }

    function compare(a, b) {
      var x = a.dataset, y = b.dataset, mode = sort ? sort.value : "score";
      if (mode === "deadline") {
        var dx = num(x.days, 99999), dy = num(y.days, 99999);
        if (dx < 0) { dx = 100000 - dx; }
        if (dy < 0) { dy = 100000 - dy; }
        if (dx !== dy) { return dx - dy; }
      } else if (mode === "verified") {
        var vx = VERIF_RANK[x.verif] === undefined ? 9 : VERIF_RANK[x.verif];
        var vy = VERIF_RANK[y.verif] === undefined ? 9 : VERIF_RANK[y.verif];
        if (vx !== vy) { return vx - vy; }
        if (x.vpassed !== y.vpassed) { return num(y.vpassed, 0) - num(x.vpassed, 0); }
      } else if (mode === "title") {
        return x.text < y.text ? -1 : (x.text > y.text ? 1 : 0);
      }
      return num(y.score, 0) - num(x.score, 0) || (x.text < y.text ? -1 : 1);
    }

    function paintStars() {
      $all(".star", list).forEach(function (b) {
        var on = stars.indexOf(b.getAttribute("data-star")) >= 0;
        b.hidden = false;
        b.setAttribute("aria-pressed", on ? "true" : "false");
        b.textContent = on ? "★" : "☆";
        b.title = on ? "Remove from my shortlist" : "Add to my shortlist (kept on this computer only)";
      });
      if (starCount) { starCount.textContent = String(stars.length); }
    }

    function apply() {
      var visible = 0;
      cards.slice().sort(compare).forEach(function (card) {
        list.appendChild(card);
        var ok = matches(card);
        card.hidden = !ok;
        if (ok) { visible++; }
      });
      if (shown) { shown.textContent = "Showing " + visible + " of " + cards.length; }
      if (empty) { empty.hidden = visible > 0; }
      $all(".chip", toolbar).forEach(function (c) {
        var f = c.getAttribute("data-f"), v = c.getAttribute("data-v");
        var on = v ? !!state[f][v] : !!state[f];
        c.setAttribute("aria-pressed", on ? "true" : "false");
      });
      $all(".tile[data-tile]").forEach(function (t) {
        var k = t.getAttribute("data-tile"), on = false;
        if (k === "verified") { on = !!state.verif.verified && !state.closed; }
        if (k === "conflict") { on = !!state.verif.conflict; }
        if (k === "blocked") { on = !!state.elig.blocked; }
        if (k === "closed") { on = state.closed; }
        t.classList.toggle("active", on);
      });
    }

    function reset() {
      state.verif = {}; state.elig = {}; state.soon = false; state.starred = false;
      state.closed = false; state.intl = false;
      if (q) { q.value = ""; }
    }

    toolbar.addEventListener("click", function (e) {
      var c = e.target.closest ? e.target.closest(".chip") : null;
      if (!c) { return; }
      var f = c.getAttribute("data-f"), v = c.getAttribute("data-v");
      if (v) { state[f][v] = !state[f][v]; } else { state[f] = !state[f]; }
      apply();
    });
    if (q) { q.addEventListener("input", apply); }
    if (sort) { sort.addEventListener("change", apply); }
    var clear = $("#clear");
    if (clear) { clear.addEventListener("click", function () { reset(); apply(); }); }

    if (expand) {
      expand.addEventListener("click", function () {
        var open = expand.getAttribute("data-open") !== "yes";
        $all("details", list).forEach(function (d) { d.open = open; });
        expand.setAttribute("data-open", open ? "yes" : "no");
        expand.textContent = open ? "Collapse all reasoning" : "Expand all reasoning";
      });
    }

    list.addEventListener("click", function (e) {
      var b = e.target.closest ? e.target.closest(".star") : null;
      if (!b) { return; }
      var id = b.getAttribute("data-star"), i = stars.indexOf(id);
      if (i >= 0) { stars.splice(i, 1); } else { stars.push(id); }
      saveStars(stars);
      paintStars();
      apply();
    });

    $all(".tile[data-tile]").forEach(function (t) {
      t.addEventListener("click", function () {
        var k = t.getAttribute("data-tile");
        reset();
        if (k === "verified") { state.verif.verified = true; }
        if (k === "conflict") { state.verif.conflict = true; state.closed = true; state.intl = true; }
        if (k === "blocked") { state.elig.blocked = true; state.closed = true; state.intl = true; }
        if (k === "closed") { state.closed = true; state.intl = true; }
        apply();
        toolbar.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });

    // Deadline radar: jump to the listing, making sure it is visible, and flash it.
    $all("[data-jump]").forEach(function (a) {
      a.addEventListener("click", function (e) {
        var id = a.getAttribute("data-jump");
        var card = cards.filter(function (c) { return c.dataset.id === id; })[0];
        if (!card) { return; }
        e.preventDefault();
        if (!matches(card)) { reset(); state.intl = true; apply(); }
        card.scrollIntoView({ behavior: "smooth", block: "center" });
        card.classList.remove("flash");
        void card.offsetWidth;
        card.classList.add("flash");
        var det = card.querySelector("details");
        if (det) { det.open = true; }
      });
    });

    document.addEventListener("keydown", function (e) {
      var tag = (e.target && e.target.tagName) || "";
      if (e.key === "/" && q && tag !== "INPUT" && tag !== "TEXTAREA" && tag !== "SELECT") {
        e.preventDefault();
        q.focus();
      }
    });

    paintStars();
    apply();
  }

  document.addEventListener("DOMContentLoaded", function () {
    setupDropzone();
    setupResults();
  });
})();
