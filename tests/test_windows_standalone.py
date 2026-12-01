"""Standalone entry point lifecycle, launcher switching and immutable payload checks."""

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts/windows_standalone.py"
spec = importlib.util.spec_from_file_location("windows_standalone", SCRIPT)
manager = importlib.util.module_from_spec(spec)
spec.loader.exec_module(manager)


def payload(path, version):
    (path / "runtime").mkdir(parents=True)
    (path / "runtime/python.exe").write_bytes(b"MZ-python")
    (path / "runtime/python314.dll").write_bytes(b"MZ-dll")
    (path / "src").mkdir(exist_ok=True)
    (path / "src/source.py").write_text(version)
    files = {
        p.relative_to(path).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in path.rglob("*")
        if p.is_file()
    }
    (path / "provenance.json").write_text(
        json.dumps({"version": version, "commit": "a" * 40, "files": files})
    )
    return path


def invoke(monkeypatch, root, source, action):
    monkeypatch.setattr(manager, "PAYLOAD", source)
    monkeypatch.setattr(sys, "argv", ["manager", "--root", str(root), action])
    return manager.main()


def test_installed_launcher_tracks_update_rollback_and_data(tmp_path, monkeypatch):
    root = tmp_path / "installation with spaces"
    first = payload(tmp_path / "first", "1.0")
    second = payload(tmp_path / "second", "2.0")
    invoke(monkeypatch, root, first, "install")
    data = root / "data/user.db"
    data.write_bytes(b"original")
    initial = (root / "KiraBridge.cmd").read_bytes()
    assert initial.endswith(b"%* & call exit /b %%errorlevel%%\r\n")
    invoke(monkeypatch, root, second, "update")
    assert initial != (root / "KiraBridge.cmd").read_bytes()
    data.write_bytes(b"newer user data")
    invoke(monkeypatch, root, second, "rollback")
    assert initial == (root / "KiraBridge.cmd").read_bytes()
    assert data.read_bytes() == b"newer user data"
    invoke(monkeypatch, root, second, "uninstall")
    assert data.read_bytes() == b"newer user data"
    assert not (root / "current.json").exists()
    assert not (root / "KiraBridge.cmd").exists()
    assert list((root / "releases").iterdir()) == []


def test_modified_payload_never_installs(tmp_path, monkeypatch):
    source = payload(tmp_path / "source", "1.0")
    (source / "src/source.py").write_text("tampered")
    root = tmp_path / "install"
    with pytest.raises(manager.PackageError, match="provenance"):
        invoke(monkeypatch, root, source, "install")
    assert not (root / "current.json").exists()


def test_installed_runtime_cannot_delete_itself(tmp_path, monkeypatch):
    root = tmp_path / "install"
    source = payload(tmp_path / "source", "1.0")
    invoke(monkeypatch, root, source, "install")
    current = manager.status(root)["current"]["release"]
    installed = root / "releases" / current
    with pytest.raises(manager.PackageError, match="extracted package"):
        invoke(monkeypatch, root, installed, "uninstall")
    assert (installed / "runtime/python.exe").exists()
    assert manager.status(root)["installed"]


@pytest.mark.parametrize("application_args", [["--help"], ["setup", "--help"]])
def test_run_forwards_application_help_and_propagates_no_bytecode(
    tmp_path, monkeypatch, application_args
):
    root = tmp_path / "install"
    source = payload(tmp_path / "source", "1.0")
    invoke(monkeypatch, root, source, "install")
    calls = []
    monkeypatch.setattr(manager.subprocess, "call", lambda argv: calls.append(argv) or 0)
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "")
    monkeypatch.setattr(manager, "PAYLOAD", source)
    monkeypatch.setattr(sys, "argv", ["manager", "--root", str(root), "run", *application_args])
    assert manager.main() == 0
    assert calls[0][-len(application_args) :] == application_args
    assert manager.os.environ["PYTHONDONTWRITEBYTECODE"] == "1"


def kiros_payload(path, version):
    (path / "src/kiros").mkdir(parents=True)
    (path / "src/kiros/cli.py").write_text("def main():\n    return 0\n")
    return payload(path, version)


