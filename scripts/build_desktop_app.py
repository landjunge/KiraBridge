"""Build the local macOS companion window; configuration and credentials remain private."""

import argparse
import hashlib
import os
import platform
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

# Bundle members of the reused Agent Authority product header: the pinned shared manifest
# plus one dark 256 px icon per family product, copied verbatim from the console assets.
def _family_endpoint() -> dict[str, str]:
    origin = os.environ.get("KB_FAMILY_PORTAL_ORIGIN")
    if not origin:
        return {}
    if not re.fullmatch(r"https://[a-zA-Z0-9][a-zA-Z0-9.-]*(?::[0-9]{1,5})?", origin):
        raise ValueError("Invalid Family portal origin")
    return {"FamilyPortalOrigin": origin}


PRODUCT_HEADER_ASSETS = (
    "networkpunkt-appbar-assets.json",
    "np-appbar-kirabridge-dark-256.png",
    "np-appbar-threaddesk-dark-256.png",
    "np-appbar-4allpass-dark-256.png",
    "np-appbar-tollgate-dark-256.png",
    "np-appbar-agent-authority-dark-256.png",
)


def macos_cpu():
    cpu = os.environ.get("KB_MACOS_TARGET", platform.machine())
    if cpu not in {"x86_64", "arm64"}:
        raise ValueError("Unsupported macOS target")
    return cpu


def _release_source(root):
    if subprocess.check_output(["git", "-C", str(root), "status", "--porcelain"], text=True):
        raise RuntimeError("Commit all source changes before building the companion")
    commit = subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "HEAD"], text=True
    ).strip()
    version = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    numeric_version = re.fullmatch(r"(\d+\.\d+\.\d+)(?:(?:a|b|rc)\d+)?", version)
    if not numeric_version or not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise RuntimeError("Cannot identify companion source version")
    return commit, version, numeric_version.group(1)


def _build_pty_child(pty, child, clang):
    subprocess.run(
        [*clang, str(pty / "FamilyPTYChild.c"), "-o", str(child)], check=True, timeout=60
    )


def _sign(bundle):
    subprocess.run(
        ["/usr/bin/codesign", "--force", "--sign", "-", str(bundle)],
        check=True,
        capture_output=True,
        timeout=30,
    )


def _staged_destination(destination):
    path = Path(destination).absolute()
    roots = (Path("/Applications"), Path.home() / "Applications")
    if any(path.resolve().is_relative_to(root.resolve()) for root in roots):
        raise RuntimeError("Stage outside Applications; only the installer publishes an app")
    return path


