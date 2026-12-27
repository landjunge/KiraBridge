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
        "check_for_update_on_startup = false\n"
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
        "(version 1)(allow default)(deny network*)(deny file-write*)"
        f'(allow file-write* (subpath "{root}") (literal "/dev/tty") '
        '(literal "/dev/null") (regex #"^/dev/ttys[0-9]+$"))'
    )
    fixture = root / "offline-codex"
    arguments = [
        "/usr/bin/env",
        "-i",
        f"HOME={root}",
        f"CODEX_HOME={codex_home}",
        f"TMPDIR={temp}",
        "PATH=/usr/bin:/bin",
        "TERM=xterm-256color",
        "LANG=en_US.UTF-8",
        "/usr/bin/sandbox-exec",
        "-f",
        str(sandbox),
        str(Path(binary).resolve()),
        "--no-daemon",
        "--no-alt-screen",
        "--sandbox",
        "read-only",
        "--ask-for-approval",
        "never",
    ]
    fixture.write_text(
        f"#!/bin/sh\ncd {shlex.quote(str(root))} || exit 1\nexec {shlex.join(arguments)}\n"
    )
    fixture.chmod(0o700)
    return fixture, config


def offline_opencode_fixture(tmp_path, binary):
    import shlex

    root = tmp_path.resolve()
    environment = {
        "HOME": str(root),
        "TMPDIR": str(root / "tmp"),
        "XDG_STATE_HOME": str(root / "worker-state"),
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_DATA_HOME": str(root / "data"),
        "XDG_CACHE_HOME": str(root / "cache"),
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "TERM": "xterm-256color",
        "LANG": "en_US.UTF-8",
        "OPENCODE_DISABLE_MODELS_FETCH": "true",
        "OPENCODE_DISABLE_AUTOUPDATE": "true",
        "OPENCODE_DISABLE_DEFAULT_PLUGINS": "true",
        "OPENCODE_CONFIG_CONTENT": '{"autoupdate":false,"share":"disabled"}',
    }
    for key in ("TMPDIR", "XDG_STATE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
        Path(environment[key]).mkdir()
    other_peer = root / "other-worker-state" / "opencode" / "model.json"
    other_peer.parent.mkdir(parents=True)
    other_peer.write_text('{"recent":[]}\n')
    sandbox = root / "opencode.sb"
    sandbox.write_text(
        "(version 1)(allow default)(deny network*)(deny file-write*)"
        '(allow network-bind (local ip "localhost:*"))'
        '(allow network-inbound (local ip "localhost:*"))'
        '(allow network-outbound (remote ip "localhost:*"))'
        f'(allow file-write* (subpath "{root}") (literal "/dev/tty") '
        '(literal "/dev/null") (regex #"^/dev/ttys[0-9]+$"))'
    )
    fixture = root / "offline-opencode"
    arguments = [
        "/usr/bin/env",
        "-i",
        *(f"{name}={value}" for name, value in environment.items()),
        "/usr/bin/sandbox-exec",
        "-f",
        str(sandbox),
        str(Path(binary).resolve()),
        "--pure",
        "--hostname",
        "127.0.0.1",
        "--port",
        "0",
        "--model",
        "opencode/big-pickle",
        str(root),
    ]
    fixture.write_text(
        f"#!/bin/sh\ncd {shlex.quote(str(root))} || exit 1\nexec {shlex.join(arguments)}\n"
    )
    fixture.chmod(0o700)
    return fixture, root / "worker-state" / "opencode" / "model.json", other_peer


def offline_claude_fixture(tmp_path, binary):
    import json
    import shlex

    root = tmp_path.resolve()
    config = root / "claude-config"
    config.mkdir()
    key = "synthetic-offline-fixture"
    (config / ".claude.json").write_text(
        json.dumps(
            {
                "hasCompletedOnboarding": True,
                "theme": "dark",
                "customApiKeyResponses": {"approved": [key[-20:]], "rejected": []},
                "projects": {str(root): {"hasTrustDialogAccepted": True}},
            }
        )
    )
    sandbox = root / "claude.sb"
    sandbox.write_text(
        "(version 1)(allow default)(deny network*)(deny file-write*)"
        f'(allow file-write* (subpath "{root}") (literal "/dev/tty") '
        '(literal "/dev/null") (regex #"^/dev/ttys[0-9]+$"))'
    )
    fixture = root / "offline-claude"
    arguments = [
        "/usr/bin/env",
        "-i",
        f"HOME={root}",
        f"TMPDIR={root}",
        f"CLAUDE_CONFIG_DIR={config}",
        "PATH=/usr/bin:/bin:/usr/sbin:/sbin",
        "TERM=xterm-256color",
        "LANG=en_US.UTF-8",
        f"ANTHROPIC_API_KEY={key}",
        "ANTHROPIC_BASE_URL=http://127.0.0.1:1",
        "DISABLE_AUTOUPDATER=1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1",
        "CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION=false",
        "/usr/bin/sandbox-exec",
        "-f",
        str(sandbox),
        str(Path(binary).resolve()),
        "--model",
        "sonnet",
    ]
    fixture.write_text(
        f"#!/bin/sh\ncd {shlex.quote(str(root))} || exit 1\nexec {shlex.join(arguments)}\n"
    )
    fixture.chmod(0o700)
    return fixture, config / "settings.json"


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
        ],
        timeout=900,
    )
    return binary, launcher, pty / "web/index.html"


