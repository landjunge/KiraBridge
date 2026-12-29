"""Nonprivileged installer tests. No shell program is executed beyond syntax validation."""

import hashlib
import runpy
import shlex
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
command = runpy.run_path(str(HERE / "install.py"))["command"]


def test_pinned_copy_precedes_extract_and_single_move(tmp_path):
    source = tmp_path / "space and ' quote.tar"
    source.write_bytes(b"fixture")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    argv = shlex.split(command(source, digest))
    assert argv[:2] == ["/usr/bin/env", "-i"]
    assert argv[-3:-1] == ["/bin/sh", "-c"]
    plan = argv[-1]
    subprocess.run(["/bin/sh", "-n"], input=plan, check=True, text=True)
    order = [
        plan.index(s)
        for s in (
            "/usr/bin/install",
            "openssl dgst",
            digest,
            "/usr/bin/tar",
            "/usr/bin/codesign",
            "/usr/sbin/chown",
            '/bin/mv payload "$target"',
        )
    ]
    assert order == sorted(order)
    assert 'test ! -L "$target"' in plan and 'test ! -e "$target"' in plan
    assert "sudo" not in plan and "setup" not in plan
    assert shlex.quote(str(source.resolve())) in plan
    source.write_bytes(b"tampered")
    with pytest.raises(ValueError):
        command(source, digest)


def test_retire_requires_exact_receipt_before_moving():
    digest = "b" * 64
    plan = shlex.split(command(None, digest))[-1]
    subprocess.run(["/bin/sh", "-n"], input=plan, check=True, text=True)
    assert plan.index("/.bundle-sha256") < plan.index(digest) < plan.index("/bin/mv")
    assert "/bin/rm " not in plan
    for bad in ["", digest.upper(), digest + ";"]:
        with pytest.raises(ValueError):
            command(None, bad)


def test_installer_default_is_dry_and_dialog_receives_literal(tmp_path, monkeypatch, capsys):
    import json
    import sys

    archive = tmp_path / "demo $(ignored) ' quote.tar"
    archive.write_bytes(b"fixture")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    namespace = runpy.run_path(str(HERE / "install.py"))
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: calls.append(argv))
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "argv", ["install.py", "--install", str(archive), "--sha256", digest])
    namespace["main"]()
    plan = command(archive, digest)
    assert capsys.readouterr().out == plan + "\n"
    assert not calls
    sys.argv.append("--approve")
    namespace["main"]()
    assert len(calls) == 1 and calls[0][:4] == ["/usr/bin/osascript", "-l", "JavaScript", "-e"]
    assert (
        f"app.doShellScript({json.dumps(plan)}, {{administratorPrivileges: true}})" in calls[0][-1]
    )
