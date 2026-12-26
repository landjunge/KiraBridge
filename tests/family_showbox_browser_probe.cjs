"use strict";

const assert = require("node:assert/strict");
const { execFileSync, spawn } = require("node:child_process");
const { createHash } = require("node:crypto");
const { mkdir, mkdtemp, readFile, realpath, rm, writeFile } = require("node:fs/promises");
const { tmpdir } = require("node:os");
const { join, resolve } = require("node:path");
const { once } = require("node:events");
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

function startConsole(directory) {
  const python = process.env.KB_CONSOLE_TEST_PYTHON || "python3";
  const child = spawn(python, [join(root, "tests/console_fixture_server.py"), directory], {
    env: { ...process.env, PYTHONPATH: join(root, "src") }, stdio: ["ignore", "ignore", "inherit"],
  });
  return child;
}

async function waitForConsole(child, directory) {
  const result = () => readFile(join(directory, "fixture.json"), "utf8").then(JSON.parse);
  for (let tries = 0; tries < 600 && child.exitCode === null && child.signalCode === null; tries += 1) {
    try { return await result(); }
    catch (error) {
      if (error.code !== "ENOENT") throw error;
      await new Promise(resolve => setTimeout(resolve, 50));
    }
  }
  throw new Error("The isolated approval console did not start");
}

