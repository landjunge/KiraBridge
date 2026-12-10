"""Exercise the shared protocol asset and its native logout observer."""

import shutil
import subprocess
from pathlib import Path

import pytest


def test_protocol_unauthorized_and_cross_window_logout_revoke_the_native_log():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required for the activity log scripts")
    root = Path(__file__).resolve().parents[1]
    bridge = root / "integrations/desktop/tauri/FamilyTauriProtocolWindow.swift"
    observer = bridge.read_text().split('scripts.addUserScript(WKUserScript(source: """\n', 1)[1]
    observer = (
        observer.split('\n            """', 1)[0]
        .replace(r"\(protocolURL.absoluteString)", "http://127.0.0.1:8766/protocol")
        .replace(r"\(revocationMessage)", "protocolSessionEnded")
    )
    script = (root / "src/kirabridge/console_assets/protocol.js").read_text()
    entry = (root / "src/kirabridge/console_assets/center.js").read_text()
    assert 'window.open("/protocol","kirabridge-protocol",' in entry
    fixture = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const observer = process.argv[1];
const protocol = process.argv[2];

function windowWithProtocol(status, href = "http://127.0.0.1:8766/protocol") {
    let closes = 0;
    const window = new EventTarget();
    const storage = { getItem: () => "synthetic-session" };
    const element = {
      addEventListener() {}, replaceChildren() {}, append() {}, querySelectorAll: () => [],
    };
    const document = {documentElement: {lang: "de"}, querySelectorAll: () => [],
                      getElementById: () => element, createElement: () => ({})};
    window.webkit = {messageHandlers: {protocolSessionEnded: {postMessage(body) {
        assert.equal(body, null);
        closes++;
    }}}};
    const context = vm.createContext({document, window, Event, localStorage: storage,
        location: {href}, setInterval() {}, async fetch(url, options) {
            assert.equal(url, "/api/control/protocol");
            assert.equal(options.headers.Authorization, "Bearer synthetic-session");
            assert.equal(options.credentials, "omit");
            assert.equal(options.cache, "no-store");
            assert.equal(options.redirect, "error");
            return {status, ok: status === 200, json: async () => status === 200
                ? {entries: [], last_seq: 0} : {error: "unauthorized"}};
        },
    });
    vm.runInContext(observer, context);
    const pending = vm.runInContext(protocol, context);
    return {get closes() { return closes; }, pending, storage, window};
}

function emitStorage(target, key, storageArea = target.storage) {
    const event = new Event("storage");
    Object.assign(event, {key, storageArea});
    target.window.dispatchEvent(event);
}

(async () => {
    const active = windowWithProtocol(200);
    await active.pending;
    assert.equal(active.closes, 0);
    emitStorage(active, "theme");
    emitStorage(active, "kirabridge.session", {});
    assert.equal(active.closes, 0);
    emitStorage(active, "kirabridge.session");
    assert.equal(active.closes, 1);
    const cleared = windowWithProtocol(200);
    await cleared.pending;
    emitStorage(cleared, null);
    assert.equal(cleared.closes, 1);
    const unauthorized = windowWithProtocol(401);
    await unauthorized.pending;
    assert.equal(unauthorized.closes, 1);
    const otherOrigin = windowWithProtocol(401, "http://localhost:8766/protocol");
    await otherOrigin.pending;
    emitStorage(otherOrigin, "kirabridge.session");
    assert.equal(otherOrigin.closes, 0);
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    subprocess.run([node, "-e", fixture, observer, script], check=True, timeout=10)
