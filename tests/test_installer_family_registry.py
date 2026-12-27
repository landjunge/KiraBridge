"""Private fixtures for the family registry lifecycle; no real installation."""

import hashlib
import importlib.util
import json
import plistlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from kirabridge import family_windows as family
from kirabridge.bridge_core.config import load_config
from kirabridge.bridge_core.models import BridgeError

OLD = {"source_root": "/old/src", "command": "/old/python"}
NEW = {"source_root": "/next/src", "command": "/next/python"}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "install_family_test", Path(__file__).parents[1] / "installer/install.py"
    )
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    apps = tmp_path / "Applications"
    apps.mkdir()
    path = tmp_path / "config.toml"
    raw = (
        f"data_dir = {json.dumps(str(tmp_path / 'state'))}\n"
        '[principals.local]\npermission_level = "full"\n'
        f"roots = {json.dumps([str(apps)])}\n"
        'capabilities = ["windows.focus","accessibility.set","apps.launch"]\n'
        '[threaddesk]\ncommand = "/old/python"\nsource_root = "/old/src"\n'
        'args = ["-m","threaddesk.ui.mcp_stdio"]\n'
        '[terminal]\nhome = "/untouched"\n'
    ).encode()
    path.write_bytes(raw)
    path.chmod(0o600)
    registry = tmp_path / "family-windows.json"
    values = {}
    for product, (_, bundle_id) in family.PRODUCTS.items():
        bundle = apps / (product + ".app")
        executable = bundle / "Contents/MacOS/main"
        executable.parent.mkdir(parents=True)
        executable.write_bytes(b"synthetic executable not run")
        executable.chmod(0o700)
        executable.parent.parent.joinpath("Info.plist").write_bytes(
            plistlib.dumps({"CFBundleIdentifier": bundle_id, "CFBundleExecutable": "main"})
        )
        values[product] = {"path": str(bundle), "bundle_id": bundle_id}
    value = {
        "schema": family.SCHEMA,
        "enabled": True,
        "policy": family.policy_snapshot(load_config(str(path)), "local"),
        "apps": values,
    }
    registry.write_text(json.dumps(value))
    registry.chmod(0o600)
    monkeypatch.setattr(family, "registry_path", lambda: registry)

    def capture(_release, config):
        try:
            return family.installer_registry_snapshot(str(config))
        except (BridgeError, OSError, ValueError, TypeError) as exc:
            # The actual installer observes only a subprocess failure, not its contents.
            raise RuntimeError("fixture refused") from exc

    monkeypatch.setattr(installer, "_family_registry_snapshot", capture)

    def locate(_release, config):
        try:
            return family.installer_registry_location(str(config))
        except (BridgeError, OSError, ValueError, TypeError) as exc:
            raise RuntimeError("fixture refused") from exc

    monkeypatch.setattr(installer, "_family_registry_location", locate)
    backup = tmp_path / "backup"
    backup.mkdir(mode=0o700)
    args = SimpleNamespace(config=path)
    return installer, args, registry, backup, raw


def update(setup, after=None):
    installer, args, _registry, backup, before = setup
    if after is None:
        after = installer.threaddesk_config(before.decode(), NEW)
    installer.write_config(args, after, release=backup, backup=backup, expected_before=before)


def test_valid_registry_survives_update_and_rollback(setup):
    installer, args, registry, backup, before = setup
    original = registry.read_bytes()
    snapshot = family.installer_registry_snapshot(str(args.config))
    assert snapshot["sha256"] == hashlib.sha256(original).hexdigest()
    update(setup)
    assert args.config.read_bytes() != before
    fresh = json.loads(original)
    fresh["policy"]["sha256"] = hashlib.sha256(args.config.read_bytes()).hexdigest()
    assert json.loads(registry.read_bytes()) == fresh
    assert registry.stat().st_mode & 0o777 == 0o600
    assert family.installer_registry_snapshot(str(args.config)) is not None
    saved = backup / ("family-windows.before-" + snapshot["sha256"] + ".json")
    assert saved.read_bytes() == original and saved.stat().st_mode & 0o777 == 0o600
    installer.restore_threaddesk_config(
        args, {"installed": NEW, "previous": OLD}, release=backup, backup=backup
    )
    assert args.config.read_bytes() == before
    assert json.loads(registry.read_bytes()) == json.loads(original)
    assert family.installer_registry_snapshot(str(args.config)) is not None


