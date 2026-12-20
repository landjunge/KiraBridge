"""Same-release desktop updates and a rollback that waits for a locked database."""

import contextlib
import importlib.util
import json
import plistlib
import sqlite3
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def installer():
    path = Path(__file__).parents[1] / "installer/install.py"
    spec = importlib.util.spec_from_file_location("install_same_release_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def same_release_world(installer, monkeypatch, tmp_path, *, healthy=True, desktop_fails=False):
    home = tmp_path.resolve()
    monkeypatch.setattr(Path, "home", lambda: home)
    prefix = tmp_path / "install"
    prefix.mkdir()
    config = tmp_path / "config.toml"
    config.write_text("data_dir = " + json.dumps(str(tmp_path / "data")))
    launcher = tmp_path / "bin/kirabridge"
    launcher.parent.mkdir()
    service_plist = tmp_path / "service.plist"
    release = tmp_path / "release"
    release.mkdir()
    manifest = {"version": "0.8.0rc88", "commit": "a" * 40}
    (release / "release.json").write_text(json.dumps(manifest))
    launcher.write_text(installer.launcher_script(release, config))
    launcher.chmod(0o700)
    service_plist.write_bytes(
        plistlib.dumps(
            {"Label": installer.LABEL, "ProgramArguments": installer.service_argv(release, config)}
        )
    )
    old = {**manifest, "release": str(release), "backup": str(prefix / "backups/old")}
    current = prefix / "current.json"
    installer.jwrite(current, old)
    args = SimpleNamespace(
        prefix=prefix,
        config=config,
        launcher=launcher,
        plist=service_plist,
        service="launchd",
        desktop=True,
    )
    calls = []
    health = {"version": manifest["version"], "runtime": {"pid": 7}}

    def wait_health(args, release, version, **kwargs):
        calls.append(("wait_health", kwargs.get("seconds")))
        if not healthy:
            raise RuntimeError("not ready")
        return health

    def snapshot(*args, desktop_only, local_only):
        assert desktop_only is healthy and not local_only
        return {"services": []}

    def activate_desktop(api, args, release, active, current):
        calls.append("desktop.activate")
        assert json.loads(current.read_text())["backup"] == active["backup"]
        if desktop_fails:
            raise RuntimeError("desktop app did not start")

    def restore_desktop(api, active, current):
        calls.append("desktop.restore")

    for name in ("require_visible_terminal", "validate_service_owner", "validate_launcher_owner"):
        monkeypatch.setattr(installer, name, lambda *a: None)
    monkeypatch.setattr(installer, "fresh_config", lambda *a: None)
    monkeypatch.setattr(installer, "loaded", lambda args: True)
    monkeypatch.setattr(installer, "wait_health", wait_health)
    monkeypatch.setattr(
        installer, "wait_previous_health", lambda *a, **k: calls.append("previous") or health
    )
    monkeypatch.setattr(installer, "stop_service", lambda args: calls.append("stop_service"))
    monkeypatch.setattr(installer, "start_service", lambda args: calls.append("start_service"))
    monkeypatch.setattr(installer, "require_queue_compatibility", lambda *a: None)
    monkeypatch.setattr(installer, "require_diagnostic_compatibility", lambda *a: None)
    monkeypatch.setattr(installer, "idle_guard", lambda *a, **_: contextlib.nullcontext())
    monkeypatch.setattr(installer, "rollback", lambda *a, **k: calls.append("rollback"))
    monkeypatch.setattr(
        installer,
        "desktop_module",
        lambda args: SimpleNamespace(
            snapshot=snapshot,
            activate=activate_desktop,
            restore=restore_desktop,
        ),
    )
    monkeypatch.setattr(installer, "final_check", lambda *a: None)
    monkeypatch.setattr(installer, "sync_aux_services", lambda *a, **k: ([], []))
    monkeypatch.setattr(
        installer,
        "ensure_macos_family_folder",
        lambda *a: (_ for _ in ()).throw(RuntimeError("no family folder in test")),
    )
    monkeypatch.setattr(installer, "report_summary", lambda *a, **k: None)
    return SimpleNamespace(
        args=args,
        release=release,
        current=current,
        old=old,
        calls=calls,
        launcher=launcher.read_bytes(),
        plist=service_plist.read_bytes(),
    )


def test_same_release_desktop_update_keeps_the_healthy_bridge_running(
    installer, monkeypatch, tmp_path
):
    world = same_release_world(installer, monkeypatch, tmp_path)
    installer.activate(world.args, world.release)
    assert world.calls == [("wait_health", 60), "desktop.activate"]
    assert world.args.launcher.read_bytes() == world.launcher
    assert world.args.plist.read_bytes() == world.plist
    record = json.loads(world.current.read_text())
    assert record["release"] == str(world.release)
    assert record["previous"] == world.old
    assert record["previous_version"] == "0.8.0rc88"
    assert record["installed_plist_sha256"] == installer.sha(world.args.plist)


def test_same_release_desktop_failure_restores_only_the_desktop(installer, monkeypatch, tmp_path):
    world = same_release_world(installer, monkeypatch, tmp_path, desktop_fails=True)
    with pytest.raises(RuntimeError, match="did not start"):
        installer.activate(world.args, world.release)
    assert world.calls == [("wait_health", 60), "desktop.activate", "desktop.restore"]
    assert json.loads(world.current.read_text()) == world.old
    assert world.args.launcher.read_bytes() == world.launcher
    assert world.args.plist.read_bytes() == world.plist


def test_same_release_without_proven_health_uses_the_full_switch(installer, monkeypatch, tmp_path):
    world = same_release_world(installer, monkeypatch, tmp_path, healthy=False)
    with pytest.raises(RuntimeError, match="not ready"):
        installer.activate(world.args, world.release)
    assert world.calls[:4] == [("wait_health", 60), "previous", "stop_service", "start_service"]


def test_rollback_waits_for_a_locked_database_instead_of_giving_up(
    installer, monkeypatch, tmp_path
):
    state = tmp_path / "state"
    state.mkdir()
    sqlite3.connect(state / "bridge.sqlite3").close()
    config = tmp_path / "config.toml"
    config.write_text("data_dir = " + json.dumps(str(state)))
    root = tmp_path / "install-root"
    root.mkdir()
    current = root / "current.json"
    current.write_text(
        json.dumps(
            {
                "config": str(config),
                "launcher": str(root / "launcher"),
                "plist": str(root / "plist"),
                "service": "none",
                "backup": str(root / "backup"),
                "had_wrapper": False,
                "had_plist": False,
                "was_loaded": False,
            }
        )
    )
    args = SimpleNamespace(
        prefix=root, config=config, launcher=root / "launcher", plist=root / "plist", service="none"
    )
    reports = []
    monkeypatch.setattr(installer, "validate_service_owner", lambda _args: None)
    monkeypatch.setattr(installer, "require_queue_compatibility", lambda *a: None)
    monkeypatch.setattr(installer, "IDLE_GUARD_TIMEOUT", 0.1)
    monkeypatch.setattr(installer, "report", lambda kind, label, **k: reports.append(label))
    holder = sqlite3.connect(
        state / "bridge.sqlite3", isolation_level=None, check_same_thread=False
    )
    holder.execute("BEGIN IMMEDIATE")
    # Without retry the guard still fails on a busy database ...
    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        with installer.idle_guard(config):
            pass
    # ... but the rollback keeps trying until the bridge lets go of the lock.
    release = threading.Timer(1.5, lambda: (holder.rollback(), holder.close()))
    release.start()
    try:
        installer.rollback(args, _compensating=True)
    finally:
        release.join()
    assert "Datenbank gerade belegt" in reports
    assert not current.exists()  # Completed: no earlier record, so none stays active.
