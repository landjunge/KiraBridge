import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { mkdtemp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fetchCampaign, readCampaignZip, validatePointer, validateProject } from "../src/kirabridge/console_assets/showbox.mjs";

const app = "threaddesk";
const seite = "rechts";
const baseUrl = "https://showbox.test/showbox/v1/";
const channel = "/showbox/v1/threaddesk/rechts/";
const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9ZQmcAAAAASUVORK5CYII=", "base64");

function sha256(bytes) {
  return createHash("sha256").update(bytes).digest("hex");
}

function packageFixture({ version = "1.0", number = 1, twoMedia = false, mediaDirectory = "medien" } = {}) {
  const firstPath = mediaDirectory + "/front.png";
  const secondPath = mediaDirectory + "/back.png";
  const media = { sha256: sha256(png), bytes: png.length };
  const project = {
    app, seite, kampagne: "intro", version, format: 1, dauer_ms: 9000,
    ebenen: [
      { typ: "bild", medium: firstPath, einblendung_ms: 100 },
      twoMedia ? { typ: "bild", medium: secondPath } : null,
      { typ: "text", text: "ThreadDesk" },
    ],
    medien: { [firstPath]: media, ...(twoMedia ? { [secondPath]: media } : {}) },
  };
  const bytes = Buffer.from(JSON.stringify(project));
  const pointer = {
    app, seite, kampagne: "intro", version, veroeffentlichung: number,
    paket: "pakete/intro/" + version + "/", sha256: sha256(bytes),
  };
  const responses = new Map([
    [channel + "current.json", JSON.stringify(pointer)],
    [channel + pointer.paket + "projekt.json", bytes],
    [channel + pointer.paket + firstPath, png],
    [channel + pointer.paket + secondPath, png],
  ]);
  return { project, pointer, bytes, responses };
}

function fetchFixture(responses, onRequest = () => {}) {
  return async (url, opts) => {
    onRequest(url, opts);
    if (!responses.has(url.pathname)) return new Response(null, { status: 404 });
    return new Response(responses.get(url.pathname));
  };
}

test("downloads and verifies every asset with bounded, anonymous requests", async () => {
  const fixture = packageFixture({ twoMedia: true });
  const result = await fetchCampaign({
    app, seite, baseUrl,
    fetcher: fetchFixture(fixture.responses, (url, options) => {
      assert.equal(url.origin, "https://showbox.test");
      assert.equal(options.credentials, "omit");
      assert.equal(options.redirect, "error");
      assert.equal(options.cache, url.pathname.endsWith("/current.json") ? "no-store" : "force-cache");
    }),
  });
  assert.deepEqual(result.pointer, fixture.pointer);
  assert.deepEqual(Object.keys(result.files), ["medien/front.png", "medien/back.png"]);
  assert.equal(result.project.ebenen[0].fadeIn, 100);
  assert.ok(result.files["medien/front.png"] instanceof ArrayBuffer);
  assert.deepEqual(Buffer.from(result.files["medien/front.png"]), png);
});

test("accepts rollback with a higher publication number and rejects stale or conflicting pointers", async () => {
  const active = packageFixture({ version: "2.0", number: 2 }).pointer;
  const rollback = packageFixture({ version: "1.0", number: 3 });
  const options = { app, seite, baseUrl, current: active };
  const next = await fetchCampaign({ ...options, fetcher: fetchFixture(rollback.responses) });
  assert.equal(next.pointer.version, "1.0");
  assert.equal(next.pointer.veroeffentlichung, 3);

  const old = packageFixture({ number: 1 });
  await assert.rejects(fetchCampaign({ ...options, fetcher: fetchFixture(old.responses) }), /Outdated/);
  const conflict = packageFixture({ number: 2 });
  await assert.rejects(fetchCampaign({ ...options, fetcher: fetchFixture(conflict.responses) }), /Inconsistent/);
  const unchanged = packageFixture({ version: "2.0", number: 2 });
  assert.equal(await fetchCampaign({ ...options, fetcher: fetchFixture(unchanged.responses) }), null);
});

test("aborts pending siblings when a declared asset fails verification", async () => {
  const fixture = packageFixture({ twoMedia: true });
  fixture.responses.set(channel + fixture.pointer.paket + "medien/front.png", Buffer.alloc(png.length));
  let cancelled = false;
  const standard = fetchFixture(fixture.responses);
  const fetcher = (url, options) => {
    if (!url.pathname.endsWith("/back.png")) return standard(url, options);
    return new Promise((resolve, reject) => {
      options.signal.addEventListener("abort", () => {
        cancelled = true;
        reject(options.signal.reason);
      }, { once: true });
    });
  };
  await assert.rejects(fetchCampaign({ app, seite, baseUrl, fetcher }), /checksum mismatch/);
  assert.equal(cancelled, true);
});

test("rejects foreign, unsafe, oversized and future-format data", () => {
  const { pointer, project } = packageFixture();
  assert.throws(() => validatePointer(pointer, app, "links"), /channel mismatch/);
  assert.throws(() => validatePointer({ ...pointer, paket: "../other/" }, app, seite), /package path/);
  assert.throws(() => validateProject({ ...project, format: 2 }, pointer), /Unsupported/);
  assert.throws(() => validateProject({
    ...project, medien: { "medien/front.png": { sha256: sha256(png), bytes: 42_000_000 } },
  }, pointer), /Invalid media manifest/);
  assert.throws(() => validateProject({
    ...project, ebenen: [{ typ: "text", text: "zu groß", einblendung_ms: 9001 }, null, null], medien: {},
  }, pointer), /fade timing/);
});

test("imports deflated and stored folder ZIPs with original media and rejects wrong side or incomplete package", async () => {
  const directory = await mkdtemp(join(tmpdir(), "showbox-zip-"));
  try {
    const folder = join(directory, "Private Kampagne");
    const { bytes } = packageFixture({ mediaDirectory: "Medien" });
    await mkdir(join(folder, "Medien"), { recursive: true });
    await writeFile(join(folder, "projekt.json"), bytes);
    await writeFile(join(folder, "Medien", "front.png"), png);
    execFileSync("zip", ["-q", "-r", "campaign.zip", "Private Kampagne"], { cwd: directory });
    const archive = new Blob([await readFile(join(directory, "campaign.zip"))]);
    const imported = await readCampaignZip(archive, app, seite);
    assert.equal(imported.pointer.kampagne, "intro");
    assert.equal(imported.project.ebenen[0].medium, "medien/front.png");
    assert.deepEqual(Buffer.from(imported.files["medien/front.png"]), png);
    await assert.rejects(readCampaignZip(archive, app, "links"), /identity mismatch/);

    execFileSync("zip", ["-q", "-0", "-r", "stored.zip", "Private Kampagne"], { cwd: directory });
    const stored = await readCampaignZip(new Blob([await readFile(join(directory, "stored.zip"))]), app, seite);
    assert.deepEqual(Buffer.from(stored.files["medien/front.png"]), png);

    execFileSync("zip", ["-q", "incomplete.zip", "Private Kampagne/projekt.json"], { cwd: directory });
    const incomplete = new Blob([await readFile(join(directory, "incomplete.zip"))]);
    await assert.rejects(readCampaignZip(incomplete, app, seite), /ZIP media/);
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});
