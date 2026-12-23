"""Build a signed native installer launcher around the exact existing macOS release.

The embedded release still uses installer/install.py, including its visibility,
backup, idle, integrity and rollback gates. This builder never installs anything.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import plistlib
import re
import stat
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]


def release_files(archive: Path, commit: str, version: str, architecture: str):
    """Validate all archive paths and hashes before creating the destination app."""
    if archive.is_symlink() or not archive.is_file():
        raise RuntimeError("A regular exact release archive is required")
    files, modes, total = {}, {}, 0
    with tarfile.open(archive, "r:gz") as source:
        for member in source:
            path = PurePosixPath(member.name)
            if (
                not member.isfile()
                or str(path) != member.name
                or path.is_absolute()
                or len(path.parts) < 2
                or path.parts[0] != "KiraBridge"
                or any(part in {".", ".."} for part in path.parts)
                or member.size > 64 * 1024 * 1024
                or len(files) >= 20000
            ):
                raise RuntimeError("Unsafe release archive member")
            name = str(PurePosixPath(*path.parts[1:]))
            if name in files or member.mode not in {0o644, 0o755}:
                raise RuntimeError("Duplicate or unsafe release archive member")
            total += member.size
            if total > 256 * 1024 * 1024:
                raise RuntimeError("Release archive exceeds installer limits")
            with source.extractfile(member) as handle:
                files[name] = handle.read(member.size + 1)
            if len(files[name]) != member.size:
                raise RuntimeError("Incomplete release member")
            modes[name] = member.mode
    manifest = json.loads(files.get("release.json", b"{}"))
    if (
        manifest.get("source_commit") != commit
        or manifest.get("commit") != commit
        or manifest.get("version") != version
        or manifest.get("platforms") != ["Darwin-" + architecture]
        or manifest.get("native_app_required") is not True
        or not isinstance(manifest.get("files"), dict)
        or set(files) != set(manifest["files"]) | {"release.json"}
    ):
        raise RuntimeError("Release identity or complete file inventory differs")
    for name, expected in manifest["files"].items():
        if (
            not isinstance(expected, str)
            or not re.fullmatch(r"[a-f0-9]{64}", expected)
            or hashlib.sha256(files[name]).hexdigest() != expected
        ):
            raise RuntimeError("Release member checksum differs: " + name)
    native = manifest.get("native_app", {})
    binary = "native/KiraBridge.app/Contents/MacOS/KiraBridge"
    metadata = plistlib.loads(files.get("native/KiraBridge.app/Contents/Info.plist", b""))
    if (
        native.get("source_commit") != commit
        or native.get("architecture") != architecture
        or hashlib.sha256(files.get(binary, b"")).hexdigest() != native.get("binary_sha256")
        or modes.get(binary) != 0o755
        or metadata.get("KiraBridgeSourceCommit") != commit
        or metadata.get("KiraBridgeVersion") != version
        or metadata.get("CFBundleExecutable") != "KiraBridge"
        or metadata.get("CFBundleIdentifier") != "de.netzwerkpunkt.kirabridge"
    ):
        raise RuntimeError("Native app identity differs")
    native_apps = manifest.get("native_apps")
    if manifest.get("native_apps_required") or native_apps is not None:
        expected = {
            "kirabridge": ("native/KiraBridge.app", "de.netzwerkpunkt.kirabridge", "KiraBridge"),
            "kiros": ("native/KirOS.app", "de.netzwerkpunkt.kiros", "KirOS"),
        }
        if (
            manifest.get("native_apps_required") is not True
            or not isinstance(native_apps, dict)
            or set(native_apps) != set(expected)
        ):
            raise RuntimeError("Native app set identity differs")
        primary = native_apps["kirabridge"]
        if primary != {
            **native,
            "bundle_id": expected["kirabridge"][1],
            "executable": expected["kirabridge"][2],
        }:
            raise RuntimeError("Primary native app set descriptor differs")
        native_files = {name for name in files if name.startswith("native/")}
        native_modes = manifest.get("file_modes")
        if (
            not isinstance(native_modes, dict)
            or set(native_modes) != native_files
            or any(modes.get(name) != native_modes.get(name) for name in native_files)
        ):
            raise RuntimeError("Native app file modes differ")
        for app_id, (app_path, bundle_id, executable) in expected.items():
            descriptor = native_apps[app_id]
            prefix = app_path + "/"
            binary = prefix + "Contents/MacOS/" + executable
            info_path = prefix + "Contents/Info.plist"
            required = {
                binary,
                info_path,
                prefix + "Contents/_CodeSignature/CodeResources",
            }
            app_entries = {name for name in native_files if name.startswith(prefix)}
            metadata = plistlib.loads(files[info_path]) if info_path in files else {}
            required_descriptor_keys = {
                "schema",
                "path",
                "bundle_id",
                "executable",
                "source_commit",
                "binary_sha256",
                "signing",
                "architecture",
            }
            if app_id == "kirabridge":
                required_descriptor_keys.add("protocol")
            if (
                not isinstance(descriptor, dict)
                or set(descriptor) != required_descriptor_keys
                or descriptor.get("schema") != "kirabridge.native-app.v1"
                or descriptor.get("path") != app_path
                or descriptor.get("bundle_id") != bundle_id
                or descriptor.get("executable") != executable
                or descriptor.get("source_commit") != commit
                or descriptor.get("signing") != "ad-hoc"
                or descriptor.get("architecture") != architecture
                or not isinstance(descriptor.get("binary_sha256"), str)
                or hashlib.sha256(files.get(binary, b"")).hexdigest()
                != descriptor.get("binary_sha256")
                or modes.get(binary) != 0o755
                or not required.issubset(app_entries)
                or metadata.get("CFBundleIdentifier") != bundle_id
                or metadata.get("CFBundleExecutable") != executable
                or metadata.get("KiraBridgeSourceCommit") != commit
                or metadata.get("KiraBridgeVersion") != version
            ):
                raise RuntimeError(f"Native {app_id} app identity differs")
            if app_id == "kirabridge" and (
                descriptor.get("protocol") != 1 or metadata.get("KiraBridgeSystemProtocol") != 1
            ):
                raise RuntimeError("Native KiraBridge protocol identity differs")
            if app_id == "kiros" and any(
                key in metadata
                for key in (
                    "KiraBridgeSystemProtocol",
                    "KiraBridgeKeyboardProtocol",
                    "KiraBridgeMouseProtocol",
                    "KiraBridgeFamilyWindowProtocol",
                )
            ):
                raise RuntimeError("Standalone KirOS carries KiraBridge-only protocols")
        if any(
            not any(name.startswith(path + "/") for path, _, _ in expected.values())
            for name in native_files
        ):
            raise RuntimeError("Native app set has an undeclared bundle")
    for name in ("installer/install.py", "installer/visible_terminal.py", "install.sh"):
        if name not in files:
            raise RuntimeError("Existing installer is missing")
    return files, modes


def build(destination: Path, archive: Path, private_cpu=None):
    if destination.is_symlink() or destination.exists():
        raise RuntimeError("Use a new installer app destination; existing artifacts are preserved")
    if sys.platform != "darwin" or platform.machine() not in {"x86_64", "arm64"}:
        raise RuntimeError("Build this installer on its target macOS architecture")
    if subprocess.check_output(["git", "-C", str(ROOT), "status", "--porcelain"], text=True):
        raise RuntimeError("Commit all source changes before building the installer")
    commit = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True
    ).strip()
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    if not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise RuntimeError("Invalid exact source commit")
    packager = commit
    cpu = private_cpu or platform.machine()
    if private_cpu:
        commit = "0e2046e00f874ce5306db0dc7babbecf3dc5521c"
        approved = {
            "x86_64": "9df96aa70f8cf1a1e3836c6c405a083642986df62a06b460c36ef2afbc5d4daf",
            "arm64": "563b8df76cf184cd96c63c79b1b190983f0e5a0014eaf5ef5f11cd98ed539a1b",
        }
        if hashlib.sha256(archive.read_bytes()).hexdigest() != approved[cpu]:
            raise RuntimeError("Unexpected private input archive")
    files, modes = release_files(archive, commit, version, cpu)
    if private_cpu:
        # Keep the verified app, service and library bytes. Only installer code changes.
        release = json.loads(files["release.json"])
        release["installer_source_commit"] = packager
        for key in ("installer/install.py", "installer/desktop.py"):
            files[key] = (ROOT / key).read_bytes()
            release["files"][key] = hashlib.sha256(files[key]).hexdigest()
        files["release.json"] = (json.dumps(release, indent=2) + "\n").encode()
    resources = destination / "Contents/Resources"
    runtime = resources / "Runtime"
    runtime.mkdir(parents=True)
    for name, data in files.items():
        target = runtime / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        target.chmod(modes[name])
    command = resources / "KiraBridge-Installieren.command"
    command.write_bytes((ROOT / "integrations/installer/install.command").read_bytes())
    command.chmod(0o755)
    envelope = {
        "schema": "kirabridge.installer-app.v1",
        "source_commit": commit,
        "version": version,
        "architecture": cpu,
        "installer_source_commit": packager,
        "runtime_archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "files": {
            **{"Runtime/" + name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
            command.name: hashlib.sha256(command.read_bytes()).hexdigest(),
        },
    }
    receipt = resources / "installer-package.json"
    receipt.write_text(json.dumps(envelope, indent=2, sort_keys=True) + "\n")
    numeric = re.fullmatch(r"(\d+\.\d+\.\d+)(?:(?:a|b|rc)\d+)?", version)
    if not numeric:
        raise RuntimeError("Invalid package version")
    (destination / "Contents/Info.plist").write_bytes(
        plistlib.dumps(
            {
                "CFBundleExecutable": "KiraBridgeInstaller",
                "CFBundleIdentifier": "de.netzwerkpunkt.kirabridge.installer",
                "CFBundleName": "KiraBridge installieren",
                "CFBundleDisplayName": "KiraBridge installieren",
                "CFBundlePackageType": "APPL",
                "CFBundleVersion": "1",
                "CFBundleShortVersionString": numeric.group(1),
                "NSHighResolutionCapable": True,
                "LSMinimumSystemVersion": "12.0",
                "KiraBridgeVersion": version,
                "KiraBridgeSourceCommit": commit,
                "KiraBridgeInstallerCommit": packager,
                "KiraBridgePackageSHA256": hashlib.sha256(receipt.read_bytes()).hexdigest(),
            }
        )
    )
    binary = destination / "Contents/MacOS/KiraBridgeInstaller"
    binary.parent.mkdir()
    subprocess.run(
        [
            "/usr/bin/xcrun",
            "swiftc",
            "-swift-version",
            "5",
            "-O",
            "-target",
            cpu + "-apple-macosx12.0",
            "-framework",
            "Cocoa",
            "-framework",
            "CryptoKit",
            str(ROOT / "integrations/installer/main.swift"),
            "-o",
            str(binary),
        ],
        check=True,
        timeout=120,
    )
    binary.chmod(0o755)
    for member in destination.rglob("*"):
        if member.is_symlink():
            raise RuntimeError("Installer app symlink refused")
        if member.is_dir():
            member.chmod(0o755)
        elif member.is_file():
            member.chmod(0o755 if stat.S_IMODE(member.stat().st_mode) & 0o111 else 0o644)
    subprocess.run(
        [
            "/usr/bin/codesign",
            "--force",
            "--sign",
            "-",
            str(destination),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    subprocess.run(
        [
            "/usr/bin/codesign",
            "--verify",
            "--deep",
            "--strict",
            str(destination),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    for executable in [binary, *runtime.glob("native/*.app/Contents/MacOS/*")]:
        actual = subprocess.check_output(["/usr/bin/lipo", "-archs", executable], text=True)
        if actual.split() != [cpu]:
            raise RuntimeError("CPU mismatch: " + executable.name)
    if cpu != platform.machine():
        for name, digest in envelope["files"].items():
            if hashlib.sha256((resources / name).read_bytes()).hexdigest() != digest:
                raise RuntimeError("Resource mismatch: " + name)
        return {"architecture": cpu, "static_checks": True, "native_check": "pending"}
    verified = subprocess.run(
        [str(binary), "--verify-package"], check=True, capture_output=True, text=True, timeout=30
    )
    return json.loads(verified.stdout)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New .app destination")
    parser.add_argument("--archive", type=Path, required=True, help="Exact KiraBridge-macos.tar.gz")
    parser.add_argument("--private-cpu", choices=("arm64", "x86_64"))
    args = parser.parse_args()
    print(
        json.dumps(build(args.out.absolute(), args.archive.absolute(), args.private_cpu), indent=2)
    )
