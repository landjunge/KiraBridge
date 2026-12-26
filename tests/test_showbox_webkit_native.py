"""Verify the Showbox panel route in a real isolated macOS WKWebView."""

import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest


def checked(args, timeout=60, **kwargs):
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout, **kwargs)
    assert result.returncode == 0, result.stderr + result.stdout
    return result.stdout.strip()


@pytest.mark.skipif(
    sys.platform != "darwin" or not shutil.which("xcrun"), reason="WKWebView requires macOS"
)
@pytest.mark.parametrize(("app", "side"), [("kirabridge", "links"), ("kiros", "rechts")])
def test_showbox_panel_cors_and_render_in_native_webkit(tmp_path, app, side):
    root = Path(__file__).resolve().parents[1]
    fixture_dir = tmp_path / "isolated-console"
    fixture_dir.mkdir(mode=0o700)
    binary = tmp_path / "showbox-webkit-fixture"
    source = root / "tests/fixtures/showbox_webkit/Panel.swift"
    checked(
        [
            "xcrun",
            "swiftc",
            "-parse-as-library",
            "-swift-version",
            "5",
            "-target",
            f"{platform.machine()}-apple-macosx12.0",
            "-framework",
            "Cocoa",
            "-framework",
            "WebKit",
            str(source),
            "-o",
            str(binary),
        ],
        timeout=120,
    )

    env = os.environ.copy()
    env["HOME"] = str(tmp_path / "home")
    Path(env["HOME"]).mkdir(mode=0o700)
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join(
        item for item in (str(root / "src"), existing_pythonpath) if item
    )
    server = subprocess.Popen(
        [sys.executable, str(root / "tests/console_fixture_server.py"), str(fixture_dir)],
        cwd=root,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        fixture_path = fixture_dir / "fixture.json"
        deadline = time.monotonic() + 12
        while not fixture_path.is_file() and server.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert fixture_path.is_file(), f"isolated console did not start; exit={server.poll()}"
        fixture = json.loads(fixture_path.read_text())
        result = subprocess.run(
            [
                str(binary),
                fixture["url"] + f"/showbox-panel?app={app}&seite={side}&lang=en&theme=dark",
            ],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=40,
        )
        assert result.returncode == 0, result.stderr + result.stdout
        observed = json.loads(result.stdout)
        assert observed["state"] == "ready"
        assert observed["app"] == app
        assert observed["side"] == side
        help_file = root / f"src/kirabridge/console_assets/hilfe-{app}.json"
        entries = [e for g in json.loads(help_file.read_text())["gruppen"] for e in g["eintraege"]]
        assert observed["film"] is True
        assert observed["helpCount"] == len(entries)
        assert observed["newsCount"] > 0
        assert observed["buttonCount"] == 4
        assert observed["accessibleButtons"][:2] == ["Next campaign", "Previous campaign"]
        assert observed["accessibleButtons"][2] in {"Play", "Stop"}
        assert observed["accessibleButtons"][3] == "Unmute"
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
