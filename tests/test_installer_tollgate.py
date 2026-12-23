# ruff: noqa: F811 - the installer fixture comes from test_installer_kiros
"""Desktop TollGate: pinned wheel --no-deps in the release venv, fingerprint in release.json."""

import hashlib
import json
import re

import pytest
from test_installer_kiros import COMMIT, PIN, VERSION, WHEEL, installer, pip_installs  # noqa: F401

TG_PIN = "ab" * 20
TG_WHEEL = "tollgate/tollgate-1.0.12-py3-none-any.whl"
FINGERPRINT = "f" * 64


def bundle(tmp_path, *, tollgate=True):
    root = tmp_path / "bundle"
    files = {
        "wheel/kirabridge-0.8.0rc84-py3-none-any.whl": b"kirabridge wheel",
        "payload/uv.lock": b"version = 1\n",
        "payload/pyproject.toml": b"[project]\n",
        WHEEL: b"kiros wheel",
    }
    if tollgate:
        files[TG_WHEEL] = b"tollgate wheel"
    for name, data in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    manifest = {
        "version": VERSION,
        "commit": COMMIT,
        "wheel": "wheel/kirabridge-0.8.0rc84-py3-none-any.whl",
        "files": {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
        "kiros": {"commit": PIN, "wheel": WHEEL},
    }
    if tollgate:
        manifest["tollgate"] = {"commit": TG_PIN, "wheel": TG_WHEEL}
    (root / "release.json").write_text(json.dumps(manifest))
    return root


def prepare(installer, monkeypatch, tmp_path, *, tollgate=True, fingerprint=FINGERPRINT):  # noqa: F811
    from pathlib import Path
    from types import SimpleNamespace

    calls = []

    def fake_run(argv, *, capture=False, **kwargs):
        argv = [str(x) for x in argv]
        calls.append((argv, kwargs.get("env")))
        if argv[0].endswith("/kiros") and argv[1:] == ["--version"]:
            return b"kiros 0.1.0\n"
        if argv[1:] == ["--version"]:
            return b"uv 0.11.6 (fake)"
        if argv[1:3] == ["-I", "-c"] and "package_fingerprint" in argv[3]:
            if isinstance(fingerprint, Exception):
                raise fingerprint
            return fingerprint.encode() + b"\n"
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
    args = SimpleNamespace(
        bundle=bundle(tmp_path, tollgate=tollgate),
        prefix=tmp_path / "install",
        cache_dir=tmp_path / "cache",
    )
    return args, calls


def test_tollgate_is_installed_no_deps_and_its_fingerprint_recorded(
    installer, monkeypatch, tmp_path
):  # noqa: F811
    args, calls = prepare(installer, monkeypatch, tmp_path)
    release = installer.prepare_bundle(args)
    python = str(release / "source/.venv/bin/python")
    *_, tollgate = pip_installs(calls)
    assert tollgate[-1] == str((args.bundle / TG_WHEEL).resolve())
    assert "--no-deps" in tollgate and tollgate[tollgate.index("--python") + 1] == python
    ((check, env),) = [(a, e) for a, e in calls if a[1:3] == ["-I", "-c"] and "tollgate" in a[3]]
    assert "tollgate.agent_gate" in check[3] and "tollgate.usage_ledger" in check[3]
    assert "TOLLGATE_HOME" not in env and env["HOME"] != str(tmp_path / "home")
    saved = json.loads((release / "release.json").read_text())
    assert saved["tollgate"] == {"commit": TG_PIN, "package_sha256": FINGERPRINT}
    assert saved["kiros"] == PIN
    launcher = release / "source/.venv/bin/kiros"
    assert saved["kiros_launcher_sha256"] == hashlib.sha256(launcher.read_bytes()).hexdigest()


def test_bundle_without_tollgate_installs_none(installer, monkeypatch, tmp_path):  # noqa: F811
    args, calls = prepare(installer, monkeypatch, tmp_path, tollgate=False)
    release = installer.prepare_bundle(args)
    assert len(pip_installs(calls)) == 2
    assert "tollgate" not in json.loads((release / "release.json").read_text())


@pytest.mark.parametrize("bad", ["", "not-a-hash", RuntimeError("command failed (1)")])
def test_failed_tollgate_check_keeps_nothing(installer, monkeypatch, tmp_path, bad):  # noqa: F811
    args, _ = prepare(installer, monkeypatch, tmp_path, fingerprint=bad)
    with pytest.raises(RuntimeError, match="TollGate-Prüfung fehlgeschlagen"):
        installer.prepare_bundle(args)
    assert list((args.prefix / "releases").iterdir()) == []


def test_invalid_tollgate_pin_is_refused(installer, tmp_path):  # noqa: F811
    root = bundle(tmp_path)
    manifest = json.loads((root / "release.json").read_text())
    manifest["tollgate"]["wheel"] = "tollgate/../evil.whl"
    with pytest.raises(RuntimeError, match="Invalid bundled TollGate pin"):
        installer.bundled_wheel(root, manifest, "tollgate")
    assert re.fullmatch("[a-f0-9]{40}", TG_PIN)


def test_gate_probe_excludes_the_separate_web_server(installer):
    probe = installer.TOLLGATE_FINGERPRINT
    assert "tollgate.agent_gate" in probe and "tollgate.usage_ledger" in probe
    for name in ("tollgate.server_v1", "tollgate.providerdb.server", "fastapi", "uvicorn"):
        assert name not in probe
