"""Build a native macOS distribution package and verify its expansion without installing."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "integrations/installer/pkg"
CPU = platform.machine()
LABEL = "Intel" if CPU == "x86_64" else "AppleSilicon"
IDENTITY = "de.netzwerkpunkt.kirabridge." + LABEL.lower()
APP = "KiraBridge installieren.app"
COMPONENT = "Runtime.pkg"


def output(*args):
    return subprocess.check_output(args, text=True, timeout=300).strip()


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def script(name, location):
    return (
        (TEMPLATES / name)
        .read_bytes()
        .replace(b"@LOCATION@", location.encode())
        .replace(b"@CPU@", CPU.encode())
    )


def write(path, data, mode=0o644):
    with path.open("xb") as handle:
        handle.write(data)
    path.chmod(mode)


def inventory(root):
    """Match the live modes without relying on the builder's uid or umask."""
    rows = {}
    for path in [root, *root.rglob("*")]:
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            expected = stat.S_IFDIR | 0o755
            digest = None
        elif stat.S_ISREG(mode):
            expected = stat.S_IFREG | (0o755 if mode & 0o111 else 0o644)
            digest = sha(path)
        else:
            raise ValueError(f"Unexpected installer member: {path.name}")
        if mode != expected:
            raise ValueError(f"Unsafe installer permissions: {path.name} {mode:o}")
        label = "." if path == root else "./" + path.relative_to(root).as_posix()
        rows[label] = (mode, digest)
    return rows


def verify_bom(text, expected):
    found = {}
    for row in text.splitlines():
        name, mode, owner, group = row.split("\t")
        if name in found or owner != "0" or group != "0":
            raise ValueError(f"Unexpected BOM ownership or duplicate: {name}")
        found[name] = int(mode, 8)
    if found != {name: mode for name, (mode, _) in expected.items()}:
        raise ValueError("BOM paths or permissions differ from the checked payload")


def verify_expansion(expanded, expected, location, commit, version, archive_hash):
    component = expanded / COMPONENT
    info = ET.parse(component / "PackageInfo").getroot()
    if (
        info.get("identifier") != IDENTITY
        or info.get("install-location") != location
        or info.get("relocatable") != "false"
        or info.findall(".//bundle")
        or ET.parse(expanded / "Distribution").find("options").get("hostArchitectures") != CPU
    ):
        raise ValueError("Unexpected package target or relocation")
    for name in ("preinstall", "postinstall"):
        path = component / "Scripts" / name
        if (
            info.find("scripts/" + name).get("file") != "./" + name
            or path.read_bytes() != script(name, location)
            or path.lstat().st_mode != stat.S_IFREG | 0o755
        ):
            raise ValueError(f"Incorrect package script: {name}")
        output("/bin/sh", "-n", path)
    verify_bom(output("/usr/bin/lsbom", "-p", "fmug", component / "Bom"), expected)
    payload = component / "Payload"
    if inventory(payload) != expected:
        raise ValueError("Expanded package has changed bytes or permissions")
    app = payload / APP
    resources = app / "Contents/Resources"
    runtime = resources / "Runtime"
    manifest = json.loads((runtime / "release.json").read_bytes())
    envelope = json.loads((resources / "installer-package.json").read_bytes())
    pins = json.loads((ROOT / "src/kirabridge/appcards/bundle.json").read_bytes())
    if (
        manifest.get("app_atlas") != pins
        or manifest.get("native_apps_required") is not True
        or manifest.get("platforms") != ["Darwin-" + CPU]
        or manifest.get("commit") != commit
        or manifest.get("version") != version
        or envelope.get("runtime_archive_sha256") != archive_hash
        or envelope.get("installer_source_commit") != commit
        or manifest["wheel"] not in manifest["files"]
        or not {"installer/desktop.py", "installer/install.py", "payload/uv.lock"}
        <= manifest["files"].keys()
    ):
        raise ValueError("Missing or mismatched macOS release components")
    for bundle in (app, runtime / "native/KiraBridge.app", runtime / "native/KirOS.app"):
        output("/usr/bin/codesign", "--verify", "--deep", "--strict", bundle)
        for executable in (bundle / "Contents/MacOS").iterdir():
            if (
                not os.access(executable, os.X_OK)
                or output("/usr/bin/lipo", "-archs", executable) != CPU
            ):
                raise ValueError("Wrong CPU or permissions for executable in installer")
    receipt = json.loads(output(app / "Contents/MacOS/KiraBridgeInstaller", "--verify-package"))
    if (
        receipt.get("verified") is not True
        or receipt.get("source_commit") != commit
        or receipt.get("version") != version
        or receipt.get("installation_performed") is not False
    ):
        raise ValueError("Unprivileged installer check failed")
    return receipt


