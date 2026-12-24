/* Node + an existing Playwright installation. All HTTP is intercepted.
 * KB_PLAYWRIGHT_MODULE=/path/to/playwright node tests/console_apple_apps_browser_probe.cjs
 */
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require(process.env.KB_PLAYWRIGHT_MODULE || "playwright");
const assets = path.resolve(__dirname, "../src/kirabridge/console_assets");
const origin = "http://127.0.0.1:9972";
const apps = [
  {name:"Test <img src=x>", bundle:"com.example.test", version:"3", build:"8", blocker:"",
   actions:[{id:"sample.read", title:"Messwert lesen", status:"live", evidence:"Messung", language:"de",
             version:"2", limit:"Nur in der Testumgebung"}]},
  {name:"Dokument", bundle:"com.example.document", version:"4", build:"2", blocker:"",
   actions:[{id:"text.read", title:"Text lesen",status:"adapter"},
            {id:"menu.find",title:"Menü finden",status:"resources"}]},
  {name:"Offen", bundle:"com.example."+"x".repeat(145), version:"1", build:"9", actions:[],
   blocker:"Keine isolierte Umgebung"}
];

async function probe(browser, native) {
  const page = await browser.newPage({viewport:{width:native?390:1240,height:840}});
  page.setDefaultTimeout(5000);
  const errors = [], requests = [];
  page.on("pageerror",error=>errors.push(String(error)));
  await page.addInitScript(()=>localStorage.setItem("kirabridge.session","synthetic-only"));
  await page.route("**/*",route=>{
    const request = route.request(), url = new URL(request.url());
    if (url.origin !== origin || request.method() !== "GET") {
      errors.push("unexpected request "+url.pathname);
      return route.abort();
    }
    const asset = url.pathname === "/" ? "center.html" : url.pathname.slice(1);
    if (/^(center\.html|center\.js|(?:center|networkpunkt|family-console)\.css)$/.test(asset))
      return route.fulfill({path:path.join(assets, asset)});
    if (url.pathname === "/api/apple-apps") {
      requests.push(request.headers().authorization);
      if (requests.length === 2) return route.fulfill({status:503,json:{error:"unavailable"}});
      return route.fulfill({json:{apps}});
    }
    if (url.pathname.startsWith("/api/")) return route.fulfill({status:503,json:{error:"offline"}});
    return route.fulfill({status:404});
  });
  await page.goto(origin+(native?"/?shell=native":"/"));
  assert.equal(requests.length,0);
  const root = page.locator("#apple-catalog"), rows = page.locator("#apple-results details");
  // Apple apps are a view of their own; showing it loads the catalog.
  if (native) await page.evaluate(() => window.kbShowWorkspace("appleapps", "", true));
  else await page.locator('nav [data-view="appleapps"]').click();
  await rows.nth(2).waitFor();
  assert.equal(await rows.count(),3);
  assert.equal(await root.locator("img").count(),0);
  await page.locator("#apple-search").fill("MESSWERT");
  assert.equal(await rows.count(),1);
  await rows.locator("summary").click();
  const content = await rows.innerText();
  for (const label of ["3 (8)", "Live geprüft", "sample.read · 2 · de", "Messung", "Nur in der Testumgebung"])
    assert.ok(content.includes(label),content);
  await page.locator("#apple-search").fill("");
  await page.locator("#apple-filter").selectOption("adapter");
  assert.equal(await rows.count(),1);
  assert.equal(await rows.locator("section").count(),1);
  await page.locator("#apple-filter").selectOption("blocked");
  await rows.locator("summary").click();
  assert.match(await rows.innerText(),/Keine isolierte Umgebung/);
  assert.ok(await root.evaluate(el=>el.scrollWidth <= el.clientWidth + 1));
  assert.deepEqual(requests,["Bearer synthetic-only"]);
  await page.locator("#apple-reload").click();
  await page.locator("#apple-status").getByText(/nicht verfügbar/).waitFor();
  assert.equal(await rows.count(),0);
  await page.locator("#apple-reload").click();
  await rows.first().waitFor();
  assert.equal(await rows.count(),1);
  assert.equal(requests.length,3);
  assert.deepEqual(errors,[]);
  await page.close();
}

(async()=>{
  const browser = await chromium.launch({channel:"chrome",headless:true});
  try {
    await probe(browser,false);
    await probe(browser,true);
    console.log("Apple catalog browser fixtures passed (standalone and native layout)");
  } finally { await browser.close(); }
})().catch(error=>{ console.error(error); process.exitCode=1; });
