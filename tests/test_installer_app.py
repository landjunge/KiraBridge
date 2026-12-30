"""The native installer cannot wrap a wrong, incomplete or escaping release."""

import hashlib
import importlib.util
import io
import json
import plistlib
import shutil
import tarfile
import tomllib
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

COMMIT = "a" * 40
VERSION = "0.8.0rc25"


@pytest.fixture
def builder():
    path = Path(__file__).parents[1] / "scripts/build_installer_app.py"
    spec = importlib.util.spec_from_file_location("installer_app_test", path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def package(path, *, extra=None, mutate=None, dual=False, desktop=False):
    binary = "native/KiraBridge.app/Contents/MacOS/KiraBridge"
    kiros_binary = "native/KirOS.app/Contents/MacOS/KirOS"
    files = {
        "installer/install.py": b"existing installer",
        "installer/visible_terminal.py": b"existing visibility guard",
        "install.sh": b"#!/bin/sh\nexit 0\n",
        binary: b"exact native executable",
        "native/KiraBridge.app/Contents/Info.plist": plistlib.dumps(
            {
                "KiraBridgeSourceCommit": COMMIT,
                "KiraBridgeVersion": VERSION,
                "CFBundleExecutable": "KiraBridge",
                "CFBundleIdentifier": "de.netzwerkpunkt.kirabridge",
                "KiraBridgeSystemProtocol": 1,
            }
        ),
    }
    manifest = {
        "commit": COMMIT,
        "source_commit": COMMIT,
        "version": VERSION,
        "platforms": ["Darwin-x86_64"],
        "native_app_required": True,
        "native_app": {
            "schema": "kirabridge.native-app.v1",
            "path": "native/KiraBridge.app",
            "protocol": 1,
            "source_commit": COMMIT,
            "binary_sha256": hashlib.sha256(files[binary]).hexdigest(),
            "signing": "ad-hoc",
            "architecture": "x86_64",
        },
        "files": {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
    }
    modes = {binary: 0o755}
    if dual:
        files.update(
            {
                kiros_binary: b"exact KirOS executable",
                "native/KirOS.app/Contents/_CodeSignature/CodeResources": b"signature",
                "native/KirOS.app/Contents/Info.plist": plistlib.dumps(
                    {
                        "KiraBridgeSourceCommit": COMMIT,
                        "KiraBridgeVersion": VERSION,
                        "CFBundleExecutable": "KirOS",
                        "CFBundleIdentifier": "de.netzwerkpunkt.kiros",
                    }
                ),
                "native/KiraBridge.app/Contents/_CodeSignature/CodeResources": b"signature",
            }
        )
        manifest["files"] = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
        manifest["native_apps_required"] = True
        manifest["native_apps"] = {
            "kirabridge": {
                **manifest["native_app"],
                "bundle_id": "de.netzwerkpunkt.kirabridge",
                "executable": "KiraBridge",
            },
            "kiros": {
                "schema": "kirabridge.native-app.v1",
                "path": "native/KirOS.app",
                "bundle_id": "de.netzwerkpunkt.kiros",
                "executable": "KirOS",
                "source_commit": COMMIT,
                "binary_sha256": hashlib.sha256(files[kiros_binary]).hexdigest(),
                "signing": "ad-hoc",
                "architecture": "x86_64",
            },
        }
        modes.update(
            {
                kiros_binary: 0o755,
                "native/KirOS.app/Contents/_CodeSignature/CodeResources": 0o644,
                "native/KirOS.app/Contents/Info.plist": 0o644,
                "native/KiraBridge.app/Contents/Info.plist": 0o644,
                "native/KiraBridge.app/Contents/_CodeSignature/CodeResources": 0o644,
            }
        )
        manifest["file_modes"] = modes
    if desktop:
        manifest["wheel"] = "wheel/kirabridge-test-py3-none-any.whl"
        files.update(
            {
                manifest["wheel"]: b"fixture wheel",
                "installer/desktop.py": b"desktop",
                "installer/presentation.py": b"presentation",
                "payload/uv.lock": b"lock",
                "KiraBridge.command": b"fixture start command",
            }
        )
        manifest["files"] = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
        modes = {**modes, "KiraBridge.command": 0o755}
    files["release.json"] = json.dumps(manifest).encode()
    if mutate:
        mutate(files)
    with tarfile.open(path, "w:gz") as archive:
        for name, data in files.items():
            member = tarfile.TarInfo("KiraBridge/" + name)
            member.mode = modes.get(name, 0o644)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
        if extra:
            archive.addfile(extra, io.BytesIO(b"x") if extra.isfile() else None)
    return files


def test_exact_complete_release_is_accepted_without_installing(tmp_path, builder):
    archive = tmp_path / "runtime.tar.gz"
    expected = package(archive)
    files, modes = builder.release_files(archive, COMMIT, VERSION, "x86_64")
    assert files == expected
    assert modes["native/KiraBridge.app/Contents/MacOS/KiraBridge"] == 0o755
    assert list(tmp_path.iterdir()) == [archive]


def test_dual_native_release_tracks_both_signed_app_bundles(tmp_path, builder):
    archive = tmp_path / "runtime.tar.gz"
    expected = package(archive, dual=True)
    files, modes = builder.release_files(archive, COMMIT, VERSION, "x86_64")
    assert files == expected
    assert modes["native/KirOS.app/Contents/MacOS/KirOS"] == 0o755
    assert modes["native/KirOS.app/Contents/Info.plist"] == 0o644


def test_dual_native_release_refuses_kirOS_identity_mismatch(tmp_path, builder):
    archive = tmp_path / "runtime-dual-invalid.tar.gz"

    def corrupt_kiros_identity(files):
        path = "native/KirOS.app/Contents/Info.plist"
        metadata = plistlib.loads(files[path])
        metadata["CFBundleIdentifier"] = "de.example.foreign"
        files[path] = plistlib.dumps(metadata)
        manifest = json.loads(files["release.json"])
        manifest["files"][path] = hashlib.sha256(files[path]).hexdigest()
        files["release.json"] = json.dumps(manifest).encode()

    package(archive, dual=True, mutate=corrupt_kiros_identity)
    with pytest.raises(RuntimeError, match="Native kiros app identity differs"):
        builder.release_files(archive, COMMIT, VERSION, "x86_64")


def test_corrupt_member_is_refused_before_creation(tmp_path, builder):
    archive = tmp_path / "runtime.tar.gz"
    package(archive, mutate=lambda files: files.update({"installer/install.py": b"altered"}))
    with pytest.raises(RuntimeError, match="checksum"):
        builder.release_files(archive, COMMIT, VERSION, "x86_64")


@pytest.mark.parametrize(
    "commit,version,architecture",
    [
        ("b" * 40, VERSION, "x86_64"),
        (COMMIT, "0.8.0rc24", "x86_64"),
        (COMMIT, VERSION, "arm64"),
    ],
)
def test_wrong_source_version_or_cpu_is_refused(tmp_path, builder, commit, version, architecture):
    archive = tmp_path / "runtime.tar.gz"
    package(archive)
    with pytest.raises(RuntimeError, match="identity"):
        builder.release_files(archive, commit, version, architecture)


@pytest.mark.parametrize("kind", ["escape", "symlink", "duplicate", "extra", "directory"])
def test_unlisted_unsafe_or_duplicate_members_are_refused(tmp_path, builder, kind):
    archive = tmp_path / "runtime.tar.gz"
    name = {
        "escape": "KiraBridge/../escaped",
        "symlink": "KiraBridge/link",
        "duplicate": "KiraBridge/install.sh",
        "extra": "KiraBridge/unlisted",
        "directory": "KiraBridge/directory",
    }[kind]
    member = tarfile.TarInfo(name)
    member.mode = 0o644
    member.size = 1
    if kind == "symlink":
        member.type, member.linkname, member.size = tarfile.SYMTYPE, "/outside", 0
    elif kind == "directory":
        member.type, member.size = tarfile.DIRTYPE, 0
    package(archive, extra=member)
    with pytest.raises(RuntimeError, match="Unsafe|unsafe|Duplicate|inventory"):
        builder.release_files(archive, COMMIT, VERSION, "x86_64")
    assert not (tmp_path / "escaped").exists()


def test_existing_destination_preserved_without_running_tools(tmp_path, builder, monkeypatch):
    destination = tmp_path / "installer.app"
    destination.mkdir()
    keep = destination / "keep"
    keep.write_bytes(b"previous installer")
    monkeypatch.setattr(builder.subprocess, "check_output", lambda *a, **k: pytest.fail("tool ran"))
    with pytest.raises(RuntimeError, match="preserved"):
        builder.build(destination, tmp_path / "missing.tar.gz")
    assert keep.read_bytes() == b"previous installer"


def test_native_companion_metadata_must_match_signed_release(tmp_path, builder):
    archive = tmp_path / "runtime.tar.gz"

    def mutate(files):
        name = "native/KiraBridge.app/Contents/Info.plist"
        metadata = plistlib.loads(files[name])
        metadata["KiraBridgeSourceCommit"] = "b" * 40
        files[name] = plistlib.dumps(metadata)
        manifest = json.loads(files["release.json"])
        manifest["files"][name] = hashlib.sha256(files[name]).hexdigest()
        files["release.json"] = json.dumps(manifest).encode()

    package(archive, mutate=mutate)
    with pytest.raises(RuntimeError, match="Native app identity"):
        builder.release_files(archive, COMMIT, VERSION, "x86_64")


@pytest.fixture
def dmg(tmp_path, monkeypatch):
    """Exercise Python staging only. No compiler, signing, app or disk-image commands run."""
    root = Path(__file__).parents[1]
    spec = importlib.util.spec_from_file_location(
        "dmg_test", root / "scripts/build_installer_dmg.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    project = tomllib.loads((root / "pyproject.toml").read_text())["project"]
    monkeypatch.setitem(globals(), "VERSION", project["version"])
    monkeypatch.setattr(module.sys, "platform", "darwin")
    monkeypatch.setattr(module.platform, "machine", lambda: "x86_64")

    def output(args, **kwargs):
        if args[0] == "git" and args[-2:] == ["status", "--porcelain"]:
            return ""
        if args[0] == "git" and args[-2:] == ["rev-parse", "HEAD"]:
            return COMMIT
        if args[:2] == ["/usr/bin/lipo", "-archs"]:
            return "x86_64"
        pytest.fail(f"Unexpected tool: {args}")

    def run(args, **kwargs):
        if args[:2] == ["/usr/bin/xcrun", "swiftc"]:
            assert args[args.index("-target") + 1] == "x86_64-apple-macosx12.0"
            Path(args[-1]).write_bytes(b"fixture launcher")
        elif args[0] == "/usr/bin/codesign":
            pass
        elif args[1:] == ["--verify-package"] and Path(args[0]).name == "KiraBridgeInstaller":
            return SimpleNamespace(stdout='{"verified":true,"installation_performed":false}')
        elif args[0] == "/usr/bin/ditto":
            shutil.copytree(args[1], args[2])
        elif args[:2] == ["/usr/bin/hdiutil", "create"]:
            stage = Path(args[args.index("-srcfolder") + 1])
            shutil.copytree(stage, tmp_path / "volume", symlinks=True)
            Path(args[-1]).write_bytes(b"fixture disk image")
        elif args[:2] == ["/usr/bin/hdiutil", "verify"]:
            assert Path(args[-1]).read_bytes() == b"fixture disk image"
        else:
            pytest.fail(f"Unexpected tool: {args}")

    monkeypatch.setattr(module.subprocess, "check_output", output)
    monkeypatch.setattr(module.subprocess, "run", run)
    return module


def test_intel_dmg_contains_only_double_click_app_and_exact_runtime(tmp_path, dmg, capsys):
    archive = tmp_path / "KiraBridge-macos.tar.gz"
    expected = package(archive, dual=True, desktop=True)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    out = tmp_path / "Intel.dmg"
    dmg.main(["--double-click-intel", "--archive", str(archive), "--out", str(out)])
    result = json.loads(capsys.readouterr().out)
    assert result["runtime_archive_sha256"] == digest
    assert result["source_commit"] == COMMIT
    assert result["installation_performed"] is False
    assert result["architecture"] == "x86_64"
    assert Path(result["sha256_file"]).read_text() == result["sha256"] + "  Intel.dmg\n"
    volume = tmp_path / "volume"
    app = volume / "KiraBridge installieren.app"
    assert list(volume.iterdir()) == [app]
    resources = app / "Contents/Resources"
    runtime = resources / "Runtime"
    assert {
        p.relative_to(runtime).as_posix(): p.read_bytes() for p in runtime.rglob("*") if p.is_file()
    } == expected
    assert not list(resources.rglob("*.tar.gz"))
    command = resources / "KiraBridge-Installieren.command"
    assert command.stat().st_mode & 0o111
    assert 'sh "$resources/Runtime/install.sh"' in command.read_text()
    assert "--bridge-only" in command.read_text()
    envelope = json.loads((resources / "installer-package.json").read_bytes())
    assert envelope["runtime_archive_sha256"] == digest
    assert envelope["files"] == {
        **{"Runtime/" + key: hashlib.sha256(data).hexdigest() for key, data in expected.items()},
        command.name: hashlib.sha256(command.read_bytes()).hexdigest(),
    }


def test_original_drag_dmg_preserves_applications_link(tmp_path, builder, dmg):
    archive = tmp_path / "legacy.tar.gz"
    package(archive)
    app = tmp_path / "legacy.app"
    builder.build(app, archive)
    dmg.main(["--app", str(app), "--out", str(tmp_path / "legacy.dmg")])
    volume = tmp_path / "volume"
    assert (volume / "Applications").readlink() == Path("/Applications")
    assert (volume / "KiraBridge.app/Contents/Info.plist").is_file()


@pytest.mark.parametrize("dual,desktop", [(False, True), (True, False)])
def test_intel_dmg_refuses_legacy_or_incomplete_manifest(tmp_path, dmg, dual, desktop):
    archive = tmp_path / "KiraBridge-macos.tar.gz"
    package(archive, dual=dual, desktop=desktop)
    with pytest.raises(RuntimeError, match="current Intel"):
        dmg.build(tmp_path / "reject.dmg", archive=archive)
    assert not (tmp_path / "volume").exists()


def test_intel_dmg_refuses_other_cpu(tmp_path, dmg, monkeypatch):
    monkeypatch.setattr(dmg.platform, "machine", lambda: "arm64")
    with pytest.raises(RuntimeError, match="x86_64"):
        dmg.build(tmp_path / "reject.dmg", archive=tmp_path / "archive")


def test_intel_dmg_refuses_oversized_runtime_member_before_extraction(tmp_path, dmg, monkeypatch):
    archive = tmp_path / "KiraBridge-macos.tar.gz"
    archive.write_bytes(b"fixture")
    member = tarfile.TarInfo("KiraBridge/payload/too-large")
    member.size = 64 * 1024 * 1024 + 1
    monkeypatch.setattr(tarfile, "open", lambda *args: nullcontext([member]))
    with pytest.raises(RuntimeError, match="Unsafe release archive member"):
        dmg.build(tmp_path / "reject.dmg", archive=archive)
    assert not (tmp_path / "volume").exists()


@pytest.mark.parametrize("suffix", [".dmg", ".dmg.sha256"])
def test_intel_dmg_preserves_existing_artifacts(tmp_path, dmg, suffix):
    previous = tmp_path / ("intel" + suffix)
    previous.write_bytes(b"previous")
    with pytest.raises(RuntimeError, match="preserved"):
        dmg.build(tmp_path / "intel.dmg", archive=tmp_path / "unused")
    assert previous.read_bytes() == b"previous"


@pytest.mark.parametrize(
    "args",
    [
        ["--double-click-intel"],
        ["--archive", "release"],
        ["--app", "legacy", "--archive", "release"],
        ["--app", "legacy", "--double-click-intel", "--archive", "release"],
        ["--double-click-intel", "--archive", "release", "--private-cpu", "x86_64"],
    ],
)
def test_dmg_source_is_unambiguous(tmp_path, dmg, args):
    with pytest.raises(SystemExit) as exc:
        dmg.main([*args, "--out", str(tmp_path / "invalid.dmg")])
    assert exc.value.code == 2
