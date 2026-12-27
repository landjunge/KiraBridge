"""Detached native Family header and terminal fixture. No app, vault or model."""

import hashlib
import json
import platform
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or not shutil.which("xcrun"), reason="macOS WebKit fixture"
)


def test_family_layout_offscreen(tmp_path):
    run_family_fixture(tmp_path, layout_only=True)


def test_family_header_retains_own_terminal(tmp_path):
    run_family_fixture(tmp_path, layout_only=False)


def run_family_fixture(tmp_path, *, layout_only):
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
        timeout=900,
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
if test "$*" = "-I -B -m kirabridge.family_link status"; then
    echo '{"local":{"state":"offline","version":"1"},"server":{"state":"online","version":"2"}}'
    exit 0
fi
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
    app_path = "native/KiraBridge.app"
    bundle = release / app_path
    executable = "Contents/MacOS/KiraBridge"
    members = {
        executable: binary,
        "Contents/MacOS/FamilyPTYChild": launcher,
        **{
            "Contents/Resources/FamilyTerminal/" + name: pty / "web" / name
            for name in ("index.html", "terminal.js", "terminal.css", "xterm.js", "xterm.css")
        },
        "Contents/Info.plist": tmp_path / "KiraBridge-Info.plist",
        "Contents/_CodeSignature/CodeResources": tmp_path / "KiraBridge-CodeResources",
    }
    members["Contents/Info.plist"].write_bytes(
        plistlib.dumps(
            {
                "CFBundleIdentifier": "de.netzwerkpunkt.kirabridge",
                "CFBundleExecutable": "KiraBridge",
                "KiraBridgeSourceCommit": commit,
                "KiraBridgeVersion": version,
                "KiraBridgeSystemProtocol": 1,
            }
        )
    )
    members["Contents/_CodeSignature/CodeResources"].write_bytes(b"synthetic signature")
    modes = {}
    for member, source in members.items():
        target = bundle / member
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        name = app_path + "/" + member
        signature[name] = hashlib.sha256(source.read_bytes()).hexdigest()
        modes[name] = 0o755 if member in {executable, "Contents/MacOS/FamilyPTYChild"} else 0o644
    kiros_path = "native/KirOS.app"
    kiros_bundle = release / kiros_path
    kiros_members = {
        "Contents/MacOS/KirOS": (
            b"\xcf\xfa\xed\xfe"
            + (0x01000007).to_bytes(4, "little")
            + bytes(4)
            + (2).to_bytes(4, "little")
            + bytes(16)
            + b"synthetic KirOS executable"
        ),
        "Contents/MacOS/FamilyPTYChild": launcher,
        "Contents/Info.plist": tmp_path / "KirOS-Info.plist",
        "Contents/_CodeSignature/CodeResources": tmp_path / "KirOS-CodeResources",
    }
    kiros_members["Contents/Info.plist"].write_bytes(
        plistlib.dumps(
            {
                "CFBundleIdentifier": "de.netzwerkpunkt.kiros",
                "CFBundleExecutable": "KirOS",
                "KiraBridgeSourceCommit": commit,
                "KiraBridgeVersion": version,
            }
        )
    )
    kiros_members["Contents/_CodeSignature/CodeResources"].write_bytes(b"synthetic KirOS signature")
    kiros_bundle.mkdir(parents=True)
    kiros_bundle.chmod(0o700)
    for member, source in kiros_members.items():
        target = kiros_bundle / member
        target.parent.mkdir(parents=True, exist_ok=True)
        data = source if isinstance(source, bytes) else source.read_bytes()
        target.write_bytes(data)
        name = kiros_path + "/" + member
        signature[name] = hashlib.sha256(data).hexdigest()
        modes[name] = (
            0o755
            if member
            in {
                "Contents/MacOS/KirOS",
                "Contents/MacOS/FamilyPTYChild",
            }
            else 0o644
        )
        target.chmod(modes[name])
    pin = "a" * 40
    common = {
        "commit": commit,
        "version": version,
        "files": signature,
        "file_modes": modes,
        "native_app_required": True,
        "native_app": {
            "schema": "kirabridge.native-app.v1",
            "path": app_path,
            "protocol": 1,
            "source_commit": commit,
            "binary_sha256": signature[app_path + "/" + executable],
            "signing": "ad-hoc",
            "architecture": platform.machine(),
        },
        "native_apps_required": True,
        "native_apps": {
            "kirabridge": {
                "schema": "kirabridge.native-app.v1",
                "path": app_path,
                "bundle_id": "de.netzwerkpunkt.kirabridge",
                "executable": "KiraBridge",
                "source_commit": commit,
                "binary_sha256": signature[app_path + "/" + executable],
                "signing": "ad-hoc",
                "architecture": platform.machine(),
                "protocol": 1,
            },
            "kiros": {
                "schema": "kirabridge.native-app.v1",
                "path": kiros_path,
                "bundle_id": "de.netzwerkpunkt.kiros",
                "executable": "KirOS",
                "source_commit": commit,
                "binary_sha256": signature[kiros_path + "/Contents/MacOS/KirOS"],
                "signing": "ad-hoc",
                "architecture": platform.machine(),
            },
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
            *(["--layout-only"] if layout_only else []),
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
    if layout_only:
        assert "Family layout passed without window activation or terminal launch" in output
        assert not trace.exists()
        return
    assert "retained genuine terminal renderer and PTY, test window closed" in output
    assert trace.read_text().splitlines() == ["prepare", "end", "prepare", "end"]
