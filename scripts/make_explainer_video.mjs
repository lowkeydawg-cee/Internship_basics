// Builds the BackToIt explainer video from the running local app.
//
//   uv run backtoit seed-demo && uv run backtoit serve      (in another terminal)
//   node scripts/make_explainer_video.mjs [out.mp4] [http://127.0.0.1:8765]
//   BITRATE=2500000 node scripts/make_explainer_video.mjs small.mp4   (smaller file)
//
// Drives the installed Google Chrome headless over the DevTools protocol (no extra
// packages): screenshots each part of the dashboard, then draws captions and
// highlights on a canvas and records it with the browser's own MediaRecorder.
// Nothing leaves this computer.
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const OUT = resolve(process.argv[2] || "backtoit-explainer.mp4");
const BASE = process.argv[3] || "http://127.0.0.1:8765";
const W = 1920, H = 1080, PORT = 9333;
// Pages are laid out at 1280x720 and captured at 1.5x, so text is large enough to read.
const CW = 1280, CH = 720, DSF = W / CW;
const CHROME = process.env.CHROME || "google-chrome";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function launch() {
  const dir = mkdtempSync(join(tmpdir(), "btit-chrome-"));
  const proc = spawn(CHROME, [
    "--headless=new", `--remote-debugging-port=${PORT}`, `--user-data-dir=${dir}`,
    `--window-size=${W},${H}`, "--hide-scrollbars", "--no-first-run", "--mute-audio",
    "--disable-extensions", "--force-device-scale-factor=1", "about:blank",
  ], { stdio: "ignore" });
  for (let i = 0; i < 50; i++) {
    try { await fetch(`http://127.0.0.1:${PORT}/json/version`); break; } catch { await sleep(200); }
  }
  return { proc, dir };
}

async function connect() {
  const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
  const page = targets.find((t) => t.type === "page");
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener("open", r, { once: true }));
  let id = 0;
  const pending = new Map();
  ws.addEventListener("message", (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.id && pending.has(msg.id)) {
      const { resolve: ok, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      msg.error ? reject(new Error(msg.error.message)) : ok(msg.result);
    }
  });
  const send = (method, params = {}) => new Promise((ok, reject) => {
    const n = ++id;
    pending.set(n, { resolve: ok, reject });
    ws.send(JSON.stringify({ id: n, method, params }));
  });
  const evaluate = async (expression) => {
    const r = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || "eval failed");
    return r.result.value;
  };
  return { ws, send, evaluate };
}

