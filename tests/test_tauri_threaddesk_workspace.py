"""Exercise the Tauri ThreadDesk read script without a console or token store."""

import shutil
import subprocess
from pathlib import Path

import pytest


def test_tauri_threaddesk_read_is_bound_to_the_authenticated_console():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for the native ThreadDesk read script")
    root = Path(__file__).resolve().parents[1]
    bridge = root / "integrations/desktop/tauri/FamilyTauriThreadDeskWorkspace.swift"
    script = bridge.read_text().split('private static let readScript = """\n', 1)[1]
    script = script.split('\n      """', 1)[0]
    fixture = r"""
const assert = require("node:assert/strict");
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
const read = new AsyncFunction(
  "location", "localStorage", "fetch", "AbortController", "path", process.argv[1],
);
async function probe({origin = "http://127.0.0.1:8766", pathname = "/", token = "fixture-only",
                      status = 200, replaceToken = false, fail = false} = {}) {
    const path = "/api/family/threaddesk/collection?slot=K1";
    const requests = [];
    const result = await read({origin, pathname}, {
        getItem(key) { assert.equal(key, "kirabridge.session"); return token; }
    }, async (url, options) => {
        requests.push({url, authorization: options.headers.Authorization,
            credentials: options.credentials, redirect: options.redirect, cache: options.cache});
        if (replaceToken) token = "different-session";
        if (fail) throw new Error("fixture transport failure");
        return {ok: status === 200, status, text: async () => '{"items":[]}'};
    }, AbortController, path);
    return {result, requests};
}
(async () => {
    assert.deepEqual(await probe(), {
        result: {status: 200, body: '{"items":[]}'},
        requests: [{url: "/api/family/threaddesk/collection?slot=K1",
          authorization: "Bearer fixture-only",
                    credentials: "omit", redirect: "error", cache: "no-store"}],
    });
    for (const other of [{origin: "http://localhost:8766"}, {pathname: "/protocol"}]) {
        assert.deepEqual(await probe(other), {result: null, requests: []});
    }
    assert.deepEqual(await probe({token: ""}), {result: {status: 401}, requests: []});
    assert.deepEqual((await probe({replaceToken: true})).result, {status: 401});
    assert.deepEqual((await probe({status: 401})).result, {status: 401, body: null});
    assert.deepEqual((await probe({status: 403})).result, {status: 403, body: null});
    assert.equal((await probe({fail: true})).result, null);
})().catch(err => { console.error(err); process.exitCode = 1; });
"""
    subprocess.run([node, "-e", fixture, script], check=True, timeout=10)
