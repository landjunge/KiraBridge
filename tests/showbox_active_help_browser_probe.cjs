"use strict";

const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const { mkdtemp, readFile, realpath, rm } = require("node:fs/promises");
const { tmpdir } = require("node:os");
const { join, resolve } = require("node:path");
const { chromium } = require(process.env.KB_PLAYWRIGHT_MODULE || "playwright");

async function run() {
  const root = resolve(__dirname, "..");
  const scratch = await mkdtemp(join(await realpath(tmpdir()), "kb-active-help-"));
  const child = spawn(process.env.KB_CONSOLE_TEST_PYTHON || "python3", [
    join(root, "tests/console_fixture_server.py"), scratch,
  ], { env: { ...process.env, PYTHONPATH: join(root, "src") }, stdio: ["ignore", "ignore", "inherit"] });
  const exited = once(child, "exit");
  let browser;
  try {
    let fixture;
    for (let i = 0; i < 300 && !fixture && child.exitCode === null; i++) {
      try { fixture = JSON.parse(await readFile(join(scratch, "fixture.json"), "utf8")); }
      catch (error) {
        if (error.code !== "ENOENT") throw error;
        await new Promise(resolve => setTimeout(resolve, 50));
      }
    }
    assert.ok(fixture, "isolated console did not start");
    browser = await chromium.launch({ channel: process.env.KB_SHOWBOX_CHANNEL || "chrome" });
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: "reduce" });
    const localPort = new URL(fixture.url).port;
    await ctx.route("**/*", route => {
      const url = new URL(route.request().url());
      return (["127.0.0.1", "localhost"].includes(url.hostname) && url.port === localPort)
        ? route.continue() : route.abort();
    });
    const login = await ctx.request.post(fixture.url + "/login", {
      headers: { Origin: fixture.url }, form: { ticket: fixture.ticket },
    });
    assert.ok(login.ok());
    const session = (await login.text()).match(/data-session="([^"]+)"/)[1];
    await ctx.addInitScript(value => localStorage.setItem("kirabridge.session", value), session);
    const page = await ctx.newPage();
    await page.goto(fixture.url);
    assert.equal(await page.getByRole("button", { name: "Aktivhilfe", exact: true }).count(), 0);
    await page.goto(fixture.url + "/?showbox-help=reference");

    const toggle = page.getByRole("button", { name: "Aktivhilfe", exact: true });
    const pane = page.locator("#showbox-active-help");
    const rights = page.locator('.kb-header-actions button[data-go="permissions"]');
    const settings = page.locator('.kb-header-actions button[data-go="settings"]');
    const status = page.locator("#bridge-indicator");
    const unrelated = page.locator(".kb-header-actions #refresh");
    await toggle.waitFor();
    assert.equal(await pane.isVisible(), false);
    await page.evaluate(() => {
      window.referenceActions = 0;
      for (const selector of ['.kb-header-actions [data-go="permissions"]', '.kb-header-actions [data-go="settings"]', "#bridge-indicator"]) {
        document.querySelector(selector).addEventListener("click", () => { window.referenceActions++; });
      }
    });

    const verify = async (id, source, heading) => {
      assert.equal(await pane.getAttribute("data-help-id"), id);
      assert.equal(await pane.getAttribute("data-help-source"), source);
      assert.equal(await pane.locator("h2").textContent(), heading);
      assert.equal(await pane.locator("[data-help-layer]:visible").count(), id ? 3 : 1);
      if (id) {
        assert.equal(await pane.locator("li").count(), 2);
        assert.equal(await pane.locator("h3").count(), 3);
      }
    };

    await toggle.click();
    assert.equal(await toggle.getAttribute("aria-pressed"), "true");
    await verify("", "", "Aktivhilfe");
    assert.equal(await page.locator("#agent-sidebar iframe").count(), 0);

    await rights.hover();
    await verify("kirabridge.header.permissions", "pointer", "Rechte");
    await settings.hover();
    await verify("kirabridge.header.settings", "pointer", "Einstellungen");
    await unrelated.hover();
    await verify("", "", "Aktivhilfe");
    await status.hover();
    await verify("kirabridge.header.service-status", "pointer", "Dienststatus");
    await page.locator("#overview").hover({ position: { x: 5, y: 5 } });
    await verify("", "", "Aktivhilfe");

    await page.locator(".kb-wordmark").focus();
    await page.keyboard.press("Tab");
    assert.equal(await page.evaluate(() => document.activeElement.id), "bridge-indicator");
    await verify("kirabridge.header.service-status", "focus", "Dienststatus");
    await rights.focus();
    await verify("kirabridge.header.permissions", "focus", "Rechte");
    await settings.focus();
    await verify("kirabridge.header.settings", "focus", "Einstellungen");
    await unrelated.focus();
    await verify("", "", "Aktivhilfe");
    assert.equal(await page.evaluate(() => window.referenceActions), 0);
    assert.equal(await page.locator("#overview").isVisible(), true);
    assert.equal(await page.locator("#permissions").isVisible(), false);
    assert.equal(await page.locator("#settings").isVisible(), false);

    await rights.dispatchEvent("pointerover", { pointerType: "touch", bubbles: true });
    await verify("", "", "Aktivhilfe");
    const picker = pane.getByRole("combobox");
    await picker.selectOption("kirabridge.return-channel");
    await verify("kirabridge.return-channel", "selection", "ChatGPT-Rückkanal");
    await picker.selectOption("kirabridge.header.service-status");
    await verify("kirabridge.header.service-status", "selection", "Dienststatus");
    await picker.selectOption("");
    await verify("", "", "Aktivhilfe");

    await page.locator("#agent-sidebar").evaluate(el => {
      el.style.width = "180px";
      el.style.minWidth = "0";
    });
    await settings.hover();
    const geometry = await pane.evaluate(el => ({
      width: el.getBoundingClientRect().width, scrollWidth: el.scrollWidth, clientWidth: el.clientWidth,
      layers: [...el.querySelectorAll("[data-help-layer]")].map(layer => ({
        visible: layer.getBoundingClientRect().height > 0,
        fits: layer.scrollWidth <= layer.clientWidth + 1,
      })),
    }));
    assert.ok(geometry.width > 140 && geometry.width <= 180, JSON.stringify(geometry));
    assert.ok(geometry.scrollWidth <= geometry.clientWidth + 1, JSON.stringify(geometry));
    assert.ok(geometry.layers.every(layer => layer.visible && layer.fits), JSON.stringify(geometry));
    if (process.env.KB_SHOWBOX_CAPTURE) await pane.screenshot({ path: process.env.KB_SHOWBOX_CAPTURE });

    await page.evaluate(() => dispatchEvent(new CustomEvent("np-kirabridge-workspace", { detail: "kiros" })));
    assert.equal(await pane.isVisible(), false);
    assert.equal(await toggle.isVisible(), false);
    await page.evaluate(() => dispatchEvent(new CustomEvent("np-kirabridge-workspace", { detail: "kirabridge" })));
    assert.equal(await pane.isVisible(), false);
    await toggle.click();
    await toggle.click();
    assert.equal(await pane.isVisible(), false);
    assert.equal(await status.getAttribute("tabindex"), null);
    await rights.click();
    assert.equal(await page.locator("#permissions").isVisible(), true, "existing button action still works");
    assert.equal(await page.evaluate(() => window.referenceActions), 1);

    console.log(JSON.stringify({ cases: ["opt-in", "three hover targets", "unmapped and leave",
      "keyboard and focus-out", "zero host clicks", "explicit touch picker", "narrow slot", "workspace reset", "mode off and original click"],
      narrowWidth: geometry.width, hostActionsDuringHelp: 0 }));
  } finally {
    await browser?.close();
    if (child.exitCode === null && child.signalCode === null) child.kill();
    await exited;
    await rm(scratch, { recursive: true, force: true });
  }
}
run().catch(error => { console.error(error); process.exitCode = 1; });