def distribution(folder, version):
    xml = folder / "Distribution.xml"
    output("/usr/bin/productbuild", "--synthesize", "--package", folder / COMPONENT, xml)
    tree = ET.parse(xml)
    root = tree.getroot()
    root.find("options").set("hostArchitectures", CPU)
    ET.SubElement(root, "title").text = f"KiraBridge {version} · {LABEL}"
    ET.SubElement(
        root,
        "domains",
        enable_anywhere="false",
        enable_currentUserHome="false",
        enable_localSystem="true",
    )
    ET.SubElement(root, "welcome", file="Welcome.txt", **{"mime-type": "text/plain"})
    resources = folder / "Resources"
    resources.mkdir()
    write(
        resources / "Welcome.txt",
        (TEMPLATES / "Welcome.txt").read_bytes().replace(b"@LABEL@", LABEL.encode()),
    )
    tree.write(xml, encoding="utf-8", xml_declaration=True)
    return xml, resources


def build(archive, dest):
    if sys.platform != "darwin" or CPU not in {"x86_64", "arm64"} or os.getuid() == 0:
        raise RuntimeError("Run as a normal user on a native Mac")
    if CPU == "x86_64":
        if (
            os.environ.get("CI")
            or os.environ.get("GITHUB_ACTIONS")
            or output("/usr/sbin/sysctl", "-in", "hw.optional.arm64") == "1"
        ):
            raise RuntimeError("Intel packaging is local and native only")
    elif os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_ARCH") != "ARM64":
        raise RuntimeError("Apple Silicon packaging requires a native GitHub Actions runner")
    if dest.name != f"KiraBridge-macOS-{LABEL}.pkg":
        raise ValueError("Unexpected package filename for host CPU")
    if output("git", "-C", ROOT, "status", "--porcelain"):
        raise RuntimeError("Commit the installer and source before packaging")
    commit = output("git", "-C", ROOT, "rev-parse", "HEAD")
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    match = re.fullmatch(r"(\d+\.\d+\.\d+)rc(\d+)", version)
    if not match or not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise ValueError("Expected an exact release candidate")
    if archive.is_symlink() or not archive.is_file():
        raise ValueError("A local release archive is required")
    sums = dest.with_name(dest.name + ".sha256")
    if dest.suffix != ".pkg" or any(p.exists() or p.is_symlink() for p in (dest, sums)):
        raise ValueError("Use a new package and checksum path")
    dest.parent.mkdir(parents=True, exist_ok=True)
    location = "/Library/Application Support/KiraBridge Installer/" + commit
    spec = importlib.util.spec_from_file_location(
        "installer_app", ROOT / "scripts/build_installer_app.py"
    )
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".mac-pkg-") as scratch:
        temp = Path(scratch)
        payload, scripts = temp / "root", temp / "scripts"
        payload.mkdir()
        payload.chmod(0o755)
        scripts.mkdir()
        scripts.chmod(0o755)
        snapshot = temp / "KiraBridge-macos.tar.gz"
        shutil.copyfile(archive, snapshot)
        archive_hash = sha(snapshot)
        builder.build(payload / APP, snapshot)
        for name in ("preinstall", "postinstall", "start-user.sh"):
            path = (payload if name == "start-user.sh" else scripts) / name
            write(path, script(name, location), 0o755)
            output("/bin/sh", "-n", path)
        expected = inventory(payload)
        # Embedded application bundles are installer resources, never relocatable targets.
        write(
            temp / "components.plist", b'<?xml version="1.0"?><plist version="1.0"><array/></plist>'
        )
        output(
            "/usr/bin/pkgbuild",
            "--root",
            payload,
            "--component-plist",
            temp / "components.plist",
            "--identifier",
            IDENTITY,
            "--version",
            ".".join(match.groups()),
            "--ownership",
            "recommended",
            "--install-location",
            location,
            "--scripts",
            scripts,
            temp / COMPONENT,
        )
        xml, resources = distribution(temp, version)
        package = temp / f"{LABEL}.pkg"
        output(
            "/usr/bin/productbuild",
            "--distribution",
            xml,
            "--resources",
            resources,
            "--package-path",
            temp,
            package,
        )
        expanded = temp / "expanded"
        output("/usr/sbin/pkgutil", "--expand-full", package, expanded)
        receipt = verify_expansion(expanded, expected, location, commit, version, archive_hash)
        digest = sha(package)
        os.link(package, dest)
        write(sums, f"{digest}  {dest.name}\n".encode())
    return {
        **receipt,
        "package": dest.name,
        "bom_entries": len(expected),
        "architecture": CPU,
        "sha256": digest,
        "runtime_archive_sha256": archive_hash,
        "pkg_signed": False,
        "notarized": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.archive.absolute(), args.out.absolute()), indent=2))
