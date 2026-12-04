"use strict";

const assert = require("node:assert/strict");
const { execFileSync, spawn } = require("node:child_process");
const { createHash } = require("node:crypto");
const { mkdtemp, readFile, realpath, rm, writeFile } = require("node:fs/promises");
const { tmpdir } = require("node:os");
const { join, resolve } = require("node:path");
const { chromium } = require(process.env.KB_PLAYWRIGHT_MODULE || "playwright");

const root = resolve(__dirname, "..");
const showbox = "https://v2202608211799501333.goodsrv.de/showbox/v1/";
const live = process.env.KB_SHOWBOX_LIVE === "1";

function fixtureCampaign(app, seite, name = app + "-" + seite) {
  return { app, seite, kampagne: name, version: "1.0", format: 1, dauer_ms: 15_000,
    ebenen: [{ typ: "text", text: app + " " + seite }, null, null], medien: {} };
}

async function startConsole(directory) {
  const python = process.env.KB_CONSOLE_TEST_PYTHON || "python3";
  const child = spawn(python, [join(root, "tests/console_fixture_server.py"), directory], {
    env: { ...process.env, PYTHONPATH: join(root, "src") }, stdio: ["ignore", "ignore", "inherit"],
  });
  const result = () => readFile(join(directory, "fixture.json"), "utf8").then(JSON.parse);
  for (let tries = 0; tries < 150 && child.exitCode === null; tries += 1) {
    try { return { child, fixture: await result() }; }
    catch (error) {
      if (error.code !== "ENOENT") throw error;
      await new Promise(resolve => setTimeout(resolve, 50));
    }
  }
  child.kill();
  throw new Error("The isolated approval console did not start");
}

async function representativeSelection(page, rail, app) {
  await page.locator(rail + ' [role="tab"]').nth(1).click();
  const player = page.locator(rail + " .showbox[data-showbox-app=" + app + "]");
  await player.waitFor({ state: "visible" });
  await page.waitForFunction(([selector, product]) =>
    document.querySelector(selector + " .showbox[data-showbox-app=" + product + "]")?.dataset.showboxState === "ready",
  [rail, app]);
  assert.equal(await player.getByRole("button").count(), 4);
  return player.evaluate(element => ({
    side: element.dataset.showboxSeite, version: element.dataset.showboxVersion,
    campaign: element.dataset.showboxCampaign, publication: Number(element.dataset.showboxPublication),
  }));
}

async function run() {
  const directory = await mkdtemp(join(await realpath(tmpdir()), "family-showbox-browser-"));
  const { child, fixture } = await startConsole(directory);
  const browser = await chromium.launch();
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: "reduce" });
    if (!live) await context.route(showbox + "**", async route => {
      const [app, seite, relative] = route.request().url().slice(showbox.length).split("/", 3);
      const project = fixtureCampaign(app, seite);
      const content = JSON.stringify(project);
      const contentType = "application/json";
      const headers = { "Access-Control-Allow-Origin": "*" };
      if (relative === "current.json") {
        await route.fulfill({ contentType, headers, json: { ...project, paket: "pakete/" + project.kampagne + "/1.0/",
          veroeffentlichung: 1, sha256: createHash("sha256").update(content).digest("hex") } });
      } else {
        await route.fulfill({ contentType, headers, body: content });
      }
    });
    const newSession = await context.request.post(fixture.url + "/login", {
      headers: { Origin: fixture.url }, form: { ticket: fixture.ticket },
    });
    assert.ok(newSession.ok());
    const session = (await newSession.text()).match(/data-session="([^"]+)"/)[1];
    await context.addInitScript(value => localStorage.setItem("kirabridge.session", value), session);
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.goto(fixture.url);
    const normal = [];
    for (const rail of ["#process-panel", "#details-panel"]) normal.push(await representativeSelection(page, rail, "kirabridge"));
    assert.deepEqual(await page.locator("#process-panel,#details-panel").evaluateAll(items =>
      items.map(item => item.offsetWidth)), [256, 256]);
    await page.locator('[data-go="settings"]:visible').first().click();
    await page.locator('#family-showbox-settings input').nth(1).uncheck();
    assert.ok(await page.locator("#details-panel .family-showbox-tabs").isHidden());
    assert.ok(await page.locator("#details-panel [data-family-showbox-regular]").isVisible());
    await page.locator('#family-showbox-settings input').nth(1).check();
    assert.equal(await page.locator("#details-panel [role=tab]").first().getAttribute("aria-selected"), "true");

    await page.locator('[data-view="kiros"]').click();
    assert.ok(await page.locator("#kiros").isVisible());
    assert.match(page.url(), /workspace=kiros/);
    const kirOS = [];
    for (const rail of ["#process-panel", "#details-panel"]) kirOS.push(await representativeSelection(page, rail, "kiros"));

    const left = page.locator("#process-panel");
    await left.locator(".family-showbox-management summary").click();
    assert.equal(await left.locator("select").last().inputValue(), "");
    const personal = fixtureCampaign("kiros", "links", "personal");
    await writeFile(join(directory, "projekt.json"), JSON.stringify(personal));
    execFileSync("zip", ["-q", "private.zip", "projekt.json"], { cwd: directory });
    await left.locator('input[type="file"]').setInputFiles(join(directory, "private.zip"));
    await left.locator('.showbox[data-showbox-campaign="personal"]').waitFor({ state: "visible" });
    assert.equal(await left.locator("select").last().inputValue(), "personal");

    await page.reload();
    await left.locator('.showbox[data-showbox-campaign="personal"]').waitFor({ state: "visible" });
    assert.ok(await page.locator("#kiros").isVisible());
    await page.locator('[data-view="overview"]').click();
    assert.equal(await left.locator(".showbox").getAttribute("data-showbox-app"), "kirabridge");
    assert.deepEqual(errors, []);

    const native = await context.newPage();
    const response = await native.goto(fixture.url + "/showbox-panel?app=kiros&seite=rechts&lang=en&theme=light");
    assert.match(response.headers()["content-security-policy"], /media-src 'self' blob:/);
    assert.equal(await native.locator("html").getAttribute("lang"), "en");
    assert.equal(await native.locator("html").getAttribute("data-showbox-theme"), "light");
    await native.locator(".showbox[data-showbox-app=kiros][data-showbox-state=ready]").waitFor();
    assert.equal(await native.locator(".showbox").getAttribute("data-showbox-seite"), "rechts");
    console.log(JSON.stringify({ live, kirabridge: normal, kiros: kirOS,
      equalWidths: true, optionFallback: true, zipSelectionRelaunch: true, nativeDocument: true }));
  } finally {
    await browser.close();
    child.kill();
    await new Promise(resolve => child.once("exit", resolve));
    await rm(directory, { recursive: true, force: true });
  }
}
run().catch(error => { console.error(error); process.exitCode = 1; });
