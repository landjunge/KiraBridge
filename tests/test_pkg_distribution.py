"""Exercise package invariants without running Installer, Terminal or a daemon."""

import hashlib
import importlib.util
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pkg = load("build_installer_pkg")
fetch = load("fetch_release")
BOM = ".\t40755\t0\t0\n./App file\t100644\t0\t0"


@pytest.mark.parametrize("bad", ["100600", "100640", "100664", "100777"])
def test_public_payload_rejects_restrictive_or_writable_files(tmp_path, bad):
    root = tmp_path / "package"
    root.mkdir(mode=0o755)
    root.chmod(0o755)
    item = root / "App file"
    pkg.write(item, b"example")
    expected = pkg.inventory(root)
    pkg.verify_bom(BOM, expected)
    with pytest.raises(ValueError):
        pkg.verify_bom(BOM.replace("100644", bad), expected)
    with pytest.raises(ValueError):
        pkg.verify_bom(BOM.replace("40755", "40700"), expected)
    with pytest.raises(ValueError):
        pkg.verify_bom(BOM.replace("\t0\t0", "\t501\t20"), expected)
    with pytest.raises(ValueError):
        pkg.verify_bom(BOM + "\n" + BOM, expected)
    item.chmod(int(bad, 8))
    with pytest.raises(ValueError):
        pkg.inventory(root)


def test_user_command_owns_installation_and_waits_for_completion():
    location = "/Library/Application Support/Installer/" + "f" * 40
    pre, post, user = (
        pkg.script(name, location) for name in ("preinstall", "postinstall", "start-user.sh")
    )
    for source in (pre, post, user):
        assert b"@LOCATION@" not in source and b"@CPU@" not in source
        subprocess.run(["/bin/sh", "-n"], input=source, check=True)
    assert b"-w /Applications" in pre and b"launchctl asuser" in pre
    assert b"launchctl asuser" in post and b"sudo -n -H" in post
    assert b"install.sh" not in post + pre
    assert b"Terminal.app" in user and b"start-user.sh" in post
    assert user.index(b"KiraBridge-Installieren.command") < user.index(b'touch "$work/done"')
    assert b'if [ -f "$work/failed" ]; then exit 1' in user
    launch = (ROOT / "integrations/installer/install.command").read_text()
    assert launch.index("--verify-package") < launch.index("Runtime/install.sh")
    assert "--require-visible-terminal --desktop --system-applications --bridge-only" in launch


@pytest.mark.parametrize("cpu", ["x86_64", "arm64"])
def test_cpu_bound_to_the_correct_builder(tmp_path, monkeypatch, cpu):
    monkeypatch.setattr(pkg.sys, "platform", "darwin")
    monkeypatch.setattr(pkg, "CPU", cpu)
    monkeypatch.setattr(os, "getuid", lambda: 501)
    if cpu == "x86_64":
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
    else:
        monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    with pytest.raises(RuntimeError, match="native"):
        pkg.build(tmp_path / "absent", tmp_path / "absent.pkg")


def test_only_the_expected_flat_arm_package_and_checksum_are_downloadable(tmp_path):
    package = tmp_path / "KiraBridge-macOS-AppleSilicon.pkg"
    check = tmp_path / (package.name + ".sha256")
    package.write_bytes(b"xar!fixture")
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    check.write_text(f"{digest}  {package.name}\n")
    fetch.verify(tmp_path)
    check.write_text(f"{digest}  ../another.pkg\n")
    with pytest.raises(SystemExit, match="checksum"):
        fetch.verify(tmp_path)
    package.write_bytes(b"disk image")
    with pytest.raises(SystemExit, match="flat"):
        fetch.verify(tmp_path)
    (tmp_path / "extra").write_text("extra")
    with pytest.raises(SystemExit, match="inventory"):
        fetch.verify(tmp_path)
