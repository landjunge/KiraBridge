"""Exercise the native KirOS workspace with two real, owned shell PTYs."""

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def checked(args, timeout=100, **kwargs):
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout, **kwargs)
    assert result.returncode == 0, result.stderr + result.stdout
    return result.stdout


@pytest.mark.skipif(
    sys.platform != "darwin" or not shutil.which("xcrun"), reason="macOS WebKit fixture"
)
def test_kiros_workspace_keeps_pty_and_renderer_across_layouts(tmp_path):
    root = Path(__file__).resolve().parents[1]
    desktop = root / "integrations/desktop"
    pty = desktop / "pty"
    harness = root / "tests/fixtures/kiros_workspace/Session.swift"
    palette = tmp_path / "FamilyPalette.swift"
    marker = "// MARK: ProductHeader.swift"
    source = (desktop / "FamilyShell.swift").read_text()
    assert source.count(marker) == 1
    palette.write_text(source.split(marker)[0])

    launcher = tmp_path / "FamilyPTYChild"
    transport = tmp_path / "FamilyOwnedPTY.o"
    clang = ["xcrun", "clang", "-mmacosx-version-min=12.0"]
    checked([*clang, pty / "FamilyPTYChild.c", "-o", launcher])
    checked([*clang, "-c", pty / "FamilyOwnedPTY.c", "-o", transport])
    binary = tmp_path / "workspace-fixture"
    names = (
        "FamilyTerminal.swift",
        "KirOSWorkspaceModel.swift",
        "KirOSWorkspace.swift",
        "FamilySidebar.swift",
        "FamilyComponents.swift",
        "FamilyData.swift",
        "FamilyInspector.swift",
    )
    sources = [desktop / name for name in names]
    for path in sources:
        shutil.copyfile(path, tmp_path / path.name)
    checked(
        [
            "xcrun",
            "swiftc",
            "-whole-module-optimization",
            "-swift-version",
            "5",
            "-target",
            f"{platform.machine()}-apple-macosx12.0",
            "-import-objc-header",
            pty / "FamilyOwnedPTY.h",
            palette,
            *(tmp_path / path.name for path in sources),
            harness,
            transport,
            "-o",
            binary,
        ]
    )
    fixture = tmp_path / "worker.sh"
    fixture.write_text(
        """#!/bin/sh
[ -t 0 ] || exit 126
printf 'owned-fixture: %s\\n' "$$"
while IFS= read -r line; do
    if [ "$line" = size ]; then
        printf 'owned-size: %s\\n' "$(stty size)"
    else
        printf 'owned-echo: %s\\n' "$line"
    fi
done
"""
    )
    fixture.chmod(0o700)
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}
    if capture_path := os.environ.get("KIROS_WORKSPACE_CAPTURE"):
        env["KIROS_WORKSPACE_CAPTURE"] = capture_path
    output = checked(
        [
            binary,
            tmp_path / "isolated-config" / "workspace.json",
            launcher,
            pty / "web/index.html",
            fixture,
        ],
        env=env,
    )
    assert "Two real PTYs retained across layouts, detach, reattach and team changes" in output
