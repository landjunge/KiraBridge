"""Package a drag-to-Applications DMG or a self-contained double-click Intel installer.

--app preserves the conventional KiraBridge.app and Applications link.
--double-click-intel --archive builds KiraBridge installieren.app directly from
the exact local release. Both use the existing, manifest-verified installer
(installer/install.py: visible Terminal, backup, idle and integrity gates, rollback,
preserved configuration/credentials/data). This script builds a disk image only:
it never installs, publishes, notarizes or touches running services.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VOLUME = "KiraBridge"
IDENTIFIER = "de.netzwerkpunkt.kirabridge.installer"
INTEL_APP = "KiraBridge installieren.app"


def verify_source_app(app: Path, commit: str, *, receipt: dict | None = None) -> dict:
    """Refuse anything but a complete, ad-hoc-signed installer app built from `commit`."""
    if app.is_symlink() or not app.is_dir() or app.suffix != ".app":
        raise RuntimeError("A regular installer .app built by build_installer_app.py is required")
    for member in app.rglob("*"):
        if member.is_symlink():
            raise RuntimeError("Installer app symlink refused")
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    if (
        info.get("CFBundleIdentifier") != IDENTIFIER
        or info.get("KiraBridgeSourceCommit") != commit
        or not re.fullmatch(r"[a-f0-9]{40}", commit)
    ):
        raise RuntimeError("Installer app is not built from the current source commit")
    if receipt is None:
        binary = app / "Contents/MacOS/KiraBridgeInstaller"
        # Verifies the signature and every packaged file hash; installs nothing.
        result = subprocess.run(
            [str(binary), "--verify-package"],
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
        receipt = json.loads(result.stdout)
    if receipt.get("verified") is not True or receipt.get("installation_performed") is not False:
        raise RuntimeError("Installer app verification failed")
    return info


def stage_intel(stage: Path, archive: Path, commit: str) -> tuple[dict, str]:
    """Keep the original tarball outside the volume. Sign only the unpacked runtime."""
    if platform.machine() != "x86_64":
        raise RuntimeError("Build and verify the Intel installer on x86_64 macOS")
    if archive.is_symlink() or not archive.is_file():
        raise RuntimeError("A regular exact release archive is required")
    # The app builder reads the archive twice (inventory, then SHA-256). Give it
    # a private snapshot so both reads describe the same input.
    snapshot = stage.parent / "KiraBridge-macos.tar.gz"
    with archive.open("rb") as source, snapshot.open("xb") as target:
        shutil.copyfileobj(source, target)
    with archive.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    spec = importlib.util.spec_from_file_location(
        "kirabridge_installer_app", Path(__file__).with_name("build_installer_app.py")
    )
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    app = stage / INTEL_APP
    receipt = builder.build(app, snapshot)
    info = verify_source_app(app, commit, receipt=receipt)
    resources = app / "Contents/Resources"
    package = json.loads((resources / "installer-package.json").read_bytes())
    release = json.loads((resources / "Runtime/release.json").read_bytes())
    # The general-purpose app builder also accepts older single-app releases.
    # Require the current dual-app manifest and the local desktop install path here.
    wheel = release.get("wheel")
    if (
        info.get("KiraBridgeInstallerCommit") != commit
        or package.get("installer_source_commit") != commit
        or package.get("architecture") != "x86_64"
        or package.get("runtime_archive_sha256") != digest
        or release.get("native_apps_required") is not True
        or not isinstance(wheel, str)
        or not wheel.endswith(".whl")
        or not {wheel, "installer/desktop.py", "installer/presentation.py", "payload/uv.lock"}
        <= release["files"].keys()
    ):
        raise RuntimeError("Expected the exact current Intel desktop release")
    return info, digest


def build(destination: Path, app: Path | None = None, *, archive: Path | None = None) -> dict:
    if sys.platform != "darwin":
        raise RuntimeError("Build the DMG on macOS")
    if (app is None) == (archive is None):
        raise RuntimeError("Choose exactly one installer app or Intel release archive")
    if destination.suffix != ".dmg" or destination.is_symlink() or destination.exists():
        raise RuntimeError("Use a new .dmg destination; existing artifacts are preserved")
    sums = destination.with_name(destination.name + ".sha256")
    if sums.is_symlink() or sums.exists():
        raise RuntimeError("Checksum file already exists; existing artifacts are preserved")
    if subprocess.check_output(["git", "-C", str(ROOT), "status", "--porcelain"], text=True):
        raise RuntimeError("Commit all source changes before building the DMG")
    commit = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True
    ).strip()
    if app is not None:
        info = verify_source_app(app, commit)
    details = {}
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="kirabridge-dmg-") as scratch:
        stage = Path(scratch) / VOLUME
        stage.mkdir(mode=0o755)
        if archive is not None:
            info, sha = stage_intel(stage, archive, commit)
            details = {
                "mode": "double-click-intel",
                "app": INTEL_APP,
                "architecture": "x86_64",
                "runtime_archive_sha256": sha,
            }
        else:
            # ditto keeps the ad-hoc signature, modes and bundle layout byte-exact.
            copy = stage / "KiraBridge.app"
            subprocess.run(["/usr/bin/ditto", str(app), str(copy)], check=True, timeout=120)
            (stage / "Applications").symlink_to("/Applications")
            verify_source_app(copy, commit)
        subprocess.run(
            [
                "/usr/bin/hdiutil",
                "create",
                "-volname",
                VOLUME,
                "-srcfolder",
                str(stage),
                "-fs",
                "HFS+",
                "-format",
                "UDZO",
                str(destination),
            ],
            check=True,
            capture_output=True,
            timeout=300,
        )
    subprocess.run(
        ["/usr/bin/hdiutil", "verify", str(destination)],
        check=True,
        capture_output=True,
        timeout=120,
    )
    digest = hashlib.sha256(destination.read_bytes()).hexdigest()
    with sums.open("x") as handle:  # exclusive create; never overwrites
        handle.write(digest + "  " + destination.name + "\n")
    return {
        **details,
        "dmg": str(destination),
        "sha256": digest,
        "sha256_file": str(sums),
        "version": info["KiraBridgeVersion"],
        "source_commit": commit,
        "app_signing": "ad-hoc",
        "dmg_signed": False,
        "notarized": False,
        "installation_performed": False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--app", type=Path, help="Installer .app from build_installer_app.py")
    mode.add_argument(
        "--double-click-intel", action="store_true", help="Build a standalone Intel installer"
    )
    parser.add_argument("--archive", type=Path, help="Exact local KiraBridge-macos.tar.gz")
    parser.add_argument("--out", type=Path, required=True, help="New .dmg destination")
    args = parser.parse_args(argv)
    if args.double_click_intel != (args.archive is not None):
        parser.error("--double-click-intel and --archive must be used together")
    result = build(
        args.out.absolute(),
        args.app.absolute() if args.app else None,
        archive=args.archive.absolute() if args.archive else None,
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