def test_desktop_module_kiros_gets_launcher_after_offline_check(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        manager.subprocess, "call", lambda argv, **kw: calls.append((argv, kw)) or 0
    )
    root = tmp_path / "install"
    plain = payload(tmp_path / "plain", "1.0")
    shipped = kiros_payload(tmp_path / "shipped", "2.0")
    invoke(monkeypatch, root, plain, "install")
    assert not (root / "kiros.cmd").exists() and not calls
    invoke(monkeypatch, root, shipped, "update")
    (argv, kwargs), *_ = calls
    assert argv[0] == str(shipped / "runtime/python.exe") and argv[-1] == "--version"
    assert "import kirabridge.kiros_api;from kiros.cli import main" in argv[4]
    assert kwargs["env"]["XDG_CONFIG_HOME"] == kwargs["env"]["XDG_STATE_HOME"]
    command = (root / "kiros.cmd").read_bytes()
    assert b'--root "%~dp0." kiros %* & call exit /b %%errorlevel%%\r\n' in command
    assert (
        (root / "KiraBridge.cmd")
        .read_bytes()
        .endswith(b'--root "%~dp0." %* & call exit /b %%errorlevel%%\r\n')
    )
    calls.clear()
    monkeypatch.setattr(sys, "argv", ["manager", "--root", str(root), "kiros", "models"])
    assert manager.main() == 0
    assert calls[0][0][-1] == "models" and "from kiros.cli import main" in calls[0][0][4]
    invoke(monkeypatch, root, shipped, "rollback")
    assert not (root / "kiros.cmd").exists()
    invoke(monkeypatch, root, shipped, "uninstall")
    assert not (root / "kiros.cmd").exists()


def test_failed_kiros_check_never_installs(tmp_path, monkeypatch):
    monkeypatch.setattr(manager.subprocess, "call", lambda argv, **kw: 1)
    root = tmp_path / "install"
    with pytest.raises(manager.PackageError, match="KirOS check failed"):
        invoke(monkeypatch, root, kiros_payload(tmp_path / "source", "1.0"), "install")
    assert not (root / "current.json").exists()
    assert not (root / "kiros.cmd").exists()


def tollgate_payload(path, version, *, pin=None):
    (path / "src/tollgate").mkdir(parents=True)
    (path / "src/tollgate/agent_gate.py").write_text("def agent_gate(c):\n    return {}\n")
    payload(path, version)
    provenance = json.loads((path / "provenance.json").read_text())
    fingerprint = manager.package_fingerprint(path / "src/tollgate")
    provenance["tollgate"] = {"commit": "b" * 40, "package_sha256": pin or fingerprint}
    (path / "provenance.json").write_text(json.dumps(provenance))
    return path


def test_bundled_tollgate_is_checked_offline_before_install(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        manager.subprocess, "call", lambda argv, **kw: calls.append((argv, kw)) or 0
    )
    monkeypatch.setenv("GNOM_WS", str(tmp_path / "user-data"))
    root = tmp_path / "install"
    invoke(monkeypatch, root, tollgate_payload(tmp_path / "source", "1.0"), "install")
    ((argv, kwargs),) = calls
    assert "import tollgate.agent_gate,tollgate.usage_ledger" in argv[4]
    env = kwargs["env"]
    assert env["HOME"] == env["USERPROFILE"] == env["TOLLGATE_HOME"] != str(Path.home())
    assert "GNOM_WS" not in env
    assert (root / "current.json").exists()


@pytest.mark.parametrize("failure", ["pin", "import"])
def test_failed_tollgate_check_never_installs(tmp_path, monkeypatch, failure):
    monkeypatch.setattr(manager.subprocess, "call", lambda argv, **kw: 1)
    root = tmp_path / "install"
    source = tollgate_payload(
        tmp_path / "source", "1.0", pin="0" * 64 if failure == "pin" else None
    )
    with pytest.raises(manager.PackageError, match="TollGate check failed"):
        invoke(monkeypatch, root, source, "install")
    assert not (root / "current.json").exists()