def build(destination=None, *, kiros_destination=None):
    if sys.platform != "darwin":
        raise RuntimeError("The native companion is for macOS; other systems use the browser")
    root = Path(__file__).resolve().parents[1]
    if destination is None:
        raise RuntimeError(
            "Use an explicit private staging destination; install only via the installer"
        )
    bundle = _staged_destination(destination)
    if bundle.is_symlink() or bundle.exists():
        raise RuntimeError("Use a new app destination; existing installations are preserved")
    kiros = _staged_destination(kiros_destination) if kiros_destination else None
    if kiros is not None and (
        kiros.is_symlink()
        or kiros.exists()
        or kiros.resolve() == bundle.resolve()
        or kiros.resolve().is_relative_to(bundle.resolve())
        or bundle.resolve().is_relative_to(kiros.resolve())
    ):
        raise RuntimeError("KiraBridge and KirOS require separate new app destinations")
    commit, version, display_version = _release_source(root)
    source = root / "integrations/desktop/main.swift"
    native_sources = [
        source,
        root / "integrations/desktop/DesktopConsoleBootstrap.swift",
        root / "integrations/desktop/FamilyShell.swift",
        root / "integrations/desktop/FamilyHeaderIdentity.swift",
        root / "integrations/desktop/FamilyHeaderNotice.swift",
        root / "integrations/desktop/FamilyProductStatus.swift",
        root / "integrations/desktop/FamilyServiceControls.swift",
        root / "integrations/desktop/FamilyProductNavigation.swift",
        root / "integrations/desktop/FamilyWindowToolbar.swift",
        root / "integrations/desktop/FamilyActionBar.swift",
        root / "integrations/desktop/FamilyStatusBar.swift",
        root / "integrations/desktop/FamilyVersionLabel.swift",
        root / "integrations/desktop/FamilySyncActivity.swift",
        root / "integrations/desktop/FamilyIconInstaller.swift",
        root / "integrations/desktop/FamilyViewSupport.swift",
        root / "integrations/desktop/ProtocolExport.swift",
        root / "integrations/desktop/FamilyCollectionBar.swift",
        root / "integrations/desktop/FamilyTerminal.swift",
        root / "integrations/desktop/KirOSTerminalSocket.swift",
        root / "integrations/desktop/FamilyAccount.swift",
        root / "integrations/desktop/FamilyInstalledKirOS.swift",
        root / "integrations/desktop/FamilyKirOSLaunchAuthority.swift",
        root / "integrations/desktop/KirOSWorkspaceModel.swift",
        root / "integrations/desktop/KirOSWorkspace.swift",
        root / "integrations/desktop/FamilyComponents.swift",
        root / "integrations/desktop/FamilyWindowMagnet.swift",
        root / "integrations/desktop/FamilyData.swift",
        root / "integrations/desktop/ThreadDeskFamilyView.swift",
        root / "integrations/desktop/FamilySidebar.swift",
        root / "integrations/desktop/FamilyShowbox.swift",
        root / "integrations/desktop/FamilyCenter.swift",
        root / "integrations/desktop/FamilyInspector.swift",
        root / "integrations/desktop/KirOSResultsView.swift",
        root / "integrations/desktop/FamilySwitchLogic.swift",
        root / "integrations/desktop/SystemBridge.swift",
        root / "integrations/desktop/SystemControl.swift",
        root / "integrations/desktop/SystemServices.swift",
        root / "integrations/desktop/SystemKeyboard.swift",
        root / "integrations/desktop/SystemShortcuts.swift",
        root / "integrations/desktop/SystemSpecialKeys.swift",
        root / "integrations/desktop/SystemMouse.swift",
        root / "integrations/desktop/FamilyWindowBroker.swift",
        root / "integrations/desktop/FamilyWindowNative.swift",
        root / "integrations/desktop/FamilyConfiguration.swift",
        root / "integrations/desktop/TollGateFamily.swift",
    ]
    binary = bundle / "Contents/MacOS/KiraBridge"
    binary.parent.mkdir(parents=True, exist_ok=True)
    pty = root / "integrations/desktop/pty"
    child = binary.parent / "FamilyPTYChild"
    clang = ["/usr/bin/xcrun", "clang", "-arch", macos_cpu(), "-mmacosx-version-min=12.0"]
    _build_pty_child(pty, child, clang)
    with tempfile.TemporaryDirectory(prefix="kirabridge-pty-") as build_dir:
        pty_object = Path(build_dir) / "FamilyOwnedPTY.o"
        subprocess.run(
            [*clang, "-c", str(pty / "FamilyOwnedPTY.c"), "-o", str(pty_object)],
            check=True,
            timeout=60,
        )
        subprocess.run(
            [
                "/usr/bin/xcrun",
                "swiftc",
                "-swift-version",
                "5",
                "-D",
                "FAMILY_WINDOW_BROKER",
                "-target",
                f"{macos_cpu()}-apple-macosx12.0",
                "-O",
                "-whole-module-optimization",
                "-import-objc-header",
                str(pty / "FamilyOwnedPTY.h"),
                "-framework",
                "Cocoa",
                "-framework",
                "WebKit",
                "-framework",
                "Quartz",
                "-framework",
                "ScreenCaptureKit",
                "-framework",
                "UserNotifications",
                "-framework",
                "ImageIO",
                "-framework",
                "UniformTypeIdentifiers",
                "-framework",
                "ApplicationServices",
                "-framework",
                "CryptoKit",
                "-framework",
                "SystemConfiguration",
                "-framework",
                "Security",
                "-framework",
                "CoreAudio",
                "-framework",
                "IOKit",
                *map(str, native_sources),
                str(pty_object),
                "-o",
                str(binary),
            ],
            check=True,
            # Hosted macOS runners regularly need more than 180 s for this -O build.
            timeout=1800,
        )
    binary.chmod(0o755)
    # Bundle the Dock icon: the approved dark design icon resized to ~0.89 on a transparent
    # margin so it matches the other family tools (design package bytes stay unchanged).
    # Verify against the pinned checksum so a stray file is never signed in.
    icon_bytes = _dock_icon(root)
    resources = bundle / "Contents" / "Resources"
    resources.mkdir(parents=True, exist_ok=True)
    shutil.copytree(pty / "web", resources / "FamilyTerminal")
    (resources / "KiraBridge.icns").write_bytes(icon_bytes)
    # The reused family header resolves its five product icons through the pinned shared
    # manifest, exactly where Agent Authority's productHeaderResourceURL looks for them.
    console_assets = root / "src/kirabridge/console_assets"
    product_header = resources / "ProductHeader"
    product_header.mkdir(parents=True, exist_ok=True)
    for name in PRODUCT_HEADER_ASSETS:
        (product_header / name).write_bytes((console_assets / name).read_bytes())
    # AppKit's NSImage file loader needs a raster representation of the original SVG.
    subprocess.run(
        [
            "/usr/bin/sips",
            "-s",
            "format",
            "png",
            "-z",
            "256",
            "256",
            str(root / "assets/readme/normalized/KirOS-small.svg"),
            "--out",
            str(product_header / "KirOS.png"),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    (bundle / "Contents/Info.plist").write_bytes(
        plistlib.dumps(
            {
                "CFBundleExecutable": "KiraBridge",
                **_family_endpoint(),
                "CFBundleIdentifier": "de.netzwerkpunkt.kirabridge",
                "CFBundleName": "KiraBridge",
                "CFBundleDisplayName": "KiraBridge",
                # Build 4 is installed; a lower build number would look like a downgrade.
                "CFBundleVersion": "6",
                "CFBundleShortVersionString": display_version,
                "CFBundleGetInfoString": f"KiraBridge {version} ({commit[:12]})",
                "CFBundleIconFile": "KiraBridge",
                "KiraBridgeVersion": version,
                "KiraBridgeSourceCommit": commit,
                "KiraBridgeCompanionSourceSHA256": hashlib.sha256(
                    b"".join(
                        path.name.encode() + b"\0" + path.read_bytes()
                        for path in [
                            *native_sources,
                            pty / "FamilyOwnedPTY.c",
                            pty / "FamilyOwnedPTY.h",
                            pty / "FamilyPTYChild.c",
                        ]
                    )
                ).hexdigest(),
                "KiraBridgeSystemProtocol": 1,
                "KiraBridgeKeyboardProtocol": 1,
                "KiraBridgeMouseProtocol": 1,
                "KiraBridgeFamilyWindowProtocol": 1,
                "CFBundlePackageType": "APPL",
                "NSHighResolutionCapable": True,
                "LSMinimumSystemVersion": "12.0",
            }
        )
    )
    _sign(child)
    _sign(bundle)
    # A private build directory may use umask077. The runtime manifest still
    # needs deterministic signed app member modes on every operator machine.
    for member in bundle.rglob("*"):
        if member.is_symlink():
            raise RuntimeError("Unexpected symlink in the generated companion")
        if member.is_file():
            member.chmod(0o755 if member in {binary, child} else 0o644)
    subprocess.run(
        ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(bundle)],
        check=True,
        capture_output=True,
        timeout=30,
    )
    if kiros is not None:
        build_kiros_bundle(kiros, bundle)
    return str(bundle)


def build_kiros_bundle(destination, companion):
    """Package the same compiled workspace with its own macOS app identity."""
    contents = destination / "Contents"
    source = companion / "Contents"
    destination.mkdir(parents=True, exist_ok=False)
    (contents / "MacOS").mkdir(parents=True)
    shutil.copy2(source / "MacOS/KiraBridge", contents / "MacOS/KirOS")
    shutil.copy2(source / "MacOS/FamilyPTYChild", contents / "MacOS/FamilyPTYChild")
    resources = contents / "Resources"
    shutil.copytree(
        source / "Resources", resources, ignore=shutil.ignore_patterns("KiraBridge.icns")
    )
    # The full-bleed header artwork must never be used for the padded Dock icon.
    dock = Path(__file__).resolve().parents[1] / "assets/dock/KirOS-dock.icns"
    shutil.copyfile(dock, resources / "KirOS.icns")
    info = plistlib.loads((source / "Info.plist").read_bytes())
    for key in (
        "KiraBridgeSystemProtocol",
        "KiraBridgeKeyboardProtocol",
        "KiraBridgeMouseProtocol",
        "KiraBridgeFamilyWindowProtocol",
    ):
        info.pop(key, None)
    info.update(
        CFBundleExecutable="KirOS",
        CFBundleIdentifier="de.netzwerkpunkt.kiros",
        CFBundleName="KirOS",
        CFBundleDisplayName="KirOS",
        CFBundleIconFile="KirOS",
        CFBundleGetInfoString=f"KirOS Desktop ({info['KiraBridgeSourceCommit'][:12]})",
    )
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    subprocess.run(
        ["/usr/bin/codesign", "--force", "--sign", "-", str(destination)],
        check=True,
        capture_output=True,
        timeout=30,
    )
    executables = {
        contents / "MacOS/KirOS",
        contents / "MacOS/FamilyPTYChild",
    }
    for member in destination.rglob("*"):
        if member.is_symlink():
            raise RuntimeError("Unexpected symlink in the generated KirOS app")
        if member.is_file():
            member.chmod(0o755 if member in executables else 0o644)
    subprocess.run(
        ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(destination)],
        check=True,
        capture_output=True,
        timeout=30,
    )


