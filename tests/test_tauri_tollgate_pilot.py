"""Exercise the Tauri pilot coordinator with stand-ins for its owned dashboard."""

import platform
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def test_tauri_pilot_reuses_the_dashboard_and_drains_a_late_owned_start(tmp_path):
    if sys.platform != "darwin" or not shutil.which("xcrun"):
        pytest.skip("macOS SDK required")
    root = Path(__file__).resolve().parents[1]
    desktop = root / "integrations/desktop"
    sources = (
        "DesktopConsoleBootstrap.swift",
        "FamilyConfiguration.swift",
        "FamilyWindowBroker.swift",
        "FamilyWindowNative.swift",
        "SystemBridge.swift",
        "SystemControl.swift",
        "SystemServices.swift",
        "SystemKeyboard.swift",
        "SystemShortcuts.swift",
        "SystemSpecialKeys.swift",
        "SystemMouse.swift",
        "TollGateFamily.swift",
        "tauri/FamilyTauriTollGatePilot.swift",
    )
    binary = tmp_path / "pilot-fixture"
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
            str(root / "tests/fixtures/tollgate_family/TauriPilot.swift"),
            "-o",
            str(binary),
        ],
        capture_output=True,
        text=True,
        timeout=100,
    )
    assert built.returncode == 0, built.stderr
    result = subprocess.run(
        [str(binary)],
        capture_output=True,
        text=True,
        timeout=10,
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "CFFIXED_USER_HOME": str(tmp_path)},
    )
    assert result.returncode == 0, result.stderr
    assert (
        result.stdout
        == "opt-in fixture auth, retained view, natural end, late startup and single cleanup\n"
    )
