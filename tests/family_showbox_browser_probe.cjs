"use strict";

const assert = require("node:assert/strict");
const { execFileSync, spawn } = require("node:child_process");
const { createHash } = require("node:crypto");
const { mkdir, mkdtemp, readFile, realpath, rm, writeFile } = require("node:fs/promises");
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

async function saveCapture(page, name) {
  const directory = process.env.KB_SHOWBOX_CAPTURE_DIR;
  if (!directory) return;
  await mkdir(directory, { recursive: true });
  await page.screenshot({ path: join(directory, name) });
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
  const frame = page.frameLocator(rail + " iframe");
  const player = frame.locator(".showbox[data-showbox-app=" + app + "]");
  await player.waitFor({ state: "visible" });
  await frame.locator(".showbox[data-showbox-state=ready]").waitFor({ state: "visible" });
  const frameOrigin = await frame.locator("html").evaluate(() => location.origin);
  assert.equal(new URL(frameOrigin).hostname, "localhost");
  assert.notEqual(frameOrigin, await page.evaluate(() => location.origin));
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
    let feedRequests = 0;
    if (!live) await context.route(showbox + "**", async route => {
      feedRequests += 1;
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
    const rootResponse = await page.goto(fixture.url);
    const rootPolicy = rootResponse.headers()["content-security-policy"];
    const localPort = new URL(fixture.url).port;
    assert.match(rootPolicy, new RegExp(`frame-src 'self' http://localhost:${localPort}`));
    assert.doesNotMatch(rootPolicy, /goodsrv\.de/);
    if (!live) assert.equal(feedRequests, 0, "collapsed Showbox panels do not fetch campaigns");
    const normal = [];
    for (const rail of ["#process-panel", "#details-panel"]) normal.push(await representativeSelection(page, rail, "kirabridge"));
    if (!live) assert.ok(feedRequests > 0, "opening a Showbox tab starts the configured feed read");
    const panelWidths = await page.locator("#process-panel,#details-panel").evaluateAll(items =>
      items.map(item => item.offsetWidth));
    assert.ok(panelWidths[0] >= 176 && panelWidths[0] <= 220);
    assert.ok(panelWidths[1] >= 292 && panelWidths[1] <= 370);
    await page.locator('#process-panel [role="tab"]').first().click();
    assert.equal(await page.locator("#process-panel iframe").count(), 0);
    await page.locator('#process-panel [role="tab"]').nth(1).click();
    await page.frameLocator("#process-panel iframe")
      .locator(".showbox[data-showbox-state=ready]").waitFor({ state: "visible" });
    await saveCapture(page, "showbox-wide.png");
    await page.setViewportSize({ width: 960, height: 900 });
    await page.waitForFunction(() => document.querySelector("#details-panel iframe") === null);
    assert.equal(await page.locator("#details-panel iframe").count(), 0);
    await saveCapture(page, "showbox-compact.png");
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.frameLocator("#details-panel iframe")
      .locator(".showbox[data-showbox-state=ready]").waitFor({ state: "visible" });
    await page.locator('[data-go="settings"]:visible').first().click();
    await page.locator('#family-showbox-settings input').nth(1).uncheck();
    assert.equal(await page.locator("#details-panel iframe").count(), 0);
    assert.ok(await page.locator("#details-panel [data-family-showbox-regular]").isVisible());
    await page.locator('#family-showbox-settings input').nth(1).check();
    assert.equal(await page.locator("#details-panel [role=tab]").first().getAttribute("aria-selected"), "true");

    await page.locator('[data-view="kiros"]').click();
    assert.ok(await page.locator("#kiros").isVisible());
    assert.match(page.url(), /workspace=kiros/);
    const kirOS = [];
    for (const rail of ["#process-panel", "#details-panel"]) kirOS.push(await representativeSelection(page, rail, "kiros"));

    const left = page.locator("#process-panel");
    const leftFrame = page.frameLocator("#process-panel iframe");
    await leftFrame.locator(".family-showbox-management summary").click();
    assert.equal(await leftFrame.locator("select").last().inputValue(), "");
    const personal = fixtureCampaign("kiros", "links", "personal");
    await writeFile(join(directory, "projekt.json"), JSON.stringify(personal));
    execFileSync("zip", ["-q", "private.zip", "projekt.json"], { cwd: directory });
    await leftFrame.locator('input[type="file"]').setInputFiles(join(directory, "private.zip"));
    await leftFrame.locator('.showbox[data-showbox-campaign="personal"]').waitFor({ state: "visible" });
    assert.equal(await leftFrame.locator("select").last().inputValue(), "personal");

    await page.reload();
    const restoredLeftFrame = page.frameLocator("#process-panel iframe");
    await restoredLeftFrame.locator('.showbox[data-showbox-campaign="personal"]').waitFor({ state: "visible" });
    assert.ok(await page.locator("#kiros").isVisible());
    await page.locator('[data-view="overview"]').click();
    const kiraBridgeLeftFrame = page.frameLocator("#process-panel iframe");
    await kiraBridgeLeftFrame.locator(".showbox[data-showbox-app=kirabridge]").waitFor({ state: "visible" });
    assert.equal(await kiraBridgeLeftFrame.locator(".showbox").getAttribute("data-showbox-app"), "kirabridge");
    assert.deepEqual(errors, []);

    const native = await context.newPage();
    const response = await native.goto(fixture.url + "/showbox-panel?app=kiros&seite=rechts&lang=en&theme=light");
    assert.match(response.headers()["content-security-policy"], /media-src 'self' blob:/);
    assert.match(
      response.headers()["content-security-policy"],
      /connect-src 'self' https:\/\/v2202608211799501333\.goodsrv\.de\/showbox\/v1\//,
    );
    assert.match(
      response.headers()["content-security-policy"],
      new RegExp(`frame-ancestors http://127\\.0\\.0\\.1:${localPort}`),
    );
    assert.equal(await native.locator("html").getAttribute("lang"), "en");
    assert.equal(await native.locator("html").getAttribute("data-showbox-theme"), "light");
    await native.locator(".showbox[data-showbox-app=kiros][data-showbox-state=ready]").waitFor();
    assert.equal(await native.locator(".showbox").getAttribute("data-showbox-seite"), "rechts");
    console.log(JSON.stringify({ live, kirabridge: normal, kiros: kirOS,
      panelWidths, optionFallback: true, zipSelectionRelaunch: true, nativeDocument: true }));
  } finally {
    await browser.close();
    child.kill();
    await new Promise(resolve => child.once("exit", resolve));
    await rm(directory, { recursive: true, force: true });
  }
}
run().catch(error => { console.error(error); process.exitCode = 1; });