// Each scene: where to go, what to do there, what to highlight, and the words to show.
const scenes = [
  { title: true, secs: 6,
    caption: "BackToIt finds real internships and scholarships for students in Rwanda, and shows you why each one can be trusted." },
  { title: true, secs: 7, heading: "The problem",
    caption: "Opportunities are scattered across ministry, university and council websites. Deadlines hide inside PDFs. Some \"opportunities\" are scams that ask for fees." },
  { title: true, secs: 7, heading: "What we built",
    caption: "BackToIt reads a short list of official sources, keeps the exact words for every fact, checks them, and matches them to your CV. It never applies or sends anything for you." },
  { url: "/dashboard?show=open", secs: 7, top: "#upload", hl: ".dropzone",
    caption: "Step 1 · Drop your CV here. It is read on this computer only. Emails and phone numbers are removed first." },
  { url: "/dashboard?show=open", secs: 7, top: "#read", hl: "#read table",
    caption: "Step 2 · See what BackToIt found in your CV: each fact comes with the exact line it was read from." },
  { url: "/dashboard?show=open", secs: 7, top: "#read h3", hl: "fieldset.skills",
    caption: "Fix anything that is wrong, untick skills you don't have, then confirm. Nothing is used until you confirm." },
  { url: "/dashboard?show=open", secs: 8, top: "#results", hl: "#runway",
    caption: "Step 3 · Deadlines ahead. Each dot is an open opportunity: the further right, the more time you have. Green means fully verified." },
  { url: "/dashboard?show=open", secs: 6, top: "#results", hl: "#runway",
    act: `(() => { const d = document.querySelectorAll('.rw-dot'); const x = d[d.length - 1]; x.focus(); })()`,
    caption: "Point at a dot to see its name and days left. Click it to jump straight to that opportunity." },
  { url: "/dashboard?show=open", secs: 7, top: ".tiles", hl: ".tiles",
    caption: "These boxes count what matters, and each one is a button: click one to show only those opportunities." },
  { url: "/dashboard?show=open", secs: 7, top: ".tiles", hl: "#toolbar",
    act: `document.querySelector('.tile.ok').click()`,
    caption: "Clicked \"open and fully verified\": the list now shows only those. Search, sort and filter right here." },
  { url: "/dashboard?show=open", secs: 7, top: "#toolbar", hl: "#toolbar input[type=search]",
    act: `(() => { const q = document.querySelector('#toolbar input[name=q]'); q.value = 'mauritius'; q.dispatchEvent(new Event('input', { bubbles: true })); })()`,
    caption: "Type a name, an organisation or a skill. The list updates as you type." },
  { url: "/dashboard?show=open", secs: 9, top: "article.result:not([hidden])", hl: "article.result:not([hidden])",
    act: `(() => { const q = document.querySelector('#toolbar input[name=q]'); q.value = 'mauritius'; q.dispatchEvent(new Event('input', { bubbles: true })); document.querySelector('article.result:not([hidden]) details').open = true; })()`,
    caption: "Every result explains itself: a score out of 100, days left, whether a rule blocks you, and the reasons step by step, with quotes from the official source." },
  { url: "/dashboard?show=open", secs: 8, top: "#how-verified", hl: "#how-verified table",
    caption: "Step 4 · How verified is it? Verified means every check passed on the official source. Click a level to show only those results." },
  { url: "/review", secs: 9, top: "#source-health", hl: "#source-health table",
    caption: "Review listings · Source health shows whether each website was read correctly. If a site changes its design, BackToIt stops and closes nothing." },
  { title: true, secs: 8, heading: "You stay in control",
    caption: "BackToIt helps you find, check and decide. It never applies, emails or posts for you: you apply yourself on the official page." },
  { title: true, secs: 7, heading: "Open it",
    caption: "In the project folder run:  uv run backtoit serve   then open  127.0.0.1:8765/dashboard" },
];

async function capture(cdp) {
  await cdp.send("Emulation.setDeviceMetricsOverride", { width: CW, height: CH, deviceScaleFactor: DSF, mobile: false });
  await cdp.send("Page.enable");
  await cdp.send("Runtime.enable");
  const shots = [];
  for (const s of scenes) {
    if (s.title) { shots.push(null); continue; }
    await cdp.send("Page.navigate", { url: BASE + s.url });
    for (let i = 0; i < 50; i++) {
      await sleep(150);
      if ((await cdp.evaluate("document.readyState")) === "complete") break;
    }
    await sleep(400);
    if (s.act) { await cdp.evaluate(s.act); await sleep(300); }
    const rect = await cdp.evaluate(`(() => {
      const top = document.querySelector(${JSON.stringify(s.top)});
      if (top) window.scrollTo(0, top.getBoundingClientRect().top + window.scrollY - 24);
      const el = document.querySelector(${JSON.stringify(s.hl)});
      if (!el) return null;
      const r = el.getBoundingClientRect();
      const k = ${DSF};
      return { x: r.left * k, y: r.top * k, w: r.width * k, h: Math.min(r.height, ${CH} - r.top - 8) * k };
    })()`);
    await sleep(350);
    const png = await cdp.send("Page.captureScreenshot", { format: "jpeg", quality: 92 });
    shots.push({ data: png.data, rect });
    console.log(`captured ${s.url} ${s.hl}`);
  }
  return shots;
}