@pytest.mark.parametrize(
    "change", ["stale", "disabled", "mode", "path", "bundle", "duplicate", "duplicate_json"]
)
def test_invalid_registry_is_not_rebound(setup, change):
    _, args, registry, _, _ = setup
    value = json.loads(registry.read_text())
    if change == "stale":
        value["policy"]["sha256"] = "0" * 64
    elif change == "disabled":
        value["enabled"] = False
    elif change == "path":
        value["apps"]["kirabridge"]["path"] = str(registry.parent / "Other.app")
    elif change == "bundle":
        value["apps"]["kirabridge"]["bundle_id"] = "wrong.bundle"
    elif change == "duplicate":
        value["apps"]["kirabridge"]["path"] = value["apps"]["threaddesk"]["path"]
    serialized = json.dumps(value)
    if change == "duplicate_json":
        serialized = '{"enabled": false,' + serialized[1:]
    registry.write_text(serialized)
    if change == "mode":
        registry.chmod(0o644)
    original = registry.read_bytes()
    with pytest.raises((BridgeError, ValueError)):
        family.installer_registry_snapshot(str(args.config))
    update(setup)
    assert registry.read_bytes() == original


@pytest.mark.parametrize(
    "old,new",
    [
        ('permission_level = "full"', 'permission_level = "ask"'),
        ("roots = [", 'roots = ["/other",'),
        ('"windows.focus",', '"bridge.health",'),
        ('home = "/untouched"', 'home = "/different"'),
    ],
)
def test_non_neutral_policy_change_does_not_rebind(setup, old, new):
    installer, _, registry, _, before = setup
    original = registry.read_bytes()
    after = installer.threaddesk_config(before.decode(), NEW).replace(old, new)
    with pytest.raises(RuntimeError, match="only rewrite"):
        update(setup, after)
    assert registry.read_bytes() == original
    assert setup[1].config.read_bytes() == before


def test_changed_registry_is_not_overwritten_in_write_race(setup, monkeypatch):
    installer, args, registry, _, _ = setup
    original_atomic = installer.atomic
    owner_edit = json.loads(registry.read_text())
    owner_edit["enabled"] = False
    edited = json.dumps(owner_edit).encode()

    def atomic(path, data, *args_, **kwargs):
        if path == args.config:
            registry.write_bytes(edited)
        return original_atomic(path, data, *args_, **kwargs)

    monkeypatch.setattr(installer, "atomic", atomic)
    update(setup)
    assert registry.read_bytes() == edited


def test_missing_registry_is_not_created(setup):
    _, _, registry, _, _ = setup
    registry.unlink()
    update(setup)
    assert not registry.exists()


def test_config_changed_before_install_is_preserved(setup):
    installer, args, registry, _, before = setup
    original = registry.read_bytes()
    after = installer.threaddesk_config(before.decode(), NEW)
    edited = before + b"# owner edit\n"
    args.config.write_bytes(edited)
    with pytest.raises(RuntimeError, match="Configuration changed"):
        update(setup, after)
    assert args.config.read_bytes() == edited
    assert registry.read_bytes() == original


def test_switched_registry_locator_is_not_overwritten(setup, monkeypatch):
    installer, _, registry, _, _ = setup
    original = registry.read_bytes()
    monkeypatch.setattr(
        installer,
        "_family_registry_location",
        lambda *_: {"path": str(registry.with_name("other.json")), "alias": None},
    )
    update(setup)
    assert registry.read_bytes() == original
    assert not registry.with_name("other.json").exists()


