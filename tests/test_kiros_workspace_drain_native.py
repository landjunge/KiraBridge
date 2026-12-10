"""Exercise the shared workspace's receipt state without AppKit or a PTY."""

import platform
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def test_workspace_joins_exact_pane_cleanup_before_a_window_may_close(tmp_path):
    if sys.platform != "darwin" or not shutil.which("xcrun"):
        pytest.skip("macOS Swift compiler required")
    root = Path(__file__).resolve().parents[1]
    source = (root / "integrations/desktop/KirOSWorkspace.swift").read_text()
    start = "@MainActor\nfinal class KirOSWorkspaceDrain"
    end = "/// The saved pane is a layout slot."
    assert source.count(start) == source.count(end) == 1
    native = tmp_path / "KirOSWorkspaceDrain.swift"
    native.write_text("import Foundation\n\n" + start + source.split(start, 1)[1].split(end, 1)[0])
    fixture = root / "tests/fixtures/kiros_workspace/Drain.swift"
    binary = tmp_path / "workspace-drain"
    compiled = subprocess.run(
        [
            "xcrun",
            "swiftc",
            "-swift-version",
            "5",
            "-parse-as-library",
            "-target",
            f"{platform.machine()}-apple-macosx12.0",
            str(native),
            str(fixture),
            "-o",
            str(binary),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert compiled.returncode == 0, compiled.stderr
    result = subprocess.run(
        [str(binary)],
        capture_output=True,
        text=True,
        timeout=10,
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == (
        "exact owned pane identity, duplicate drain, late start, unconfirmed cleanup, empty drain\n"
    )
