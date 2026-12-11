// Browser check for the interactive dashboard. Drives a real Chromium through the
// whole flow and fails loudly if any interaction does not work.
//
//   uv run backtoit seed-demo && uv run backtoit serve --port 8799 &
//   node scripts/ui_check.mjs http://127.0.0.1:8799 demo/cv/demo_cv.txt
//
// Needs Node and Playwright (npm i -D playwright). Uses a throwaway browser profile.
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { chromium } = require("playwright");

const base = process.argv[2] || "http://127.0.0.1:8799";
const cvPath = process.argv[3] || "demo/cv/demo_cv.txt";
let failures = 0;
function check(ok, what) {
  console.log(`${ok ? "PASS" : "FAIL"}  ${what}`);
  if (!ok) failures++;
}

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
const problems = [];
page.on("console", (m) => { if (m.type() === "error") problems.push(m.text()); });
page.on("pageerror", (e) => problems.push(String(e)));

await page.goto(`${base}/dashboard`);

// 1. Drop zone: a wrong file type is refused before anything is sent.
await page.evaluate(() => {
  const dt = new DataTransfer();
  dt.items.add(new File(["MZ"], "virus.exe", { type: "application/octet-stream" }));
  const zone = document.querySelector("#dropzone");
  zone.dispatchEvent(new DragEvent("drop", { dataTransfer: dt, bubbles: true, cancelable: true }));
});
check(await page.locator("#cv-submit").isDisabled(), "drop zone refuses a .exe file and disables the button");
check((await page.textContent("#dz-file")).includes("can't be read"), "drop zone explains why the file was refused");

// A real CV dropped onto the zone is accepted.
await page.evaluate(() => {
  const dt = new DataTransfer();
  dt.items.add(new File(["EDUCATION\nBSc Computer Science 2028"], "my_cv.txt", { type: "text/plain" }));
  document.querySelector("#dropzone").dispatchEvent(new DragEvent("drop", { dataTransfer: dt, bubbles: true, cancelable: true }));
});
check((await page.textContent("#dz-file")).startsWith("Ready: my_cv.txt"), "drag-and-drop accepts a .txt CV and shows its name");

// 2. Upload the demo CV and confirm the suggested profile.
await page.setInputFiles("#cv-file", cvPath);
await Promise.all([page.waitForNavigation(), page.click("#cv-submit")]);
check(await page.locator("#read").isVisible(), "CV was read and 'What BackToIt read' is shown");
const pillText = await page.textContent("#skill-count");
const firstPill = page.locator("#skill-pills .pill").first();
await firstPill.click();
const pillText2 = await page.textContent("#skill-count");
check(/\d+ of \d+ selected/.test(pillText) && pillText !== pillText2, `skill pills toggle and the count updates (${pillText} -> ${pillText2})`);
await firstPill.click();
await Promise.all([page.waitForNavigation(), page.click("form.profile button.primary")]);
check(await page.locator("#toolbar").isVisible(), "results toolbar appears (JavaScript is running under the CSP)");
check(!(await page.locator("#nojs-filters").isVisible()), "plain no-JavaScript links are replaced by the toolbar");

const shownCount = async () => Number((await page.textContent("#shown")).match(/Showing (\d+)/)[1]);
const visibleCards = () => page.locator("article.result:not([hidden])");
let start = await shownCount();
check(start > 0 && start === (await visibleCards().count()), `counter matches visible results (${start})`);

// 3. Live search.
await page.fill("#q", "scholarship");
const afterSearch = await shownCount();
const titles = await visibleCards().evaluateAll((els) => els.map((e) => e.dataset.text));
check(afterSearch > 0 && afterSearch < start && titles.every((t) => t.includes("scholarship")), `search narrows to ${afterSearch} matching results`);
await page.fill("#q", "zzzz-no-such-thing");
check(await page.locator("#empty").isVisible(), "an impossible search shows the empty-state message");
await page.click("#clear");
check((await shownCount()) === start, "Clear filters restores every result");

// 4. Filter chips.
await page.click('.chip[data-f="verif"][data-v="verified"]');
const verifs = await visibleCards().evaluateAll((els) => els.map((e) => e.dataset.verif));
check(verifs.length > 0 && verifs.every((v) => v === "verified"), `'Verified' chip shows only verified results (${verifs.length})`);
check((await page.getAttribute('.chip[data-f="verif"][data-v="verified"]', "aria-pressed")) === "true", "chip shows it is switched on");
await page.click("#clear");
await page.click('.chip[data-f="closed"]');
check((await shownCount()) > start, "'Include closed' adds closed and expired results");
await page.click("#clear");

// 5. Sorting.
await page.selectOption("#sort", "deadline");
const days = await visibleCards().evaluateAll((els) => els.map((e) => (e.dataset.days === "" ? 99999 : Number(e.dataset.days))));
check(days.every((d, i) => i === 0 || days[i - 1] <= d), "sort by deadline puts the soonest first");
await page.selectOption("#sort", "score");
const scores = await visibleCards().evaluateAll((els) => els.map((e) => Number(e.dataset.score)));
check(scores.every((s, i) => i === 0 || scores[i - 1] >= s), "sort by best match puts the highest score first");

// 6. Shortlist survives a reload.
const firstId = await visibleCards().first().getAttribute("data-id");
await visibleCards().first().locator(".star").click();
check((await page.textContent("#star-count")) === "1", "starring a result adds it to My shortlist");
await page.reload();
check((await page.textContent("#star-count")) === "1", "shortlist is still there after reloading the page");
await page.click('.chip[data-f="starred"]');
const starred = await visibleCards().evaluateAll((els) => els.map((e) => e.dataset.id));
check(starred.length === 1 && starred[0] === firstId, "'My shortlist' chip shows only the starred result");
await page.click("#clear");