TAURI_PRODUCT_INPUTS = (
    "integrations/desktop/DesktopConsoleBootstrap.swift",
    "integrations/desktop/FamilyShowboxPolicy.swift",
    "integrations/desktop/FamilyConfiguration.swift",
    "integrations/desktop/FamilyViewSupport.swift",
    "integrations/desktop/ProtocolExport.swift",
    "integrations/desktop/FamilyComponents.swift",
    "integrations/desktop/FamilyCollectionBar.swift",
    "integrations/desktop/ThreadDeskFamilyView.swift",
    "integrations/desktop/KirOSWorkspaceModel.swift",
    "integrations/desktop/KirOSWorkspace.swift",
    "integrations/desktop/KirOSResultsView.swift",
    "integrations/desktop/FamilyKirOSLaunchAuthority.swift",
    "integrations/desktop/FamilyAccount.swift",
    "integrations/desktop/FamilyInstalledKirOS.swift",
    "integrations/desktop/FamilyTerminal.swift",
    "integrations/desktop/KirOSTerminalSocket.swift",
    "integrations/desktop/FamilySwitchLogic.swift",
    "integrations/desktop/FamilyWindowBroker.swift",
    "integrations/desktop/FamilyWindowNative.swift",
    "integrations/desktop/TollGateFamily.swift",
    "integrations/desktop/SystemBridge.swift",
    "integrations/desktop/SystemControl.swift",
    "integrations/desktop/SystemServices.swift",
    "integrations/desktop/SystemKeyboard.swift",
    "integrations/desktop/SystemShortcuts.swift",
    "integrations/desktop/SystemSpecialKeys.swift",
    "integrations/desktop/SystemMouse.swift",
    "integrations/desktop/pty",
    "integrations/desktop/FamilyShowboxSurface.swift",
    "integrations/desktop/tauri/Cargo.lock",
    "integrations/desktop/tauri/Cargo.toml",
    "integrations/desktop/tauri/build.rs",
    "integrations/desktop/tauri/tauri.conf.json",
    "integrations/desktop/tauri/src",
    "integrations/desktop/tauri/DesktopConsoleTauriBootstrap.swift",
    "integrations/desktop/tauri/FamilyShowboxTauriHost.swift",
    "integrations/desktop/tauri/FamilyTauriProtocolWindow.swift",
    "integrations/desktop/tauri/FamilyTauriProductShell.swift",
    "integrations/desktop/tauri/FamilyTauriThreadDeskWorkspace.swift",
    "integrations/desktop/tauri/TauriSystemWorker.swift",
    "integrations/desktop/tauri/FamilyTauriTollGatePilot.swift",
    "integrations/desktop/tauri/KirOSTauriWorkspaceAdapter.swift",
    "integrations/desktop/tauri/KirOSWorkspaceSelection.swift",
    "integrations/desktop/tauri/KirOSOwnedSession.swift",
    "integrations/desktop/tauri/KirOSTauriLauncherCheck.swift",
    "integrations/desktop/tauri/icons",
    "src/kirabridge/console_assets",
    "assets/dock/KiraBridge-dock.icns",
    "pyproject.toml",
    "LICENSE",
)
TAURI_NATIVE_SYMBOLS = {
    "_kirabridge_desktop_console_bootstrap",
    "_kirabridge_desktop_console_load_login",
    "_kirabridge_desktop_console_probe",
    "_kirabridge_family_showbox_apply",
    "_kirabridge_family_showbox_attach",
    "_kirabridge_tauri_is_review_bundle",
    "_kirabridge_tauri_next_main_turn",
    "_kirabridge_tauri_permits_installed_app",
    "_kirabridge_tauri_product_attach",
    "_kirabridge_tauri_product_drain_kiros",
    "_kirabridge_tauri_product_status",
    "_kirabridge_tauri_protocol_close",
    "_kirabridge_tauri_protocol_open",
    "_kirabridge_tauri_run_system_worker",
}