async function representativeSelection(page, rail, app) {
  await page.locator(rail + ' [role="tab"]').nth(1).click();
  const frame = page.frameLocator(rail + " iframe");
  const player = frame.locator(".showbox[data-showbox-app=" + app + "]");
  await frame.locator("[data-sf-tab=program]").click();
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
  const child = startConsole(directory);
  let browser;
  try {
    const fixture = await waitForConsole(child, directory);
    browser = await chromium.launch({ channel: process.env.KB_SHOWBOX_CHANNEL });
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
    if (!live) assert.equal(feedRequests, 0, "intro does not fetch campaigns");
    const a = page.frameLocator("#agent-sidebar iframe");
    const b = page.frameLocator("#details-panel iframe");
    await a.locator(".fs-story").waitFor();
    await b.locator(".fs-story").waitFor();
    await b.locator('[aria-label="Nächste Frage"]').click();
    await a.locator(".fs-title").filter({hasText:"2 / 7"}).waitFor();
    const normal = [];
    for (const rail of ["#agent-sidebar", "#details-panel"]) normal.push(await representativeSelection(page, rail, "kirabridge"));
    if (!live) assert.ok(feedRequests > 0, "opening a Showbox tab starts the configured feed read");
    const panelWidths = await page.locator("#agent-sidebar,#details-panel").evaluateAll(items =>
      items.map(item => item.offsetWidth));
    assert.deepEqual(panelWidths, [292, 292]);
    assert.equal(await page.locator("[data-resize]").count(), 0);
    await page.locator('#agent-sidebar [role="tab"]').first().click();
    assert.equal(await page.locator("#agent-sidebar iframe").count(), 0);
    await page.locator('#agent-sidebar [role="tab"]').nth(1).click();
    await page.frameLocator("#agent-sidebar iframe")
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

    const leftFrame = page.frameLocator("#agent-sidebar iframe");
    await leftFrame.locator(".family-showbox-management summary").click();
    assert.equal(await leftFrame.locator("select").last().inputValue(), "");
    const personal = fixtureCampaign("kirabridge", "links", "personal");
    await writeFile(join(directory, "projekt.json"), JSON.stringify(personal));
    execFileSync("zip", ["-q", "private.zip", "projekt.json"], { cwd: directory });
    await leftFrame.locator('.family-showbox-management input[type="file"]').setInputFiles(join(directory, "private.zip"));
    await leftFrame.locator('.showbox[data-showbox-campaign="personal"]').waitFor({ state: "visible" });
    assert.equal(await leftFrame.locator("select").last().inputValue(), "personal");

    await page.reload();
    const restoredLeftFrame = page.frameLocator("#agent-sidebar iframe");
    await restoredLeftFrame.locator('.showbox[data-showbox-campaign="personal"]').waitFor({ state: "visible" });
    const kiraBridgeLeftFrame = page.frameLocator("#agent-sidebar iframe");
    await kiraBridgeLeftFrame.locator(".showbox[data-showbox-app=kirabridge]").waitFor({ state: "visible" });
    assert.equal(await kiraBridgeLeftFrame.locator(".showbox").getAttribute("data-showbox-app"), "kirabridge");
    assert.deepEqual(errors, []);
    await page.locator('[data-family-dock-app="kiros"]').click();
    const browserDockHint = page.getByRole("dialog", {name: "KirOS"});
    assert.match(await browserDockHint.textContent(), /KiraBridge-Mac-App/);
    assert.ok(await page.locator("#overview").isVisible());
    await browserDockHint.getByRole("button", {name: "Schließen"}).click();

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
    await native.locator("[data-sf-tab=program]").click();
    await native.locator(".showbox[data-showbox-app=kiros][data-showbox-state=ready]").waitFor();
    assert.equal(await native.locator(".showbox").getAttribute("data-showbox-seite"), "rechts");
    const nativeChannels = [];
    for (const app of ["kirabridge", "kiros"]) {
      for (const side of ["links", "rechts"]) {
        await native.goto(fixture.url + `/showbox-panel?app=${app}&seite=${side}&lang=en&theme=light`);
        const panel = native.locator(`.showbox[data-showbox-app=${app}][data-showbox-seite=${side}][data-showbox-state=ready]`);
        await native.locator("[data-sf-tab=program]").click();
        await panel.waitFor();
        if (!live) assert.equal(await panel.getAttribute("data-showbox-campaign"), `${app}-${side}`);
        const family = native.locator(".showbox-family");
        await family.locator("[data-sf-tab=films]").click();
        await family.locator(".sf-stage canvas").waitFor();
        await family.locator("[data-sf-tab=help]").click();
        const help = JSON.parse(await readFile(join(root, `src/kirabridge/console_assets/hilfe-${app}.json`), "utf8"));
        await family.locator(".sf-list button").first().waitFor();
        assert.equal(await family.locator(".sf-list button").count(),
          help.gruppen.flatMap(group => group.eintraege).length);
        await family.locator("[data-sf-tab=news]").click();
        await family.locator(".sf-news a").first().waitFor();
        await family.locator("[data-sf-tab=extras]").click();
        await family.locator(".sf-clock").waitFor();
        nativeChannels.push(`${app}/${side}`);
      }
    }
    // One film a minute: general films everywhere, product films only in their own app.
    const products = { kirabridge: "KiraBridge", kiros: "KirOS" };
    const moving = await browser.newContext({ viewport: { width: 400, height: 900 } });
    await moving.route(showbox + "**", route => route.abort());
    const rotation = {};
    for (const app of Object.keys(products)) {
      const reel = await moving.newPage();
      await reel.clock.install();
      await reel.goto(fixture.url + `/showbox-panel?app=${app}&seite=links&lang=de&theme=dark`);
      await reel.locator("[data-sf-tab=films]").click();
      const title = reel.locator(".sf-stage + h3");
      const first = await title.textContent();
      await reel.clock.fastForward(50_000);
      assert.equal(await title.textContent(), first, "a film stays for its minute");
      await reel.clock.fastForward(15_000);
      assert.notEqual(await title.textContent(), first, "the next film follows after a minute");
      const { seen, total } = await reel.evaluate(async name => {
        const films = (await import("/showbox-family.mjs")).filmsFor(name).length;
        const heading = document.querySelector(".sf-stage + h3");
        const next = document.querySelector(".sf-controls button:last-child");
        const names = new Set();
        // Two rounds reach every film once, wherever the first round started.
        for (let index = 0; index < films * 2; index += 1) {
          names.add(heading.textContent.split(":")[0]);
          next.click();
        }
        return { seen: [...names], total: films };
      }, app);
      assert.deepEqual(seen.sort(),
        ["Drahtgitter", "Family", "Luftkampf", "Roboterkampf", "Showbox", products[app]].sort());
      rotation[app] = total;
      await reel.close();
    }
    await moving.close();
    // A news source leaves the sandboxed frame as a normal browser tab.
    if (!live) {
      // Outside the Program tab no campaign is requested; returning asks again.
      const watched = await context.newPage();
      await watched.clock.install();
      await watched.goto(fixture.url + "/showbox-panel?app=kiros&seite=links&lang=de&theme=dark");
      await watched.locator("[data-sf-tab=program]").click();
      await watched.locator(".showbox[data-showbox-state=ready]").waitFor({ state: "visible" });
      await watched.locator("[data-sf-tab=films]").click();
      await watched.waitForLoadState("networkidle");
      const before = feedRequests;
      await watched.clock.fastForward(65_000);
      await watched.waitForTimeout(200);
      assert.equal(feedRequests, before, "no campaign requests outside the Program tab");
      await Promise.all([watched.waitForRequest(showbox + "**"), watched.locator("[data-sf-tab=program]").click()]);
      await watched.close();
    }
    await context.route("https://github.com/**", route => route.fulfill({ contentType: "text/html", body: "source" }));
    await page.bringToFront();
    const newsFrame = page.frameLocator("#agent-sidebar iframe");
    await newsFrame.locator("[data-sf-tab=news]").click();
    const [source] = await Promise.all([context.waitForEvent("page"), newsFrame.locator(".sf-news a").first().click()]);
    assert.match(source.url(), /^https:\/\/github\.com\/landjunge\//);
    await source.close();
    const hostSource = await readFile(join(root, "integrations/desktop/tauri/FamilyTauriProductShell.swift"), "utf8");
    const presentation = hostSource.split('private static let presentationScript = """')[1].split('"""')[0];
    const tauriConsole = await context.newPage();
    await tauriConsole.addInitScript({ content: `
      window.fixturePresentations = [];
      window.fixtureDockRequests = [];
      window.webkit = { messageHandlers: {
        kbTauriFamilyPresentation: { postMessage: value => window.fixturePresentations.push(value) },
        kbTauriFamilyDock: { postMessage: value => {
          window.fixtureDockRequests.push(value);
          return Promise.resolve("missing");
        } },
      } };
      ${presentation.replace("http://127.0.0.1:8766", fixture.url)}
    ` });
    await tauriConsole.goto(fixture.url);
    assert.equal(await tauriConsole.locator(".family-showbox-tabs, [data-showbox-app]").count(), 0);
    assert.equal(await tauriConsole.locator("#family-showbox-settings").evaluate(item => item.hidden), true);
    assert.ok(await tauriConsole.locator("#agent-sidebar").isVisible());
    assert.ok(await tauriConsole.locator("#details-panel").isVisible());
    const kirosDockName = tauriConsole.locator('[data-family-dock-app="kiros"]');
    await kirosDockName.click();
    // No local KirOS view exists; the fixture bridge answers "missing", so the Dock
    // records "kiros" and shows the not-installed notice.
    const tauriKirOSHint = tauriConsole.getByRole("dialog", {name: "KirOS"});
    assert.match(await tauriKirOSHint.textContent(), /nicht installiert/);
    assert.ok(await tauriConsole.locator("#overview").isVisible());
    assert.deepEqual(await tauriConsole.evaluate(() => window.fixtureDockRequests), ["kiros"]);
    await tauriKirOSHint.getByRole("button", {name: "Schließen"}).click();
    const kiraDockName = tauriConsole.locator('[data-family-dock-app="kirabridge"]');
    await kiraDockName.click();
    assert.ok(await tauriConsole.locator("#overview").isVisible());
    assert.equal(await kiraDockName.getAttribute("aria-current"), "page");
    assert.equal(await tauriConsole.locator(":focus").getAttribute("data-view"), "overview");
    await tauriConsole.locator('[data-product-header] [data-app-id="kirabridge"]').click();
    assert.ok(await tauriConsole.locator("#overview").isVisible());
    assert.deepEqual(await tauriConsole.evaluate(() => window.fixtureDockRequests), ["kiros"]);
    await tauriConsole.locator('[data-family-dock-app="threaddesk"]').click();
    await tauriConsole.waitForFunction(() => window.fixtureDockRequests.length === 2);
    assert.deepEqual(await tauriConsole.evaluate(() => window.fixtureDockRequests), ["kiros", "threaddesk"]);
    await tauriConsole.goto(fixture.url + "/showbox-panel?app=kiros&seite=rechts&lang=en&theme=light");
    assert.equal(await tauriConsole.evaluate(() => window.__kbNativeFamilyShowboxes), undefined);
    assert.equal(await tauriConsole.evaluate(() => window.__kbFamilySwitch), undefined);

    console.log(JSON.stringify({ live, kirabridge: normal,
      panelWidths, nativeChannels, rotation, newsOpensTab: true, optionFallback: true, zipSelectionRelaunch: true, nativeDocument: true,
      tauriKeepsBrowserConsole: true, tauriSuppressesDuplicateRails: true, tauriKirOSHint: true,
      localDockWorkspaceRoutes: true, peerDockOnlySendsCatalogID: true }));
  } finally {
    try {
      await browser?.close();
    } finally {
      if (child.exitCode === null && child.signalCode === null) {
        const exited = once(child, "exit");
        child.kill();
        await exited;
      }
      await rm(directory, { recursive: true, force: true });
    }
  }
}
run().catch(error => { console.error(error); process.exitCode = 1; });
