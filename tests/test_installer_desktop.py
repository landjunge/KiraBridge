"""Desktop upgrade boundaries and recovery must preserve unrelated operator data."""

import contextlib
import hashlib
import importlib.util
import json
import os
import plistlib
import shlex
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def desktop():
    path = Path(__file__).parents[1] / "installer/desktop.py"
    spec = importlib.util.spec_from_file_location("desktop_install_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_app_processes_matches_requested_bundle_executable(desktop, monkeypatch, tmp_path):
    app = tmp_path / "KiraBridge KirOS.app"
    expected = str(app / "Contents/MacOS/KirOS")
    monkeypatch.setattr(
        desktop.subprocess,
        "check_output",
        lambda argv, text: (
            f"123 Sun Dec  6 00:00:00 2026 {expected}\n"
            f"456 Sun Dec  6 00:00:01 2026 {app}/Contents/MacOS/KiraBridge\n"
        ),
    )

    assert desktop.app_processes(app, "KirOS") == [
        {"pid": 123, "started": "Sun Dec 6 00:00:00 2026"}
    ]


def test_foreign_companion_is_preserved_before_service_access(desktop, monkeypatch, tmp_path):
    monkeypatch.setattr(desktop.Path, "home", lambda: tmp_path)
    app = tmp_path / "Applications/KiraBridge.app"
    app.mkdir(parents=True)
    (app / "operator.txt").write_text("unrelated app data")
    release = tmp_path / "release"
    release.mkdir()
    (release / "release.json").write_text(json.dumps({"native_app_required": True}))
    api = SimpleNamespace(LABEL="com.kirabridge.bridge", validate_destination=lambda p: None)
    with pytest.raises(RuntimeError, match="Legacy user-local"):
        desktop.snapshot(api, SimpleNamespace(service="launchd"), release, {}, tmp_path)
    assert (app / "operator.txt").read_text() == "unrelated app data"


def test_rollback_does_not_overwrite_later_operator_service_changes(desktop, tmp_path):
    plist = tmp_path / "chatgpt.plist"
    plist.write_bytes(plistlib.dumps({"operator": "changed after installation"}))
    old_hash = hashlib.sha256(b"installed plist").hexdigest()
    active = {
        "backup": str(tmp_path),
        "desktop": {
            "services": [
                {
                    "changed": True,
                    "path": str(plist),
                    "installed_sha256": old_hash,
                    "before_sha256": "a" * 64,
                }
            ]
        },
    }
    api = SimpleNamespace(sha=lambda p: hashlib.sha256(p.read_bytes()).hexdigest())
    with pytest.raises(RuntimeError, match="changed after activation"):
        desktop.restore(api, active)
    assert plistlib.loads(plist.read_bytes())["operator"] == "changed after installation"


def test_activation_detects_concurrent_plist_change_before_any_mutation(
    desktop, monkeypatch, tmp_path
):
    plist = tmp_path / "approvals.plist"
    plist.write_text("changed")
    monkeypatch.setattr(desktop, "SYSTEM_APPLICATIONS", tmp_path / "SystemApplications")
    monkeypatch.setattr(desktop.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(desktop, "system_app_files", lambda path: None)
    app = desktop.SYSTEM_APPLICATIONS / "KiraBridge.app"
    active = {
        "backup": str(tmp_path),
        "desktop": {
            "app": str(app),
            "app_before": None,
            "services": [{"path": str(plist), "before_sha256": "a" * 64}],
        },
    }
    api = SimpleNamespace(sha=lambda p: hashlib.sha256(p.read_bytes()).hexdigest())
    with pytest.raises(RuntimeError, match="service changed during"):
        desktop.activate(api, None, tmp_path, active, tmp_path / "current.json")
    assert not app.exists()
    assert plist.read_text() == "changed"


def test_failed_upgrade_restores_old_companion_and_keeps_failed_build(desktop, tmp_path):
    app = tmp_path / "KiraBridge.app"
    app.mkdir()
    (app / "binary").write_bytes(b"new app")
    backup = tmp_path / "backup"
    previous = backup / "desktop.before.app"
    previous.mkdir(parents=True)
    (previous / "binary").write_bytes(b"previous app")
    active = {
        "backup": str(backup),
        "desktop": {
            "services": [],
            "app_mutating": True,
            "app": str(app),
            "app_installed": desktop.files(app),
            "app_before": {"binary": hashlib.sha256(b"previous app").hexdigest()},
        },
    }
    desktop.restore(SimpleNamespace(), active)
    assert (app / "binary").read_bytes() == b"previous app"
    assert (backup / "desktop.failed.app/binary").read_bytes() == b"new app"


def test_desktop_module_rejects_corruption_before_executing(tmp_path):
    path = Path(__file__).parents[1] / "installer/install.py"
    spec = importlib.util.spec_from_file_location("installer_loader_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (tmp_path / "release.json").write_text(
        json.dumps(
            {
                "files": {"installer/desktop.py": "a" * 64},
            }
        )
    )
    with pytest.raises(RuntimeError, match="checksum mismatch"):
        module.desktop_module(SimpleNamespace(bundle=tmp_path))


@pytest.mark.parametrize("failure", ["timeout", "process"])
def test_readiness_probe_failure_is_named_and_sanitized(desktop, monkeypatch, failure):
    def run(*args, **kwargs):
        if failure == "timeout":
            raise subprocess.TimeoutExpired("secret-argument", 1)
        raise RuntimeError("credential=private-value")

    api = SimpleNamespace(run=run)
    with pytest.raises(RuntimeError) as error:
        desktop._run_readiness_probe(api, ["ignored"], label="approval console", timeout=1)
    assert "approval console readiness" in str(error.value)
    assert "private-value" not in str(error.value)
    assert "secret-argument" not in str(error.value)


def test_approval_readiness_refuses_other_listener_before_signed_probe(
    desktop, monkeypatch, tmp_path
):
    path = tmp_path / "com.kirabridge.approvals.plist"
    argv = ["/trusted/python", "-m", "kirabridge.cli", "--config", "/config", "approval-server"]
    job = (
        f"path = {path}\nprogram = {argv[0]}\narguments = {{\n"
        + "\n".join(argv)
        + "\n}\npid = 41\n"
    )
    responses = iter((job, "p42\nn127.0.0.1:8766\n"))
    commands = []

    def run(command, **kwargs):
        commands.append(command[0])
        return subprocess.CompletedProcess(command, 0, stdout=next(responses), stderr="")

    monkeypatch.setattr(desktop.subprocess, "run", run)
    api = SimpleNamespace(run=lambda *a, **kw: pytest.fail("Signed probe could accept this owner"))
    with pytest.raises(RuntimeError, match="listener does not match the loaded job"):
        desktop._wait_approval_console(api, path, {"ProgramArguments": argv})
    assert commands == ["/bin/launchctl", "/usr/sbin/lsof"]


@pytest.mark.parametrize("new_pid, new_birth", [(42, "birth"), (41, "different birth")])
def test_approval_readiness_refuses_generation_drift_after_signed_probe(
    desktop, monkeypatch, tmp_path, new_pid, new_birth
):
    path = tmp_path / "com.kirabridge.approvals.plist"
    argv = ["/trusted/python", "-m", "kirabridge.cli", "--config", "/config", "approval-server"]
    actions = []
    job_calls = iter(((41, "birth"), (new_pid, new_birth)))
    generation = None

    def inspect(command, **kwargs):
        nonlocal generation
        if command[0] == "/bin/launchctl":
            generation = next(job_calls)
            out = (
                f"path = {path}\nprogram = {argv[0]}\narguments = {{\n"
                + "\n".join(argv)
                + f"\n}}\npid = {generation[0]}\n"
            )
        elif command[0] == "/usr/sbin/lsof":
            out = f"p{generation[0]}\nn127.0.0.1:8766\n"
        else:
            assert command == ["/bin/ps", "-p", str(generation[0]), "-o", "uid=,lstart="]
            out = f"{os.getuid()} {generation[1]}\n"
        return subprocess.CompletedProcess(command, 0, stdout=out, stderr="")

    monkeypatch.setattr(desktop.subprocess, "run", inspect)
    api = SimpleNamespace(run=lambda command, **kwargs: actions.append(command[-1]))
    with pytest.raises(RuntimeError, match="listener identity changed during signed readiness"):
        desktop._wait_approval_console(api, path, {"ProgramArguments": argv})
    assert actions == ["/config"]


@pytest.mark.parametrize("difference", ["path", "program", "arguments"])
def test_loaded_job_identity_is_verified_before_unload(desktop, monkeypatch, tmp_path, difference):
    path = tmp_path / "service.plist"
    arguments = ["/trusted/python", "-m", "kirabridge.cli", "approval-server"]
    observed = arguments.copy()
    observed_path = str(path)
    program = arguments[0]
    if difference == "path":
        observed_path = "/other/foreign.plist"
    elif difference == "program":
        program = "/other/program"
    else:
        observed[-1] = "unrelated-service"
    output = (
        f"path = {observed_path}\nprogram = {program}\narguments = {{\n"
        + "\n".join(observed)
        + "\n}\n"
    )
    calls = []

    def inspect(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=output, stderr="")

    monkeypatch.setattr(desktop.subprocess, "run", inspect)
    with pytest.raises(RuntimeError, match="differs from expected"):
        desktop.stop(
            SimpleNamespace(),
            "com.kirabridge.approvals",
            path=path,
            definition={"ProgramArguments": arguments},
        )
    assert len(calls) == 1
    assert calls[0][1] == "print"


def test_stop_waits_for_exact_loaded_job_to_disappear_after_one_bootout(
    desktop, monkeypatch, tmp_path
):
    path = tmp_path / "service.plist"
    arguments = ["/trusted/python", "-m", "kirabridge.cli", "approval-server"]
    output = (
        f"path = {path}\nprogram = {arguments[0]}\narguments = {{\n"
        + "\n".join(arguments)
        + "\n}\n"
    )
    results = iter(
        [
            subprocess.CompletedProcess([], 0, stdout=output, stderr=""),
            subprocess.CompletedProcess([], 0, stdout=output, stderr=""),
            subprocess.CompletedProcess([], 113, stdout="", stderr=""),
        ]
    )
    inspections, bootouts = [], []

    def inspect(argv, **kwargs):
        inspections.append(argv)
        return next(results)

    monkeypatch.setattr(desktop.subprocess, "run", inspect)
    api = SimpleNamespace(run=lambda argv, **kwargs: bootouts.append(argv))

    desktop.stop(
        api,
        "com.kirabridge.approvals",
        path=path,
        definition={"ProgramArguments": arguments},
    )

    assert [argv[1] for argv in inspections] == ["print", "print", "print"]
    assert bootouts == [
        ["/bin/launchctl", "bootout", f"gui/{os.getuid()}/com.kirabridge.approvals"]
    ]


def test_rollback_preserves_plist_if_loaded_definition_stays_wrong_after_bootout(
    desktop, monkeypatch, tmp_path
):
    path = tmp_path / "chatgpt.plist"
    installed = plistlib.dumps(
        {"Label": "com.kirabridge.chatgpt", "ProgramArguments": ["/new/python", "run"]}
    )
    original = plistlib.dumps(
        {"Label": "com.kirabridge.chatgpt", "ProgramArguments": ["/old/python", "run"]}
    )
    path.write_bytes(installed)
    backup = tmp_path / "backup"
    backup.mkdir()
    (backup / "chatgpt.before.plist").write_bytes(original)
    loaded = f"path = {path}\nprogram = /new/python\narguments = {{\n/new/python\nrun\n}}\n"
    stale = f"path = {path}\nprogram = /new/python\narguments = {{\n/new/python\nrun\nextra\n}}\n"
    results = iter(
        [
            subprocess.CompletedProcess([], 0, stdout=loaded, stderr=""),
            subprocess.CompletedProcess([], 0, stdout=stale, stderr=""),
        ]
    )
    bootouts, writes = [], []

    def inspect(argv, **kwargs):
        return next(results)

    monkeypatch.setattr(desktop.subprocess, "run", inspect)
    api = SimpleNamespace(
        sha=lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest(),
        run=lambda argv, **kwargs: bootouts.append(argv),
        atomic=lambda *args, **kwargs: writes.append(args[0]),
    )
    active = {
        "backup": str(backup),
        "desktop": {
            "services": [
                {
                    "name": "chatgpt",
                    "label": "com.kirabridge.chatgpt",
                    "path": str(path),
                    "changed": True,
                    "existed": True,
                    "was_loaded": True,
                    "before_sha256": hashlib.sha256(original).hexdigest(),
                    "installed_sha256": hashlib.sha256(installed).hexdigest(),
                }
            ]
        },
    }

    with pytest.raises(RuntimeError, match=r"label=com.kirabridge.chatgpt, mismatches=arguments"):
        desktop.restore(api, active)

    assert path.read_bytes() == installed
    assert writes == []
    assert len(bootouts) == 1


def test_pre_rename_interruption_preserves_untouched_old_app(desktop, tmp_path):
    app = tmp_path / "KiraBridge.app"
    app.mkdir()
    (app / "binary").write_bytes(b"old app remains untouched")
    active = {
        "backup": str(tmp_path / "backup"),
        "desktop": {
            "services": [],
            "app_mutating": True,
            "app": str(app),
            "app_before": desktop.files(app),
            "app_was_running": False,
            "app_expected": {"binary": "a" * 64},
        },
    }
    desktop.restore(SimpleNamespace(), active)
    assert (app / "binary").read_bytes() == b"old app remains untouched"
    assert not (tmp_path / "backup/desktop.failed.app").exists()


def test_missing_old_app_backup_refuses_before_renaming_current_app(desktop, tmp_path):
    app = tmp_path / "KiraBridge.app"
    app.mkdir()
    (app / "binary").write_bytes(b"current installed app")
    active = {
        "backup": str(tmp_path / "backup"),
        "desktop": {
            "services": [],
            "app_mutating": True,
            "app": str(app),
            "app_before": {"binary": "a" * 64},
            "app_installed": desktop.files(app),
        },
    }
    with pytest.raises(RuntimeError, match="backup missing"):
        desktop.restore(SimpleNamespace(), active)
    assert (app / "binary").read_bytes() == b"current installed app"


def test_service_rollback_restores_original_bytes_modes_and_can_resume(
    desktop, monkeypatch, tmp_path
):
    path = tmp_path / "chatgpt.plist"
    path.write_bytes(plistlib.dumps({"Label": "com.kirabridge.chatgpt", "KeepAlive": True}))
    backup = tmp_path / "backup"
    backup.mkdir()
    saved = backup / "chatgpt.before.plist"
    original = plistlib.dumps(
        {"Label": "com.kirabridge.chatgpt", "KeepAlive": {"SuccessfulExit": False}}
    )
    saved.write_bytes(original)
    saved.chmod(0o644)
    row = {
        "name": "chatgpt",
        "label": "com.kirabridge.chatgpt",
        "path": str(path),
        "changed": True,
        "existed": True,
        "was_loaded": True,
        "before_sha256": hashlib.sha256(original).hexdigest(),
        "installed_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    active = {"backup": str(backup), "desktop": {"services": [row]}}
    writes = []
    starts = []
    stops = []

    def atomic(destination, data, mode, *, exact_mode=False):
        assert exact_mode
        writes.append(destination)
        destination.write_bytes(data)
        destination.chmod(mode)

    def start(api, destination):
        starts.append(destination)
        if len(starts) == 1:
            raise RuntimeError("simulated bootstrap failure")

    api = SimpleNamespace(sha=lambda p: hashlib.sha256(p.read_bytes()).hexdigest(), atomic=atomic)
    monkeypatch.setattr(desktop, "stop", lambda *a, **kw: stops.append(a[1]))
    monkeypatch.setattr(desktop, "job", lambda *a, **kw: False)
    monkeypatch.setattr(desktop, "start", start)
    with pytest.raises(RuntimeError, match="simulated bootstrap"):
        desktop.restore(api, active)
    assert row["restored"]
    assert path.read_bytes() == original
    assert path.stat().st_mode & 0o777 == 0o644
    desktop.restore(api, active)
    assert writes == [path] and stops == [row["label"]] and starts == [path, path]


def test_partial_desktop_failure_keeps_core_recovery_record_until_resumed(monkeypatch, tmp_path):
    path = Path(__file__).parents[1] / "installer/install.py"
    spec = importlib.util.spec_from_file_location("installer_recovery_review", path)
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    prefix = tmp_path / "install"
    backup = prefix / "backups/transaction"
    backup.mkdir(parents=True)
    launcher = tmp_path / "launcher"
    plist = tmp_path / "service.plist"
    config = tmp_path / "config.toml"
    config.write_text("preserved configuration")
    launcher.write_bytes(b"new launcher")
    plist.write_bytes(b"new plist")
    (backup / "launcher.before").write_bytes(b"previous launcher")
    (backup / "service.before.plist").write_bytes(b"previous plist")
    previous = {"release": str(tmp_path / "old-release"), "commit": "a" * 40}
    active = {
        "previous": previous,
        "release": str(tmp_path / "new-release"),
        "backup": str(backup),
        "had_wrapper": True,
        "had_plist": True,
        "was_loaded": True,
        "previous_version": "0.8.0rc24",
        "config": str(config),
        "launcher": str(launcher),
        "plist": str(plist),
        "service": "launchd",
        "desktop": {"services": []},
        "installed_wrapper_sha256": hashlib.sha256(launcher.read_bytes()).hexdigest(),
        "installed_plist_sha256": hashlib.sha256(plist.read_bytes()).hexdigest(),
    }
    current = prefix / "current.json"
    installer.jwrite(current, active)
    args = SimpleNamespace(
        prefix=prefix, config=config, launcher=launcher, plist=plist, service="launchd"
    )
    monkeypatch.setattr(installer, "require_visible_terminal", lambda *a: None)
    monkeypatch.setattr(installer, "validate_service_owner", lambda *a: None)
    monkeypatch.setattr(installer, "require_queue_compatibility", lambda *a: None)
    monkeypatch.setattr(installer, "idle_guard", lambda *a, **_: contextlib.nullcontext())
    monkeypatch.setattr(installer, "loaded", lambda *a: True)
    core_actions = []
    monkeypatch.setattr(installer, "stop_service", lambda *a: core_actions.append("stop"))
    monkeypatch.setattr(installer, "start_service", lambda *a: core_actions.append("start"))
    monkeypatch.setattr(installer, "wait_health", lambda *a: None)
    attempts = []

    def restore(api, recorded, recorded_current):
        attempts.append(True)
        assert recorded_current == current
        assert json.loads(current.read_text())["rollback_core_restored"]
        if len(attempts) == 1:
            raise RuntimeError("simulated desktop recovery interruption")

    monkeypatch.setattr(installer, "desktop_module", lambda *a: SimpleNamespace(restore=restore))
    with pytest.raises(RuntimeError, match="recovery interruption"):
        installer.rollback(args)
    assert launcher.read_bytes() == b"previous launcher"
    assert plist.read_bytes() == b"previous plist"
    assert config.read_text() == "preserved configuration"
    assert json.loads(current.read_text())["desktop"] == {"services": []}
    installer.rollback(args)
    assert core_actions == ["stop", "start"]
    assert json.loads(current.read_text()) == previous


DEV = "/Users/operator/KiraBridge"


def service_definitions(config):
    return {
        "grok-app": {
            "Label": "com.kirabridge.grok-app",
            "EnvironmentVariables": {"PATH": "/operator/bin"},
            "KeepAlive": True,
            "ProgramArguments": [
                DEV + "/.venv/bin/python",
                *["-m", "kirabridge.cli", "--config", str(config), "grok-connector", "serve"],
            ],
        },
        "chat-events": {
            "Label": "com.kirabridge.chat-events",
            "KeepAlive": False,
            "WorkingDirectory": DEV,
            "ProgramArguments": [
                DEV + "/integrations/chat-events/.venv/bin/python",
                DEV + "/integrations/chat-events/serve.py",
                *["--config", str(config), "--principal", "chatgpt"],
                *["--state", "/operator/event-state", "--sender-only"],
            ],
        },
    }


@pytest.fixture
def services(desktop, monkeypatch, tmp_path):
    """Real installer file helpers; launchd, codesign and the app are simulated."""
    spec = importlib.util.spec_from_file_location(
        "installer_services_test", Path(__file__).parents[1] / "installer/install.py"
    )
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    monkeypatch.setattr(desktop.Path, "home", lambda: tmp_path)
    canonical = tmp_path / "SystemApplications"
    monkeypatch.setattr(desktop, "SYSTEM_APPLICATIONS", canonical)
    monkeypatch.setattr(installer, "SYSTEM_APPLICATIONS", canonical)
    monkeypatch.setattr(
        desktop, "system_app_files", lambda path: desktop.files(path) if path.exists() else None
    )
    config = tmp_path / "config.toml"
    agents = tmp_path / "Library/LaunchAgents"
    agents.mkdir(parents=True)
    for name, definition in service_definitions(config).items():
        (agents / f"com.kirabridge.{name}.plist").write_bytes(plistlib.dumps(definition))
    log = []
    monkeypatch.setattr(desktop, "job", lambda api, label, **kw: bool(kw.get("definition")))
    monkeypatch.setattr(desktop, "stop", lambda api, label, **kw: log.append(("stop", label)))
    monkeypatch.setattr(desktop, "start", lambda api, path: log.append(("start", path.name)))
    monkeypatch.setattr(desktop, "service_disabled", lambda label: False)
    monkeypatch.setattr(desktop, "_approval_listener_generation", lambda *a: (41, "fixture"))
    monkeypatch.setattr(desktop, "app_processes", lambda app, executable="KiraBridge": [])
    monkeypatch.setattr(desktop, "start_app", lambda api, app: [])

    def release(name):
        root = tmp_path / name
        (root / "source/integrations/chat-events").mkdir(parents=True)
        (root / "source/integrations/chat-events/serve.py").write_text("sender")
        (root / "release.json").write_text(json.dumps({"native_app_required": True}))
        return root

    def copy_native(source, staged, active):
        (staged / "native/KiraBridge.app").mkdir(parents=True)
        (staged / "native/KiraBridge.app/binary").write_text(source.name)

    def transaction(target, old=None):
        backup = tmp_path / "backups" / target.name
        backup.mkdir(parents=True)
        if old:
            app = canonical / "KiraBridge.app"
            recorded = {"native/KiraBridge.app/" + k: v for k, v in desktop.files(app).items()}
        state = desktop.snapshot(
            api, args, target, {"release": str(old), "files": recorded} if old else None, backup
        )
        return {"backup": str(backup), "desktop": state}

    args = SimpleNamespace(service="launchd", config=config, bridge_only=True)
    args.prefix = tmp_path / "install"
    api = SimpleNamespace(
        **{
            **vars(installer),
            "validate_destination": lambda path, **kw: None,
            "copy_native": copy_native,
            "run": lambda argv, **kw: log.append(("run", Path(argv[0]).name)),
        }
    )
    return SimpleNamespace(
        api=api, args=args, agents=agents, log=log, release=release, transaction=transaction
    )


def fake_base_python(prefix):
    """A real executable file as base interpreter, so the test needs no host Python path."""
    home = prefix.parent / "base-python/bin"
    home.mkdir(parents=True, exist_ok=True)
    interpreter = home / "python3.11"
    interpreter.write_text("#!/bin/sh\n")
    interpreter.chmod(0o755)
    return interpreter


def recorded_previous_release(services):
    prefix = services.args.prefix
    releases = prefix / "releases"
    backups = prefix / "backups"
    releases.mkdir(parents=True, mode=0o700)
    backups.mkdir(mode=0o700)
    prefix.chmod(0o700)
    commit = "93539ff8c482" + "a" * 28
    release = releases / f"0.8.0rc57-{commit[:12]}"
    package = release / "source/.venv/lib/python3.11/site-packages/kirabridge"
    venv = release / "source/.venv"
    (venv / "bin").mkdir(parents=True, mode=0o700)
    package.mkdir(parents=True, mode=0o700)
    (package / "__init__.py").write_text("__version__ = '0.8.0rc57'\n")
    base_python = fake_base_python(prefix)
    (venv / "bin/python").symlink_to(base_python)
    (venv / "pyvenv.cfg").write_text(
        f"home = {base_python.parent}\nimplementation = CPython\nversion_info = 3.11.15\n"
        "include-system-site-packages = false\n"
    )
    release.chmod(0o700)
    native_relative = "native/KiraBridge.app/Contents/MacOS/KiraBridge"
    native_file = release / native_relative
    native_file.parent.mkdir(parents=True, mode=0o700)
    native_file.write_bytes(b"verified prior desktop binary")
    native_file.chmod(0o600)
    files = {native_relative: hashlib.sha256(native_file.read_bytes()).hexdigest()}
    modes = {native_relative: 0o600}
    backup = backups / "20261119-061959-1740b1af"
    backup.mkdir(mode=0o700)
    manifest = {
        "version": "0.8.0rc57",
        "commit": commit,
        "source_commit": commit,
        "files": files,
        "file_modes": modes,
        "native_app_required": True,
    }
    manifest_path = release / "release.json"
    manifest_path.write_text(json.dumps(manifest))
    manifest_path.chmod(0o600)
    transaction = {
        "version": manifest["version"],
        "commit": commit,
        "source_commit": commit,
        "release": str(release),
        "backup": str(backup),
        "files": files,
        "file_modes": modes,
    }
    transaction_path = backup / "transaction.json"
    transaction_path.write_text(json.dumps(transaction))
    transaction_path.chmod(0o600)
    source = {
        "source_package_path": str(package),
    }
    source.update(services.api.source_tree_identity(package))
    previous = {
        "version": manifest["version"],
        "commit": commit,
        "source_commit": commit,
        "release": str(release),
        "backup": str(backup),
        "files": files,
        "file_modes": modes,
    }
    current_release = prefix / "releases/0.8.0rc59-945e3f3008e6"
    (current_release / "source/.venv/bin").mkdir(parents=True, mode=0o700)
    (current_release / "source/.venv/bin/python").symlink_to(base_python)
    return current_release, previous, source, release


def plist(services, name):
    return plistlib.loads((services.agents / f"com.kirabridge.{name}.plist").read_bytes())


@pytest.mark.parametrize("outcome", ["manual_rollback", "automatic_rollback", "unhealthy"])
def test_local_desktop_preserves_auxiliary_services(
    desktop, services, monkeypatch, tmp_path, outcome
):
    module = services.api.activate.__globals__
    args = services.args
    args.desktop = args.preserve_aux_services = True
    args.launcher = tmp_path / "kirabridge"
    args.plist = services.agents / "com.kirabridge.bridge.plist"
    args.config.write_text("unchanged")
    args.launcher.write_text("unchanged")
    args.plist.write_text("unchanged")
    target = services.release("exact-release")
    args.bundle = target
    manifest = json.loads((target / "release.json").read_text())
    manifest.update(version="0.8.0rc91", commit="a" * 40)
    services.api.jwrite(target / "release.json", manifest)
    args.prefix.mkdir()
    current = args.prefix / "current.json"
    previous = {
        **manifest,
        "release": str(target),
        "canonical_service_environment": {"HOME": str(tmp_path)},
        "chat_events_sender_sha256": "b" * 64,
    }
    services.api.jwrite(current, previous)
    for label in ("chatgpt", "chat-events-http", "remote-relay"):
        (services.agents / f"com.kirabridge.{label}.plist").write_bytes(b"untouched")
    auxiliary = {path: path.read_bytes() for path in services.agents.glob("*.plist")}

    def forbidden(*args, **kwargs):
        pytest.fail("A local desktop update touched Core or an auxiliary service")

    for name in (
        "fresh_config",
        "preflight_localdata_aux_services",
        "preflight_localdata_bridge_environment",
        "start_service",
        "stop_service",
        "sync_aux_services",
        "restore_aux_services",
        "_restart_owned_tunnel",
        "prune_install_history",
        "ensure_macos_family_folder",
        "final_check",
    ):
        monkeypatch.setitem(module, name, forbidden)
    monkeypatch.setitem(module, "require_visible_terminal", lambda args: None)
    monkeypatch.setitem(module, "validate_service_owner", lambda args: None)
    monkeypatch.setitem(module, "validate_launcher_owner", lambda args: None)
    monkeypatch.setitem(module, "settings", lambda path: {})
    monkeypatch.setitem(module, "loaded", lambda args: True)
    health = None if outcome == "unhealthy" else {"version": "0.8.0rc91"}
    monkeypatch.setitem(module, "running_release_health", lambda *args: health)
    monkeypatch.setitem(
        module,
        "desktop_module",
        lambda args: SimpleNamespace(
            snapshot=lambda _api, *a, **k: desktop.snapshot(services.api, *a, **k),
            activate=lambda _api, *a: desktop.activate(services.api, *a),
            restore=lambda _api, *a: desktop.restore(services.api, *a),
        ),
    )
    if outcome == "unhealthy":
        monkeypatch.setitem(module, "desktop_module", forbidden)
        with pytest.raises(RuntimeError, match="requires a verified healthy running release"):
            module["activate"](args, target)
    elif outcome == "automatic_rollback":

        def fail(*args):
            raise RuntimeError("Approval readiness failed")

        monkeypatch.setattr(desktop, "_wait_approval_console", fail)
        with pytest.raises(RuntimeError, match="Approval readiness failed"):
            module["activate"](args, target)
    else:
        module["activate"](args, target)
        active = json.loads(current.read_text())
        assert [row["name"] for row in active["desktop"]["services"]] == ["approvals"]
        assert active["preserve_aux_services"] and active["desktop_local_only"]
        assert active["chat_events_sender_sha256"] == previous["chat_events_sender_sha256"]
        assert active["canonical_service_environment"] == previous["canonical_service_environment"]
        args.preserve_aux_services = False
        module["rollback"](args)
    assert json.loads(current.read_text()) == previous
    assert all(path.read_bytes() == data for path, data in auxiliary.items())
    assert all(
        "com.kirabridge.approvals" in service
        for action, service in services.log
        if action in ("stop", "start")
    )


def test_preserved_aux_requires_identical_installed_payload_without_legacy_manifest_hashes(
    services, monkeypatch, tmp_path
):
    previous, candidate, bundle = [tmp_path / name for name in ("before", "after", "bundle")]
    payload = {"uv.lock": b"locked", "src/kirabridge/runtime.py": b"same source"}
    for root in (previous, candidate):
        for name, data in payload.items():
            path = root / "source" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    bundle.mkdir()
    version = "0.8.0rc91"
    old = {"version": version, "release": str(previous), "lock_sha256": "a" * 64, "files": {}}
    manifest = {"version": version, "commit": "b" * 40, "lock_sha256": old["lock_sha256"]}
    (bundle / "release.json").write_text(
        json.dumps(
            {
                **manifest,
                "files": {
                    "payload/" + name: hashlib.sha256(data).hexdigest()
                    for name, data in payload.items()
                },
            }
        )
    )
    source = {"source_tree_sha256": "c" * 64, "source_file_count": 1}
    match = services.api._auxiliary_runtime_matches
    monkeypatch.setitem(match.__globals__, "release_source", lambda path: source)
    args = SimpleNamespace(bundle=bundle)
    assert match(args, old, candidate, manifest, {"runtime": source})
    (previous / "source/src/kirabridge/runtime.py").write_text("different")
    assert not match(args, old, candidate, manifest, {"runtime": source})


@pytest.mark.parametrize("compensating", [False, True])
def test_core_rollback_uses_recorded_auxiliary_preservation(
    services, monkeypatch, tmp_path, compensating
):
    module = services.api.rollback.__globals__
    args = services.args
    args.launcher = tmp_path / "kirabridge"
    args.plist = services.agents / "com.kirabridge.bridge.plist"
    backup = args.prefix / "backups" / "core"
    backup.mkdir(parents=True)
    (backup / "launcher.before").write_bytes(b"old launcher")
    (backup / "service.before.plist").write_bytes(b"old service")
    args.launcher.write_bytes(b"new launcher")
    args.plist.write_bytes(b"new service")
    current = args.prefix / "current.json"
    previous = {"release": str(tmp_path / "old-release"), "version": "0.8.0rc91"}
    services.api.jwrite(
        current,
        {
            "release": str(tmp_path / "new-release"),
            "backup": str(backup),
            "previous": previous,
            "previous_version": previous["version"],
            "config": str(args.config),
            "launcher": str(args.launcher),
            "plist": str(args.plist),
            "service": "launchd",
            "had_wrapper": True,
            "had_plist": True,
            "was_loaded": True,
            "preserve_aux_services": True,
        },
    )
    for name in (
        "require_visible_terminal",
        "validate_service_owner",
        "require_diagnostic_compatibility",
        "require_queue_compatibility",
        "wait_health",
    ):
        monkeypatch.setitem(module, name, lambda *args, **kwargs: None)
    monkeypatch.setitem(module, "idle_guard", lambda *a, **k: contextlib.nullcontext())

    def forbidden(*args, **kwargs):
        pytest.fail("Core rollback restarted an auxiliary service")

    monkeypatch.setitem(module, "_restart_owned_tunnel", forbidden)
    monkeypatch.setitem(module, "restore_aux_services", forbidden)
    actions = []
    monkeypatch.setitem(module, "stop_service", lambda args: actions.append("stop"))
    monkeypatch.setitem(module, "start_service", lambda args: actions.append("start"))
    module["rollback"](args, _compensating=compensating)
    assert actions == ["stop", "start"]
    assert args.launcher.read_bytes() == b"old launcher"
    assert args.plist.read_bytes() == b"old service"
    assert json.loads(current.read_text()) == previous


def test_upgrade_does_not_start_services_that_were_off_or_are_disabled(
    desktop, services, monkeypatch
):
    """A disabled/not-running aux service must not make the upgrade fail (launchd 119)."""
    off = {"com.kirabridge.grok-app"}
    disabled = {"com.kirabridge.chat-events"}
    monkeypatch.setattr(
        desktop, "job", lambda api, label, **kw: bool(kw.get("definition")) and label not in off
    )
    monkeypatch.setattr(desktop, "service_disabled", lambda label: label in disabled)
    release = services.release("rc81")
    active = services.transaction(release)
    desktop.activate(services.api, services.args, release, active, release / "current.json")
    started = [name for kind, name in services.log if kind == "start"]
    assert "com.kirabridge.approvals.plist" in started
    assert "com.kirabridge.grok-app.plist" not in started  # was not running before
    assert "com.kirabridge.chat-events.plist" not in started  # disabled in launchd
    rows = {row["name"]: row for row in active["desktop"]["services"]}
    assert rows["grok-app"]["not_started"] == "was_not_loaded"
    assert rows["chat-events"]["not_started"] == "disabled"
    # The definitions are still updated on disk to the new release.
    assert (
        str(release / "source/.venv/bin/python") in plist(services, "grok-app")["ProgramArguments"]
    )


def test_install_moves_existing_services_to_release_venv_and_rollback_restores(desktop, services):
    original = {
        name: (services.agents / f"com.kirabridge.{name}.plist").read_bytes()
        for name in ("grok-app", "chat-events")
    }
    release = services.release("rc44")
    active = services.transaction(release)
    assert [row["name"] for row in active["desktop"]["services"]] == [
        "approvals",
        "grok-app",
        "chat-events",
    ]
    desktop.activate(services.api, services.args, release, active, release / "current.json")
    runtime = str(release / "source/.venv/bin/python")
    grok, events = plist(services, "grok-app"), plist(services, "chat-events")
    config = str(services.args.config)
    assert grok["ProgramArguments"] == [
        *[runtime, "-m", "kirabridge.cli", "--config", config, "grok-connector", "serve"]
    ]
    assert grok["EnvironmentVariables"] == {"PATH": "/operator/bin"}
    assert events["ProgramArguments"] == [
        runtime,
        str(release / "source/integrations/chat-events/serve.py"),
        *service_definitions(config)["chat-events"]["ProgramArguments"][2:],
    ]
    assert events["WorkingDirectory"] == str(release / "source")
    assert ("start", "com.kirabridge.chat-events.plist") in services.log
    desktop.restore(services.api, active)
    for name, data in original.items():
        assert (services.agents / f"com.kirabridge.{name}.plist").read_bytes() == data


@pytest.fixture
def tunnel_install(desktop, services):
    args, api = services.args, services.api
    root = args.config.parent
    candidate = services.release("install/releases/0.8.0rc84-bbbbbbbbbbbb")
    prior = services.release("install/releases/0.8.0rc83-aaaaaaaaaaaa")
    old = args.prefix / "releases/0.8.0rc82-cccccccccccc"
    args.bundle = root / "bundle"
    args.bundle.mkdir()
    api.jwrite(
        args.bundle / "release.json",
        {"files": {"payload/" + desktop.SENDER: api.sha(candidate / desktop.SENDER_MEMBER)}},
    )
    runner = root / "operator checkout/integrations/chat-events/.venv/bin/python"
    runner.parent.mkdir(parents=True)
    runner.touch(mode=0o700)
    venv = runner.parent.parent
    (venv / "pyvenv.cfg").write_text("include-system-site-packages = false\n")
    packages = venv / "lib/python3.11/site-packages/mcp-2.3.0.dist-info"
    packages.mkdir(parents=True)
    (packages / "METADATA").write_text("Name: mcp\nVersion: 2.3.0\n")
    plist_path = services.agents / "com.kirabridge.chatgpt.plist"
    plist_path.write_bytes(
        plistlib.dumps(
            {
                "Label": "com.kirabridge.chatgpt",
                "ProgramArguments": [
                    "/bin/tunnel-client",
                    "run",
                    "--profile-dir",
                    str(args.config.parent / "tunnel"),
                    "--profile",
                    "kirabridge",
                ],
            }
        )
    )
    profile = args.config.parent / api.TUNNEL_PROFILE
    state = root / "events state"
    state.mkdir()
    marker = state / "user-state"
    marker.write_text("existing event data")
    argv = [
        str(runner),
        str(old / desktop.SENDER_MEMBER),
        "--config",
        str(args.config),
        "--principal",
        "chatgpt",
        "--state",
        str(state),
        "--allow-callback-host",
        "callback.example.test",
        "--external-sender",
    ]
    settings = {
        "control_plane": {"alias": "kirabridge", "key_ref": "file:private-fixture.key"},
        "mcp": {
            "commands": [
                {"channel": "main", "command": shlex.join(argv)},
                {"channel": "custom", "command": "/bin/echo 'operator option'"},
            ],
            "stdio_send_initialized_notification": True,
        },
    }
    original = (json.dumps(settings, indent=4) + "\n").encode()
    api.atomic(profile, original)
    backup = root / "tunnel-backup"
    backup.mkdir(mode=0o700)

    def transaction(previous):
        state = desktop.snapshot(
            api, args, candidate, {"release": str(previous)} if previous else None, backup
        )
        return {"backup": str(backup), "desktop": state}

    def command():
        current = json.loads(profile.read_bytes())
        command = shlex.split(current["mcp"]["commands"][0]["command"])
        current["mcp"]["commands"][0]["command"] = shlex.join(argv)
        assert current == settings
        return command

    return SimpleNamespace(
        api=api,
        args=args,
        candidate=candidate,
        prior=prior,
        old=old,
        runner=runner,
        profile=profile,
        settings=settings,
        argv=argv,
        original=original,
        backup=backup,
        marker=marker,
        plist=plist_path,
        current=root / "current.json",
        transaction=transaction,
        command=command,
    )


@pytest.mark.parametrize("recovery", ["original", "previous", "candidate"])
def test_tunnel_sender_switches_before_bootstrap_and_keeps_a_usable_rollback(
    desktop, tunnel_install, monkeypatch, recovery
):
    world = tunnel_install
    if recovery == "original":
        original = world.old / desktop.SENDER_MEMBER
        original.parent.mkdir(parents=True)
        original.write_text("previously installed events sender")
    previous = world.prior if recovery != "candidate" else None
    active = world.transaction(previous)
    notes = []
    bootstraps = []
    readiness = []
    world.api.report = lambda *args, **kwargs: notes.append(kwargs.get("detail", ""))
    world.api.run = lambda command, **kwargs: (
        readiness.append(list(bootstraps))
        if any("wait_for_tunnel_readiness" in str(arg) for arg in command)
        else None
    )
    monkeypatch.setattr(
        desktop,
        "start",
        lambda api, path: bootstraps.append(world.command()) if path == world.plist else None,
    )
    desktop.activate(world.api, world.args, world.candidate, active, world.current)
    candidate = str(world.candidate / desktop.SENDER_MEMBER)
    assert bootstraps == [[world.argv[0], candidate, *world.argv[2:]]]
    assert readiness == [bootstraps]
    assert world.command() == bootstraps[0]
    assert world.profile.stat().st_mode & 0o777 == 0o600
    assert world.marker.read_text() == "existing event data"
    assert str(world.api.python(world.candidate)) != world.command()[0]
    assert "private-fixture.key" not in world.current.read_text()

    desktop.restore(world.api, json.loads(world.current.read_text()), world.current)
    expected = {"original": world.old, "previous": world.prior, "candidate": world.candidate}
    assert world.command() == [
        world.argv[0],
        str(expected[recovery] / desktop.SENDER_MEMBER),
        *world.argv[2:],
    ]
    if recovery == "original":
        assert world.profile.read_bytes() == world.original
    assert any("nicht geprüft" in note for note in notes) == (recovery == "candidate")


@pytest.mark.parametrize(
    "variant", ["current", "fresh", "custom-option", "custom-script", "core-sdk"]
)
def test_explicit_or_already_current_tunnel_commands_are_untouched(
    desktop, tunnel_install, variant
):
    world = tunnel_install
    argv = world.argv.copy()
    if variant == "current":
        argv[1] = str(world.candidate / desktop.SENDER_MEMBER)
    elif variant == "fresh":
        argv = [
            "/fixture/.local/bin/kirabridge",
            "--config",
            str(world.args.config),
            "--principal",
            "chatgpt",
            "connect",
        ]
    elif variant == "custom-option":
        argv[8:8] = ["--protocol-version", "operator-value"]
    elif variant == "custom-script":
        argv[1] = "/fixture/custom/integrations/chat-events/serve.py"
    else:
        argv[0] = str(world.api.python(world.prior))
    world.settings["mcp"]["commands"][0]["command"] = shlex.join(argv)
    data = json.dumps(world.settings).encode()
    world.api.atomic(world.profile, data)
    assert (
        desktop._snapshot_tunnel_profile(world.api, world.args, world.candidate, None, world.backup)
        is None
    )
    assert world.profile.read_bytes() == data
    assert not list(world.backup.iterdir())


def test_tunnel_sender_checksum_is_required_before_any_profile_write(desktop, tunnel_install):
    world = tunnel_install
    (world.candidate / desktop.SENDER_MEMBER).write_text("tampered")
    with pytest.raises(RuntimeError, match="differs from the verified release package"):
        world.transaction(world.prior)
    assert world.profile.read_bytes() == world.original


def test_disabled_tunnel_is_repinned_on_disk_without_being_started(
    desktop, services, tunnel_install, monkeypatch
):
    world = tunnel_install
    monkeypatch.setattr(desktop, "service_disabled", lambda label: label == world.plist.stem)
    active = world.transaction(world.prior)

    def run(command, **kwargs):
        assert not any("wait_for_tunnel_readiness" in str(arg) for arg in command)

    world.api.run = run
    desktop.activate(world.api, world.args, world.candidate, active, world.current)
    assert world.command()[1] == str(world.candidate / desktop.SENDER_MEMBER)
    assert ("start", world.plist.name) not in services.log


@pytest.mark.parametrize("interrupt", ["concurrent-edit", "after-profile-write", "readiness"])
def test_tunnel_sender_recovery_checks_a_partial_write_against_the_journal(
    desktop, tunnel_install, interrupt
):
    world = tunnel_install
    active = world.transaction(world.prior)
    write = world.api.atomic
    operator_edit = b'{"operator": "changed after snapshot"}\n'

    def atomic(path, data, *args, **kwargs):
        if path == world.profile and interrupt == "concurrent-edit":
            write(path, operator_edit)
        write(path, data, *args, **kwargs)
        if path == world.profile and interrupt == "after-profile-write":
            raise KeyboardInterrupt("interrupted after replacement")

    def run(command, **kwargs):
        if interrupt == "readiness" and any(
            "wait_for_tunnel_readiness" in str(arg) for arg in command
        ):
            raise RuntimeError("tunnel failed readiness")

    world.api.atomic = atomic
    world.api.run = run
    failure = KeyboardInterrupt if interrupt == "after-profile-write" else RuntimeError
    with pytest.raises(failure):
        desktop.activate(world.api, world.args, world.candidate, active, world.current)
    world.api.atomic = write
    interrupted = json.loads(world.current.read_text())
    if interrupt == "concurrent-edit":
        with pytest.raises(RuntimeError, match="profile changed after activation"):
            desktop.restore(world.api, interrupted, world.current)
        assert world.profile.read_bytes() == operator_edit
    else:
        assert world.command()[1] == str(world.candidate / desktop.SENDER_MEMBER)
        desktop.restore(world.api, interrupted, world.current)
        assert world.command()[1] == str(world.prior / desktop.SENDER_MEMBER)


def test_rc57_approvals_migration_is_transaction_proven_and_rollback_exact(desktop, services):
    target = services.release("rc59")
    current_release, previous, source, previous_release = recorded_previous_release(services)
    approval_path = services.agents / "com.kirabridge.approvals.plist"
    original = plistlib.dumps(
        {
            "Label": "com.kirabridge.approvals",
            "ProgramArguments": [
                str(previous_release / "source/.venv/bin/python"),
                "-m",
                "kirabridge.cli",
                "--config",
                str(services.args.config),
                "approval-server",
            ],
        }
    )
    approval_path.write_bytes(original)
    approval_path.chmod(0o600)
    backup = services.args.prefix / "backups/candidate"
    backup.mkdir(parents=True, mode=0o700)
    state = desktop.snapshot(
        services.api,
        services.args,
        target,
        {
            "release": str(current_release),
            "previous": previous,
            "previous_source": source,
        },
        backup,
    )
    assert state["services"][0]["name"] == "approvals"
    assert state["services"][0]["before_sha256"] == hashlib.sha256(original).hexdigest()

    active = {"backup": str(backup), "desktop": state}
    current = services.args.prefix / "current.json"
    desktop.activate(services.api, services.args, target, active, current)
    assert plist(services, "approvals")["ProgramArguments"][0] == str(
        target / "source/.venv/bin/python"
    )
    desktop.restore(services.api, active, current)
    assert approval_path.read_bytes() == original


@pytest.mark.parametrize(
    "mutation", ["external_interpreter", "foreign_label", "wrong_config", "bad_transaction"]
)
def test_rc57_approvals_migration_rejects_unproven_or_foreign_plist_before_mutation(
    desktop, services, mutation
):
    target = services.release("rc59")
    current_release, previous, source, previous_release = recorded_previous_release(services)
    approval_path = services.agents / "com.kirabridge.approvals.plist"
    definition = {
        "Label": "com.kirabridge.approvals",
        "ProgramArguments": [
            str(previous_release / "source/.venv/bin/python"),
            "-m",
            "kirabridge.cli",
            "--config",
            str(services.args.config),
            "approval-server",
        ],
    }
    if mutation == "external_interpreter":
        definition["ProgramArguments"][0] = "/tmp/untrusted/python"
    elif mutation == "foreign_label":
        definition["Label"] = "com.operator.approvals"
    elif mutation == "wrong_config":
        definition["ProgramArguments"][4] = "/tmp/other-config.toml"
    else:
        transaction_path = Path(previous["backup"]) / "transaction.json"
        transaction_path.write_text(json.dumps({**previous, "commit": "f" * 40}))
        transaction_path.chmod(0o600)
    original = plistlib.dumps(definition)
    approval_path.write_bytes(original)
    approval_path.chmod(0o600)
    backup = services.args.prefix / "backups/candidate"
    backup.mkdir(parents=True, mode=0o700)
    releases = services.args.prefix / "releases"
    releases.mkdir(parents=True, mode=0o700, exist_ok=True)
    called = []
    source_tree_identity = services.api.source_tree_identity

    def observe_source(package):
        called.append(True)
        return source_tree_identity(package)

    services.api.source_tree_identity = observe_source
    message = (
        "Unexpected desktop service label"
        if mutation == "foreign_label"
        else "console service differs"
    )
    with pytest.raises(RuntimeError, match=message):
        desktop.snapshot(
            services.api,
            services.args,
            target,
            {
                "release": str(current_release),
                "previous": previous,
                "previous_source": source,
            },
            backup,
        )
    assert called == ([] if mutation != "external_interpreter" else [True])
    assert approval_path.read_bytes() == original
    assert not (backup / "approvals.before.plist").exists()
    assert not (backup / "desktop.before.app").exists()
    assert not (Path.home() / "Applications/KiraBridge.app").exists()
    assert services.log == []


def test_update_repins_services_from_previous_release(desktop, services):
    first = services.release("rc44")
    active = services.transaction(first)
    desktop.activate(services.api, services.args, first, active, first / "current.json")
    installed = plist(services, "chat-events")
    second = services.release("rc45")
    update = services.transaction(second, old=first)
    desktop.activate(services.api, services.args, second, update, second / "current.json")
    runtime = str(second / "source/.venv/bin/python")
    assert plist(services, "grok-app")["ProgramArguments"][0] == runtime
    assert plist(services, "chat-events")["ProgramArguments"][:2] == [
        runtime,
        str(second / "source/integrations/chat-events/serve.py"),
    ]
    desktop.restore(services.api, update)
    assert plist(services, "chat-events") == installed


def test_unexpected_or_missing_services_are_preserved(desktop, services):
    path = services.agents / "com.kirabridge.grok-app.plist"
    path.unlink()
    events = services.agents / "com.kirabridge.chat-events.plist"
    definition = plist(services, "chat-events")
    definition["ProgramArguments"].remove("--sender-only")  # MCP-2 frontend, not the sender
    events.write_bytes(plistlib.dumps(definition))
    with pytest.raises(RuntimeError, match="chat-events service differs"):
        services.transaction(services.release("rc44"))
    assert not path.exists() and plistlib.loads(events.read_bytes()) == definition


def approvals_definition(services, runtime):
    return {
        "Label": "com.kirabridge.approvals",
        "ProgramArguments": [
            str(runtime),
            *["-m", "kirabridge.cli", "--config", str(services.args.config)],
            "approval-server",
        ],
    }


def test_console_plist_on_an_older_release_is_found_down_the_previous_chain(desktop, services):
    """rc88 reinstalled over rc88 must still recognize a console plist left on rc87."""
    target = services.release("rc89")
    current_release, older, source, older_release = recorded_previous_release(services)
    path = services.agents / "com.kirabridge.approvals.plist"
    original = plistlib.dumps(
        approvals_definition(services, older_release / "source/.venv/bin/python")
    )
    path.write_bytes(original)
    path.chmod(0o600)
    backup = services.args.prefix / "backups/candidate"
    backup.mkdir(parents=True, mode=0o700)
    # current (rc88) -> previous (rc88 again, same-release reinstall) -> rc87.
    reinstall = {
        "release": str(current_release),
        "backup": str(services.args.prefix / "backups/reinstall"),
        "previous": older,
        "previous_source": source,
    }
    old = {"release": str(current_release), "previous": reinstall, "previous_source": {}}
    state = desktop.snapshot(services.api, services.args, target, old, backup)
    assert state["services"][0]["name"] == "approvals"
    active = {"backup": str(backup), "desktop": state}
    current = services.args.prefix / "current.json"
    desktop.activate(services.api, services.args, target, active, current)
    assert plist(services, "approvals")["ProgramArguments"][0] == str(
        target / "source/.venv/bin/python"
    )
    desktop.restore(services.api, active, current)
    assert path.read_bytes() == original


def _legacy_previous_approval_chain(desktop, services, monkeypatch, tmp_path):
    home = tmp_path / "canonical-home"
    config_dir = home / "KiraBridge/LocalData/config"
    config_dir.mkdir(parents=True)
    config_dir.chmod(0o700)
    config = config_dir / "config.toml"
    config.write_text("data_dir = '/private/state'\n")
    config.chmod(0o600)
    config_alias = home / ".config/kirabridge"
    config_alias.parent.mkdir(parents=True)
    config_alias.symlink_to(config_dir, target_is_directory=True)
    runtime_root = home / "KiraBridge/LocalData/runtime"
    prefix = runtime_root / "install"
    prefix.mkdir(parents=True)
    runtime_root.chmod(0o700)
    alias_root = home / ".local/share/kirabridge"
    alias_root.parent.mkdir(parents=True)
    alias_root.symlink_to(runtime_root, target_is_directory=True)
    monkeypatch.setattr(desktop.Path, "home", lambda: home)
    monkeypatch.setattr(sys, "platform", "darwin")
    services.args.prefix = prefix
    services.args.config = config

    current_release, previous, source, release = recorded_previous_release(services)
    alias_release = alias_root / "install/releases" / release.name
    backup = Path(previous["backup"])
    alias_backup = alias_root / "install/backups" / backup.name
    previous["release"] = str(alias_release)
    previous["backup"] = str(alias_backup)
    transaction_path = backup / "transaction.json"
    transaction = json.loads(transaction_path.read_text())
    transaction.update(release=str(alias_release), backup=str(alias_backup))
    transaction_path.write_text(json.dumps(transaction))
    transaction_path.chmod(0o600)

    old = {
        "release": str(current_release),
        "previous": previous,
        "previous_source": source,
    }
    return SimpleNamespace(
        home=home,
        prefix=prefix,
        alias_root=alias_root,
        release=release,
        current_release=current_release,
        previous=previous,
        source=source,
        old=old,
        alias_runtime=alias_release / "source/.venv/bin/python",
    )


def test_console_previous_chain_accepts_exact_legacy_release_alias(
    desktop, services, monkeypatch, tmp_path
):
    case = _legacy_previous_approval_chain(desktop, services, monkeypatch, tmp_path)
    verified = desktop._verified_previous_chain(
        services.api,
        SimpleNamespace(prefix=case.prefix),
        case.old,
        str(case.alias_runtime),
    )
    assert verified == case.alias_runtime


@pytest.mark.parametrize("shadow_runtime", [False, True])
def test_console_previous_chain_verifies_legacy_venv_with_canonical_records(
    desktop, services, monkeypatch, tmp_path, shadow_runtime
):
    case = _legacy_previous_approval_chain(desktop, services, monkeypatch, tmp_path)
    backup = case.prefix / "backups" / Path(case.previous["backup"]).name
    case.previous.update(release=str(case.release), backup=str(backup))
    transaction_path = backup / "transaction.json"
    transaction_path.write_text(json.dumps(case.previous))

    if shadow_runtime:
        relative = case.alias_runtime.relative_to(case.alias_root)
        base_python = case.alias_runtime.resolve(strict=True)
        foreign_root = case.home / "outside-runtime"
        foreign_python = foreign_root / relative
        foreign_python.parent.mkdir(parents=True)
        foreign_python.symlink_to(base_python)
        case.alias_root.unlink()
        case.alias_root.symlink_to(foreign_root, target_is_directory=True)
        assert case.alias_runtime.resolve(strict=True) == base_python

    verified = desktop._verified_previous_chain(
        services.api,
        SimpleNamespace(prefix=case.prefix),
        case.old,
        str(case.alias_runtime),
    )
    assert verified == (None if shadow_runtime else case.alias_runtime)


def test_console_previous_chain_reaches_legacy_alias_after_same_release_record(
    desktop, services, monkeypatch, tmp_path
):
    case = _legacy_previous_approval_chain(desktop, services, monkeypatch, tmp_path)
    repeated_release = case.prefix / "releases/0.8.0rc91-d1bbe15667ba"
    repeated_release.mkdir(mode=0o700)
    repeated = {
        "version": "0.8.0rc91",
        "commit": "d1bbe15667ba" + "38a9e4999958974bdf9f0e4d49c9",
        "source_commit": "d1bbe15667ba" + "38a9e4999958974bdf9f0e4d49c9",
        "release": str(repeated_release),
        "backup": str(case.prefix / "backups/reinstall"),
        "previous": case.previous,
        "previous_source": case.source,
    }
    old = {
        "release": str(repeated_release),
        "previous": repeated,
        "previous_source": case.source,
    }
    verified = desktop._verified_previous_chain(
        services.api,
        SimpleNamespace(prefix=case.prefix),
        old,
        str(case.alias_runtime),
    )
    assert verified == case.alias_runtime


def _legacy_console_definition(desktop, services, case):
    home = case.home
    agents = home / "Library/LaunchAgents"
    agents.mkdir(parents=True)
    target = case.current_release
    (target / "release.json").write_text(json.dumps({"native_app_required": True}))
    sender = target / "source/integrations/chat-events/serve.py"
    sender.parent.mkdir(parents=True)
    sender.write_text("sender")

    canonical_argv = desktop.release_argv(services.api, services.args, target, "approvals")
    approvals = list(canonical_argv)
    approvals[0] = str(case.alias_runtime)
    approvals[4] = str(home / ".config/kirabridge/config.toml")
    approval_path = agents / "com.kirabridge.approvals.plist"
    approval_path.write_bytes(
        plistlib.dumps({"Label": "com.kirabridge.approvals", "ProgramArguments": approvals})
    )
    grok = [
        str(target / "source/.venv/bin/python"),
        "-m",
        "kirabridge.cli",
        "--config",
        str(case.home / "KiraBridge/LocalData/config/config.toml"),
        "grok-connector",
        "serve",
    ]
    (agents / "com.kirabridge.grok-app.plist").write_bytes(
        plistlib.dumps({"Label": "com.kirabridge.grok-app", "ProgramArguments": grok})
    )
    chat_events = [
        str(target / "source/.venv/bin/python"),
        str(sender),
        "--config",
        str(case.home / "KiraBridge/LocalData/config/config.toml"),
        "--principal",
        "chatgpt",
        "--state",
        str(case.home / "KiraBridge/LocalData/config/event-state"),
        "--sender-only",
    ]
    (agents / "com.kirabridge.chat-events.plist").write_bytes(
        plistlib.dumps({"Label": "com.kirabridge.chat-events", "ProgramArguments": chat_events})
    )
    backup = case.prefix / "backups/candidate"
    backup.mkdir(mode=0o700)
    return target, approval_path, backup


def test_desktop_snapshot_accepts_canonical_installer_with_legacy_console_paths(
    desktop, services, monkeypatch, tmp_path
):
    case = _legacy_previous_approval_chain(desktop, services, monkeypatch, tmp_path)
    target, _, backup = _legacy_console_definition(desktop, services, case)

    state = desktop.snapshot(services.api, services.args, target, case.old, backup)
    approval_state = next(row for row in state["services"] if row["name"] == "approvals")
    assert approval_state["was_loaded"] is True
    assert approval_state["before_sha256"]


def _mock_console_config_validation(services, rejected):
    checks = []
    real_run = services.api.run

    def run(argv, **kwargs):
        if "-c" in argv:
            code = argv[argv.index("-c") + 1]
            if "load_config(sys.argv[1])" in code:
                assert argv[1:4] == ["-I", "-B", "-c"]
                assert "approval-server" not in argv
                checks.append(("config", str(argv[0]), argv[-1]))
                if str(argv[0]) in rejected:
                    raise RuntimeError("could not parse native protocol version")
            elif "from kirabridge.console_runtime import probe" in code:
                checks.append(("signed health", str(argv[0]), argv[-1]))
        return real_run(argv, **kwargs)

    services.api.run = run
    return checks


@pytest.mark.parametrize("reject_candidate", [False, True])
def test_desktop_snapshot_preserves_running_console_without_compatible_rollback(
    desktop, services, monkeypatch, tmp_path, reject_candidate
):
    case = _legacy_previous_approval_chain(desktop, services, monkeypatch, tmp_path)
    target, path, backup = _legacy_console_definition(desktop, services, case)
    original = path.read_bytes()
    candidate_runtime = str(services.api.python(target))
    rejected = {str(case.alias_runtime)}
    if reject_candidate:
        rejected.add(candidate_runtime)
    checks = _mock_console_config_validation(services, rejected)
    error = "Release approval runtime" if reject_candidate else "no compatible rollback target"

    with pytest.raises(RuntimeError, match=error):
        desktop.snapshot(services.api, services.args, target, case.old, backup)

    assert checks[0] == ("config", candidate_runtime, str(services.args.config))
    if not reject_candidate:
        assert checks[1] == ("config", str(case.alias_runtime), str(services.args.config))
        assert (backup / "approvals.before.plist").read_bytes() == original
    assert path.read_bytes() == original
    assert not (backup / "approvals.rollback.plist").exists()
    assert not any(action in {"stop", "start"} for action, _ in services.log)


@pytest.mark.parametrize("interrupted", [None, "unloaded", "published"])
def test_same_release_desktop_rollback_keeps_compatible_console_and_restores_gui(
    desktop, services, monkeypatch, tmp_path, interrupted
):
    case = _legacy_previous_approval_chain(desktop, services, monkeypatch, tmp_path)
    target, path, backup = _legacy_console_definition(desktop, services, case)
    original = path.read_bytes()
    path.chmod(0o644)
    app = desktop.SYSTEM_APPLICATIONS / "KiraBridge.app"
    app.mkdir(parents=True)
    (app / "binary").write_bytes(b"old gui")
    case.old["files"] = {"native/KiraBridge.app/binary": services.api.sha(app / "binary")}
    checks = _mock_console_config_validation(services, {str(case.alias_runtime)})
    approval_label = "com.kirabridge.approvals"
    loaded_console = True
    fail_when_stopped = interrupted == "unloaded"
    fail_when_published = interrupted == "published"
    old_job, old_stop, old_start = desktop.job, desktop.stop, desktop.start
    old_atomic = services.api.atomic

    def job(api, label, **kwargs):
        return loaded_console if label == approval_label else old_job(api, label, **kwargs)

    def stop(api, label, **kwargs):
        nonlocal loaded_console, fail_when_stopped
        old_stop(api, label, **kwargs)
        if label == approval_label:
            loaded_console = False
            if fail_when_stopped:
                fail_when_stopped = False
                raise RuntimeError("activation interrupted after console unload")

    def start(api, service_path):
        nonlocal loaded_console
        old_start(api, service_path)
        if service_path == path:
            loaded_console = True

    def atomic(destination, *args, **kwargs):
        nonlocal fail_when_published
        old_atomic(destination, *args, **kwargs)
        if destination == path and fail_when_published:
            fail_when_published = False
            raise RuntimeError("activation interrupted after console publication")

    monkeypatch.setattr(desktop, "job", job)
    monkeypatch.setattr(desktop, "stop", stop)
    monkeypatch.setattr(desktop, "start", start)
    monkeypatch.setattr(services.api, "atomic", atomic)

    state = desktop.snapshot(
        services.api, services.args, target, case.old, backup, desktop_only=True
    )
    row = state["services"][0]
    assert row["compatible_console_fallback"]
    raw_backup = backup / "approvals.before.plist"
    rollback_plist = backup / "approvals.rollback.plist"
    expected = desktop.release_argv(services.api, services.args, target, "approvals")
    assert raw_backup.read_bytes() == original
    assert plistlib.loads(rollback_plist.read_bytes())["ProgramArguments"] == expected
    active = {"backup": str(backup), "desktop": state}
    current = case.prefix / "current.json"
    if interrupted:
        with pytest.raises(RuntimeError, match="activation interrupted"):
            desktop.activate(services.api, services.args, target, active, current)
        active = json.loads(current.read_text())
    else:
        desktop.activate(services.api, services.args, target, active, current)
    checks.clear()
    services.log.clear()

    desktop.restore(services.api, active, current)

    assert (app / "binary").read_bytes() == b"old gui"
    assert plistlib.loads(path.read_bytes())["ProgramArguments"] == expected
    assert path.stat().st_mode & 0o777 == 0o644
    assert raw_backup.read_bytes() == original
    assert json.loads((backup / "transaction.json").read_text())["desktop"]["services"][0][
        "restored"
    ]
    assert checks == [(kind, expected[0], expected[4]) for kind in ("config", "signed health")]
    assert loaded_console
    assert (("start", path.name) in services.log) == bool(interrupted)
    assert (("stop", approval_label) in services.log) == (interrupted == "unloaded")


@pytest.mark.parametrize("mutation", ["foreign_runtime_alias", "wrong_commit", "journal_path"])
def test_console_previous_chain_rejects_unproven_legacy_alias(
    desktop, services, monkeypatch, tmp_path, mutation
):
    case = _legacy_previous_approval_chain(desktop, services, monkeypatch, tmp_path)
    runtime = str(case.alias_runtime)
    if mutation == "foreign_runtime_alias":
        foreign_root = case.home / "outside-runtime"
        foreign_root.mkdir()
        case.alias_root.unlink()
        case.alias_root.symlink_to(foreign_root, target_is_directory=True)
    elif mutation == "wrong_commit":
        case.previous["commit"] = "f" * 40
    else:
        backup = case.prefix / "backups" / Path(case.previous["backup"]).name
        transaction_path = backup / "transaction.json"
        transaction = json.loads(transaction_path.read_text())
        transaction["release"] = str(case.release)
        transaction_path.write_text(json.dumps(transaction))
        transaction_path.chmod(0o600)

    verified = desktop._verified_previous_chain(
        services.api,
        SimpleNamespace(prefix=case.prefix),
        case.old,
        runtime,
    )
    assert verified is None


def test_previous_chain_walk_stops_on_a_loop(desktop, services):
    target = services.release("rc89")
    current_release, older, source, older_release = recorded_previous_release(services)
    path = services.agents / "com.kirabridge.approvals.plist"
    path.write_bytes(plistlib.dumps(approvals_definition(services, "/tmp/untrusted/python")))
    backup = services.args.prefix / "backups/candidate"
    backup.mkdir(parents=True, mode=0o700)
    looped = {"release": str(current_release), "backup": "x", "previous_source": source}
    looped["previous"] = looped
    with pytest.raises(RuntimeError, match="console service differs"):
        desktop.snapshot(
            services.api,
            services.args,
            target,
            {"release": str(current_release), "previous": looped, "previous_source": {}},
            backup,
        )
    assert services.log == []


def test_system_application_destination_is_exact(desktop, tmp_path):
    with pytest.raises(RuntimeError, match="Unexpected system application"):
        desktop.system_app_files(tmp_path / "KiraBridge.app")


def test_system_kiros_rollback_preserves_changed_app(desktop, monkeypatch, tmp_path):
    monkeypatch.setattr(desktop, "system_app_files", lambda path: {"binary": "changed"})
    state = {"services": [], "kiros_expected": {"binary": "verified"}, "kiros_before": None}
    with pytest.raises(RuntimeError, match="KirOS changed"):
        desktop.restore(None, {"backup": str(tmp_path), "desktop": state})


def test_bridge_only_keeps_standalone_kiros(desktop, services, monkeypatch, tmp_path):
    checked = []
    services.args.system_applications = True
    services.args.bridge_only = True
    monkeypatch.setattr(desktop, "SYSTEM_APPLICATIONS", Path("/Applications"))
    monkeypatch.setattr(desktop, "system_app_files", lambda path: checked.append(path))
    target = services.release("private-target")
    state = services.transaction(target)["desktop"]
    assert checked == [Path("/Applications/KiraBridge.app")]
    assert "kiros_before" not in state
    assert state["app"] == str(checked[0])


def test_tunnel_preflight_requires_exact_existing_config(desktop, services):
    args, api = services.args, services.api
    directory = args.config.parent / "tunnel"
    directory.mkdir(mode=0o700, exist_ok=True)
    assert desktop._existing_tunnel_config(api, args, str(directory)) == args.config
    with pytest.raises(RuntimeError, match="service differs"):
        desktop._existing_tunnel_config(api, args, str(directory.parent / "other"))


def test_default_desktop_target_is_canonical_and_no_legacy_written(desktop, services):
    release = services.release("canonical-default")
    state = services.transaction(release)["desktop"]
    assert state["app"] == str(desktop.SYSTEM_APPLICATIONS / "KiraBridge.app")
    assert not (Path.home() / "Applications").exists()


def test_inactive_legacy_kiros_copy_blocks_without_deletion(desktop, services):
    legacy = Path.home() / "Applications/KirOS.app"
    legacy.mkdir(parents=True)
    (legacy / "sample").write_bytes(b"untouched")
    release = services.release("legacy-copy")
    with pytest.raises(RuntimeError, match="Legacy user-local KirOS"):
        services.transaction(release)
    assert (legacy / "sample").read_bytes() == b"untouched"
    assert services.log == []
