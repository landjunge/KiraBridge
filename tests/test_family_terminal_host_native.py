"""Detached native Family header and terminal fixture. No app, vault or model."""

import hashlib
import json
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

    def checked(argv, *, timeout=100, **kwargs):
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, **kwargs)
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
        ],
        timeout=240,
    )
    home = tmp_path / "home"
    install = home / ".local/share/kirabridge/install"
    version, commit = "0.8.0rc83", "b" * 40
    release = install / "releases" / (version + "-" + commit[:12])
    entrypoint = release / "source/.venv/bin/kiros"
    entrypoint.parent.mkdir(parents=True)
    for directory in (install, release.parent, release):
        directory.chmod(0o700)
    entrypoint.write_text(
        """#!/bin/sh
test -t 0 && test "$TERM" = xterm-256color && test "$PWD" = "$KIROS_FIXTURE_WORK" || exit 126
test "$KIRABRIDGE_SESSION_FILE" = "$KIROS_FIXTURE_SESSION" || exit 126
printf 'own-pty Grüße: %s\n' "$$"
while IFS= read -r line; do
    case "$line" in fail) exit 127;; quit) exit 0;; esac
    printf 'echoed: %s\n' "$line"
done
"""
    )
    entrypoint.chmod(0o700)
    work = tmp_path / "work"
    work.mkdir()
    session = tmp_path / "fixture-session.json"
    prepared = tmp_path / "prepared.json"
    prepared.write_text(
        json.dumps(
            {
                "executable": str(entrypoint),
                "arguments": [],
                "directory": str(work),
                "environment": {"KIRABRIDGE_SESSION_FILE": str(session)},
                "session": "kiros#42",
            }
        )
    )
    interpreter = entrypoint.with_name("python")
    trace = tmp_path / "launcher-trace"
    interpreter.write_text(
        """#!/bin/sh
test "$1 $2 $3 $4" = "-I -B -m kirabridge.kiros_workspace" || exit 126
case "$5:$6" in
    prepare:kiros) printf 'prepare\n' >> "$KIROS_FIXTURE_TRACE"
       cat "$KIROS_FIXTURE_PREPARED" ;;
    end:kiros#42) printf 'end\n' >> "$KIROS_FIXTURE_TRACE"
       printf '{"session":"kiros#42","ended":true}\n' ;;
    *) exit 126 ;;
esac
"""
    )
    interpreter.chmod(0o700)

    signature = {}
    bundle = tmp_path / "KiraBridge.app"
    app_path = "native/KiraBridge.app"
    executable = "Contents/MacOS/KiraBridge"
    members = {
        executable: binary,
        "Contents/MacOS/FamilyPTYChild": launcher,
        **{
            "Contents/Resources/FamilyTerminal/" + name: pty / "web" / name
            for name in ("index.html", "terminal.js", "terminal.css", "xterm.js", "xterm.css")
        },
    }
    for member, source in members.items():
        target = bundle / member
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        signature[app_path + "/" + member] = hashlib.sha256(source.read_bytes()).hexdigest()
    pin = "a" * 40
    common = {
        "commit": commit,
        "version": version,
        "files": signature,
        "native_app": {
            "schema": "kirabridge.native-app.v1",
            "path": app_path,
            "source_commit": commit,
            "binary_sha256": signature[app_path + "/" + executable],
        },
    }
    installed = {
        **common,
        "kiros": pin,
        "kiros_launcher_sha256": hashlib.sha256(entrypoint.read_bytes()).hexdigest(),
    }
    # installer.activate copies the private release receipt into current.json.
    active = {**installed, "release": str(release)}
    for path, content in (
        (install / "current.json", active),
        (release / "release.json", installed),
    ):
        path.write_text(json.dumps(content))
        path.chmod(0o600)
    output = checked(
        [
            str(binary),
            str(home),
            str(bundle),
            version,
            commit,
            str(entrypoint),
            str(release / "release.json"),
        ],
        cwd=tmp_path,
        env={
            "HOME": str(home),
            "PATH": "/usr/bin:/bin",
            "TERM": "dumb",
            "KIROS_FIXTURE_PREPARED": str(prepared),
            "KIROS_FIXTURE_WORK": str(work),
            "KIROS_FIXTURE_SESSION": str(session),
            "KIROS_FIXTURE_TRACE": str(trace),
        },
    )
    assert "retained genuine terminal renderer and PTY, no windows opened" in output
    assert trace.read_text().splitlines() == ["prepare", "end", "prepare", "end"]
