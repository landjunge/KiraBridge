"""Run the product readiness script with synthetic HTTP responses and no server."""

import shutil
import subprocess
from pathlib import Path

import pytest


def test_product_console_requires_authentication_and_owned_document():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for the native console readiness script")
    root = Path(__file__).resolve().parents[1]
    bridge = root / "integrations/desktop/tauri/DesktopConsoleTauriBootstrap.swift"
    script = bridge.read_text().split('private let authenticatedConsoleProbe = """\n', 1)[1]
    script = script.split('\n"""', 1)[0]
    fixture = r"""
const assert = require("node:assert/strict");
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
const probe = new AsyncFunction(
  "location", "document", "localStorage", "fetch", "retryStartup", process.argv[1],
);
async function check({origin = "http://127.0.0.1:8766", path = "/", shell = true,
                      session = "synthetic-ticket", status = 200, wellFormed = true,
                      revokeWhileFetching = false, retryStartup = false, secondStatus = status,
                      transientNetwork = false, revokeBeforeRetry = false}) {
    const calls = [];
    const result = await probe({origin, pathname: path},
        {querySelector: () => shell ? {} : null},
        {getItem: key => key === "kirabridge.session" ? session : null},
        async (url, options) => {
            calls.push([url, options.headers.Authorization, options.redirect, options.cache]);
            if (revokeWhileFetching) session = "";
            if (calls.length === 1 && revokeBeforeRetry) setTimeout(() => { session = ""; }, 0);
            if (calls.length === 1 && transientNetwork) throw Error("synthetic transport loss");
            return {status: calls.length === 1 ? status : secondStatus,
                    json: async () => wellFormed ? {bridge: {}, services: []} : {}};
        }, retryStartup);
    return {result, calls};
}
(async () => {
    assert.deepEqual(await check({}), {
        result: true,
        calls: [["/api/control/status", "Bearer synthetic-ticket", "error", "no-store"]],
    });
    for (const alternate of [
        {origin: "http://localhost:8766"}, {origin: "tauri://localhost"}, {path: "/login"},
        {shell: false}, {session: ""},
    ]) {
        assert.deepEqual(await check(alternate), {result: false, calls: []});
    }
    for (const alternate of [
        {status: 401}, {status: 403}, {wellFormed: false},
    ]) {
        const rejected = await check({...alternate, retryStartup: true, secondStatus: 200});
        assert.equal(rejected.result, false);
        assert.equal(rejected.calls.length, 1);
    }
    assert.equal((await check({revokeWhileFetching: true})).result, false);
    for (const transient of [{status: 503}, {transientNetwork: true}]) {
        const startup = await check({...transient, retryStartup: true, secondStatus: 200});
        assert.equal(startup.result, true);
        assert.equal(startup.calls.length, 2);
        assert.deepEqual(startup.calls[0], startup.calls[1]);
        const operational = await check({...transient, secondStatus: 200});
        assert.equal(operational.result, false);
        assert.equal(operational.calls.length, 1);
    }
    const unavailable = await check({status: 503, retryStartup: true});
    assert.equal(unavailable.result, false);
    assert.equal(unavailable.calls.length, 2);
    const revoked = await check({
      status: 503, retryStartup: true, secondStatus: 200, revokeBeforeRetry: true,
    });
    assert.equal(revoked.result, false);
    assert.equal(revoked.calls.length, 1);
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    subprocess.run([node, "-e", fixture, script], check=True, timeout=10)