// 7. Summary tiles act as filters.
await page.click('.tile[data-tile="closed"]');
check((await shownCount()) > start, "clicking the 'closed' tile reveals closed listings");
check(await page.locator('.tile[data-tile="closed"].active').count() === 1, "the clicked tile is highlighted");
await page.click("#clear");

// 8. Deadline radar jumps to the listing and opens its reasoning.
const jump = page.locator("#radar [data-jump]").first();
const target = await jump.getAttribute("data-jump");
await jump.click();
await page.waitForTimeout(300);
const card = page.locator(`article.result[data-id="${target}"]`);
check(await card.isVisible(), "deadline radar scrolls to the listing");
check(await card.evaluate((e) => e.classList.contains("flash") && e.querySelector("details").open), "the listing flashes and its reasoning opens");

// 9. Expand all and the '/' shortcut.
await page.click("#expand-all");
const closedDetails = await visibleCards().evaluateAll((els) => els.filter((e) => !e.querySelector("details").open).length);
check(closedDetails === 0, "'Expand all reasoning' opens every result");
await page.click("h2");
await page.keyboard.press("/");
check(await page.evaluate(() => document.activeElement && document.activeElement.id === "q"), "pressing / jumps to the search box");

// 10. Deadlines-ahead timeline.
const dots = page.locator("#timeline .tl-dot");
check(await page.locator("#timeline").isVisible() && (await dots.count()) > 0, `timeline shows ${await dots.count()} deadline dots`);
const dotId = await dots.last().getAttribute("data-dot");
check((await dots.last().getAttribute("title")).includes("days left"), "pointing at a dot shows its name and days left");
await dots.last().click();
await page.waitForTimeout(300);
const dotCard = page.locator(`article.result[data-id="${dotId}"]`);
check(await dotCard.evaluate((e) => !e.hidden && e.classList.contains("flash")), "clicking a dot jumps to that listing");

// 11. Demo listings are hidden by default and can be shown; skill chips (the demo
// listings name the demo CV's skills, so they are shown for this check).
check((await page.textContent(".demo-bar")).includes("hidden"), "fictional demo listings are hidden by default");
check(await page.locator('.chip[data-f="fresh"]').count() === 1, "a 'New since your last visit' filter is offered");
await page.goto(`${base}/dashboard?demo=1`);
check((await page.textContent(".demo-bar")).includes("Showing fictional demo"), "'Show the demo' brings the demo listings back, clearly labelled");
start = await shownCount();
const chip = page.locator("article.result:not([hidden]) .skill-chip").first();
if (await chip.count()) {
  const skill = await chip.getAttribute("data-skill");
  await chip.click();
  const texts = await visibleCards().evaluateAll((els) => els.map((e) => e.dataset.text));
  check((await page.inputValue("#q")) === skill && texts.length > 0 && texts.every((t) => skill.split(" ").every((w) => t.includes(w))), `clicking the '${skill}' chip shows every listing that names it (${texts.length})`);
} else {
  check(false, "a result shows a clickable skill chip");
}

// 12. Filters are kept in the address and survive a reload.
await page.click("#clear");
await page.click('.chip[data-f="elig"][data-v="eligible"]');
await page.selectOption("#sort", "deadline");
const before = await shownCount();
check(page.url().includes("e=eligible") && page.url().includes("sort=deadline"), "filters are written into the page address");
await page.reload();
check((await page.getAttribute('.chip[data-f="elig"][data-v="eligible"]', "aria-pressed")) === "true" && (await page.inputValue("#sort")) === "deadline" && (await shownCount()) === before, "a reload (or bookmark) brings the same filtered view back");
await page.click("#clear");
await page.selectOption("#sort", "score");
check(!page.url().includes("e=") && !page.url().includes("sort="), "Clear filters also cleans the address");

// 13. 'How verified' levels filter the list.
await page.click('.level-btn[data-level="partial"]');
const lv = await visibleCards().evaluateAll((els) => els.map((e) => e.dataset.verif));
check(lv.length > 0 && lv.every((v) => v === "partial"), `clicking 'Partly verified' shows only those results (${lv.length})`);
await page.click('.level-btn[data-level="partial"]');
check((await shownCount()) === start, "clicking it again clears the filter");

// 13b. "What kind?" separates academic from professional internships.
const kinds = ["academic", "professional"];
for (const k of kinds) {
  const chip = page.locator(`.chip[data-f="type"][data-v="${k}"]`);
  if (await chip.count() === 0) { check(false, `a '${k}' type chip is offered`); continue; }
  await chip.click();
  const ts = await visibleCards().evaluateAll((els) => els.map((e) => e.dataset.type));
  check(ts.length > 0 && ts.every((t) => t === k) && page.url().includes(`t=${k}`), `'${k}' shows only ${k} internships (${ts.length}) and is kept in the address`);
  await chip.click();
}
check((await shownCount()) === start, "turning the type filter off shows everything again");

// 14. Round score dial.
check(await page.locator(".scorebox.dial").count() === (await page.locator(".scorebox").count()), "every result shows a round score dial");

// 15. Tiles toggle off on a second click.
await page.click('.tile[data-tile="verified"]');
const vcount = await shownCount();
await page.click('.tile[data-tile="verified"]');
check(vcount < start && (await shownCount()) === start, "clicking a count box again clears its filter");

check(problems.length === 0, `no JavaScript errors or CSP violations${problems.length ? ": " + problems.join(" | ") : ""}`);
await browser.close();
console.log(failures ? `\n${failures} check(s) failed` : "\nAll dashboard interactions work.");
process.exit(failures ? 1 : 0);
