"""Original header assets must load under the console's real CSP and MIME guard."""

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest

from kirabridge.approval_console import ORIGIN, ApprovalConsole
from kirabridge.operator_application import operator_application


async def test_all_five_original_images_are_served_under_existing_console_boundary(bridge):
    app = ApprovalConsole(operator_application(bridge), "isolated-five-tool-key-" + "x" * 48)
    assets = Path(__file__).resolve().parents[1] / "src/kirabridge/console_assets"
    manifest = json.loads((assets / "networkpunkt-appbar-assets.json").read_text())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        page = await client.get("/")
        assert page.text.count("data-product-header") == 1
        assert "img-src 'self'" in page.headers["content-security-policy"]
        assert "unsafe-inline" not in page.headers["content-security-policy"]
        for item in manifest["files"]:
            response = await client.get("/" + item["file"])
            assert response.status_code == 200
            assert response.headers["content-type"] == "image/png"
            assert hashlib.sha256(response.content).hexdigest() == item["sha256"]
        assert (await client.get("/networkpunkt-product-header.js")).status_code == 200
        wordmark = await client.get("/kirabridge-wordmark.svg")
        assert wordmark.headers["content-type"] == "image/svg+xml"
        original = assets.parents[2] / "assets/design/wordmarks/KiraBridge-dark.svg"
        assert wordmark.content == original.read_bytes()
        assert (await client.get("/api/control/status")).status_code == 401


def _run_open_kiros(outcomes, tauri_dock=True, clicks=1):
    """Run the real openKirOS source in node with stubbed bridge/dialog."""
    root = Path(__file__).resolve().parents[1]
    header = (root / "src/kirabridge/console_assets/product-header.js").read_text()
    body = header.split("// kiros-open:start")[1].split("// kiros-open:end")[0]
    script = """
const body = process.argv[1];
const cfg = JSON.parse(process.argv[2]);
const calls = [], shown = [];
let release;
const gate = new Promise(r => { release = r; });
const window = { __kbFamilySwitch: cfg.outcomes === null ? undefined : async id => {
  calls.push(id);
  const value = cfg.outcomes[Math.min(calls.length - 1, cfg.outcomes.length - 1)];
  await gate;
  if (value && value.throw) throw Object.assign(new Error(value.throw), { code: value.throw });
  return value;
} };
const tauriDock = cfg.tauriDock, locale = "de";
const say = (de) => shown.push(de);
const showHint = () => shown.push("hint"), showMissing = () => shown.push("missing"),
  showUncertain = () => shown.push("uncertain");
(async () => {
  const fn = new Function("window", "tauriDock", "showHint", "showMissing", "showUncertain",
    body + "; return openKirOS;")(window, tauriDock, showHint, showMissing, showUncertain);
  const pending = [];
  for (let i = 0; i < cfg.clicks; i++) pending.push(fn());
  await new Promise(r => setTimeout(r, 5));
  const during = calls.length;
  release();
  await Promise.all(pending);
  await fn();
  console.log(JSON.stringify({ calls, shown, during }));
})();
"""
    result = subprocess.run(
        [
            "node",
            "-e",
            script,
            body,
            json.dumps({"outcomes": outcomes, "tauriDock": tauri_dock, "clicks": clicks}),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="node required")
@pytest.mark.parametrize(
    ("outcome", "shown"),
    [
        ("focused", []),
        ("failed", []),
        ("uncertain", ["uncertain"]),
        ("missing", ["missing"]),
        ("surprise", ["uncertain"]),
        ({"throw": "family_target_invalid"}, ["missing"]),
        ({"throw": "boom"}, ["uncertain"]),
    ],
)
def test_tauri_dock_kiros_outcomes_have_one_action_path(outcome, shown):
    result = _run_open_kiros([outcome])
    # one broker call for the click, one for the follow-up call after the pending lock released
    assert result["calls"] == ["kiros", "kiros"]
    assert result["shown"] == shown * 2


@pytest.mark.skipif(shutil.which("node") is None, reason="node required")
def test_tauri_dock_kiros_double_click_starts_one_switch():
    result = _run_open_kiros(["focused"], clicks=3)
    assert result["during"] == 1
    assert result["calls"] == ["kiros", "kiros"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node required")
def test_kiros_without_bridge_or_in_browser():
    assert _run_open_kiros(None)["shown"] == ["missing", "missing"]
    browser = _run_open_kiros(["focused"], tauri_dock=False)
    assert browser["calls"] == [] and browser["shown"] == ["hint", "hint"]


def test_kiros_has_no_dead_local_fallback_and_swift_maps_unregistered_to_missing():
    root = Path(__file__).resolve().parents[1]
    header = (root / "src/kirabridge/console_assets/product-header.js").read_text()
    assert 'openDockWorkspace("kiros")' not in header
    logic = (root / "integrations/desktop/FamilySwitchLogic.swift").read_text()
    assert '"family_target_invalid" ? "missing"' in logic
    assert '"kiros"' in logic.split("familySwitchCatalogIDs")[1].split("]")[0]
