#!/usr/bin/env python3
"""Build an offline Windows x64 package with a supplied complete CPython runtime."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from kirabridge.windows_package import _copy_regular_tree, _digest_tree  # noqa: E402
from kirabridge.windows_runtime import validate_bundled_runtime  # noqa: E402


def add_pinned(payload: Path, repo: Path, name: str, variable: str, marker: str) -> str | None:
    """Desktop module source at the named pin in packaged release-versions.json."""
    version_source = payload / "src" / "kirabridge" / "release-versions.json"
    if not version_source.is_file():
        return None
    from kirabridge.release_versions import load_release_versions

    pin = load_release_versions(version_source).get(variable)
    if pin is None:
        return None
    # Committed bytes on every build host: no autocrlf rewrite, same fingerprint everywhere.
    archive = subprocess.check_output(
        ["git", "-C", str(repo), "-c", "core.autocrlf=false", "archive", "--format=tar", pin]
        + [f"src/{name}"]
    )
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(payload, filter="data")
    if not (payload / "src" / name / marker).is_file():
        raise ValueError(f"{name} source at the pin is incomplete")
    return pin


def add_kiros(payload: Path, repo: Path) -> str | None:
    """Desktop module KirOS at the source's pin (scripts/build_release.py KIROS)."""
    return add_pinned(payload, repo, "kiros", "KIROS", "cli.py")


def add_tollgate(payload: Path, repo: Path) -> dict | None:
    """TollGate at the source's pin; its fingerprint approves it for the budget gate."""
    from kirabridge.configured_workflow import package_fingerprint

    pin = add_pinned(payload, repo, "tollgate", "TOLLGATE", "agent_gate.py")
    if pin is None:
        return None
    return {"commit": pin, "package_sha256": package_fingerprint(payload / "src" / "tollgate")}


