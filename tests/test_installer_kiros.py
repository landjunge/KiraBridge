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
        if argv[1:] == ["--version"]:
            return b"uv 0.11.6 (fake)"
        if argv[1:] == ["models"] and smoke_fails:
            raise RuntimeError("command failed (1): kiros")
        if argv[1:] == ["models"]:
            return b"Kostenlos:\n  model:free\n"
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
    (models, env), *_ = [(argv, env) for argv, env in calls if argv[1:] == ["models"]]
    assert models[0] == str(release / "source/.venv/bin/kiros")
    # The check never reads the operator's KirOS config/history.
    assert env["XDG_CONFIG_HOME"] == env["XDG_STATE_HOME"] != str(Path.home())
    assert json.loads((release / "release.json").read_text())["kiros"] == PIN


def test_server_package_skips_kiros(installer, monkeypatch, tmp_path):
    args, calls = prepare(installer, monkeypatch, tmp_path, desktop=False)
    release = installer.prepare_bundle(args)
    assert len(pip_installs(calls)) == 1
    assert not [argv for argv, _ in calls if argv[1:] == ["models"]]
    assert "kiros" not in json.loads((release / "release.json").read_text())


def test_smoke_failure_fails_install_step_clearly_and_keeps_nothing(
    installer, monkeypatch, tmp_path
):
    args, _ = prepare(installer, monkeypatch, tmp_path, smoke_fails=True)
    with pytest.raises(RuntimeError, match="KirOS-Prüfung fehlgeschlagen.*kiros models"):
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
    # Update follows the active release; rollback returns to the earlier launcher.
    _, second = activate(installer, monkeypatch, tmp_path, "rc85")
    assert kiros.read_text() == launcher_of(second)
    installer.rollback(args)
    assert kiros.read_text() == launcher_of(release)
    installer.rollback(args)
    assert not kiros.exists()


def test_server_activation_creates_no_kiros_launcher(installer, monkeypatch, tmp_path):
    activate(installer, monkeypatch, tmp_path, "rc84", kiros=False)
    assert (tmp_path / "bin/kirabridge").exists()
    assert not (tmp_path / "bin/kiros").exists()


def test_uv_tool_shim_is_replaced_and_restored_on_rollback(installer, monkeypatch, tmp_path):
    tool = tmp_path / "uv/tools/kiros/bin/kiros"
    tool.parent.mkdir(parents=True)
    tool.write_text("#!/bin/sh\necho uv tool\n")
    kiros = tmp_path / "bin/kiros"
    kiros.parent.mkdir()
    kiros.symlink_to(tool)
    args, release = activate(installer, monkeypatch, tmp_path, "rc84")
    assert not kiros.is_symlink()
    assert kiros.read_text() == launcher_of(release)
    assert tool.read_text() == "#!/bin/sh\necho uv tool\n"
    backup = Path(json.loads((args.prefix / "current.json").read_text())["backup"])
    assert (backup / "kiros.before.symlink").read_text() == str(tool)
    installer.rollback(args)
    assert kiros.is_symlink() and os.readlink(kiros) == str(tool)


def test_unrelated_kiros_file_is_backed_up_and_restored(installer, monkeypatch, tmp_path):
    kiros = tmp_path / "bin/kiros"
    kiros.parent.mkdir()
    kiros.write_text("#!/bin/sh\necho my own tool\n")
    kiros.chmod(0o750)
    args, release = activate(installer, monkeypatch, tmp_path, "rc84")
    assert kiros.read_text() == launcher_of(release)
    backup = Path(json.loads((args.prefix / "current.json").read_text())["backup"])
    assert (backup / "kiros.before").read_text() == "#!/bin/sh\necho my own tool\n"
    installer.rollback(args)
    assert kiros.read_text() == "#!/bin/sh\necho my own tool\n"
    assert kiros.stat().st_mode & 0o777 == 0o750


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
