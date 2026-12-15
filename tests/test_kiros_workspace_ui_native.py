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


def offline_codex_fixture(tmp_path, binary, catalogue):
    import shlex

    root = tmp_path.resolve()
    codex_home, temp = root / "codex-home", root / "codex-tmp"
    codex_home.mkdir()
    temp.mkdir()
    config = codex_home / "config.toml"
    model_catalogue = root / "models.json"
    shutil.copyfile(catalogue, model_catalogue)
    config.write_text(
        'check_for_update_on_startup = false\n'
        'cli_auth_credentials_store = "file"\n'
        'model = "gpt-6.3-astra"\n'
        f'model_catalog_json = "{model_catalogue}"\n'
        "[tui]\nscreen_reader_detection_done = true\n"
    )
    auth = codex_home / "auth.json"
    auth.write_text('{"auth_mode":"apikey","OPENAI_API_KEY":"synthetic-offline-probe"}\n')
    auth.chmod(0o600)
    sandbox = root / "codex.sb"
    sandbox.write_text(
        '(version 1)(allow default)(deny network*)(deny file-write*)'
        f'(allow file-write* (subpath "{root}") (literal "/dev/tty") '
        '(literal "/dev/null") (regex #"^/dev/ttys[0-9]+$"))'
    )
    fixture = root / "offline-codex"
    arguments = [
        "/usr/bin/env", "-i", f"HOME={root}", f"CODEX_HOME={codex_home}", f"TMPDIR={temp}",
        "PATH=/usr/bin:/bin", "TERM=xterm-256color", "LANG=en_US.UTF-8",
        "/usr/bin/sandbox-exec", "-f", str(sandbox), str(Path(binary).resolve()), "--no-daemon",
        "--no-alt-screen", "--sandbox", "read-only", "--ask-for-approval", "never",
    ]
    fixture.write_text(f"#!/bin/sh\ncd {shlex.quote(str(root))} || exit 1\nexec {shlex.join(arguments)}\n")
    fixture.chmod(0o700)
    return fixture, config


def compile_workspace_fixture(tmp_path):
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
    return binary, launcher, pty / "web/index.html"


@pytest.mark.skipif(
    sys.platform != "darwin" or not shutil.which("xcrun"), reason="macOS WebKit fixture"
)
@pytest.mark.parametrize("real_codex", [False, True])
def test_kiros_workspace_keeps_pty_and_renderer_across_layouts(tmp_path, real_codex):
    if real_codex and not (os.environ.get("KIROS_REAL_CODEX") and os.environ.get("KIROS_REAL_CODEX_CATALOG")):
        pytest.skip("Set the isolated Codex binary and its embedded test model catalogue")
    binary, launcher, document = compile_workspace_fixture(tmp_path)
    root = Path(__file__).resolve().parents[1]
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
    if real_codex:
        fixture, config = offline_codex_fixture(
            tmp_path, os.environ["KIROS_REAL_CODEX"], os.environ["KIROS_REAL_CODEX_CATALOG"],
        )
        original_config = config.read_bytes()
        env["KIROS_REAL_CODEX_PROBE"] = "1"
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
                document,
                fixture,
            ],
            env=env,
        )
    if real_codex:
        assert "Real Codex changed model in the same native KirOS PTY without changing defaults" in output
        assert config.read_bytes() == original_config
        return
    assert "Solo shows Add worker, confirms the card, and offers a separate visible Start" in output
    assert "Exact visible worker received a direct inbox probe" in output
    assert "Command-V filled the visible terminal and waited for explicit Return" in output
    assert "Explicit Start opened the solo worker terminal in the same workspace" in output
    assert "Both exact KirOS terminal endpoints respected process identity" in output
    assert "Native model confirmation wrote Return once for the exact highlighted choice" in output
    assert "Two real PTYs retained across layouts, detach, reattach and team changes" in output