// Runs inside the browser: draws every scene on a canvas and records it.
const COMPOSER = String.raw`
const BITRATE = ${Number(process.env.BITRATE || 8_000_000)};
window.compose = async (scenes, W, H, fps) => {
  const c = document.createElement("canvas"); c.width = W; c.height = H;
  document.body.appendChild(c);
  const g = c.getContext("2d");
  const imgs = await Promise.all(scenes.map((s) => s.data ? new Promise((ok) => {
    const im = new Image(); im.onload = () => ok(im); im.src = "data:image/jpeg;base64," + s.data; }) : null));
  const types = ["video/mp4;codecs=avc1.640028", "video/mp4;codecs=avc1.42E01E", "video/mp4", "video/webm;codecs=vp9", "video/webm"];
  const mime = types.find((t) => MediaRecorder.isTypeSupported(t));
  const rec = new MediaRecorder(c.captureStream(fps), { mimeType: mime, videoBitsPerSecond: BITRATE });
  const chunks = []; rec.ondataavailable = (e) => e.data.size && chunks.push(e.data);
  const FOREST = "#1d4d38", PAPER = "#f3f6f2", OCHRE = "#e0a63a";
  const wrap = (text, max, font) => { g.font = font; const words = text.split(" "); const lines = []; let line = "";
    for (const w of words) { const t = line ? line + " " + w : w; if (g.measureText(t).width > max && line) { lines.push(line); line = w; } else line = t; }
    if (line) lines.push(line); return lines; };
  const ease = (t) => t < 0 ? 0 : t > 1 ? 1 : t * t * (3 - 2 * t);
  const total = scenes.reduce((a, s) => a + s.secs, 0);
  const brand = (alpha) => { g.globalAlpha = alpha; g.fillStyle = FOREST; g.fillRect(0, 0, W, 64);
    g.fillStyle = "#fff"; g.font = "600 30px Charter, Georgia, serif"; g.fillText("BackToIt", 40, 43);
    g.font = "20px system-ui, sans-serif"; g.fillStyle = "#cfe3d6"; g.fillText("explainer", 190, 42); g.globalAlpha = 1; };
  function frame(t) {
    let acc = 0, i = 0; while (i < scenes.length - 1 && t >= acc + scenes[i].secs) { acc += scenes[i].secs; i++; }
    const s = scenes[i], local = t - acc, p = local / s.secs;
    const fadeIn = ease(local / 0.5), fadeOut = 1 - ease((local - (s.secs - 0.4)) / 0.4);
    const a = Math.min(fadeIn, fadeOut);
    g.globalAlpha = 1; g.fillStyle = "#0f2a1f"; g.fillRect(0, 0, W, H);
    if (!s.data) {
      g.globalAlpha = a; g.fillStyle = FOREST; g.fillRect(0, 0, W, H);
      g.fillStyle = "rgba(255,255,255,.06)"; for (let k = 0; k < 6; k++) { g.beginPath(); g.arc(W * (0.15 + k * 0.15), H * 0.82, 90 + k * 30, 0, Math.PI, true); g.fill(); }
      g.fillStyle = "#fff"; g.font = "700 112px Charter, Georgia, serif"; g.textAlign = "center";
      g.fillText(s.heading || "BackToIt", W / 2, H * 0.36 + (1 - fadeIn) * 20);
      g.fillStyle = OCHRE; g.fillRect(W / 2 - 60, H * 0.36 + 34, 120, 6);
      const lines = wrap(s.caption, 1300, "400 46px system-ui, sans-serif");
      g.fillStyle = "#e8f1eb"; g.font = "400 46px system-ui, sans-serif";
      lines.forEach((l, k) => g.fillText(l, W / 2, H * 0.36 + 130 + k * 64));
      g.textAlign = "left"; g.globalAlpha = 1; return;
    }
    const im = imgs[i], r = s.rect;
    const z = 1 + 0.035 * ease(p);
    const cx = r ? r.x + r.w / 2 : W / 2, cy = r ? r.y + r.h / 2 : H / 2;
    g.save(); g.globalAlpha = a;
    g.translate(cx, cy); g.scale(z, z); g.translate(-cx, -cy);
    g.drawImage(im, 0, 0, W, H);
    if (r) {
      const show = ease((local - 0.6) / 0.6);
      g.fillStyle = "rgba(15, 30, 22," + (0.45 * show) + ")";
      g.beginPath(); g.rect(0, 0, W, H);
      const pad = 10; g.roundRect(r.x - pad, r.y - pad, r.w + pad * 2, r.h + pad * 2, 14);
      g.fill("evenodd");
      g.lineWidth = 6; g.strokeStyle = "rgba(224,166,58," + show + ")";
      g.beginPath(); g.roundRect(r.x - pad, r.y - pad, r.w + pad * 2, r.h + pad * 2, 14); g.stroke();
    }
    g.restore();
    brand(a);
    const lines = wrap(s.caption, W - 260, "500 40px system-ui, sans-serif");
    const bh = 56 * lines.length + 50, by = H - bh - 40;
    g.globalAlpha = a; g.fillStyle = "rgba(17, 40, 29, .92)";
    g.beginPath(); g.roundRect(80, by, W - 160, bh, 18); g.fill();
    g.fillStyle = OCHRE; g.fillRect(80, by, 10, bh);
    g.fillStyle = "#fff"; g.font = "500 40px system-ui, sans-serif";
    lines.forEach((l, k) => g.fillText(l, 130, by + 64 + k * 56));
    g.fillStyle = "rgba(255,255,255,.35)"; g.fillRect(80, H - 22, (W - 160) * (t / total), 6);
    g.globalAlpha = 1;
  }
  rec.start(1000);
  const start = performance.now();
  await new Promise((done) => {
    const tick = () => { const t = (performance.now() - start) / 1000; frame(Math.min(t, total - 0.001));
      if (t < total) setTimeout(tick, 1000 / fps); else done(); };
    tick();
  });
  await new Promise((ok) => { rec.onstop = ok; rec.stop(); });
  const blob = new Blob(chunks, { type: mime });
  const buf = new Uint8Array(await blob.arrayBuffer());
  let bin = ""; for (let k = 0; k < buf.length; k += 0x8000) bin += String.fromCharCode.apply(null, buf.subarray(k, k + 0x8000));
  return { mime, b64: btoa(bin) };
};`;

