"use strict";

const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { createHash } = require("node:crypto");
const { createServer } = require("node:http");
const fs = require("node:fs/promises");
const { tmpdir } = require("node:os");
const { join, resolve } = require("node:path");
const providers = require(process.env.KB_PLAYWRIGHT_MODULE || "playwright");

const assets = resolve(__dirname, "../src/kirabridge/console_assets");
const assetTypes = { "/showbox.css": "text/css", "/showbox.mjs": "application/javascript" };
const pixel = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGMQsU0DAAEgALjRuCWBAAAAAElFTkSuQmCC",
  "base64",
);
const pixelManifest = { sha256: createHash("sha256").update(pixel).digest("hex"), bytes: pixel.length };
const index = '<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="/showbox.css">'
  + '<div id="left" style="width: 240px"></div><div id="right" style="width: 240px"></div>'
  + '<script type="module">'
  + 'import {mountShowbox} from "/showbox.mjs";'
  + 'const common = {app:"threaddesk",baseUrl:"/showbox/v1/",pollIntervalMs:350,locale:"en"};'
  + 'window.showboxStatus = {};'
  + 'window.leftBox = mountShowbox(document.querySelector("#left"), {...common,seite:"links",'
  + 'onStatus: status => window.showboxStatus.left = status});'
  + 'window.rightBox = mountShowbox(document.querySelector("#right"), {...common,seite:"rechts",'
  + 'onStatus: status => window.showboxStatus.right = status});'
  + '</script>';

function campaign(seite, kampagne, version, text, number, withMedia = false) {
  const identity = { app: "threaddesk", seite, kampagne, version };
  const manifest = JSON.stringify({
    ...identity, format: 1, dauer_ms: 2500,
    ebenen: [withMedia ? { typ: "bild", medium: "medien/sample.png" } : null,
      { typ: "text", text, einblendung_ms: 300, ausblendung_ms: 300 }, null],
    medien: withMedia ? { "medien/sample.png": pixelManifest } : {},
  });
  const pointer = {
    ...identity, veroeffentlichung: number,
    paket: "pakete/" + kampagne + "/" + version + "/",
    sha256: createHash("sha256").update(manifest).digest("hex"),
  };
  return { manifest, pointer };
}