def _dock_icon(root):
    icon_bytes = (root / "assets/dock/KiraBridge-dock.icns").read_bytes()
    if hashlib.sha256(icon_bytes).hexdigest() != (
        "7b81891dca24c85ca2d27265e54e75d05f1495ae185662981eb2b97ad39dcaa0"
    ):
        raise RuntimeError("Unexpected macOS icon bytes")
    return icon_bytes


def _read_review_executable(executable, expected_sha256):
    if not re.fullmatch(r"[a-f0-9]{64}", expected_sha256):
        raise RuntimeError("A known SHA-256 for the linked executable is required")
    fd = os.open(executable, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or not (32 <= info.st_size <= 32 * 1024 * 1024)
        ):
            raise RuntimeError("Use the owned linked executable file")
        data = stream.read(info.st_size + 1)
    if len(data) != info.st_size or hashlib.sha256(data).hexdigest() != expected_sha256:
        raise RuntimeError("Linked executable checksum differs")
    if data[:4] != b"\xcf\xfa\xed\xfe" or int.from_bytes(data[12:16], "little") != 2:
        raise RuntimeError("The Tauri review requires a thin 64-bit Mach-O executable")
    return data


def _verify_review_executable(binary):
    def mac_tool(*args):
        return subprocess.check_output(
            ["/usr/bin/xcrun", *args, str(binary)], text=True, timeout=30
        )

    arch = mac_tool("lipo", "-archs").split()
    if arch != [platform.machine()] or arch[0] not in {"x86_64", "arm64"}:
        raise RuntimeError("Tauri review executable CPU architecture differs from the build host")
    build = mac_tool("vtool", "-show-build")
    if re.findall(r"^\s*platform\s+(\S+)\s*$", build, re.MULTILINE) != ["MACOS"] or (
        re.findall(r"^\s*minos\s+(\S+)\s*$", build, re.MULTILINE) != ["12.0"]
    ):
        raise RuntimeError("Tauri review executable must target macOS 12.0")
    exports = {line.split()[-1] for line in mac_tool("nm", "-gU").splitlines() if line.strip()}
    if not TAURI_NATIVE_SYMBOLS <= exports:
        raise RuntimeError("Tauri review executable lacks the native product host")


