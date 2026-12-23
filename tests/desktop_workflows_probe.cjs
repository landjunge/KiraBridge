// Exercise desktop assets with isolated HTTP responses and a real browser download.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium } = require(process.env.KB_PLAYWRIGHT_MODULE || "playwright");
const origin = "http://127.0.0.1:9972";
const assets = path.resolve(__dirname, "../src/kirabridge/console_assets");
async function run(browser) {
  const page = await browser.newPage({ viewport: { width: 900, height: 680 } });
  page.setDefaultTimeout(5000);
  const errors = [], operations = [];
  let offline = false, paused = false;
  page.on("pageerror", e => errors.push(e.message));
  await page.addInitScript(() => localStorage.setItem("kirabridge.session", "private-fixture"));
  await page.route("**/*", async route => {
    const url = new URL(route.request().url());
    const reply = json => route.fulfill({ json });
    if (url.origin !== origin) return route.abort();
    const file = url.pathname === "/" ? "center.html" : url.pathname === "/protocol" ? "protocol.html" : url.pathname.slice(1);
    if (/^[a-z0-9-]+\.(js|html|mjs|css|svg|png|json)$/i.test(file))
      return route.fulfill({path:path.join(assets,file)});
    switch (url.pathname) {
      case "/api/team": return reply({teams:[{id:"kirabridge-team",members:{}}]});
      case "/api/team/kirabridge-team/messages":
        return offline ? route.abort() : reply({messages:[{sender:"A",recipient:"B",body:"Test\n<img> Ende"}]});
      case "/api/control/status":
        return reply({services:[],bridge:{dispatcher_active:!paused},pending:[],settings_loaded:true,permissions_consistent:true,level:"full"});
      case "/api/control/keyboard/request": {
        const payload = route.request().postDataJSON();
        operations.push(payload.operation);
        const id = "ui-keyboard-" + payload.id.replaceAll("-", "") + "-main";
        const result = {applications:[{pid:42,started_at:1,name:"TextEdit",bundle_id:"com.example.test"}]};
        return reply({request_id:payload.id,task:{id,state:"completed",result,ui_primary:true,ui_stage:"main",ui_workflow_status:"primary"},status_url:"/api/control/keyboard/task/"+id});
      }
      case "/api/control/protocol": return reply({entries:[
        {seq:1,at:1,kind:"control.open",details:{hidden:"filtered-out"}},
        {seq:2,at:2,kind:"control.failed",details:{description:"Prüfung Ä"}}],last_seq:2,observed_at:2});
      default: return reply({workers:[],agents:[],checks:[],tasks:[]});
    }
  });
  const click = selector => page.locator(selector).click();
  const wait = (selector, text) => page.locator(selector).filter({hasText:text}).waitFor();
  await page.goto(origin);
  await click('[data-view="status"]');
  await wait("#status-current","läuft");
  paused = true;
  await page.locator("#status-refresh").press("Enter");
  await wait("#status-current","keine Aufträge");
  await click('[data-view="inbox"]');
  await wait("#inbox-items","<img> Ende");
  assert.equal(await page.locator("#inbox-items img").count(),0);
  offline = true;
  await page.locator("#inbox-refresh").press("Space");
  await wait("#inbox-state","nicht erreichbar");
  assert.equal(await page.locator("#inbox-items").innerText(),"");
  offline = false;
  await click("#inbox-refresh");
  await wait("#inbox-items","Offen");
  console.log("PASS status, pause, inbox, failure, recovery");
  await page.goto(origin+"/?shell=native");
  assert.ok(await page.evaluate(()=>window.kbShowWorkspace("keyboard","",true)));
  await wait("#keyboard-app-help","1 laufende");
  await wait("#keyboard-guide-title","anderes Programm");
  assert.deepEqual(operations,["apps.list"]);
  assert.ok(await page.locator("#keyboard-send").isDisabled());
  console.log("PASS native keyboard entry, guidance, no dispatch");
  await page.goto(origin+"/protocol");
  await wait("#entries","filtered-out");
  await click("#pause");
  await page.locator("#filter").selectOption("errors");
  const download = page.waitForEvent("download");
  await page.locator("#save-log").press("Enter");
  const text = await fs.readFile(await (await download).path(),"utf8");
  assert.match(text,/Prüfung Ä/);
  assert.doesNotMatch(text,/private-fixture|filtered-out/);
  await page.locator("#filter").selectOption("messages");
  assert.ok(await page.locator("#save-log").isDisabled());
  await page.locator("#filter").selectOption("all");
  await page.evaluate(()=>window.dispatchEvent(new Event("kirabridge-protocol-session-ended")));
  assert.ok(await page.locator("#save-log").isDisabled());
  assert.deepEqual(errors,[]);
  console.log("PASS downloaded filtered file, empty selection, revocation");
}
(async()=>{
  const browser = await chromium.launch({channel:"chrome"});
  try { await run(browser); } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