def build(
    runtime: Path,
    output: Path,
    version: str | None = None,
    source_export: Path | None = None,
    source_sha256: str | None = None,
    commit: str | None = None,
    kiros_repo: Path | None = None,
    tollgate_repo: Path | None = None,
) -> dict:
    if source_export is not None:
        if not source_sha256 or not commit:
            raise ValueError("Native export builds require --source-sha256 and --commit")
        source = source_export.read_bytes()
        if hashlib.sha256(source).hexdigest() != source_sha256:
            raise ValueError("Source export SHA256 mismatch")
        if len(commit) != 40 or any(c not in "0123456789abcdef" for c in commit):
            raise ValueError("Expected a complete source commit")
        pin = commit
    else:
        pin = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        # Export committed bytes: unrelated dirty work cannot enter a release.
        source = subprocess.check_output(
            ["git", "archive", "--format=zip", pin, "src", "scripts", "pyproject.toml", "LICENSE"],
            cwd=ROOT,
        )
    runtime_identity = validate_bundled_runtime(runtime)
    with tempfile.TemporaryDirectory() as temporary:
        payload = Path(temporary) / "payload"
        payload.mkdir()
        archive = Path(temporary) / "source.zip"
        archive.write_bytes(source)
        with zipfile.ZipFile(archive) as zipped:
            if version is None:
                version = tomllib.loads(zipped.read("pyproject.toml").decode("utf-8"))["project"][
                    "version"
                ]
            if not isinstance(version, str) or not version:
                raise ValueError("Source project version must be a nonempty string")
            zipped.extractall(payload)
        kiros = add_kiros(payload, kiros_repo) if kiros_repo is not None else None
        tollgate = add_tollgate(payload, tollgate_repo) if tollgate_repo is not None else None
        _copy_regular_tree(runtime, payload / "runtime")
        # The development runtime can contain an older KiraBridge. Child Python
        # processes must resolve this release's source too, including under -I.
        site = payload / "runtime" / "Lib" / "site-packages"
        for path in site.glob("kirabridge*"):
            if path.name == "kirabridge" or (
                path.name.startswith("kirabridge-") and path.name.endswith(".dist-info")
            ):
                shutil.rmtree(path)
        (site / "kirabridge-source.pth").write_bytes(b"../../../src\n")
        # Runtime bytecode can embed machine paths and is regenerated nowhere (-B).
        for path in (payload / "runtime").rglob("__pycache__"):
            shutil.rmtree(path)
        (payload / "Manage.cmd").write_bytes(
            b"@echo off\r\n"
            b'"%~dp0runtime\\python.exe" -I -B "%~dp0scripts\\windows_standalone.py" %*\r\n'
        )
        for action, filename in (
            ("install", "Install.cmd"),
            ("update", "Update.cmd"),
            ("uninstall", "Uninstall.cmd"),
        ):
            command = (
                "@echo off\r\n"
                '"%~dp0runtime\\python.exe" -I -B '
                '"%~dp0scripts\\windows_standalone.py" '
                '--root "%LOCALAPPDATA%\\KiraBridge" ' + action + "\r\n"
            )
            (payload / filename).write_bytes(command.encode("utf-8"))
        (payload / "INSTALL.txt").write_text(
            "Offline Windows x64 package. Extract the complete directory.\n"
            "No Python installation required. Run Install.cmd for the default per-user root.\n"
            'Manage.cmd --root "%LOCALAPPDATA%\\KiraBridge" install\n'
            'Installed: "%LOCALAPPDATA%\\KiraBridge\\KiraBridge.cmd" status\n'
            "Start: KiraBridge.cmd run --help (then setup/serve using an explicit config).\n"
            "KirOS: kiros.cmd (terminal chat, installed next to KiraBridge.cmd).\n"
            "TollGate is bundled: KiraBridge asks its budget gate before each agent run.\n"
            "Update: extract a newer package, then Manage.cmd --root <same-root> update.\n"
            "KiraBridge.cmd rollback. Uninstall from the extracted package with:\n"
            "Manage.cmd --root <root> uninstall. Data stays in <root>\\data.\n"
            "No service, PATH, registry or PowerShell policy changes.\n"
            "Keep configuration in data.\n",
            encoding="utf-8",
        )
        inventory = _digest_tree(payload)
        document = {
            "commit": pin,
            "commit_source": "git-archive-sha256",
            "source_archive_sha256": hashlib.sha256(source).hexdigest(),
            "dirty": False,
            "version": version,
            "kind": "offline-bundled-cpython-windows-x64",
            "runtime": runtime_identity,
            **({"kiros": kiros} if kiros else {}),
            **({"tollgate": tollgate} if tollgate else {}),
            "files": inventory,
        }
        (payload / "provenance.json").write_text(
            json.dumps(document, sort_keys=True), encoding="utf-8"
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED) as zipped:
            for path in sorted(payload.rglob("*")):
                if path.is_file():
                    zipped.write(path, path.relative_to(payload).as_posix())
    return {
        "path": str(output),
        "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
        "commit": pin,
        "version": version,
        "bundled_runtime": runtime_identity,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--version", help="Override the version from the verified source archive")
    parser.add_argument("--source-export", type=Path)
    parser.add_argument("--source-sha256")
    parser.add_argument("--commit")
    parser.add_argument(
        "--kiros-repo",
        type=Path,
        default=Path.home() / "KirOS",
        help="KirOS Git checkout containing the pinned commit (only Git objects are read)",
    )
    parser.add_argument(
        "--tollgate-repo",
        type=Path,
        default=Path.home() / "tollgate",
        help="TollGate Git checkout containing the pinned commit (only Git objects are read)",
    )
    args = parser.parse_args()
    print(
        json.dumps(
            build(
                args.runtime,
                args.output,
                args.version,
                args.source_export,
                args.source_sha256,
                args.commit,
                args.kiros_repo.expanduser().resolve(),
                args.tollgate_repo.expanduser().resolve(),
            ),
            sort_keys=True,
        )
    )
