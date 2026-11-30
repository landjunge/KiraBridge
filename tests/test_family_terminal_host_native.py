"""Detached native Family header and terminal fixture. No app, vault or model."""

import platform
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(
    sys.platform != "darwin" or not shutil.which("xcrun"), reason="macOS WebKit fixture"
)
def test_family_header_retains_own_terminal(tmp_path):
    root = Path(__file__).resolve().parents[1]
    desktop = root / "integrations/desktop"
    pty = desktop / "pty"
    harness = root / "tests/fixtures/family_terminal/Host.swift"
    main = (desktop / "main.swift").read_text()
    marker = 'if CommandLine.arguments == [CommandLine.arguments[0], "--system-operation"]'
    assert main.count(marker) == 1
    entry = tmp_path / "main.swift"
    entry.write_text(main.split(marker)[0] + harness.read_text())

    def checked(argv, **kwargs):
        result = subprocess.run(argv, capture_output=True, text=True, timeout=100, **kwargs)
        assert result.returncode == 0, result.stderr + result.stdout
        return result.stdout

    launcher = tmp_path / "FamilyPTYChild"
    transport = tmp_path / "FamilyOwnedPTY.o"
    clang = ["xcrun", "clang", "-mmacosx-version-min=12.0"]
    checked([*clang, str(pty / "FamilyPTYChild.c"), "-o", str(launcher)])
    checked([*clang, "-c", str(pty / "FamilyOwnedPTY.c"), "-o", str(transport)])
    binary = tmp_path / "family-terminal-fixture"
    checked(
        [
            "xcrun",
            "swiftc",
            "-whole-module-optimization",
            "-swift-version",
            "5",
            "-D",
            "FAMILY_WINDOW_BROKER",
            "-target",
            f"{platform.machine()}-apple-macosx12.0",
            "-import-objc-header",
            str(pty / "FamilyOwnedPTY.h"),
            str(entry),
            *sorted(str(path) for path in desktop.glob("*.swift") if path.name != "main.swift"),
            str(transport),
            "-framework",
            "Carbon",
            "-framework",
            "ScreenCaptureKit",
            "-framework",
            "UserNotifications",
            "-framework",
            "CoreAudio",
            "-framework",
            "IOKit",
            "-o",
            str(binary),
        ]
    )
    output = checked(
        [str(binary), str(launcher), str(pty / "web/index.html")],
        cwd=tmp_path,
    )
    assert "retained genuine terminal renderer and PTY, no windows opened" in output
