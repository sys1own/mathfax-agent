"use strict";
// Drives the real page against a server whose model calls are slow and mocked. Run by tests/test_ui_browser.py.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

const [base, projects] = process.argv.slice(2);
const shots = process.env.MATHFAX_UI_SHOTS;
const REQUEST = "Find an integer x whose square is 49.";
const PELL = JSON.stringify({
  spec_id: "pell", problem_class: "INTEGER_SYSTEM",
  symbols: [{ name: "x", sort: "Int" }, { name: "y", sort: "Int" }],
  constraints: [{ axiom_id: "a", expr: "x^2 - 61*y^2 == 1" }, { axiom_id: "b", expr: "y >= 1" },
    { axiom_id: "c", expr: "y <= 50" }],
  sanity_cases: [0, 1, 2].map((i) => ({ case_id: `c${i}`, expected_satisfies: false, assignment: { x: i + 2, y: i + 1 } })),
});

async function shot(page, name) {
  if (!shots) return;
  for (const [width, height] of [[1440, 900], [1280, 800]]) {
    await page.setViewportSize({ width, height });
    await page.screenshot({ path: path.join(shots, `${name}-${width}.png`) });
  }
  await page.setViewportSize({ width: 1440, height: 900 });
}
const text = (page, selector) => page.locator(selector).innerText();
const processing = (page) => page.locator("#deck").getAttribute("data-processing");
const logText = (page) => text(page, "#live-log-body");
const newest = (page) => page.evaluate(async () => (await (await fetch("/api/v1/projects")).json())[0].project_id);

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: shots ? 2 : 1 });
  const problems = [];
  const outside = [];
  page.on("pageerror", (error) => problems.push(`page error: ${error.message}`));
  page.on("console", (entry) => {
    if (entry.type() === "error" && !/status of 4(00|04|09|22)/.test(entry.text())) problems.push(entry.text());
  });
  page.on("request", (request) => {
    if (!request.url().startsWith(base) && !request.url().startsWith("blob:")) outside.push(request.url());
  });
  await page.goto(base);
  await page.waitForSelector("body[data-ready='true']");
  assert.equal(await processing(page), null, "an idle page has no glow");

  // Plan with Flash: an entry and the glow at once, then the server's lines and heartbeats
  await page.fill("#directive", REQUEST);
  await page.click("#plan-btn");
  await page.waitForFunction(() => document.querySelector("#live-log-body li"), null, { timeout: 1000 });
  assert.equal(await processing(page), "true");
  assert.match(await text(page, "#deck-phase"), /PLANNING WITH FLASH/);
  await page.waitForFunction(() => /in progress \(\d+s elapsed/.test(document.querySelector("#live-log-body").innerText),
    null, { timeout: 15000 });
  const halo = await page.evaluate(() => {
    const deck = document.querySelector("#deck").getBoundingClientRect();
    const box = document.querySelector("#workspace").getBoundingClientRect();
    return { left: deck.left - box.left, right: box.right - deck.right, top: deck.top - box.top,
      animation: getComputedStyle(document.querySelector("#deck")).animationName };
  });
  assert.equal(halo.animation, "mathfax-deck-pulse");
  assert.ok(halo.left >= 20 && halo.right >= 20 && halo.top >= 20, `the halo has no room: ${JSON.stringify(halo)}`);
  await shot(page, "planning");
  // an edit while the plan is in flight: the late card must not be approvable
  await page.fill("#directive", `${REQUEST} `);
  await page.waitForSelector("#review-card:not([hidden])", { timeout: 30000 });
  assert.equal(await page.locator("#approve-btn").isDisabled(), true, "a stale plan must not be approvable");
  assert.equal(await text(page, "#review-status"), "INVALIDATED");
  await page.waitForFunction(() => !document.querySelector("#deck").dataset.processing, null, { timeout: 10000 });

  // New project resets every composer field
  await page.selectOption("#task-mode", "REFUTATION_PROOF");
  await page.selectOption("#paradigm-hint", "ALGEBRAIC");
  await page.selectOption("#carrier-hint", "INTEGERS");
  await page.fill("#recon-max", "5");
  await page.fill("#budget", "0.9");
  await page.click("#new-project");
  const fields = await page.evaluate(() => ["directive", "task-mode", "top-mode", "paradigm-hint", "carrier-hint",
    "recon-max", "budget"].map((id) => document.getElementById(id).value));
  assert.deepEqual(fields, ["", "", "", "", "", "", "0.5"]);

  // plan, approve, and watch it finish
  await page.fill("#directive", REQUEST);
  await page.click("#plan-btn");
  await page.waitForSelector("#approve-btn:not([disabled])", { timeout: 30000 });
  await shot(page, "review");
  await page.click("#approve-btn");
  await page.waitForFunction(() => /Approved/.test(document.querySelector("#live-log-body").innerText), null,
    { timeout: 1000 });
  await page.waitForSelector("#verdict-banner.verdict-model", { timeout: 90000 });
  await page.waitForFunction(() => !document.querySelector("#deck").dataset.processing, null, { timeout: 10000 });
  assert.match(await logText(page), /INIT/);
  const certified = await newest(page);
  await page.waitForSelector("#dossier-content:not([hidden])");
  await shot(page, "certified");

  // a reload keeps the log, without duplicates
  const before = await page.locator("#live-log-body li").count();
  await page.reload();
  await page.waitForSelector("body[data-ready='true']");
  await page.waitForSelector("#verdict-banner.verdict-model");
  assert.equal(await page.locator("#live-log-body li").count(), before);

  // report text cannot stand in for a formula
  const rendered = await page.evaluate(() => {
    const box = document.createElement("div");
    window.MathfaxInspector.renderMarkdown(box, "literal \u27E6M0\u27E7 and \\(x^2\\) and `\u27E6M1\u27E7`");
    return { text: box.textContent, formulas: box.querySelectorAll(".katex").length };
  });
  assert.equal(rendered.formulas, 1);
  assert.ok(rendered.text.includes("\u27E6M0\u27E7") && rendered.text.includes("\u27E6M1\u27E7"));

  // a checkpoint, then Resume with an emptied budget
  await page.click("#new-project");
  await page.fill("#directive", PELL);
  await page.fill("#budget", "0");
  await page.click("#plan-btn");
  await page.waitForSelector("#approve-btn:not([disabled])", { timeout: 30000 });
  await page.click("#approve-btn");
  await page.waitForSelector("#resume-btn:not([hidden])", { timeout: 90000 });
  assert.equal(await processing(page), null, "a checkpoint does not glow");
  if (!(await page.locator("#budget").isVisible())) await page.click("#composer-toggle");
  await page.fill("#budget", "");
  await page.click("#resume-btn");
  assert.match(await text(page, "#verdict-note"), /Budget Cap must be zero or more/);

  // unknown project tag
  await page.fill("#command-input", "@project:nonexistent");
  await page.press("#command-input", "Enter");
  await page.waitForFunction(() => /NOT_FOUND/.test(document.querySelector("#command-output").innerText));

  // tamper with the certified workspace on disk: a crimson wall and nothing that looks certified
  fs.appendFileSync(path.join(projects, certified, "workspace", "MATH_DOSSIER.md"), "x");
  await page.goto(`${base}/#${certified}`);
  await page.reload();
  await page.waitForSelector("body[data-ready='true']");
  await page.waitForSelector("#verdict-banner.tamper-wall");
  await page.waitForTimeout(1000);
  assert.match(await text(page, "#verdict-title"), /TAMPERED . INTEGRITY HALT/);
  assert.doesNotMatch(await text(page, "#workspace"), /CERTIFIED_MODEL_FOUND|SEALED|CLAIM PROVED/);
  const colours = await page.evaluate(() => Array.from(document.querySelectorAll(
    ".verdict-model, .verdict-proof, .tcb-badge, .seal-banner:not(.bad), .audit-badge.ok, .cert-card, .cut-card"))
    .filter((node) => node.getClientRects().length).map((node) => node.className));
  assert.deepEqual(colours, [], "nothing certified may remain visible on a tampered project");
  assert.equal(await processing(page), null);
  await shot(page, "tampered");

  assert.deepEqual(outside, [], "no request may leave the server");
  assert.deepEqual(problems, []);
  await browser.close();
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