async function startServer() {
  const left = campaign("links", "left", "1.0", "Left content", 1);
  const old = campaign("rechts", "guide", "1.0", "Right original", 1, true);
  const next = campaign("rechts", "new", "2.0", "Right update", 2, true);
  const bad = campaign("rechts", "bad", "3.0", "Must never appear", 3);
  const rollback = campaign("rechts", "guide", "1.0", "Right original", 4, true);
  const projects = new Map(
    [left, old, next, bad].map(({ pointer, manifest }) =>
      ["/" + pointer.seite + "/" + pointer.paket + "projekt.json", manifest])
  );
  projects.set("/rechts/" + bad.pointer.paket + "projekt.json", "{}");
  const fixture = { left, old, next, bad, rollback, right: old, offline: false };
  const prefix = "/showbox/v1/threaddesk";
  const server = createServer(async (request, response) => {
    const url = new URL(request.url, "http://127.0.0.1");
    if (assetTypes[url.pathname]) {
      response.setHeader("Content-Type", assetTypes[url.pathname]);
      response.end(await fs.readFile(join(assets, url.pathname)));
    } else if (url.pathname === "/") {
      response.setHeader("Content-Type", "text/html");
      response.end(index);
    } else if (fixture.offline) {
      response.writeHead(503).end();
    } else if (url.pathname === prefix + "/links/current.json" || url.pathname === prefix + "/rechts/current.json") {
      response.setHeader("Cache-Control", "no-store");
      response.end(JSON.stringify((url.pathname.includes("/links/") ? fixture.left : fixture.right).pointer));
    } else if (url.pathname === prefix + "/rechts/" + old.pointer.paket + "medien/sample.png"
      || url.pathname === prefix + "/rechts/" + next.pointer.paket + "medien/sample.png") {
      response.setHeader("Content-Type", "image/png");
      response.end(pixel);
    } else if (projects.has(url.pathname.slice(prefix.length))) {
      response.end(projects.get(url.pathname.slice(prefix.length)));
    } else {
      response.writeHead(404).end();
    }
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  return { server, fixture, url: "http://127.0.0.1:" + server.address().port };
}

async function waitPublication(page, side, expected) {
  await page.waitForFunction(([selector, publication]) =>
    document.querySelector(selector)?.dataset.showboxPublication === publication,
  ["#" + side + " .showbox", String(expected)]);
}

async function waitState(page, side, expected) {
  await page.waitForFunction(([selector, state]) =>
    document.querySelector(selector)?.dataset.showboxState === state,
  ["#" + side + " .showbox", expected]);
}

async function run() {
  const { server, fixture, url } = await startServer();
  const directory = await fs.mkdtemp(join(tmpdir(), "showbox-browser-"));
  const engine = providers[process.env.KB_SHOWBOX_BROWSER || "chromium"];
  const profile = join(directory, "profile");
  const launch = async () => {
    const context = await engine.launchPersistentContext(profile, { channel: process.env.KB_SHOWBOX_CHANNEL, headless: true, viewport: { width: 900, height: 660 } });
    const page = context.pages()[0];
    const pageErrors = [];
    page.on("pageerror", error => pageErrors.push(error.message));
    await page.goto(url);
    return { context, page, pageErrors };
  };
  let context;
  try {
    let run = await launch();
    ({ context } = run);
    let { page } = run;
    await waitPublication(page, "left", 1);
    await waitPublication(page, "right", 1);
    const right = page.locator("#right .showbox");
    assert.equal(await right.getByRole("button").count(), 4);
    assert.deepEqual(await right.locator(".showbox-icon").evaluateAll(icons =>
      icons.map(icon => [icon.offsetWidth, icon.offsetHeight])), Array.from({ length: 4 }, () => [10, 10]));
    await right.getByRole("button", { name: "Stop" }).focus();
    await page.keyboard.press("Space");
    assert.ok(await right.getByRole("button", { name: "Play", exact: true }).isEnabled());
    await right.getByRole("button", { name: "Play", exact: true }).click();

    const syncStart = performance.now();
    fixture.right = fixture.next;
    await waitPublication(page, "right", 2);
    const syncMs = Math.round(performance.now() - syncStart);
    assert.equal(await right.locator(".showbox-layer-text").textContent(), "Right update");
    assert.equal(await right.locator("img").evaluate(image => image.naturalWidth), 1);
    assert.equal(await page.locator("#left .showbox-layer-text").textContent(), "Left content");
    await right.getByRole("button", { name: "Previous campaign" }).click();
    await page.waitForFunction(() => window.rightBox.getSelectedCampaign() === "guide");
    assert.deepEqual(await page.evaluate(() => {
      const { selection, pointer, displayed } = window.showboxStatus.right;
      return [selection, pointer.kampagne, displayed.kampagne];
    }), ["guide", "new", "guide"]);
    await page.evaluate(() => window.rightBox.selectCampaign(null));
    await waitPublication(page, "right", 2);
    assert.deepEqual(await page.evaluate(() => {
      const { selection, pointer, displayed } = window.showboxStatus.right;
      return [selection, pointer.kampagne, displayed.kampagne];
    }), [null, "new", "new"]);

    fixture.right = fixture.bad;
    await waitState(page, "right", "stale");
    await waitPublication(page, "right", 2);
    assert.equal(await right.locator(".showbox-layer-text").textContent(), "Right update");
    assert.equal(await right.locator("img").evaluate(image => image.naturalWidth), 1);

    const local = campaign("links", "personal", "3.1", "Personal archived text").manifest;
    await fs.writeFile(join(directory, "projekt.json"), local);
    execFileSync("zip", ["-q", "private.zip", "projekt.json"], { cwd: directory });
    const archive = Array.from(await fs.readFile(join(directory, "private.zip")));
    const selectionAfterImport = await page.evaluate(async bytes => {
      const file = new Blob([new Uint8Array(bytes)]);
      const archiveBytes = await file.arrayBuffer();
      let startRead;
      let finishRead;
      const readStarted = new Promise(resolve => { startRead = resolve; });
      const readFinished = new Promise(resolve => { finishRead = resolve; });
      file.arrayBuffer = () => {
        startRead();
        return readFinished;
      };

      const imported = leftBox.importCampaign(file);
      await readStarted;
      const automatic = leftBox.selectCampaign(null);
      finishRead(archiveBytes);
      await Promise.all([imported, automatic]);
      return leftBox.getSelectedCampaign();
    }, archive);
    assert.equal(selectionAfterImport, "left", "A slow ZIP must not overwrite a later selection");
    await page.evaluate(bytes => leftBox.importCampaign(new Blob([new Uint8Array(bytes)])), archive);
    assert.equal(await page.locator("#left .showbox-layer-text").textContent(), "Personal archived text");
    assert.deepEqual(run.pageErrors, []);

    fixture.offline = true;
    await context.close();
    context = null;
    run = await launch();
    ({ context, page } = run);
    await waitState(page, "right", "stale");
    await waitPublication(page, "right", 2);
    assert.equal(await page.locator("#right .showbox-layer-text").textContent(), "Right update");
    assert.equal(await page.locator("#right .showbox img").evaluate(image => image.naturalWidth), 1);
    assert.equal(await page.locator("#left .showbox-layer-text").textContent(), "Personal archived text");
    assert.deepEqual(await page.evaluate(() => {
      const { selection, pointer, displayed } = window.showboxStatus.left;
      return [selection, pointer.kampagne, displayed.kampagne];
    }), ["personal", "left", "personal"]);

    const rollbackStart = performance.now();
    fixture.offline = false;
    fixture.right = fixture.rollback;
    await waitPublication(page, "right", 4);
    const rollbackMs = Math.round(performance.now() - rollbackStart);
    assert.equal(await page.locator("#right .showbox-layer-text").textContent(), "Right original");
    assert.equal(await page.locator("#left .showbox-layer-text").textContent(), "Personal archived text");
    await page.evaluate(() => leftBox.selectCampaign(null));
    assert.equal(await page.locator("#left .showbox-layer-text").textContent(), "Left content");
    assert.deepEqual(run.pageErrors, []);
    if (process.env.KB_SHOWBOX_SCREENSHOT) await page.screenshot({ path: process.env.KB_SHOWBOX_SCREENSHOT });
    console.log(JSON.stringify({ browser: engine.name(), syncMs, rollbackMs, badPackagePreserved: true,
      browserRelaunchOffline: true, mediaRelaunchOffline: true, selectionRelaunchOffline: true, controls: 4, icons: "10x10" }));
  } finally {
    await context?.close();
    await new Promise(resolve => server.close(resolve));
    await fs.rm(directory, { recursive: true, force: true });
  }
}

run().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
