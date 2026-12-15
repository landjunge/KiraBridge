"""Exercise the native KirOS workspace with real, owned shell PTYs."""

import os
import platform
import shutil
import subprocess
import sys
import tempfile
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
    palette = desktop / "FamilyViewSupport.swift"

    launcher = tmp_path / "FamilyPTYChild"
    transport = tmp_path / "FamilyOwnedPTY.o"
    clang = ["xcrun", "clang", "-mmacosx-version-min=12.0"]
    checked([*clang, pty / "FamilyPTYChild.c", "-o", launcher])
    checked([*clang, "-c", pty / "FamilyOwnedPTY.c", "-o", transport])
    binary = tmp_path / "workspace-fixture"
    names = (
        "FamilyTerminal.swift",
        "KirOSTerminalSocket.swift",
        "KirOSWorkspaceModel.swift",
        "KirOSWorkspace.swift",
        "FamilySidebar.swift",
        "FamilyComponents.swift",
        "FamilyData.swift",
        "FamilyInspector.swift",
        "KirOSResultsView.swift",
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
    if [ "$line" = model-menu ]; then
        saved_terminal=$(stty -g)
        stty -icanon -echo min 1 time 0
        printf '%s\\n' 'Select Model and Effort' \
            '  1. GPT-Fixture  Free choice.' \
            '› 2. GPT-Previous (current)  Current choice.' \
            'enter select · esc back'
        arrow=$(dd bs=1 count=3 2>/dev/null)
        if [ "$arrow" = "$(printf '\\033[A')" ]; then
            printf '%s\\n' 'Select Model and Effort' \
                '› 1. GPT-Fixture  Ready choice.' \
                '  2. GPT-Previous (current)  Current choice.' \
                'enter select · esc back'
            key=$(dd bs=1 count=1 2>/dev/null)
            if [ -z "$key" ]; then
                printf '%s\\n' 'Select Reasoning Level for GPT-Fixture' \
                    '› 1. Low (default)  Short.' '  2. Medium  Deeper.' \
                    'enter default · s session · esc back'
                apply=$(dd bs=1 count=1 2>/dev/null)
                if [ "$apply" = s ]; then
                    printf 'fixture-model-confirmed\\n'
                fi
            fi
        fi
        stty "$saved_terminal"
    elif [ "$line" = size ]; then
        printf 'owned-size: %s\\n' "$(stty size)"
    else
        printf 'owned-echo: %s\\n' "$line"
    fi
done
"""
    )
    fixture.chmod(0o700)
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "PYTHONPATH": str(root / "src")}
    if capture_path := os.environ.get("KIROS_WORKSPACE_CAPTURE"):
        env["KIROS_WORKSPACE_CAPTURE"] = capture_path
    with tempfile.TemporaryDirectory(prefix="kiros-pty-", dir="/tmp") as sockets:
        env["KIROS_FIXTURE_SOCKET_DIR"] = sockets
        env["KIROS_FIXTURE_PYTHON"] = sys.executable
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
    assert "Solo shows Add worker, confirms the card, and offers a separate visible Start" in output
    assert "Exact visible worker received a direct inbox probe" in output
    assert "Command-V filled the visible terminal and waited for explicit Return" in output
    assert "Explicit Start opened the solo worker terminal in the same workspace" in output
    assert "Both exact KirOS terminal endpoints respected process identity" in output
    assert "Native model confirmation wrote Return once for the exact highlighted choice" in output
    assert "Two real PTYs retained across layouts, detach, reattach and team changes" in output