async function main() {
  const { proc, dir } = await launch();
  try {
    const cdp = await connect();
    const shots = await capture(cdp);
    await cdp.send("Emulation.setDeviceMetricsOverride", { width: W, height: H, deviceScaleFactor: 1, mobile: false });
    await cdp.send("Page.navigate", { url: "about:blank" });
    await sleep(500);
    await cdp.evaluate(COMPOSER);
    await cdp.evaluate("window.S = []");
    for (let i = 0; i < scenes.length; i++) {
      const s = scenes[i], shot = shots[i];
      await cdp.evaluate(`window.S.push(${JSON.stringify({
        secs: s.secs, caption: s.caption, heading: s.heading || null,
        data: shot ? shot.data : null, rect: shot ? shot.rect : null,
      })})`);
    }
    const total = scenes.reduce((a, s) => a + s.secs, 0);
    console.log(`recording ${total} s of video in real time...`);
    const { mime, b64 } = await cdp.evaluate(`window.compose(window.S, ${W}, ${H}, 30)`);
    const out = mime.startsWith("video/webm") ? OUT.replace(/\.mp4$/, ".webm") : OUT;
    writeFileSync(out, Buffer.from(b64, "base64"));
    console.log(`wrote ${out} (${mime}, ${(b64.length * 0.75 / 1e6).toFixed(1)} MB)`);
    cdp.ws.close();
  } finally {
    proc.kill();
    await sleep(300);
    rmSync(dir, { recursive: true, force: true });
  }
}

main().catch((e) => { console.error(e); process.exit(1); });
