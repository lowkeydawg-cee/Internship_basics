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
    var FILTER_KEYS = ["q", "v", "e", "t", "new", "soon", "star", "closed", "intl", "sort"];

    toolbar.hidden = false;
    var nojs = $("#nojs-filters");
    if (nojs) { nojs.hidden = true; }

    var state = { verif: {}, elig: {}, kind: {}, fresh: false, soon: false, starred: false, closed: false, intl: false };
    $all(".chip", toolbar).forEach(function (c) {
      var f = c.getAttribute("data-f");
      if ((f === "closed" || f === "intl") && c.getAttribute("aria-pressed") === "true") { state[f] = true; }
    });

    // Filters live in the page address, so a filtered view can be bookmarked or shared
    // with yourself. Only filter names and words you typed go there; nothing is sent.
    function readURL() {
      var u = new URLSearchParams(window.location.search);
      if (u.has("q") && q) { q.value = u.get("q").slice(0, 100); }
      (u.get("v") || "").split(",").forEach(function (x) { if (x) { state.verif[x] = true; } });
      (u.get("e") || "").split(",").forEach(function (x) { if (x) { state.elig[x] = true; } });
      (u.get("t") || "").split(",").forEach(function (x) { if (x) { state.kind[x] = true; } });
      ["soon", "closed", "intl"].forEach(function (k) { if (u.get(k) === "1") { state[k] = true; } });
      if (u.get("star") === "1") { state.starred = true; }
      if (u.get("new") === "1") { state.fresh = true; }
      if (u.get("sort") && sort) {
        var want = u.get("sort");
        for (var i = 0; i < sort.options.length; i++) { if (sort.options[i].value === want) { sort.value = want; } }
      }
    }
    function writeURL() {
      var u = new URLSearchParams(window.location.search);
      FILTER_KEYS.forEach(function (k) { u.delete(k); });
      var text = (q && q.value || "").trim();
      if (text) { u.set("q", text); }
      var v = Object.keys(state.verif).filter(function (k) { return state.verif[k]; });
      var e = Object.keys(state.elig).filter(function (k) { return state.elig[k]; });
      if (v.length) { u.set("v", v.join(",")); }
      if (e.length) { u.set("e", e.join(",")); }
      var t = Object.keys(state.kind).filter(function (k) { return state.kind[k]; });
      if (t.length) { u.set("t", t.join(",")); }
      if (state.fresh) { u.set("new", "1"); }
      if (state.soon) { u.set("soon", "1"); }
      if (state.starred) { u.set("star", "1"); }
      if (state.closed) { u.set("closed", "1"); }
      if (state.intl) { u.set("intl", "1"); }
      if (sort && sort.value !== "score") { u.set("sort", sort.value); }
      var qs = u.toString();
      var url = window.location.pathname + (qs ? "?" + qs : "") + window.location.hash;
      try { window.history.replaceState(null, "", url); } catch (err) { /* ignore */ }
    }

    var VERIF_RANK = { verified: 0, partial: 1, conflict: 2, unknown: 3, closed: 4, rejected: 5 };

    function num(v, fallback) { var n = parseInt(v, 10); return isNaN(n) ? fallback : n; }
    function anyOn(obj) { for (var k in obj) { if (obj[k]) { return true; } } return false; }

    function matches(card) {
      var d = card.dataset;
      if (!state.closed && d.open !== "yes") { return false; }
      if (!state.intl && d.feed !== "yes") { return false; }
      if (anyOn(state.verif) && !state.verif[d.verif]) { return false; }
      if (anyOn(state.elig) && !state.elig[d.elig]) { return false; }
      if (anyOn(state.kind)) {
        // A card matches when any chosen type is its own type or its group.
        var kinds = (d.kinds || "").split(" ");
        if (!kinds.some(function (k) { return !!state.kind[k]; })) { return false; }
      }
      if (state.fresh && d.new !== "yes") { return false; }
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
      $all(".level-btn").forEach(function (b) {
        b.classList.toggle("active", !!state.verif[b.getAttribute("data-level")]);
      });
      writeURL();
    }

    function reset() {
      state.verif = {}; state.elig = {}; state.kind = {}; state.fresh = false; state.soon = false; state.starred = false;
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
        var wasActive = t.classList.contains("active");
        reset();
        if (wasActive) { apply(); return; }
        if (k === "verified") { state.verif.verified = true; }
        if (k === "conflict") { state.verif.conflict = true; state.closed = true; state.intl = true; }
        if (k === "blocked") { state.elig.blocked = true; state.closed = true; state.intl = true; }
        if (k === "closed") { state.closed = true; state.intl = true; }
        apply();
        toolbar.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });

    function jumpTo(card) {
      if (!matches(card)) { reset(); state.intl = true; state.closed = true; apply(); }
      card.scrollIntoView({ behavior: "smooth", block: "center" });
      card.classList.remove("flash");
      void card.offsetWidth;
      card.classList.add("flash");
      var det = card.querySelector("details");
      if (det) { det.open = true; }
    }
    function cardById(id) { return cards.filter(function (c) { return c.dataset.id === id; })[0]; }

    // Deadline radar: jump to the listing, making sure it is visible, and flash it.
    $all("[data-jump]").forEach(function (a) {
      a.addEventListener("click", function (e) {
        var card = cardById(a.getAttribute("data-jump"));
        if (!card) { return; }
        e.preventDefault();
        jumpTo(card);
      });
    });

    // Arriving from the Alerts screen with #r-<id>: show and flash that listing.
    if (location.hash.indexOf("#r-") === 0) {
      var target = cards.filter(function (c) { return "#" + c.id === location.hash; })[0];
      if (target) { jumpTo(target); }
    }

    // Deadlines ahead: one dot per open listing with a known deadline.
    var timeline = $("#timeline"), track = $("#tl-track");
    if (timeline && track) {
      var SPAN = 120, placed = [];
      $all(".tl-tick", track).forEach(function (t) {
        t.style.left = (num(t.getAttribute("data-at"), 0) / SPAN * 100) + "%";
      });
      cards.forEach(function (card) {
        var d = card.dataset, days = num(d.days, -1);
        if (d.open !== "yes" || days < 0) { return; }
        var x = Math.min(days, SPAN) / SPAN * 100, row = 0;
        while (placed.some(function (p) { return p.row === row && Math.abs(p.x - x) < 1.6; })) { row++; }
        placed.push({ x: x, row: row });
        var dot = document.createElement("button");
        dot.type = "button";
        dot.className = "tl-dot v-" + d.verif;
        dot.style.left = x + "%";
        dot.style.top = (8 + row * 16) + "px";
        var label = d.title + " · " + days + " days left";
        dot.title = label;
        dot.setAttribute("aria-label", label);
        dot.setAttribute("data-dot", d.id);
        dot.addEventListener("click", function () { jumpTo(card); });
        track.appendChild(dot);
      });
      var rows = placed.reduce(function (m, p) { return Math.max(m, p.row); }, 0);
      track.style.height = (40 + rows * 16) + "px";
      timeline.hidden = placed.length === 0;
    }

    // A skill on a result: show every listing that names it.
    list.addEventListener("click", function (e) {
      var chip = e.target.closest ? e.target.closest(".skill-chip") : null;
      if (!chip || !q) { return; }
      reset();
      q.value = chip.getAttribute("data-skill");
      apply();
      toolbar.scrollIntoView({ behavior: "smooth", block: "start" });
    });

    // "How verified" levels act as filters too.
    $all(".level-btn").forEach(function (b) {
      b.addEventListener("click", function () {
        var lvl = b.getAttribute("data-level"), was = !!state.verif[lvl];
        reset();
        if (!was) {
          state.verif[lvl] = true;
          if (lvl === "conflict") { state.closed = true; state.intl = true; }
        }
        apply();
        toolbar.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });

    // Round score dial (the plain meter stays for browsers without JavaScript).
    $all(".scorebox[data-dial]").forEach(function (box) {
      var v = Math.max(0, Math.min(100, num(box.getAttribute("data-dial"), 0)));
      box.style.setProperty("--p", String(v));
      box.classList.add("dial", v >= 70 ? "dial-ok" : (v >= 40 ? "dial-mid" : "dial-low"));
    });

    document.addEventListener("keydown", function (e) {
      var tag = (e.target && e.target.tagName) || "";
      if (e.key === "/" && q && tag !== "INPUT" && tag !== "TEXTAREA" && tag !== "SELECT") {
        e.preventDefault();
        q.focus();
      }
    });

    readURL();
    paintStars();
    apply();
  }

  function setupSkillPills() {
    var box = $("#skill-pills"), out = $("#skill-count");
    if (!box || !out) { return; }
    var inputs = $all("input[type=checkbox]", box);
    function count() {
      var n = 0;
      inputs.forEach(function (i) { i.parentNode.classList.toggle("on", i.checked); if (i.checked) { n++; } });
      out.textContent = n + " of " + inputs.length + " selected";
    }
    box.addEventListener("change", count);
    count();
  }

  document.addEventListener("DOMContentLoaded", function () {
    setupSkillPills();
    setupDropzone();
    setupResults();
  });
})();
