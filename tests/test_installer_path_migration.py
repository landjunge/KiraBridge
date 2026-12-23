"""Focused path identity checks for the one-time LocalData path migration."""

import hashlib
import importlib.util
import json
import plistlib
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def installer():
    path = Path(__file__).parents[1] / "installer/install.py"
    spec = importlib.util.spec_from_file_location("install_path_migration_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def canonical_config_home(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    home = tmp_path / "home"
    canonical_dir = home / "KiraBridge/LocalData/config"
    canonical_dir.mkdir(parents=True, mode=0o700)
    canonical = canonical_dir / "config.toml"
    canonical.write_text("data_dir = '/private/state'\n")
    canonical.chmod(0o600)

    alias_parent = home / ".config/kirabridge"
    alias_parent.parent.mkdir(parents=True, mode=0o700)
    alias_parent.symlink_to(canonical_dir, target_is_directory=True)
    alias = alias_parent / "config.toml"

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    return SimpleNamespace(home=home, canonical=canonical, alias=alias)


@pytest.fixture
def canonical_runtime_home(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    home = tmp_path / "home"
    canonical = home / "KiraBridge/LocalData/runtime"
    canonical.mkdir(parents=True, mode=0o700)
    alias_parent = home / ".local/share/kirabridge"
    alias_parent.parent.mkdir(parents=True, mode=0o700)
    alias_parent.symlink_to(canonical, target_is_directory=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    return SimpleNamespace(home=home, canonical=canonical, alias=alias_parent)


@pytest.fixture
def legacy_service_identity(installer, tmp_path, monkeypatch):
    home = tmp_path / "home"
    config_dir = home / "KiraBridge/LocalData/config"
    config_dir.mkdir(parents=True, mode=0o700)
    config = config_dir / "config.toml"
    config.write_text("data_dir = '/private/state'\n")
    config.chmod(0o600)
    config_alias = home / ".config/kirabridge"
    config_alias.parent.mkdir(parents=True, mode=0o700)
    config_alias.symlink_to(config_dir, target_is_directory=True)

    runtime = home / "KiraBridge/LocalData/runtime"
    install = runtime / "install"
    version = "0.8.0rc91"
    commit = "a" * 40
    release_name = f"{version}-{commit[:12]}"
    release = install / "releases" / release_name
    python = release / "source/.venv/bin/python"
    python.parent.mkdir(parents=True, mode=0o700)
    python.write_text("#!/bin/sh\nexit 0\n")
    python.chmod(0o755)
    file_name = "source/.venv/bin/python"
    files = {file_name: hashlib.sha256(python.read_bytes()).hexdigest()}
    modes = {file_name: 0o755}
    manifest_path = release / "release.json"
    manifest_path.write_text(
        json.dumps(
            {
                "version": version,
                "commit": commit,
                "source_commit": commit,
                "files": files,
                "file_modes": modes,
            }
        )
    )
    manifest_path.chmod(0o600)

    runtime_alias = home / ".local/share/kirabridge"
    runtime_alias.parent.mkdir(parents=True, mode=0o700)
    runtime_alias.symlink_to(runtime, target_is_directory=True)
    alias_release = runtime_alias / "install/releases" / release_name
    alias_config = config_alias / "config.toml"
    backup_name = "20261217-010203-deadbeef"
    backup = install / "backups" / backup_name
    backup.mkdir(parents=True, mode=0o700)
    alias_backup = runtime_alias / "install/backups" / backup_name
    launcher = home / ".local/bin/kirabridge"
    launcher.parent.mkdir(parents=True, mode=0o700)
    launcher.write_text(installer.launcher_script(alias_release, alias_config))
    launcher.chmod(0o700)
    plist = home / "Library/LaunchAgents/com.kirabridge.bridge.plist"
    plist.parent.mkdir(parents=True, mode=0o700)
    argv = installer.service_argv(alias_release, alias_config)
    definition = {"Label": installer.LABEL, "ProgramArguments": argv}
    plist.write_bytes(plistlib.dumps(definition))
    plist.chmod(0o600)

    wrapper_sha = hashlib.sha256(launcher.read_bytes()).hexdigest()
    plist_sha = hashlib.sha256(plist.read_bytes()).hexdigest()
    transaction = {
        "release": str(alias_release),
        "backup": str(alias_backup),
        "version": version,
        "commit": commit,
        "source_commit": commit,
        "files": files,
        "file_modes": modes,
        "config": str(alias_config),
        "launcher": str(launcher),
        "plist": str(plist),
        "installed_wrapper_sha256": wrapper_sha,
        "installed_plist_sha256": plist_sha,
    }
    journal = backup / "transaction.json"
    journal.write_text(json.dumps(transaction))
    journal.chmod(0o600)
    current = install / "current.json"
    current.write_text(json.dumps(transaction))
    current.chmod(0o600)

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(installer.sys, "platform", "darwin")
    args = SimpleNamespace(
        service="launchd",
        prefix=install,
        config=config,
        launcher=launcher,
        plist=plist,
    )
    return SimpleNamespace(home=home, args=args, argv=argv, plist=plist)


def test_config_argument_accepts_only_exact_legacy_alias_to_private_canonical_file(
    installer, canonical_config_home
):
    paths = canonical_config_home
    args = SimpleNamespace(config=paths.canonical)

    assert installer.config_argument_matches(args, str(paths.canonical))
    assert installer.config_argument_matches(args, str(paths.alias))


def test_config_argument_rejects_foreign_file_even_when_private(installer, canonical_config_home):
    paths = canonical_config_home
    foreign = paths.home / "elsewhere/config.toml"
    foreign.parent.mkdir(parents=True)
    foreign.write_bytes(paths.canonical.read_bytes())
    foreign.chmod(0o600)

    args = SimpleNamespace(config=paths.canonical)
    assert not installer.config_argument_matches(args, str(foreign))


def test_config_argument_rejects_alias_parent_pointing_elsewhere(installer, canonical_config_home):
    paths = canonical_config_home
    alias_parent = paths.home / ".config/kirabridge"
    alias_parent.unlink()
    other_dir = paths.home / "other/config"
    other_dir.mkdir(parents=True)
    other = other_dir / "config.toml"
    other.write_bytes(paths.canonical.read_bytes())
    other.chmod(0o600)
    alias_parent.symlink_to(other_dir, target_is_directory=True)

    args = SimpleNamespace(config=paths.canonical)
    assert not installer.config_argument_matches(args, str(alias_parent / "config.toml"))


def test_config_argument_rejects_symlink_config_file(installer, canonical_config_home):
    paths = canonical_config_home
    canonical = paths.canonical
    contents = canonical.read_bytes()
    canonical.unlink()
    target = canonical.parent / "target.toml"
    target.write_bytes(contents)
    target.chmod(0o600)
    canonical.symlink_to(target)

    args = SimpleNamespace(config=canonical)
    assert not installer.config_argument_matches(args, str(paths.alias))


def test_config_argument_rejects_unsafe_mode(installer, canonical_config_home):
    paths = canonical_config_home
    paths.canonical.chmod(0o644)

    args = SimpleNamespace(config=paths.canonical)
    assert not installer.config_argument_matches(args, str(paths.alias))


def test_config_descendant_path_normalizes_to_same_existing_localdata_target(
    installer, canonical_config_home
):
    paths = canonical_config_home
    target = paths.canonical.parent / "chat-events-prepared/event-state"
    target.mkdir(parents=True, mode=0o700)
    target.chmod(0o700)
    alias = paths.home / ".config/kirabridge/chat-events-prepared/event-state"

    args = SimpleNamespace(config=paths.canonical)
    assert installer.legacy_config_path(args, str(alias)) == str(target)


def test_config_descendant_path_rejects_missing_or_escaping_targets(
    installer, canonical_config_home
):
    paths = canonical_config_home
    args = SimpleNamespace(config=paths.canonical)
    missing = paths.home / ".config/kirabridge/chat-events-prepared/missing"
    outside = paths.home / "outside"
    outside.mkdir()
    escape_parent = paths.canonical.parent / "escape"
    escape_parent.symlink_to(outside, target_is_directory=True)

    assert installer.legacy_config_path(args, str(missing)) is None
    assert installer.legacy_config_path(args, str(paths.home / ".config/kirabridge/escape")) is None


def test_config_descendant_path_rejects_final_symlink(installer, canonical_config_home):
    paths = canonical_config_home
    target = paths.canonical.parent / "event.sock"
    backing = paths.canonical.parent / "backing.sock"
    backing.write_bytes(b"not a socket")
    target.symlink_to(backing)
    alias = paths.home / ".config/kirabridge/event.sock"
    args = SimpleNamespace(config=paths.canonical)

    assert installer.legacy_config_path(args, str(alias)) is None


def test_bridge_state_environment_is_canonicalized_only_for_proven_config_descendant(
    installer, canonical_config_home, canonical_runtime_home
):
    paths = canonical_config_home
    runtime = canonical_runtime_home
    state = paths.canonical.parent / "chat-events-prepared-20261019/event-state"
    state.mkdir(parents=True, mode=0o700)
    state.chmod(0o700)
    plist = paths.home / "Library/LaunchAgents/com.kirabridge.bridge.plist"
    plist.parent.mkdir(parents=True)
    plist.write_bytes(
        plistlib.dumps(
            {
                "Label": "com.kirabridge.bridge",
                "EnvironmentVariables": {
                    "KIRABRIDGE_CHAT_EVENTS_STATE": str(
                        paths.home / ".config/kirabridge/chat-events-prepared-20261019/event-state"
                    )
                },
            }
        )
    )
    args = SimpleNamespace(
        config=paths.canonical,
        prefix=runtime.canonical / "install",
        plist=plist,
    )

    environment = installer.preflight_localdata_bridge_environment(args)
    assert environment == {"KIRABRIDGE_CHAT_EVENTS_STATE": str(state)}
    updated = installer.apply_canonical_service_environment(
        plistlib.loads(plist.read_bytes()), environment
    )
    assert updated["EnvironmentVariables"]["KIRABRIDGE_CHAT_EVENTS_STATE"] == str(state)


def test_runtime_path_normalizes_only_existing_target_through_exact_alias(
    installer, canonical_runtime_home
):
    paths = canonical_runtime_home
    target = paths.canonical / "install/releases/rc91/source"
    target.mkdir(parents=True)
    alias_value = str(paths.alias / "install/releases/rc91/source")

    args = SimpleNamespace(prefix=paths.canonical / "install")
    assert installer.legacy_runtime_path(args, alias_value) == str(target)


def test_runtime_path_rejects_missing_or_foreign_targets(installer, canonical_runtime_home):
    paths = canonical_runtime_home
    args = SimpleNamespace(prefix=paths.canonical / "install")
    missing_alias = str(paths.alias / "install/releases/missing/source")
    foreign_root = paths.home / "elsewhere"
    foreign_root.mkdir()
    foreign_target = foreign_root / "source"
    foreign_target.mkdir()
    foreign_alias = paths.home / "other/share/kirabridge"
    foreign_alias.parent.mkdir(parents=True)
    foreign_alias.symlink_to(foreign_root, target_is_directory=True)

    assert installer.legacy_runtime_path(args, missing_alias) is None
    assert installer.legacy_runtime_path(args, str(foreign_alias / "source")) is None


def test_runtime_path_rejects_canonical_target_escaping_runtime(installer, canonical_runtime_home):
    paths = canonical_runtime_home
    outside = paths.home / "outside/source"
    outside.mkdir(parents=True)
    link = paths.canonical / "install/releases/escape"
    link.parent.mkdir(parents=True)
    link.symlink_to(outside, target_is_directory=True)
    args = SimpleNamespace(prefix=paths.canonical / "install")

    assert installer.legacy_runtime_path(args, str(paths.alias / "install/releases/escape")) is None


def _aux_preflight_case(installer, monkeypatch, request, *, legacy_paths):
    home = Path(tempfile.mkdtemp(prefix="kb-aux-", dir="/tmp"))
    request.addfinalizer(lambda: shutil.rmtree(home, ignore_errors=True))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(installer.sys, "platform", "darwin")
    config_dir = home / "KiraBridge/LocalData/config"
    config_dir.mkdir(parents=True, mode=0o700)
    config_file = config_dir / "config.toml"
    config_file.write_text("data_dir = '/private/state'\n")
    config_file.chmod(0o600)
    config_alias_dir = home / ".config/kirabridge"
    config_alias_dir.parent.mkdir(parents=True, mode=0o700)
    config_alias_dir.symlink_to(config_dir, target_is_directory=True)

    runtime_root = home / "KiraBridge/LocalData/runtime"
    runtime_root.mkdir(parents=True, mode=0o700)
    runtime_alias = home / ".local/share/kirabridge"
    runtime_alias.parent.mkdir(parents=True, mode=0o700)
    runtime_alias.symlink_to(runtime_root, target_is_directory=True)
    prefix = runtime_root / "install"
    commits = (
        "d1bbe15667ba38a9e4999958974bdf9f0e4d49c9",
        "01362ba0c3703eaa2a47ae93a1bb1a7d518f7c1c",
    )
    records = []
    for commit in commits:
        version = "0.8.0rc91"
        release = prefix / "releases" / f"{version}-{commit[:12]}"
        sender = release / "source/integrations/chat-events/serve.py"
        sender.parent.mkdir(parents=True, mode=0o700)
        sender.write_text("verified sender payload\n")
        sender.chmod(0o644)
        release.chmod(0o700)
        files = {"native/test": "a" * 64}
        modes = {"native/test": 0o644}
        (release / "release.json").write_text(
            json.dumps(
                {
                    "version": version,
                    "commit": commit,
                    "source_commit": commit,
                    "files": files,
                    "file_modes": modes,
                }
            )
        )
        (release / "release.json").chmod(0o600)
        records.append(
            {
                "version": version,
                "commit": commit,
                "source_commit": commit,
                "release": str(release),
                "config": str(config_file),
                "files": files,
                "file_modes": modes,
            }
        )

    candidate_commit = "60948be416ae3af7efe9b6705f0e2251da31554b"
    candidate = prefix / "releases" / f"0.8.0rc91-{candidate_commit[:12]}"
    candidate_sender = candidate / "source/integrations/chat-events/serve.py"
    candidate_sender.parent.mkdir(parents=True, mode=0o700)
    candidate_sender.write_text("verified sender payload\n")
    candidate_sender.chmod(0o644)
    candidate.chmod(0o700)
    candidate_manifest = {
        "version": "0.8.0rc91",
        "commit": candidate_commit,
        "source_commit": candidate_commit,
    }
    (candidate / "release.json").write_text(json.dumps(candidate_manifest))
    (candidate / "release.json").chmod(0o600)
    bundle = home / "verified-package"
    package_sender = bundle / "payload/integrations/chat-events/serve.py"
    package_sender.parent.mkdir(parents=True, mode=0o700)
    package_sender.write_text("verified sender payload\n")
    package_digest = hashlib.sha256(package_sender.read_bytes()).hexdigest()
    (bundle / "release.json").write_text(
        json.dumps(
            {
                **candidate_manifest,
                "files": {"payload/integrations/chat-events/serve.py": package_digest},
            }
        )
    )

    runner = runtime_root / "chat-events-http-runtime/integrations/chat-events/.venv/bin/python"
    runner.parent.mkdir(parents=True, mode=0o700)
    runner.write_text("runner")
    runner.chmod(0o700)
    relay = runtime_root / "remote-relay/run.sh"
    relay.parent.mkdir(parents=True, mode=0o700)
    relay.write_text("#!/bin/sh\nexit 0\n")
    relay.chmod(0o700)
    state = config_dir / "chat-events-prepared-20261019/event-state"
    state.mkdir(parents=True, mode=0o700)
    sock_path = state / "mcp.sock"
    sock = socket.socket(socket.AF_UNIX)
    try:
        sock.bind(str(sock_path))
        sock_path.chmod(0o600)
    finally:
        sock.close()

    current = dict(records[0], prefix=str(prefix), previous=records[1])
    current_file = prefix / "current.json"
    current_file.write_text(json.dumps(current))
    current_file.chmod(0o600)
    agents = home / "Library/LaunchAgents"
    agents.mkdir(parents=True, mode=0o700)
    chat_path = agents / "com.kirabridge.chat-events-http.plist"
    relay_path = agents / "com.kirabridge.remote-relay.plist"
    config_ref = config_alias_dir / "config.toml" if legacy_paths else config_file
    state_ref = config_alias_dir / state.relative_to(config_dir)
    if not legacy_paths:
        state_ref = state
    runtime_ref = runtime_alias if legacy_paths else runtime_root
    sender_release = prefix / "releases/0.8.0rc91-d1bbe15667ba"
    sender_ref = (
        runtime_alias / sender_release.relative_to(runtime_root) if legacy_paths else sender_release
    )
    argv = [
        str(runtime_ref / "chat-events-http-runtime/integrations/chat-events/.venv/bin/python"),
        str(sender_ref / "source/integrations/chat-events/serve.py"),
        "--config",
        str(config_ref),
        "--principal",
        "chatgpt",
        "--state",
        str(state_ref),
        "--external-sender",
        "--http-unix-socket",
        str(state_ref / "mcp.sock"),
        "--allow-callback-host",
        "connectors.api.openai.com",
    ]
    chat_path.write_bytes(plistlib.dumps({"Label": chat_path.stem, "ProgramArguments": argv}))
    relay_ref = runtime_ref / "remote-relay/run.sh"
    relay_path.write_bytes(
        plistlib.dumps({"Label": relay_path.stem, "ProgramArguments": [str(relay_ref)]})
    )
    args = SimpleNamespace(
        prefix=prefix,
        config=config_file,
        plist=agents / "com.kirabridge.bridge.plist",
        bundle=bundle,
    )

    def fake_launchctl(command, **_kwargs):
        label = command[2].rsplit("/", 1)[-1]
        plist = agents / f"{label}.plist"
        definition = plistlib.loads(plist.read_bytes())
        values = definition["ProgramArguments"]
        stdout = "\n".join(
            [
                f"path = {plist}",
                f"program = {values[0]}",
                "arguments = {",
                *(f"    {value}" for value in values),
                "}",
            ]
        )
        return subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")

    monkeypatch.setattr(installer.subprocess, "run", fake_launchctl)
    return SimpleNamespace(
        args=args,
        candidate=candidate,
        current_file=current_file,
        runtime_alias=runtime_alias,
        config_alias=config_alias_dir,
        chat_path=chat_path,
    )


@pytest.mark.parametrize(
    "legacy_paths", [True, False], ids=["legacy-aliases", "canonical-second-upgrade"]
)
def test_aux_preflight_accepts_only_verified_legacy_or_canonical_paths(
    installer, monkeypatch, request, legacy_paths
):
    case = _aux_preflight_case(installer, monkeypatch, request, legacy_paths=legacy_paths)

    installer.preflight_localdata_aux_services(case.args, case.candidate)


def test_aux_preflight_skips_macos_launchagents_on_linux(installer, monkeypatch, tmp_path):
    monkeypatch.setattr(installer.sys, "platform", "linux")
    args = SimpleNamespace(config=Path.home() / ".config/kirabridge/config.toml", bundle=None)
    assert installer.preflight_localdata_aux_services(args, tmp_path) is None


def test_aux_preflight_rejects_foreign_runtime_alias(installer, monkeypatch, request):
    case = _aux_preflight_case(installer, monkeypatch, request, legacy_paths=True)
    foreign = case.args.prefix.parent.parent / "foreign-runtime"
    foreign.mkdir(mode=0o700)
    case.runtime_alias.unlink()
    case.runtime_alias.symlink_to(foreign, target_is_directory=True)

    with pytest.raises(RuntimeError):
        installer.preflight_localdata_aux_services(case.args, case.candidate)


def test_aux_preflight_rejects_different_loaded_launchagent_argv(installer, monkeypatch, request):
    case = _aux_preflight_case(installer, monkeypatch, request, legacy_paths=False)

    def altered_launchctl(command, **_kwargs):
        label = command[2].rsplit("/", 1)[-1]
        path = case.args.plist.parent / f"{label}.plist"
        values = plistlib.loads(path.read_bytes())["ProgramArguments"]
        values = [*values[:-1], "foreign-argument"]
        stdout = "\n".join(
            [
                f"path = {path}",
                f"program = {values[0]}",
                "arguments = {",
                *(f"    {value}" for value in values),
                "}",
            ]
        )
        return subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")

    monkeypatch.setattr(installer.subprocess, "run", altered_launchctl)
    with pytest.raises(RuntimeError, match="Loaded auxiliary service differs"):
        installer.preflight_localdata_aux_services(case.args, case.candidate)


def test_aux_preflight_requires_config_flag_in_exact_argv_position(installer, monkeypatch, request):
    case = _aux_preflight_case(installer, monkeypatch, request, legacy_paths=False)
    definition = plistlib.loads(case.chat_path.read_bytes())
    definition["ProgramArguments"][2] = "--config-foreign"
    case.chat_path.write_bytes(plistlib.dumps(definition))

    with pytest.raises(RuntimeError, match="config argument differs"):
        installer.preflight_localdata_aux_services(case.args, case.candidate)


@pytest.mark.parametrize("field", ["files", "file_modes"])
def test_aux_preflight_checks_previous_release_record_manifest(
    installer, monkeypatch, request, field
):
    case = _aux_preflight_case(installer, monkeypatch, request, legacy_paths=False)
    current = json.loads(case.current_file.read_text())
    current["previous"][field]["native/test"] = "b" * 64 if field == "files" else 0o600
    case.current_file.write_text(json.dumps(current))
    case.current_file.chmod(0o600)

    with pytest.raises(RuntimeError, match="Auxiliary release record differs"):
        installer.preflight_localdata_aux_services(case.args, case.candidate)


def test_rollback_resumes_after_partial_restore_with_canonical_args_and_legacy_config(
    installer, canonical_config_home, canonical_runtime_home, monkeypatch
):
    config = canonical_config_home
    runtime = canonical_runtime_home
    assert config.home == runtime.home
    monkeypatch.setattr(installer.sys, "platform", "darwin")

    prefix = runtime.canonical / "install"
    backup = prefix / "backups/txn"
    backup.mkdir(parents=True)
    launcher = config.home / ".local/bin/kirabridge"
    plist = config.home / "Library/LaunchAgents/com.kirabridge.bridge.plist"
    args = SimpleNamespace(
        prefix=prefix,
        config=config.canonical,
        launcher=launcher,
        plist=plist,
        service="none",
        language="en",
    )
    previous = {
        "config": str(config.alias),
        "release": str(runtime.alias / "install/releases/old"),
        "version": "0.8.0rc90",
        "commit": "a" * 40,
    }
    active = {
        "backup": str(backup),
        "config": str(config.alias),
        "launcher": str(launcher),
        "plist": str(plist),
        "service": "none",
        "was_loaded": False,
        "had_wrapper": False,
        "had_plist": False,
        "rollback_core_restored": True,
        "canonical_path_migration": True,
        "previous": previous,
        "aux_services": [{"label": "com.kirabridge.remote-relay"}],
    }
    current = prefix / "current.json"
    current.write_text(installer.json.dumps(active))
    current.chmod(0o600)

    monkeypatch.setattr(installer, "validate_service_owner", lambda *_: None)
    monkeypatch.setattr(
        installer,
        "idle_guard",
        lambda *_a, **_k: installer.contextlib.nullcontext(),
    )
    monkeypatch.setattr(installer, "require_queue_compatibility", lambda *_: None)
    restore_results = iter((False, True))
    monkeypatch.setattr(installer, "restore_aux_services", lambda *_a, **_k: next(restore_results))
    monkeypatch.setattr(installer, "report", lambda *_a, **_k: None)
    monkeypatch.setattr(installer, "report_summary", lambda *_a, **_k: None)

    installer.rollback(args, _compensating=True)
    interrupted = installer.json.loads(current.read_text())
    assert interrupted["rollback_core_restored"] is True
    assert interrupted["config"] == str(config.alias)

    installer.rollback(args, _compensating=True)
    restored = installer.json.loads(current.read_text())
    assert restored["config"] == str(config.canonical)
    assert restored["release"] == previous["release"]
    assert restored["canonical_path_migration"] is True


def test_aux_update_and_rollback_keep_old_release_with_canonical_data_paths(
    installer, canonical_config_home, canonical_runtime_home, tmp_path, monkeypatch
):
    config = canonical_config_home
    runtime = canonical_runtime_home
    assert config.home == runtime.home
    prefix = runtime.canonical / "install"
    legacy_config = config.home / ".config/kirabridge"
    old = prefix / "releases/0.8.0rc90-aaaaaaaaaaaa"
    new = prefix / "releases/0.8.0rc91-bbbbbbbbbbbb"
    for release in (old, new):
        sender = release / "source/integrations/chat-events/serve.py"
        sender.parent.mkdir(parents=True)
        sender.write_text("sender")
    runner = (
        runtime.canonical / "chat-events-http-runtime/integrations/chat-events/.venv/bin/python"
    )
    runner.parent.mkdir(parents=True)
    runner.write_text("runner")
    relay = runtime.canonical / "remote-relay/run.sh"
    relay.parent.mkdir(parents=True)
    relay.write_text("#!/bin/sh\nexit 0\n")
    state = config.canonical.parent / "chat-events-prepared-20261019/event-state"
    state.mkdir(parents=True)
    sock = state / "mcp.sock"
    sock.write_bytes(b"socket placeholder")

    agents = config.home / "Library/LaunchAgents"
    agents.mkdir(parents=True)
    bridge_plist = agents / "com.kirabridge.bridge.plist"
    bridge_plist.write_bytes(
        plistlib.dumps({"Label": "com.kirabridge.bridge", "ProgramArguments": ["bridge"]})
    )
    chat_path = agents / "com.kirabridge.chat-events-http.plist"
    chat_path.write_bytes(
        plistlib.dumps(
            {
                "Label": chat_path.stem,
                "ProgramArguments": [
                    str(
                        runtime.alias
                        / "chat-events-http-runtime"
                        / "integrations/chat-events/.venv/bin/python"
                    ),
                    str(
                        runtime.alias
                        / "install/releases/0.8.0rc90-aaaaaaaaaaaa"
                        / "source/integrations/chat-events/serve.py"
                    ),
                    "--config",
                    str(legacy_config / "config.toml"),
                    "--state",
                    str(legacy_config / "chat-events-prepared-20261019/event-state"),
                    "--http-unix-socket",
                    str(legacy_config / "chat-events-prepared-20261019/event-state/mcp.sock"),
                ],
            }
        )
    )
    relay_path = agents / "com.kirabridge.remote-relay.plist"
    relay_path.write_bytes(
        plistlib.dumps(
            {
                "Label": relay_path.stem,
                "ProgramArguments": [str(runtime.alias / "remote-relay/run.sh")],
            }
        )
    )
    backup = prefix / "backups/txn"
    backup.mkdir(parents=True)
    args = SimpleNamespace(
        service="launchd", prefix=prefix, config=config.canonical, plist=bridge_plist
    )
    monkeypatch.setattr(installer, "_aux_loaded_from", lambda _label: None)
    monkeypatch.setattr(installer, "_restart_owned_tunnel", lambda _agents: None)
    transaction = {"backup": str(backup), "aux_services": []}

    records, problems = installer.sync_aux_services(args, new, backup, transaction=transaction)
    assert not problems
    assert {Path(row["plist"]).stem for row in records} == {
        "com.kirabridge.chat-events-http",
        "com.kirabridge.remote-relay",
    }
    active_chat = plistlib.loads(chat_path.read_bytes())["ProgramArguments"]
    assert str(config.canonical) in active_chat
    assert any(str(new) in value for value in active_chat)
    assert not any("/.config/kirabridge/" in value for value in active_chat)
    assert not any("/.local/share/kirabridge/" in value for value in active_chat)

    assert installer.restore_aux_services(transaction)
    restored_chat = plistlib.loads(chat_path.read_bytes())["ProgramArguments"]
    assert any(str(old) in value for value in restored_chat)
    assert str(config.canonical) in restored_chat
    assert not any("/.config/kirabridge/" in value for value in restored_chat)
    assert not any("/.local/share/kirabridge/" in value for value in restored_chat)
    assert plistlib.loads(relay_path.read_bytes())["ProgramArguments"] == [str(relay)]


def _launchctl_result(case, *, loaded_path=None, program=None, actual=None):
    argv = case.argv if actual is None else actual
    lines = [
        f"path = {case.plist if loaded_path is None else loaded_path}",
        f"program = {case.argv[0] if program is None else program}",
        "arguments = {",
        *(f"    {value}" for value in argv),
        "}",
    ]
    return subprocess.CompletedProcess(
        args=["/bin/launchctl", "print"],
        returncode=0,
        stdout="\n".join(lines),
        stderr="",
    )


def test_legacy_service_identity_accepts_verified_current_record_and_loaded_plist(
    installer, legacy_service_identity, monkeypatch
):
    case = legacy_service_identity
    monkeypatch.setattr(
        installer.subprocess, "run", lambda *_args, **_kwargs: _launchctl_result(case)
    )

    installer.validate_service_owner(case.args)


@pytest.mark.parametrize("field", ["loaded_path", "program", "actual"])
def test_legacy_service_identity_rejects_foreign_loaded_launchagent(
    installer, legacy_service_identity, monkeypatch, field
):
    case = legacy_service_identity
    observed = {}
    if field == "loaded_path":
        observed[field] = case.home / "Library/LaunchAgents/foreign.plist"
    elif field == "program":
        observed[field] = "/tmp/foreign/python"
    else:
        observed[field] = [*case.argv[:-1], "foreign-command"]
    monkeypatch.setattr(
        installer.subprocess,
        "run",
        lambda *_args, **_kwargs: _launchctl_result(case, **observed),
    )

    with pytest.raises(RuntimeError, match="Legacy service identity could not be proven"):
        installer.validate_service_owner(case.args)


def test_legacy_service_identity_rejects_changed_transaction_commit(
    installer, legacy_service_identity, monkeypatch
):
    case = legacy_service_identity
    journal = case.args.prefix / "backups/20261217-010203-deadbeef/transaction.json"
    transaction = json.loads(journal.read_text())
    transaction["commit"] = "b" * 40
    journal.write_text(json.dumps(transaction))
    monkeypatch.setattr(
        installer.subprocess, "run", lambda *_args, **_kwargs: _launchctl_result(case)
    )

    with pytest.raises(RuntimeError, match="Legacy service identity could not be proven"):
        installer.validate_service_owner(case.args)


@pytest.mark.parametrize("variant", ["preserved", "changed", "not-desktop", "bad-record"])
def test_aux_preflight_after_same_core_desktop_update(installer, monkeypatch, request, variant):
    case = _aux_preflight_case(installer, monkeypatch, request, legacy_paths=False)
    prior = json.loads(case.current_file.read_text())
    core = prior.pop("previous")
    digest = hashlib.sha256(b"verified sender payload\n").hexdigest()
    prior["chat_events_sender_sha256"] = "0" * 64 if variant == "changed" else digest
    if variant == "bad-record":
        prior["files"]["native/test"] = "f" * 64
    core.update(chat_events_sender_sha256=digest, preserve_aux_services=True, previous=prior)
    desktop = dict(core, previous=core, desktop_local_only=variant != "not-desktop")
    case.current_file.write_text(json.dumps(desktop))
    if variant == "preserved":
        installer.preflight_localdata_aux_services(case.args, case.candidate)
    else:
        with pytest.raises(RuntimeError, match="command/state differs|record differs"):
            installer.preflight_localdata_aux_services(case.args, case.candidate)


@pytest.mark.parametrize("defect", [None, "pin", "record", "not-preserved"])
def test_aux_preflight_multiple_preserved_pairs(installer, monkeypatch, request, defect):
    case = _aux_preflight_case(installer, monkeypatch, request, legacy_paths=False)
    prior = json.loads(case.current_file.read_text())
    core = prior.pop("previous")
    digest = hashlib.sha256(b"verified sender payload\n").hexdigest()
    prior["chat_events_sender_sha256"] = digest
    core.update(chat_events_sender_sha256=digest, preserve_aux_services=True, previous=prior)
    desktop = dict(core, previous=core, desktop_local_only=True)
    latest = dict(core, previous=desktop)
    current = dict(latest, previous=latest, desktop_local_only=True)
    if defect == "pin":
        core["chat_events_sender_sha256"] = "0" * 64
    elif defect == "record":
        core["files"] = {"native/test": "f" * 64}
    elif defect == "not-preserved":
        core["preserve_aux_services"] = False
    case.current_file.write_text(json.dumps(current))
    if defect:
        with pytest.raises(
            RuntimeError, match="sender is unsafe|command/state differs|record differs"
        ):
            installer.preflight_localdata_aux_services(case.args, case.candidate)
    else:
        installer.preflight_localdata_aux_services(case.args, case.candidate)
