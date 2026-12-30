"""Use the real private copy and desktop transaction with only temporary paths."""

import hashlib
import importlib.util
import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest


def load(name):
    source = Path(__file__).parents[1] / "installer" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"staging_{name}", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def mode(path):
    return stat.S_IMODE(path.lstat().st_mode)


@pytest.fixture
def world(tmp_path, monkeypatch):
    installer, desktop = load("install"), load("desktop")
    root = tmp_path.resolve()
    home, apps = root / "home", root / "Applications"
    backup, release = root / "backup", root / "release"
    for path in (home, apps, backup):
        path.mkdir(mode=0o700)
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(installer, "SYSTEM_APPLICATIONS", apps)
    monkeypatch.setattr(desktop, "SYSTEM_APPLICATIONS", apps)
    # Model the standard macOS parent without weakening any app ownership checks.
    original = Path.lstat

    def parent_info(path):
        info = original(path)
        if path == apps:
            return SimpleNamespace(
                st_mode=stat.S_IFDIR | 0o775, st_uid=0, st_gid=80, st_dev=info.st_dev
            )
        return info

    monkeypatch.setattr(Path, "lstat", parent_info)
    events = []
    monkeypatch.setattr(desktop, "app_processes", lambda *a: [])
    monkeypatch.setattr(desktop, "job", lambda *a, **k: False)
    monkeypatch.setattr(desktop, "service_disabled", lambda name: False)
    monkeypatch.setattr(desktop, "_approval_config_accepted", lambda *a: True)
    monkeypatch.setattr(desktop, "_wait_approval_console", lambda *a: None)
    monkeypatch.setattr(desktop, "stop_app", lambda *a: events.append("stop_app"))
    monkeypatch.setattr(desktop, "start_app", lambda *a: [])
    monkeypatch.setattr(desktop, "stop", lambda *a, **kw: events.append("stop"))
    monkeypatch.setattr(desktop, "start", lambda *a: None)
    monkeypatch.setattr(installer, "validate_destination", lambda path: None)
    monkeypatch.setattr(installer, "run", lambda argv, **kw: events.append(Path(argv[-1]).name))
    args = SimpleNamespace(service="launchd", config=home / "config.toml")
    app = apps / "KiraBridge.app"
    app.mkdir(mode=0o700)
    (app / "old").write_bytes(b"old")
    old = {"files": {"native/KiraBridge.app/old": installer.sha(app / "old")}}
    manifest = {"native_app_required": True, "files": {}, "file_modes": {}}
    for name in ("KiraBridge", "KirOS"):
        for member, perms in ((f"MacOS/{name}", 0o755), ("Resources/Base.lproj/Info", 0o644)):
            relative = f"native/{name}.app/Contents/{member}"
            path = root / "archive" / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(relative.encode())
            path.chmod(perms)
            manifest["files"][relative] = hashlib.sha256(path.read_bytes()).hexdigest()
            manifest["file_modes"][relative] = perms
    before = os.umask(0o077)
    try:
        installer.copy_native(root / "archive", release, manifest)
        installer.jwrite(release / "release.json", manifest)
        yield SimpleNamespace(**locals())
    finally:
        os.umask(before)


def transaction(w):
    state = w.desktop.snapshot(w.installer, w.args, w.release, w.old, w.backup)
    return {**w.manifest, "backup": str(w.backup), "desktop": state}


def activate(w, active):
    w.desktop.activate(w.installer, w.args, w.release, active, w.root / "current.json")


def test_actual_staging_under_private_umask_only_exposes_the_two_new_bundles(world):
    w = world
    active = transaction(w)
    activate(w, active)
    stage = w.backup / "app-stage"
    assert w.events == ["KiraBridge.app", "KirOS.app", "stop_app", "stop"]
    for directory in (stage, stage / "native", w.backup, w.release, w.release / "native"):
        assert mode(directory) == 0o700
    old = w.backup / "desktop.before.app"
    assert mode(old) == 0o700 and (old / "old").read_bytes() == b"old"
    for app in w.apps.iterdir():
        for path in (app, *app.rglob("*")):
            relative = "native/" + path.relative_to(w.apps).as_posix()
            assert path.stat().st_uid == os.getuid()
            if path.is_dir():
                assert mode(path) == 0o755
                assert mode(w.release / relative) == 0o700
            else:
                assert mode(path) == w.manifest["file_modes"][relative]
                assert w.installer.sha(path) == w.manifest["files"][relative]


def test_snapshot_refuses_missing_exchange_rights_before_services(world, monkeypatch):
    w = world
    monkeypatch.setattr(os, "access", lambda path, flags: path != w.apps)
    with pytest.raises(RuntimeError, match="Cannot replace apps"):
        transaction(w)
    assert not w.events and (w.app / "old").read_bytes() == b"old"


def test_never_reuse_old_stage_or_relax_a_snapshot(world):
    w = world
    active = transaction(w)
    (w.backup / "app-stage").symlink_to(w.app, target_is_directory=True)
    with pytest.raises(FileExistsError):
        activate(w, active)
    assert not w.events and mode(w.app) == 0o700
    assert json.loads((w.release / "release.json").read_text()) == w.manifest


def test_changed_app_between_snapshot_and_swap_is_preserved(world, monkeypatch):
    w = world
    active = transaction(w)
    monkeypatch.setattr(w.installer, "run", lambda *a, **kw: (w.app / "old").write_bytes(b"new"))
    with pytest.raises(RuntimeError, match="changed"):
        activate(w, active)
    assert not w.events and (w.app / "old").read_bytes() == b"new"
    assert not (w.apps / "KirOS.app").exists()
