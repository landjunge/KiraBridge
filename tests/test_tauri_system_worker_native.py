"""Exercise the shared worker's request boundary without starting the real worker or Cocoa."""

import platform
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def test_tauri_worker_review_and_family_dispatch_use_the_existing_native_contract(tmp_path):
    if sys.platform != "darwin" or not shutil.which("xcrun"):
        pytest.skip("macOS SDK required")
    repo = Path(__file__).resolve().parents[1]
    desktop = repo / "integrations/desktop"
    sources = (
        "DesktopConsoleBootstrap.swift",
        "FamilyConfiguration.swift",
        "FamilySwitchLogic.swift",
        "FamilyWindowBroker.swift",
        "FamilyWindowNative.swift",
        "SystemBridge.swift",
        "SystemControl.swift",
        "SystemServices.swift",
        "SystemKeyboard.swift",
        "SystemShortcuts.swift",
        "SystemSpecialKeys.swift",
        "SystemMouse.swift",
        "tauri/TauriSystemWorker.swift",
    )
    binary = tmp_path / "worker-fixture"
    built = subprocess.run(
        [
            "xcrun",
            "swiftc",
            "-swift-version",
            "5",
            "-D",
            "FAMILY_WINDOW_BROKER",
            "-target",
            f"{platform.machine()}-apple-macosx12.0",
            "-parse-as-library",
            *(str(desktop / name) for name in sources),
            str(repo / "tests/fixtures/desktop_bootstrap/TauriWorkerHarness.swift"),
            "-o",
            str(binary),
        ],
        capture_output=True,
        text=True,
        timeout=100,
    )
    assert built.returncode == 0, built.stderr
    result = subprocess.run(
        [str(binary)], capture_output=True, text=True, timeout=10, env={"PATH": "/usr/bin:/bin"}
    )
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert result.stdout == (
        "Shared worker: Review blocked before metadata; exact Family frames dispatched only"
        " to the fixture broker\n"
    )