def test_fresh_hash_does_not_override_an_invalid_path_scope(setup):
    installer, args, registry, backup, before = setup
    edited = (
        before.decode()
        .replace("roots = [", 'roots = ["/other",')
        .replace(json.dumps(str(registry.parent / "Applications")), '"/unrelated"')
        .encode()
    )
    args.config.write_bytes(edited)
    value = json.loads(registry.read_text())
    value["policy"]["sha256"] = hashlib.sha256(edited).hexdigest()
    registry.write_text(json.dumps(value))
    original = registry.read_bytes()
    # The current hash is valid, but no registered bundle is inside the current roots.
    with pytest.raises((BridgeError, OSError, ValueError)):
        family.installer_registry_snapshot(str(args.config))
    update((installer, args, registry, backup, edited))
    assert registry.read_bytes() == original


@pytest.fixture
def linked_config(setup, monkeypatch):
    _, args, registry, _, _ = setup
    home = args.config.parent / "operator"
    link = home / ".config/kirabridge"
    link.parent.mkdir(parents=True, mode=0o700)
    link.symlink_to(args.config.parent, target_is_directory=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(family, "registry_path", lambda: link / registry.name)
    return link


def test_private_operator_alias_update_rollback_update(setup, linked_config):
    installer, args, registry, backup, before = setup
    original = registry.read_bytes()
    snapshot = family.installer_registry_snapshot(str(args.config))
    assert snapshot["path"] == str(registry)
    assert snapshot["alias"] is not None
    update(setup)
    assert (
        family.installer_registry_snapshot(str(args.config))["policy_sha256"]
        == hashlib.sha256(args.config.read_bytes()).hexdigest()
    )
    assert (
        backup / ("family-windows.before-" + snapshot["sha256"] + ".json")
    ).read_bytes() == original
    installer.restore_threaddesk_config(
        args, {"installed": NEW, "previous": OLD}, release=backup, backup=backup
    )
    assert args.config.read_bytes() == before
    assert json.loads(registry.read_bytes()) == json.loads(original)
    update(setup)
    assert family.installer_registry_snapshot(str(args.config))["path"] == str(registry)
    assert linked_config.is_symlink() and linked_config.readlink() == args.config.parent


@pytest.mark.parametrize(
    "change", ["different", "indirect", "public", "stale", "leaf", "other_alias"]
)
def test_operator_alias_does_not_authorize_unproved_destinations(
    setup, linked_config, change, monkeypatch
):
    _, args, registry, _, _ = setup
    link = linked_config
    other = link.parent / "other"
    if change == "different":
        other.mkdir(mode=0o700)
        (other / registry.name).write_bytes(registry.read_bytes())
        (other / registry.name).chmod(0o600)
        link.unlink()
        link.symlink_to(other)
    elif change == "indirect":
        other.symlink_to(args.config.parent)
        link.unlink()
        link.symlink_to(other)
    elif change == "public":
        args.config.parent.chmod(0o755)
    elif change == "stale":
        value = json.loads(registry.read_bytes())
        value["policy"]["sha256"] = "0" * 64
        registry.write_text(json.dumps(value))
    elif change == "leaf":
        registry.rename(other)
        registry.symlink_to(other)
    elif change == "other_alias":
        other.symlink_to(args.config.parent)
        monkeypatch.setattr(family, "registry_path", lambda: other / registry.name)
    original = registry.read_bytes()
    with pytest.raises((BridgeError, OSError, ValueError)):
        family.installer_registry_snapshot(str(args.config))
    update(setup)
    assert registry.read_bytes() == original
    assert family.registry_path().read_bytes() == original


@pytest.mark.parametrize("same_target", [True, False])
def test_changed_operator_alias_cancels_registry_write(
    setup, linked_config, monkeypatch, same_target
):
    installer, args, registry, _, _ = setup
    original = registry.read_bytes()
    other = linked_config.parent / "other"
    other.mkdir(mode=0o700)
    alternate = other / registry.name
    alternate.write_bytes(original)
    alternate.chmod(0o600)
    original_atomic = installer.atomic

    def switch(path, *values, **options):
        if path == args.config:
            replacement = linked_config.with_name("new")
            replacement.symlink_to(args.config.parent if same_target else other)
            replacement.replace(linked_config)
        return original_atomic(path, *values, **options)

    monkeypatch.setattr(installer, "atomic", switch)
    update(setup)
    assert registry.read_bytes() == original and alternate.read_bytes() == original
