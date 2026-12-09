"""Compile and exercise the native Family Showbox sidebar tabs without any network or console."""

import platform
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(
    sys.platform != "darwin" or not shutil.which("xcrun"), reason="macOS AppKit required"
)
def test_native_family_showbox_tabs(tmp_path):
    root = Path(__file__).resolve().parents[1]
    desktop = root / "integrations/desktop"
    shell = (desktop / "FamilyShell.swift").read_text()
    common = tmp_path / "FamilySupport.swift"
    palette = shell.split("// MARK: ProductHeader.swift", 1)[0]
    collections = shell.split("enum FamilyWorkArea:", 1)[1].split(
        "final class FamilyCollectionBar", 1
    )[0]
    language = (
        (desktop / "KirOSWorkspace.swift")
        .read_text()
        .split("func workspaceText", 1)[1]
        .split("\n}", 1)[0]
    )
    common.write_text(
        palette
        + "\nenum FamilyWorkArea:"
        + collections
        + "\nfunc workspaceText"
        + language
        + "\n}\n"
    )
    binary = tmp_path / "family-showbox-tabs-fixture"
    command = [
        "xcrun",
        "swiftc",
        "-whole-module-optimization",
        "-swift-version",
        "5",
        "-target",
        f"{platform.machine()}-apple-macosx12.0",
        str(common),
        str(desktop / "FamilyComponents.swift"),
        str(desktop / "FamilyShowbox.swift"),
        str(root / "tests/fixtures/showbox_tabs/View.swift"),
        "-o",
        str(binary),
    ]
    built = subprocess.run(command, capture_output=True, text=True, timeout=100)
    assert built.returncode == 0, built.stderr
    result = subprocess.run([binary], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr + result.stdout
    assert "Family Showbox tabs" in result.stdout and "passed" in result.stdout