@pytest.mark.skipif(
    sys.platform != "darwin" or not shutil.which("xcrun"), reason="macOS WebKit fixture"
)
@pytest.mark.parametrize("cli", ["shell", "codex", "opencode", "claude"])
def test_kiros_workspace_keeps_pty_and_renderer_across_layouts(tmp_path, cli):
    if cli == "codex" and not (
        os.environ.get("KIROS_REAL_CODEX") and os.environ.get("KIROS_REAL_CODEX_CATALOG")
    ):
        pytest.skip("Set the isolated Codex binary and its embedded test model catalogue")
    if cli == "opencode" and not os.environ.get("KIROS_REAL_OPENCODE"):
        pytest.skip("Set the OpenCode binary for the isolated model picker")
    if cli == "claude" and not os.environ.get("KIROS_REAL_CLAUDE"):
        pytest.skip("Set the Claude Code 2.1.347 binary for the isolated model picker")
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
    elif [ "$line" = "sum 17 25" ]; then
        set -- $line
        printf 'owned-sum: %s\\n' "$(($2 + $3))"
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
    if cli == "codex":
        fixture, config = offline_codex_fixture(
            tmp_path,
            os.environ["KIROS_REAL_CODEX"],
            os.environ["KIROS_REAL_CODEX_CATALOG"],
        )
        original_config = config.read_bytes()
    elif cli == "opencode":
        fixture, model_state, other_peer = offline_opencode_fixture(
            tmp_path, os.environ["KIROS_REAL_OPENCODE"]
        )
        other_state = other_peer.read_bytes()
    elif cli == "claude":
        fixture, settings = offline_claude_fixture(tmp_path, os.environ["KIROS_REAL_CLAUDE"])
        original_settings = settings.read_bytes() if settings.is_file() else None
    if cli != "shell":
        env["KIROS_REAL_MODEL_PROBE"] = cli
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
    if cli == "codex":
        assert (
            "Real Codex changed model in the same native KirOS PTY without changing defaults"
            in output
        )
        assert config.read_bytes() == original_config
        return
    if cli == "claude":
        assert (
            "Real Claude changed model in the same native KirOS PTY without changing defaults"
            in output
        )
        assert (settings.read_bytes() if settings.is_file() else None) == original_settings
        return
    if cli == "opencode":
        assert "Real OpenCode changed model in the same native KirOS PTY" in output
        assert "minimax-m2.5-free" in model_state.read_text()
        assert other_peer.read_bytes() == other_state
        return
    assert "Solo shows Add worker, confirms the card, and offers a separate visible Start" in output
    assert "Exact visible worker received a direct inbox probe" in output
    assert "Command-V filled the visible terminal and waited for explicit Return" in output
    assert "Explicit Start opened the solo worker terminal in the same workspace" in output
    assert "Both exact KirOS terminal endpoints respected process identity" in output
    assert "Native model confirmation wrote Return once for the exact highlighted choice" in output
    assert "Two real PTYs retained across layouts, detach, reattach and team changes" in output
