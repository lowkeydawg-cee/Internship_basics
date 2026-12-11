// BackToIt CV dashboard: filtering, sorting, the deadline runway, the upload
// drop zone and live counts. Runs only in this browser and only on what the page
// already shows. It sends nothing anywhere: no fetch, no storage, no third parties.
// Without it the page still works through the server-side links.
"use strict";

(() => {
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  // ------------------------------------------------------------------ upload
  const zone = $(".dropzone");
  if (zone) {
    const input = $("input[type=file]", zone);
    const out = $(".dz-file", zone);
    const button = zone.closest("form").querySelector("button.primary");
    const maxBytes = Number(zone.dataset.maxBytes || 0);
    const allowed = (zone.dataset.accept || "").split(",").map((s) => s.trim().toLowerCase());
    const show = () => {
      const f = input.files && input.files[0];
      zone.classList.remove("bad", "ready");
      if (!f) { out.textContent = ""; button.disabled = false; return; }
      const ext = "." + f.name.split(".").pop().toLowerCase();
      const kb = Math.max(1, Math.round(f.size / 1024));
      if (allowed.length && !allowed.includes(ext)) {
        out.textContent = `${f.name} can't be read: use ${allowed.join(", ")}.`;
        zone.classList.add("bad"); button.disabled = true; return;
      }
      if (maxBytes && f.size > maxBytes) {
        out.textContent = `${f.name} is ${kb} KB, over the ${maxBytes / 1e6} MB limit.`;
        zone.classList.add("bad"); button.disabled = true; return;
      }
      out.textContent = `Ready: ${f.name} (${kb} KB). Select "Read my CV".`;
      zone.classList.add("ready"); button.disabled = false;
    };
    input.addEventListener("change", show);
    ["dragenter", "dragover"].forEach((ev) => zone.addEventListener(ev, (e) => {
      e.preventDefault(); zone.classList.add("over");
    }));
    ["dragleave", "drop"].forEach((ev) => zone.addEventListener(ev, () => zone.classList.remove("over")));
    zone.addEventListener("drop", (e) => {
      e.preventDefault();
      if (e.dataTransfer && e.dataTransfer.files.length) { input.files = e.dataTransfer.files; show(); }
    });
  }

  // ------------------------------------------------------------- skill count
  const skills = $("fieldset.skills");
  if (skills) {
    const count = $(".skill-count", skills);
    const update = () => {
      const boxes = $$("input[type=checkbox]", skills);
      const on = boxes.filter((b) => b.checked).length;
      count.textContent = boxes.length ? `${on} of ${boxes.length} selected` : "";
    };
    skills.addEventListener("change", update);
    update();
  }

  // ----------------------------------------------------------------- results
  const list = $("#result-list");
  const bar = $("#toolbar");
  if (!list || !bar) return;
  const cards = $$("article.result", list);
  cards.forEach((c) => {
    c.classList.remove("server-hidden");
    const box = $(".scorebox", c);
    if (box) box.style.setProperty("--score", c.dataset.score || "0");
  });
  bar.hidden = false;
  $$(".server-filters").forEach((el) => { el.hidden = true; });
  const empty = $("#empty-note");
  const countEl = $(".count", bar);
  const search = bar.elements.q;
  // Start from what the server rendered (?show=, ?scope=), not from whatever the
  // browser restored into the form on reload.
  const defaults = {
    q: "", sort: "rank", show: bar.dataset.show || "open", level: "", elig: "",
    intl: bar.dataset.intl === "yes",
  };
  let skillFilter = "";

  const state = () => ({
    q: search.value.trim().toLowerCase(),
    sort: bar.elements.sort.value,
    show: bar.elements.show.value,
    level: bar.elements.level.value,
    elig: bar.elements.elig.value,
    intl: bar.elements.intl.checked,
  });

  const matches = (c, s) => {
    const d = c.dataset;
    if (s.show === "open" && d.open !== "yes") return false;
    if (s.show === "closed" && d.open === "yes") return false;
    if (!s.intl && d.feed !== "yes") return false;
    if (s.level && d.level !== s.level) return false;
    if (s.elig && d.elig !== s.elig) return false;
    if (s.q && !d.search.includes(s.q)) return false;
    if (skillFilter && !d.search.includes(skillFilter.toLowerCase())) return false;
    return true;
  };

  const days = (c) => (c.dataset.days === "" ? Infinity : Number(c.dataset.days));
  const sorters = {
    rank: (a, b) => Number(a.dataset.rank) - Number(b.dataset.rank),
    deadline: (a, b) => {
      const da = days(a), db = days(b);
      const fa = da < 0 ? Infinity : da, fb = db < 0 ? Infinity : db;
      return fa - fb || Number(a.dataset.rank) - Number(b.dataset.rank);
    },
    score: (a, b) => Number(b.dataset.score) - Number(a.dataset.score)
      || Number(a.dataset.rank) - Number(b.dataset.rank),
  };

  const writeHash = (s) => {
    const p = new URLSearchParams();
    Object.entries(s).forEach(([k, v]) => { if (v !== defaults[k]) p.set(k, v === true ? "1" : v); });
    if (skillFilter) p.set("skill", skillFilter);
    const h = p.toString();
    history.replaceState(null, "", h ? `#results?${h}` : location.pathname + location.search);
  };

  const apply = (opts = {}) => {
    const s = state();
    const visible = cards.filter((c) => matches(c, s)).sort(sorters[s.sort] || sorters.rank);
    cards.forEach((c) => { c.hidden = true; });
    visible.forEach((c) => { c.hidden = false; list.appendChild(c); });
    const shown = visible.length;
    let text = `Showing ${shown} of ${cards.length} listings`;
    if (skillFilter) text += ` naming “${skillFilter}”`;
    countEl.textContent = text + ".";
    if (empty) empty.hidden = shown > 0;
    $$("button.skill-chip").forEach((b) => b.classList.toggle("active", b.dataset.skill === skillFilter));
    $$("[data-set]").forEach((b) => b.classList.toggle("active", isActive(b.dataset.set, s)));
    drawRunway();
    if (!opts.quiet) writeHash(s);
  };

  // data-set="level=verified&show=open": every pair must hold, and at least one must
  // differ from the defaults, for the control to show as active.
  const pairs = (spec) => spec.split("&").map((p) => p.split("="));
  const isActive = (spec, s) => {
    const ps = pairs(spec);
    return ps.every(([k, v]) => String(s[k]) === v) && ps.some(([k, v]) => v !== String(defaults[k]));
  };

  const setControl = (name, value) => {
    const el = bar.elements[name];
    if (!el) return;
    if (el instanceof RadioNodeList) {
      // Setting .value to "" does not tick the "Any" radio in every browser.
      Array.from(el).forEach((r) => { r.checked = r.value === String(value); });
    } else if (el.type === "checkbox") el.checked = value === true || value === "1" || value === "true";
    else el.value = value;
  };

  const reset = () => {
    Object.entries(defaults).forEach(([k, v]) => setControl(k, v));
    skillFilter = "";
  };

  bar.addEventListener("input", () => apply());
  bar.addEventListener("change", () => apply());
  bar.addEventListener("submit", (e) => e.preventDefault());
  bar.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-action]");
    if (!b) return;
    const act = b.dataset.action;
    if (act === "reset") { reset(); apply(); }
    if (act === "expand" || act === "collapse") {
      cards.filter((c) => !c.hidden).forEach((c) => { $("details", c).open = act === "expand"; });
    }
  });

  // Tiles and legend rows set one filter and bring the results into view.
  $$("[data-set]").forEach((b) => b.addEventListener("click", () => {
    const already = isActive(b.dataset.set, state());
    reset();
    if (!already) pairs(b.dataset.set).forEach(([k, v]) => setControl(k, v));
    apply();
    bar.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
  }));

  list.addEventListener("click", (e) => {
    const chip = e.target.closest("button.skill-chip");
    if (!chip) return;
    skillFilter = skillFilter === chip.dataset.skill ? "" : chip.dataset.skill;
    apply();
  });

  document.addEventListener("keydown", (e) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);
    if (e.key === "/" && !typing) { e.preventDefault(); search.focus(); }
    if (e.key === "Escape" && document.activeElement === search) { search.value = ""; apply(); }
  });

  // --------------------------------------------------------- deadline runway
  const runway = $("#runway");
  const track = runway && $(".runway-track", runway);
  function drawRunway() {
    if (!track) return;
    const open = cards.filter((c) => !c.hidden && c.dataset.open === "yes" && days(c) >= 0 && days(c) !== Infinity);
    track.textContent = "";
    if (!open.length) {
      $(".runway-next", runway).textContent = "No open listing in this view states a deadline.";
      runway.hidden = false;
      return;
    }
    const max = Math.max(...open.map(days));
    const span = max <= 30 ? 30 : max <= 60 ? 60 : max <= 90 ? 90 : Math.ceil(max / 30) * 30;
    $(".rs-mid", runway).textContent = `${span / 2} days`;
    $(".rs-end", runway).textContent = `${span} days`;
    const lanes = {};
    open.sort((a, b) => days(a) - days(b)).forEach((c) => {
      const d = days(c);
      const x = Math.min(100, (d / span) * 100);
      const bucket = Math.round(x / 4);
      const lane = (lanes[bucket] = (lanes[bucket] || 0) + 1) - 1;
      const dot = document.createElement("button");
      dot.type = "button";
      dot.className = `rw-dot d-${c.dataset.level}`;
      dot.setAttribute("role", "listitem");
      dot.style.setProperty("--x", x.toFixed(2));
      dot.style.setProperty("--lane", String(lane));
      const label = `${c.dataset.title}: ${d} day${d === 1 ? "" : "s"} left`;
      dot.setAttribute("aria-label", label);
      dot.title = label;
      const tip = document.createElement("span");
      tip.className = "rw-tip";
      tip.textContent = label;
      dot.appendChild(tip);
      dot.addEventListener("click", () => {
        $("details", c).open = true;
        c.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
        c.classList.remove("flash");
        void c.offsetWidth;
        c.classList.add("flash");
        $("a", c).focus({ preventScroll: true });
      });
      track.appendChild(dot);
    });
    track.style.setProperty("--lanes", String(Math.max(1, ...Object.values(lanes))));
    const soon = open[0];
    const d0 = days(soon);
    $(".runway-next", runway).textContent =
      `Next deadline: ${soon.dataset.title}, in ${d0} day${d0 === 1 ? "" : "s"}. ${open.length} open listing${open.length === 1 ? "" : "s"} with a known deadline.`;
    runway.hidden = false;
  }

  // Restore filters from the address (#results?level=verified&q=python).
  reset();
  const m = location.hash.match(/^#results\?(.*)$/);
  if (m) {
    const p = new URLSearchParams(m[1]);
    Object.keys(defaults).forEach((k) => { if (p.has(k)) setControl(k, p.get(k)); });
    skillFilter = p.get("skill") || "";
  }
  apply({ quiet: true });
})();
