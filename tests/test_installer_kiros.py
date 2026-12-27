"""Desktop module KirOS: pinned wheel in the release venv, `kiros` launcher, rollback.

Temp HOME and a stub `launchctl` on PATH; no live service, venv or launcher is touched.
"""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

PIN = "cd" * 20
WHEEL = "kiros/kiros-0.1.0-py3-none-any.whl"
VERSION = "0.8.0rc84"
COMMIT = "e" * 40


@pytest.fixture
def installer(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    for name in ("launchctl", "systemctl"):
        stub = stubs / name
        stub.write_text("#!/bin/sh\necho stub >&2\nexit 1\n")
        stub.chmod(0o700)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", str(stubs) + os.pathsep + os.environ["PATH"])
    path = Path(__file__).parents[1] / "installer/install.py"
    spec = importlib.util.spec_from_file_location("install_kiros_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_bundle(tmp_path, *, desktop=True):
    root = tmp_path / "bundle"
    files = {
        "wheel/kirabridge-0.8.0rc84-py3-none-any.whl": b"kirabridge wheel",
        "payload/uv.lock": b"version = 1\n",
        "payload/pyproject.toml": b"[project]\n",
    }
    if desktop:
        files[WHEEL] = b"kiros wheel"
    for name, data in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    manifest = {
        "version": VERSION,
        "commit": COMMIT,
        "wheel": "wheel/kirabridge-0.8.0rc84-py3-none-any.whl",
        "files": {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
    }
    if desktop:
        manifest["kiros"] = {"commit": PIN, "wheel": WHEEL}
    (root / "release.json").write_text(json.dumps(manifest))
    return root, manifest


def prepare(installer, monkeypatch, tmp_path, *, desktop=True, smoke_fails=False):
    bundle, _ = make_bundle(tmp_path, desktop=desktop)
    calls = []

    def fake_run(argv, *, capture=False, **kwargs):
        argv = [str(x) for x in argv]
        calls.append((argv, kwargs.get("env")))
        if argv[0].endswith("/kiros") and argv[1:] == ["--version"]:
            if smoke_fails:
                raise RuntimeError("command failed (1): kiros")
            return b"kiros 0.1.0\n"
        if argv[1:] == ["--version"]:
            return b"uv 0.11.6 (fake)"
        if argv[1:3] == ["pip", "install"] and argv[-1].endswith("/" + WHEEL):
            kiros = Path(argv[argv.index("--python") + 1]).with_name("kiros")
            kiros.write_text("#!/bin/sh\nexit 0\n")
            kiros.chmod(0o700)
        if argv[1:3] == ["sync", "--project"]:
            venv = Path(argv[3]) / ".venv/bin"
            venv.mkdir(parents=True)
            (venv / "python").write_text("")
        return b"" if capture else None

    monkeypatch.setattr(installer, "run", fake_run)
    monkeypatch.setattr(installer.shutil, "which", lambda name: "/stub/uv")
    monkeypatch.setattr(installer, "cli_version", lambda release: VERSION)
    args = SimpleNamespace(bundle=bundle, prefix=tmp_path / "install", cache_dir=tmp_path / "cache")
    return args, calls


def pip_installs(calls):
    return [argv for argv, _ in calls if argv[1:3] == ["pip", "install"]]


def test_desktop_bundle_installs_kiros_no_deps_into_release_venv_and_smokes(
    installer, monkeypatch, tmp_path
):
    args, calls = prepare(installer, monkeypatch, tmp_path)
    release = installer.prepare_bundle(args)
    python = str(release / "source/.venv/bin/python")
    kirabridge, kiros = pip_installs(calls)
    assert kirabridge[-1].endswith("kirabridge-0.8.0rc84-py3-none-any.whl")
    assert kiros[-1] == str((args.bundle / WHEEL).resolve())
    assert "--no-deps" in kiros and kiros[kiros.index("--python") + 1] == python
    smoke = [(argv, env) for argv, env in calls if argv[0] == python and "-I" in argv]
    assert smoke[0][0][-1] == "import kirabridge.kiros_api"
    (check, env), *_ = [
        (argv, env)
        for argv, env in calls
        if argv[0].endswith("/kiros") and argv[1:] == ["--version"]
    ]
    assert check[0] == str(release / "source/.venv/bin/kiros")
    # The check never reads the operator's KirOS config/history.
    assert env["XDG_CONFIG_HOME"] == env["XDG_STATE_HOME"] != str(Path.home())
    receipt = json.loads((release / "release.json").read_text())
    assert receipt["kiros"] == PIN
    assert (
        receipt["kiros_launcher_sha256"] == hashlib.sha256(Path(check[0]).read_bytes()).hexdigest()
    )
    assert "kiros_launcher_sha256" not in json.loads((args.bundle / "release.json").read_text())


def test_server_package_skips_kiros(installer, monkeypatch, tmp_path):
    args, calls = prepare(installer, monkeypatch, tmp_path, desktop=False)
    release = installer.prepare_bundle(args)
    assert len(pip_installs(calls)) == 1
    assert not [argv for argv, _ in calls if argv[0].endswith("/kiros")]
    assert "kiros" not in json.loads((release / "release.json").read_text())


def test_smoke_failure_fails_install_step_clearly_and_keeps_nothing(
    installer, monkeypatch, tmp_path
):
    args, _ = prepare(installer, monkeypatch, tmp_path, smoke_fails=True)
    with pytest.raises(RuntimeError, match="KirOS-Prüfung fehlgeschlagen.*kiros --version"):
        installer.prepare_bundle(args)
    assert list((args.prefix / "releases").iterdir()) == []


@pytest.mark.parametrize(
    "pin",
    [
        {"commit": "short", "wheel": WHEEL},
        {"commit": PIN, "wheel": "../kiros-0.1.0-py3-none-any.whl"},
        {"commit": PIN, "wheel": "kiros/unlisted-0.1.0-py3-none-any.whl"},
        "not-a-mapping",
    ],
)
def test_invalid_kiros_pin_is_refused(installer, tmp_path, pin):
    root, manifest = make_bundle(tmp_path)
    with pytest.raises(RuntimeError, match="Invalid bundled KirOS pin"):
        installer.bundled_kiros(root, {**manifest, "kiros": pin})


def activation(installer, monkeypatch, tmp_path, name, *, kiros=True):
    prefix = tmp_path / "install"
    prefix.mkdir(mode=0o700, exist_ok=True)
    release = prefix / "releases" / name
    (release / "source/.venv/bin").mkdir(parents=True)
    (release / "source/.venv/bin/python").write_text("")
    manifest = {"version": VERSION, "commit": COMMIT, **({"kiros": PIN} if kiros else {})}
    (release / "release.json").write_text(json.dumps(manifest))
    config = tmp_path / "config.toml"
    if not config.exists():
        config.write_text(f'data_dir = "{tmp_path / "state"}"\n')
        config.chmod(0o600)
    args = SimpleNamespace(
        prefix=prefix,
        config=config,
        launcher=tmp_path / "bin/kirabridge",
        plist=tmp_path / "agents/service.plist",
        service="launchd",
        full_access=False,
    )
    monkeypatch.setattr(installer, "loaded", lambda args: True)
    monkeypatch.setattr(installer, "cli", lambda *a, **kw: {"version": "0.8.0rc83"})
    monkeypatch.setattr(
        installer, "wait_health", lambda *a, **kw: {"version": VERSION, "runtime": {"pid": 1}}
    )
    monkeypatch.setattr(installer, "stop_service", lambda args: None)
    monkeypatch.setattr(installer, "start_service", lambda args: None)
    monkeypatch.setattr(installer, "final_check", lambda *a: None)
    return args, release


def activate(installer, monkeypatch, tmp_path, name, **kwargs):
    args, release = activation(installer, monkeypatch, tmp_path, name, **kwargs)
    installer.activate(args, release)
    return args, release


def launcher_of(release):
    return f'#!/bin/sh\nexec {release / "source/.venv/bin/kiros"} "$@"\n'


def test_desktop_activation_creates_kiros_launcher_next_to_kirabridge(
    installer, monkeypatch, tmp_path
):
    args, release = activate(installer, monkeypatch, tmp_path, "rc84")
    kiros = tmp_path / "bin/kiros"
    assert kiros.read_text() == launcher_of(release)
    assert kiros.stat().st_mode & 0o777 == 0o700
    assert (tmp_path / "bin/kirabridge").exists()
    active = json.loads((args.prefix / "current.json").read_text())
    assert active["kiros"] == json.loads((release / "release.json").read_text())["kiros"] == PIN
    # Update follows the active release; rollback returns to the earlier launcher.
    _, second = activate(installer, monkeypatch, tmp_path, "rc85")
    assert kiros.read_text() == launcher_of(second)
    installer.rollback(args)
    assert kiros.read_text() == launcher_of(release)
    installer.rollback(args)
    assert not kiros.exists()


def test_managed_rollback_reconciles_a_published_previous_shim(installer, monkeypatch, tmp_path):
    args, previous = activate(installer, monkeypatch, tmp_path, "rc84")
    activate(installer, monkeypatch, tmp_path, "rc85")
    kiros = args.launcher.with_name("kiros")
    real_replace = os.replace
    proof = []

    def lost_observation(source, destination, *a, **kw):
        answer = real_replace(source, destination, *a, **kw)
        if destination == kiros and not proof:
            record = json.loads((args.prefix / "current.json").read_text())
            info = kiros.stat()
            proof.append((record["kiros_restore"], [info.st_dev, info.st_ino, info.st_mtime_ns]))
            raise RuntimeError("restored before observation")
        return answer

    monkeypatch.setattr(installer.os, "replace", lost_observation)
    with pytest.raises(RuntimeError, match="restored before observation"):
        installer.rollback(args)

    record, actual = proof[0]
    assert record == {"planned": actual, "observed": None}
    assert kiros.read_text() == launcher_of(previous)

    installer.rollback(args)
    current = json.loads((args.prefix / "current.json").read_text())
    assert current["kiros_write"] == {"planned": actual, "observed": actual}
    assert kiros.stat().st_ino == actual[1]
    installer.rollback(args)
    assert not kiros.exists()


def test_server_activation_creates_no_kiros_launcher(installer, monkeypatch, tmp_path):
    activate(installer, monkeypatch, tmp_path, "rc84", kiros=False)
    assert (tmp_path / "bin/kirabridge").exists()
    assert not (tmp_path / "bin/kiros").exists()


@pytest.mark.parametrize("target_exists", [True, False])
def test_independent_kiros_symlink_survives_activation_and_rollback(
    installer, monkeypatch, tmp_path, target_exists
):
    tool = tmp_path / "uv/tools/kiros/bin/kiros"
    if target_exists:
        tool.parent.mkdir(parents=True)
        tool.write_text("#!/bin/sh\necho uv tool\n")
    kiros = tmp_path / "bin/kiros"
    kiros.parent.mkdir()
    kiros.symlink_to(tool)
    previous = kiros.lstat()

    args, _ = activate(installer, monkeypatch, tmp_path, "rc84")
    assert kiros.is_symlink() and os.readlink(kiros) == str(tool)
    installer.rollback(args)

    assert kiros.is_symlink() and os.readlink(kiros) == str(tool)
    assert kiros.lstat().st_ino == previous.st_ino
    assert kiros.lstat().st_mode == previous.st_mode
    if target_exists:
        assert tool.read_text() == "#!/bin/sh\necho uv tool\n"
    else:
        assert not tool.exists()


def test_unrelated_kiros_file_survives_activation_and_rollback(installer, monkeypatch, tmp_path):
    kiros = tmp_path / "bin/kiros"
    kiros.parent.mkdir()
    original = b"#!/bin/sh\necho my own tool\n"
    kiros.write_bytes(original)
    kiros.chmod(0o750)
    previous = kiros.stat()

    args, _ = activate(installer, monkeypatch, tmp_path, "rc84")
    assert kiros.read_bytes() == original
    assert kiros.stat().st_mode & 0o777 == 0o750
    installer.rollback(args)

    assert kiros.read_bytes() == original
    assert kiros.stat().st_mode & 0o777 == 0o750
    assert kiros.stat().st_ino == previous.st_ino


def test_new_shim_cannot_replace_a_concurrent_kiros_file(installer, monkeypatch, tmp_path):
    args, release = activation(installer, monkeypatch, tmp_path, "rc84")
    kiros = args.launcher.with_name("kiros")
    real_link = os.link
    created = []

    def concurrent_link(source, destination, *a, **kw):
        if destination == kiros:
            # Even matching wrapper bytes do not grant ownership after the plan.
            kiros.write_text(launcher_of(release))
            kiros.chmod(0o700)
            created.append(kiros.stat().st_ino)
        return real_link(source, destination, *a, **kw)

    monkeypatch.setattr(installer.os, "link", concurrent_link)
    installer.activate(args, release)
    assert created and kiros.stat().st_ino == created[0]
    installer.rollback(args)
    assert kiros.stat().st_ino == created[0]


def test_managed_update_preserves_a_path_changed_since_planning(installer, monkeypatch, tmp_path):
    args, _ = activate(installer, monkeypatch, tmp_path, "rc84")
    _, next_release = activation(installer, monkeypatch, tmp_path, "rc85")
    kiros = args.launcher.with_name("kiros")
    tool = tmp_path / "new-independent-kiros"

    def substitute(_):
        kiros.unlink()
        kiros.symlink_to(tool)

    monkeypatch.setattr(installer, "stop_service", substitute)
    installer.activate(args, next_release)
    monkeypatch.setattr(installer, "stop_service", lambda args: None)
    assert kiros.is_symlink() and os.readlink(kiros) == str(tool)
    installer.rollback(args)
    assert kiros.is_symlink() and os.readlink(kiros) == str(tool)


@pytest.mark.parametrize("failure_stage", ["stop", "core_wrapper"])
def test_failed_activation_keeps_an_independent_identical_kiros_file(
    installer, monkeypatch, tmp_path, failure_stage
):
    args, release = activation(installer, monkeypatch, tmp_path, "rc84")
    kiros = args.launcher.with_name("kiros")
    created = []
    real_atomic = installer.atomic

    def fail_once():
        kiros.parent.mkdir(exist_ok=True)
        kiros.write_text(launcher_of(release))
        kiros.chmod(0o700)
        created.append(kiros.stat().st_ino)
        raise RuntimeError("injected failure before KiROS install")

    def stop(_):
        if not created:
            fail_once()

    def write(path, *a, **kw):
        if path == args.launcher and not created:
            fail_once()
        return real_atomic(path, *a, **kw)

    if failure_stage == "stop":
        monkeypatch.setattr(installer, "stop_service", stop)
    else:
        monkeypatch.setattr(installer, "atomic", write)

    with pytest.raises(RuntimeError, match="injected failure before KiROS install"):
        installer.activate(args, release)

    assert created and kiros.stat().st_ino == created[0]
    assert kiros.read_text() == launcher_of(release)


def test_rollback_keeps_a_post_activation_identical_kiros_replacement(
    installer, monkeypatch, tmp_path
):
    args, release = activate(installer, monkeypatch, tmp_path, "rc84")
    kiros = args.launcher.with_name("kiros")
    incoming = kiros.with_name("my-kiros")
    incoming.write_text(launcher_of(release))
    incoming.chmod(0o700)
    inode = incoming.stat().st_ino
    assert kiros.stat().st_ino != inode
    incoming.replace(kiros)

    installer.rollback(args)

    assert kiros.stat().st_ino == inode
    assert kiros.read_text() == launcher_of(release)


def test_pending_own_generation_can_be_rolled_back_after_publish(installer, monkeypatch, tmp_path):
    args, release = activation(installer, monkeypatch, tmp_path, "rc84")
    kiros = args.launcher.with_name("kiros")
    real_link = os.link
    proof = []

    def lost_observation(source, destination, *a, **kw):
        answer = real_link(source, destination, *a, **kw)
        if destination == kiros:
            record = json.loads((args.prefix / "current.json").read_text())
            info = kiros.stat()
            proof.append((record.get("kiros_write"), [info.st_dev, info.st_ino, info.st_mtime_ns]))
            raise RuntimeError("published before observation")
        return answer

    monkeypatch.setattr(installer.os, "link", lost_observation)
    with pytest.raises(RuntimeError, match="published before observation"):
        installer.activate(args, release)

    record, actual = proof[0]
    assert record == {"planned": actual, "observed": None}
    assert not kiros.exists()


def legacy_kiros_backup(args, previous_type, tmp_path):
    current = args.prefix / "current.json"
    journal = json.loads(current.read_text())
    journal["had_kiros"] = previous_type
    journal.pop("kiros_write", None)
    current.write_text(json.dumps(journal))
    backup = Path(journal["backup"])
    if previous_type == "file":
        saved = backup / "kiros.before"
        saved.write_bytes(b"legacy independent executable\n")
        saved.chmod(0o750)
        return saved
    if previous_type == "symlink":
        saved = backup / "kiros.before.symlink"
        saved.write_text(str(tmp_path / "legacy-tool"))
        return saved
    return None


def assert_legacy_kiros_restored(kiros, saved, previous_type):
    if previous_type == "file":
        assert kiros.read_bytes() == saved.read_bytes()
        assert kiros.stat().st_mode & 0o777 == 0o750
    elif previous_type == "symlink":
        assert kiros.is_symlink() and os.readlink(kiros) == saved.read_text()
    else:
        assert not os.path.lexists(kiros)


@pytest.mark.parametrize("previous_type", ["file", "symlink", None])
def test_rollback_restores_a_legacy_kiros_backup(installer, monkeypatch, tmp_path, previous_type):
    args, _ = activate(installer, monkeypatch, tmp_path, "rc84")
    saved = legacy_kiros_backup(args, previous_type, tmp_path)

    installer.rollback(args)

    assert_legacy_kiros_restored(args.launcher.with_name("kiros"), saved, previous_type)


@pytest.mark.parametrize("previous_type", ["file", "symlink", None])
@pytest.mark.parametrize("independent_replacement", [True, False])
def test_rollback_retains_the_generation_of_a_recreated_legacy_shim(
    installer, monkeypatch, tmp_path, previous_type, independent_replacement
):
    args, early = activate(installer, monkeypatch, tmp_path, "rc84")
    saved = legacy_kiros_backup(args, previous_type, tmp_path)
    activate(installer, monkeypatch, tmp_path, "rc85")
    kiros = args.launcher.with_name("kiros")
    installer.rollback(args)

    restored = json.loads((args.prefix / "current.json").read_text())
    assert kiros.read_text() == launcher_of(early)
    info = kiros.stat()
    generation = [info.st_dev, info.st_ino, info.st_mtime_ns]
    if independent_replacement:
        incoming = kiros.with_name("my-kiros")
        incoming.write_text(launcher_of(early))
        incoming.chmod(0o700)
        inode = incoming.stat().st_ino
        assert inode != info.st_ino
        incoming.replace(kiros)

    installer.rollback(args)

    if independent_replacement:
        assert kiros.stat().st_ino == inode
        assert kiros.read_text() == launcher_of(early)
    else:
        assert_legacy_kiros_restored(kiros, saved, previous_type)
    assert restored.get("kiros_write") == {"planned": generation, "observed": generation}


def test_rollback_keeps_a_kiros_launcher_changed_after_activation(installer, monkeypatch, tmp_path):
    args, _ = activate(installer, monkeypatch, tmp_path, "rc84")
    kiros = tmp_path / "bin/kiros"
    kiros.write_text("#!/bin/sh\necho operator edit\n")
    installer.rollback(args)
    assert kiros.read_text() == "#!/bin/sh\necho operator edit\n"


def test_directory_named_kiros_is_left_alone(installer, monkeypatch, tmp_path):
    (tmp_path / "bin/kiros").mkdir(parents=True)
    args, _ = activate(installer, monkeypatch, tmp_path, "rc84")
    assert (tmp_path / "bin/kiros").is_dir()
    installer.rollback(args)
    assert (tmp_path / "bin/kiros").is_dir()


def linux_fixture(installer, tmp_path, monkeypatch):
    bundle, manifest = make_bundle(tmp_path)
    (bundle / manifest.pop("wheel")).unlink()
    manifest.update(
        role="linux-server",
        platform="Linux-x86_64",
        source_commit=COMMIT,
        service="systemd-user",
        desktop_gui="unavailable",
        gui_parity=False,
    )
    payload = bundle / "payload"
    source = payload / "src/kirabridge/release-versions.json"
    source.parent.mkdir(parents=True)
    source.write_text(
        json.dumps(
            dict(
                schema="kirabridge.release-versions.v1",
                version=VERSION,
                repositories=dict(KIROS=PIN, THREADDESK="a" * 40, TOLLGATE="b" * 40),
            )
        )
    )
    (payload / "uv.lock").write_text('[[package]]\nname="pypdf"\nversion="6.21.4"\n')
    events = payload / "integrations/chat-events"
    events.mkdir(parents=True)
    for name in ("README.md", "prepare.py", "pyproject.toml", "serve.py", "uv.lock"):
        (events / name).write_text(name)
    manifest["files"] = {
        p.relative_to(bundle).as_posix(): installer.sha(p)
        for p in bundle.rglob("*")
        if p.is_file() and p.name != "release.json"
    }
    (bundle / "release.json").write_text(json.dumps(manifest))
    monkeypatch.setattr(installer, "__file__", str(bundle / "installer/install.py"))
    root = tmp_path / "linux"
    import shutil

    shutil.copytree(payload, root)
    binaries = root / ".venv/bin"
    binaries.mkdir(parents=True)
    (binaries / "python3").write_text("fixture")
    (root / ".kirabridge-source").write_text(COMMIT)
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(list(map(str, argv)))
        if argv[1:3] == ["pip", "install"]:
            (binaries / "kiros").write_bytes(b"fixture launcher")
        elif argv[-1] == "--version":
            assert argv[0] == binaries / "kiros"
            return b"kiros 0.1.0"
        elif "pypdf.__version__" in argv[-1]:
            return b"6.21.4"
        elif "kirabridge.__version__" in argv[-1]:
            return VERSION.encode()
        else:
            assert argv[-1] == "import kirabridge.kiros_api"

    monkeypatch.setattr(installer, "run", fake_run)
    return SimpleNamespace(release_root=root, linux_kiros=PIN, linux_uv="/stub/uv"), bundle, calls


def test_linux_wheel_receipt_and_repeat_without_mutating_active_venv(
    installer, tmp_path, monkeypatch
):
    args, bundle, calls = linux_fixture(installer, tmp_path, monkeypatch)
    root = installer.prepare(args)
    assert installer.prepare(args) == root
    installs = [argv for argv in calls if argv[1:3] == ["pip", "install"]]
    assert installs == [
        [
            "/stub/uv",
            "pip",
            "install",
            "--offline",
            "--no-deps",
            "--reinstall",
            "--python",
            str(root / ".venv/bin/python3"),
            str(bundle / WHEEL),
        ]
    ]
    receipt = json.loads((root / "release.json").read_text())
    assert receipt["kiros"] == PIN and receipt["desktop_gui"] == "unavailable"
    assert receipt["kiros_wheel_sha256"] == installer.sha(bundle / WHEEL)
    assert receipt["kiros_launcher_sha256"] == installer.sha(root / ".venv/bin/kiros")
    (root / ".venv/bin/kiros").write_text("changed")
    with pytest.raises(RuntimeError, match="launcher differs"):
        installer.prepare(args)


@pytest.mark.parametrize("fault", ["wrong-pin", "missing", "corrupt", "symlink", "smoke"])
def test_linux_refuses_invalid_kiros_before_activation(installer, tmp_path, monkeypatch, fault):
    args, bundle, calls = linux_fixture(installer, tmp_path, monkeypatch)
    wheel = bundle / WHEEL
    if fault == "wrong-pin":
        args.linux_kiros = "f" * 40
    elif fault == "missing":
        manifest = json.loads((bundle / "release.json").read_text())
        del manifest["kiros"]
        (bundle / "release.json").write_text(json.dumps(manifest))
    elif fault == "corrupt":
        wheel.write_bytes(b"other")
    elif fault == "symlink":
        wheel.rename(bundle / "other")
        wheel.symlink_to(bundle / "other")
    else:

        def fail(_):
            raise RuntimeError("failed smoke")

        monkeypatch.setattr(installer, "kiros_smoke", fail)
    with pytest.raises(RuntimeError):
        installer.prepare(args)
    if fault != "smoke":
        assert not any(argv[1:3] == ["pip", "install"] for argv in calls)
    assert not (args.release_root / "release.json").exists()


@pytest.mark.parametrize("independent", [False, True])
def test_linux_headless_update_and_rollback(installer, tmp_path, monkeypatch, independent):
    args, _, _ = linux_fixture(installer, tmp_path, monkeypatch)
    first = installer.prepare(args)
    config = tmp_path / "config.toml"
    config.write_text(f'data_dir = "{tmp_path / "state"}"\n')
    prefix = tmp_path / "install"
    prefix.mkdir(mode=0o700)
    activation_args = SimpleNamespace(
        prefix=prefix,
        config=config,
        launcher=tmp_path / "bin/kirabridge",
        plist=tmp_path / "unused.service",
        service="none",
        full_access=False,
    )
    shim = activation_args.launcher.with_name("kiros")
    if independent:
        shim.parent.mkdir()
        shim.write_text("external")
    installer.activate(activation_args, first)
    before = shim.read_text()
    assert before == ("external" if independent else installer.kiros_launcher_text(first))
    import shutil

    second = tmp_path / "linux-next"
    shutil.copytree(first, second)
    installer.activate(activation_args, second)
    assert shim.read_text() == (
        "external" if independent else installer.kiros_launcher_text(second)
    )
    installer.rollback(activation_args)
    assert shim.read_text() == before
    installer.rollback(activation_args)
    if independent:
        assert shim.read_text() == "external"
    else:
        assert not shim.exists()
    assert not activation_args.plist.exists()


@pytest.mark.parametrize(
    "member", ["README.md", "prepare.py", "pyproject.toml", "serve.py", "uv.lock"]
)
def test_linux_requires_each_events_member(installer, tmp_path, monkeypatch, member):
    args, bundle, calls = linux_fixture(installer, tmp_path, monkeypatch)
    path = "integrations/chat-events/" + member
    (bundle / "payload" / path).unlink()
    with pytest.raises(RuntimeError, match="bundle member"):
        installer.prepare(args)
    assert not (args.release_root / "release.json").exists()
    assert not any(a[1:3] == ["pip", "install"] for a in calls)


@pytest.mark.parametrize(
    "fault", ["receipt", "pin", "wheel", "launcher", "source_commit", "payload", "flags"]
)
def test_linux_adoption_requires_matching_receipt(installer, tmp_path, monkeypatch, fault):
    args, bundle, calls = linux_fixture(installer, tmp_path, monkeypatch)
    root = args.release_root
    plain = SimpleNamespace(release_root=root)
    with pytest.raises(RuntimeError, match="bootstrap or receipt"):
        installer.prepare(plain)
    installer.prepare(args)
    path = root / "release.json"
    assert installer.prepare(plain) == root
    saved = json.loads(path.read_text())
    if fault == "receipt":
        path.unlink()
    elif fault == "payload":
        (root / "integrations/chat-events/serve.py").write_text("modified")
    elif fault == "flags":
        plain.linux_kiros = "f" * 40
    else:
        key = {
            "pin": "kiros",
            "wheel": "kiros_wheel_sha256",
            "launcher": "kiros_launcher_sha256",
            "source_commit": "source_commit",
        }[fault]
        del saved[key]
        path.write_text(json.dumps(saved))
    before = path.read_bytes() if path.exists() else None
    with pytest.raises(RuntimeError):
        installer.prepare(plain)
    assert (path.read_bytes() if path.exists() else None) == before
    assert len([a for a in calls if a[1:3] == ["pip", "install"]]) == 1


@pytest.mark.parametrize(
    "fault", ["platform", "commit", "source", "wheel", "extra", "pdf", "unlisted", "no-source"]
)
def test_linux_refuses_mixed_package_before_install(installer, tmp_path, monkeypatch, fault):
    args, bundle, calls = linux_fixture(installer, tmp_path, monkeypatch)
    path = bundle / "release.json"
    package = json.loads(path.read_text())
    if fault == "platform":
        package["platform"] = "Darwin-x86_64"
    elif fault == "commit":
        package["source_commit"] = "f" * 40
    elif fault == "source":
        package["kiros"]["commit"] = "f" * 40
    elif fault == "wheel":
        (bundle / WHEEL).unlink()
    elif fault == "extra":
        (bundle / "kiros/other.whl").write_bytes(b"other")
    elif fault == "pdf":
        for root in (bundle / "payload", args.release_root):
            lock = root / "uv.lock"
            lock.write_text(lock.read_text().replace("6.21.4", "6.21.3"))
        package["files"]["payload/uv.lock"] = installer.sha(lock)
    elif fault == "unlisted":
        del package["files"]["payload/integrations/chat-events/serve.py"]
    else:
        (args.release_root / "src/kirabridge/release-versions.json").unlink()
        args = SimpleNamespace(release_root=args.release_root)
    path.write_text(json.dumps(package))
    with pytest.raises(RuntimeError):
        installer.prepare(args)
    assert not any(a[1:3] == ["pip", "install"] for a in calls)
    assert not (args.release_root / "release.json").exists()


def _canonical_kiros_history(installer, monkeypatch):
    home = Path.home()
    runtime = home / "KiraBridge/LocalData/runtime"
    runtime.mkdir(parents=True, mode=0o700)
    alias = home / ".local/share/kirabridge"
    alias.parent.mkdir(parents=True)
    alias.symlink_to(runtime)
    prefix = runtime / "install"
    (prefix / "releases").mkdir(parents=True, mode=0o700)
    prefix.chmod(0o700)
    (prefix / "backups").mkdir(mode=0o700)
    launcher = home / ".local/bin/kirabridge"
    launcher.parent.mkdir(parents=True)
    path = launcher.with_name("kiros")
    args = SimpleNamespace(prefix=prefix, launcher=launcher)
    monkeypatch.setattr(installer, "sys", SimpleNamespace(platform="darwin"))

    def release(number, commit):
        version = f"0.8.0rc{number}"
        location = prefix / "releases" / f"{version}-{commit[:12]}"
        (location / "source/.venv/bin").mkdir(parents=True)
        location.chmod(0o700)
        (location / "source/.venv/bin/python").write_text("")
        tool = location / "source/.venv/bin/kiros"
        tool.write_text("#!/bin/sh\nexit 0\n")
        tool.chmod(0o700)
        manifest = {"version": version, "commit": commit, "kiros": PIN}
        (location / "release.json").write_text(json.dumps(manifest))
        (location / "release.json").chmod(0o600)
        return location, manifest

    old, old_manifest = release(84, "a" * 40)
    old_alias = alias / old.relative_to(runtime)
    path.write_text(installer.kiros_launcher_text(old_alias))
    path.chmod(0o700)
    generation = installer.kiros_generation(path.stat())
    prior = {
        **old_manifest,
        "release": str(old_alias),
        "kiros_launcher": str(path),
        "had_kiros": "managed",
        "kiros_write": {"planned": generation, "observed": generation},
    }
    active, active_manifest = release(102, "b" * 40)
    current = {
        **active_manifest,
        "release": str(active),
        "kiros_launcher": str(path),
        "had_kiros": "preserved",
        "previous": prior,
        "kiros_write": {"planned": None, "observed": None},
    }
    return args, path, old_alias, active, current, release


def test_historical_alias_is_generation_bound(installer, monkeypatch):
    args, path, old_alias, _, current, _ = _canonical_kiros_history(installer, monkeypatch)
    proof = installer.historical_kiros_ownership(args, path, current)
    assert proof[0] == old_alias and proof[2]["kind"] == "historical-lineage"
    # Matching bytes at a new inode are not a managed generation.
    before = path.read_bytes()
    installer.atomic(path, before, 0o700, exact_mode=True)
    assert installer.historical_kiros_ownership(args, path, current) is None


def _owner_kiros_repair(installer, monkeypatch):
    args, path, old_alias, active, current, release = _canonical_kiros_history(
        installer, monkeypatch
    )
    receipt = args.prefix / "backups/kiros-launcher-repair-fixture"
    receipt.mkdir(mode=0o700)
    original = path.read_bytes()
    archived = receipt / "kiros.before"
    archived.write_bytes(original)
    archived.chmod(0o700)
    installer.atomic(path, installer.kiros_launcher_text(active), 0o700, exact_mode=True)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    for name, value in {
        "migration.json": {
            "source": "RC84 historical exact managed launcher",
            "target_release": str(active),
            "before_sha256": hashlib.sha256(original).hexdigest(),
            "after_sha256": sha,
            "current_record_untouched": True,
        },
        "generation.json": {
            "after_generation": installer.kiros_generation(path.stat()),
            "after_sha256": sha,
            "target_release": str(active),
            "launcher": str(path),
        },
    }.items():
        installer.jwrite(receipt / name, value)
    return args, path, old_alias, active, current, release, receipt


def test_explicit_repair_receipt_adopts_only_the_current_generation(installer, monkeypatch):
    args, path, old_alias, active, current, _, receipt = _owner_kiros_repair(installer, monkeypatch)
    proof = installer.historical_kiros_ownership(args, path, current)
    assert proof[0] == active
    assert proof[2] == {
        "kind": "owner-repair",
        "source": str(old_alias),
        "receipt": str(receipt),
    }
    installer.atomic(path, path.read_bytes(), 0o700, exact_mode=True)
    assert installer.historical_kiros_ownership(args, path, current) is None


@pytest.mark.parametrize("fault", ["archive", "receipt", "generation", "lineage", "permissions"])
def test_owner_repair_without_complete_proof_is_preserved(installer, monkeypatch, fault):
    args, path, _, _, current, _, receipt = _owner_kiros_repair(installer, monkeypatch)
    if fault == "archive":
        (receipt / "kiros.before").write_text("different")
    elif fault == "receipt":
        data = json.loads((receipt / "migration.json").read_text())
        data["current_record_untouched"] = False
        installer.jwrite(receipt / "migration.json", data)
    elif fault == "generation":
        data = json.loads((receipt / "generation.json").read_text())
        data["after_generation"] = [0, 0, 0]
        installer.jwrite(receipt / "generation.json", data)
    elif fault == "lineage":
        current["previous"]["kiros_write"]["observed"] = None
    else:
        (receipt / "generation.json").chmod(0o644)
    original = path.read_bytes()
    assert installer.historical_kiros_ownership(args, path, current) is None
    assert path.read_bytes() == original


def test_legacy_alias_must_resolve_to_managed_runtime(installer, monkeypatch):
    args, path, _, _, current, _ = _canonical_kiros_history(installer, monkeypatch)
    alias = Path.home() / ".local/share/kirabridge"
    alias.unlink()
    alias.symlink_to(Path.home())
    assert installer.historical_kiros_ownership(args, path, current) is None


def test_rollback_of_adopted_managed_shim_targets_previous_active_release(installer, monkeypatch):
    args, path, _, active, current, release = _canonical_kiros_history(installer, monkeypatch)
    proof = installer.historical_kiros_ownership(args, path, current)
    new, _ = release(103, "c" * 40)
    transaction = {
        "release": str(new),
        "previous": current,
        "kiros_launcher": str(path),
        "kiros_write": {"planned": None, "observed": None},
        "had_kiros": "managed",
        "kiros_migration": proof[2],
    }
    assert installer.publish_kiros_launcher(
        path,
        new,
        transaction["kiros_write"],
        lambda: None,
        replace_guard=lambda: installer.require_kiros_launcher(path, proof[0], proof[1]),
    )
    installer.restore_kiros_launcher(transaction, args.prefix / "backups", lambda: None, args=args)
    assert path.read_text() == installer.kiros_launcher_text(active)
    assert current["had_kiros"] == "managed"
    assert current["kiros_write"]["observed"] == installer.kiros_generation(path.stat())
    installer.restore_kiros_launcher(current, args.prefix / "backups", lambda: None, args=args)
    previous = current["previous"]
    canonical_old = Path(previous["release"]).resolve()
    assert path.read_text() == installer.kiros_launcher_text(canonical_old)
    assert previous["kiros_launcher_release"] == str(canonical_old)
    assert previous["kiros_lineage_adopted"] is True