def build_tauri_review(destination, executable, source_commit, unsigned_sha256):
    """Seal the already-linked product host in a private, non-installer bundle."""
    return _build_linked_tauri(destination, executable, source_commit, unsigned_sha256, review=True)


def build_tauri_release_candidate(destination, executable, source_commit, unsigned_sha256):
    """Seal the exact linked host for the ordinary local release contract."""
    return _build_linked_tauri(
        destination, executable, source_commit, unsigned_sha256, review=False
    )


def _build_linked_tauri(destination, executable, source_commit, unsigned_sha256, *, review):
    if sys.platform != "darwin":
        raise RuntimeError("The linked Tauri host is for macOS")
    root = Path(__file__).resolve().parents[1]
    bundle = _staged_destination(destination)
    parent = bundle.parent
    if bundle.name != "KiraBridge.app" or bundle.is_symlink() or bundle.exists():
        raise RuntimeError("Use a new destination named KiraBridge.app")
    info = parent.stat()
    if (
        parent.resolve() != parent
        or not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise RuntimeError("Use a private owner-only destination directory with mode 0700")
    packager_commit, version, display_version = _release_source(root)
    if not re.fullmatch(r"[a-f0-9]{40}", source_commit):
        raise RuntimeError("Use the exact linked source commit")
    git = ["git", "-C", str(root)]
    resolved_source = subprocess.check_output(
        [*git, "rev-parse", "--verify", f"{source_commit}^{{commit}}"], text=True, timeout=30
    ).strip()
    if resolved_source != source_commit:
        raise RuntimeError("The linked source must be a Git commit")
    if not review and source_commit != packager_commit:
        raise RuntimeError("The release candidate must be linked from the exact release commit")
    source_tree = subprocess.check_output(
        [*git, "rev-parse", f"{source_commit}^{{tree}}"], text=True, timeout=30
    ).strip()
    subprocess.run(
        [*git, "diff", "--quiet", source_commit, packager_commit, "--", *TAURI_PRODUCT_INPUTS],
        check=True,
        timeout=30,
    )
    data = _read_review_executable(executable, unsigned_sha256)
    license_bytes = (root / "LICENSE").read_bytes()
    release_license = tomllib.loads((root / "pyproject.toml").read_text())["project"]["license"]
    with tempfile.TemporaryDirectory(prefix=".tauri-bundle-", dir=parent) as temporary:
        staging = Path(temporary) / bundle.name
        binary = staging / "Contents/MacOS/KiraBridge"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(data)
        binary.chmod(0o755)
        _verify_review_executable(binary)
        resources = staging / "Contents/Resources"
        resources.mkdir()
        pty = root / "integrations/desktop/pty"
        child = binary.parent / "FamilyPTYChild"
        clang = [
            "/usr/bin/xcrun",
            "clang",
            "-arch",
            platform.machine(),
            "-mmacosx-version-min=12.0",
        ]
        _build_pty_child(pty, child, clang)
        child.chmod(0o755)
        shutil.copytree(pty / "web", resources / "FamilyTerminal")
        (resources / "KiraBridge.icns").write_bytes(_dock_icon(root))
        (resources / "LICENSE").write_bytes(license_bytes)
        info = {
            "CFBundleExecutable": "KiraBridge",
            **_family_endpoint(),
            "CFBundleIdentifier": "de.netzwerkpunkt.kirabridge",
            "CFBundleName": "KiraBridge",
            "CFBundleDisplayName": "KiraBridge",
            "CFBundleVersion": "1" if review else "6",
            "CFBundleShortVersionString": display_version,
            "CFBundleGetInfoString": f"KiraBridge {version} Tauri ({source_commit[:12]})",
            "CFBundleIconFile": "KiraBridge",
            "CFBundlePackageType": "APPL",
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "12.0",
            "KiraBridgeVersion": version,
            "KiraBridgeSourceCommit": source_commit,
            "KiraBridgeSourceTree": source_tree,
            "KiraBridgePackagerSourceCommit": packager_commit,
            "KiraBridgeLinkedExecutableSHA256": unsigned_sha256,
            "KiraBridgeLicense": release_license,
            "KiraBridgeLicenseSHA256": hashlib.sha256(license_bytes).hexdigest(),
        }
        if review:
            info.update(
                CFBundleGetInfoString=f"KiraBridge {version} Tauri review ({source_commit[:12]})",
                KiraBridgeTauriReviewBundle=True,
            )
        else:
            info.update(
                KiraBridgeSystemProtocol=1,
                KiraBridgeKeyboardProtocol=1,
                KiraBridgeMouseProtocol=1,
                KiraBridgeFamilyWindowProtocol=1,
            )
        (staging / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
        for member in staging.rglob("*"):
            if member.is_symlink():
                raise RuntimeError("Unexpected symlink in the Tauri bundle")
            if member.is_file() and member not in {binary, child}:
                member.chmod(0o644)
        _sign(child)
        _sign(staging)
        subprocess.run(
            ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(staging)],
            check=True,
            capture_output=True,
            timeout=30,
        )
        if bundle.exists() or bundle.is_symlink():
            raise RuntimeError("The private app destination already exists")
        staging.rename(bundle)
    return str(bundle)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, help="New .app destination; existing apps are preserved"
    )
    parser.add_argument(
        "--kiros-out", type=Path, help="Build a separate KirOS.app beside the companion"
    )
    parser.add_argument("--tauri-review-executable", type=Path)
    parser.add_argument("--tauri-source-commit")
    parser.add_argument("--tauri-executable-sha256")
    args = parser.parse_args()
    tauri_args = (
        args.tauri_review_executable,
        args.tauri_source_commit,
        args.tauri_executable_sha256,
    )
    if any(value is not None for value in tauri_args):
        if (
            args.out is None
            or args.kiros_out is not None
            or any(value is None for value in tauri_args)
        ):
            parser.error(
                "The Tauri review needs a private --out, linked executable,"
                " source commit and SHA-256"
            )
        print(build_tauri_review(args.out, *tauri_args))
    else:
        if args.kiros_out is not None and args.out is None:
            parser.error("--kiros-out requires an explicit --out for the KiraBridge companion")
        print(build(args.out, kiros_destination=args.kiros_out))
        if args.kiros_out is not None:
            print(args.kiros_out)
