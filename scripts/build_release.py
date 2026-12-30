"""Build deterministic macOS source/wheel bundle from a clean exact Git commit."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib.util
import io
import json
import os
import platform
import plistlib
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from kirabridge.release_versions import load_release_versions  # noqa: E402

RELEASE_VERSIONS = load_release_versions(ROOT / "src/kirabridge/release-versions.json")
THREADDESK = RELEASE_VERSIONS["THREADDESK"]
KIROS = RELEASE_VERSIONS["KIROS"]
TOLLGATE = RELEASE_VERSIONS["TOLLGATE"]

# Pins are loaded from the packaged, validated release-versions.json source.


def macos_cpu():
    cpu = os.environ.get("KB_MACOS_TARGET", platform.machine())
    if cpu not in {"x86_64", "arm64"}:
        raise ValueError("Unsupported macOS target")
    return cpu


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def build_native_app(destination, *, kiros_destination=None, linked_tauri=None):
    """Use the existing companion builder, never a second compilation/signing path."""
    source = Path(__file__).with_name("build_desktop_app.py")
    spec = importlib.util.spec_from_file_location("_kirabridge_companion_builder", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if linked_tauri is None:
        return Path(module.build(destination, kiros_destination=kiros_destination))
    # The standalone KirOS app is still packaged from the AppKit companion build;
    # the linked Tauri host then takes the KiraBridge.app role in the release.
    companion = Path(destination).parent / ".appkit-companion" / "KiraBridge.app"
    companion.parent.mkdir(mode=0o700)
    module.build(companion, kiros_destination=kiros_destination)
    return Path(module.build_tauri_release_candidate(destination, *linked_tauri))


def native_payload(output, commit, version, *, linked_tauri=None):
    """Capture both exact signed native apps without retaining mutable source bundles."""
    with tempfile.TemporaryDirectory(prefix=".native-build-", dir=output) as temporary:
        requested = Path(temporary) / "KiraBridge.app"
        requested_kiros = Path(temporary) / "KirOS.app"
        if linked_tauri is None:
            app = build_native_app(requested, kiros_destination=requested_kiros)
        else:
            executable, unsigned_sha256 = linked_tauri
            app = build_native_app(
                requested,
                kiros_destination=requested_kiros,
                linked_tauri=(executable, commit, unsigned_sha256),
            )
        if app.is_symlink() or app.resolve() != requested.resolve() or not app.is_dir():
            raise RuntimeError("Companion builder returned an unexpected destination")
        if requested_kiros.is_symlink() or not requested_kiros.is_dir():
            raise RuntimeError("KirOS builder returned an unexpected destination")

        files, modes, native_apps = {}, {}, {}
        specifications = (
            ("kirabridge", app, "KiraBridge.app", "KiraBridge", "de.netzwerkpunkt.kirabridge"),
            ("kiros", requested_kiros, "KirOS.app", "KirOS", "de.netzwerkpunkt.kiros"),
        )
        for app_id, bundle, bundle_name, executable, bundle_id in specifications:
            subprocess.run(
                ["/usr/bin/codesign", "--verify", "--deep", "--strict", str(bundle)],
                check=True,
                capture_output=True,
                timeout=30,
            )
            architecture = (
                subprocess.check_output(
                    ["/usr/bin/lipo", "-archs", str(bundle / "Contents/MacOS" / executable)],
                    timeout=15,
                )
                .decode("ascii")
                .split()
            )
            if architecture != [macos_cpu()] or architecture[0] not in {"x86_64", "arm64"}:
                raise RuntimeError(f"{bundle_name} CPU architecture differs from build target")
            metadata = plistlib.loads((bundle / "Contents/Info.plist").read_bytes())
            if (
                metadata.get("CFBundleIdentifier") != bundle_id
                or metadata.get("CFBundleExecutable") != executable
                or metadata.get("KiraBridgeSourceCommit") != commit
                or metadata.get("KiraBridgeVersion") != version
                or "KiraBridgeTauriReviewBundle" in metadata
            ):
                raise RuntimeError(f"{bundle_name} identity differs from release")
            if app_id == "kirabridge" and (
                type(metadata.get("KiraBridgeSystemProtocol")) is not int
                or metadata.get("KiraBridgeSystemProtocol") != 1
            ):
                raise RuntimeError("Built companion system protocol differs from release")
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

            app_files, app_modes, total = {}, {}, 0
            for path in sorted(bundle.rglob("*")):
                if path.is_symlink():
                    raise RuntimeError("Native app symlinks are not supported")
                if path.is_dir():
                    continue
                info = path.stat()
                mode = stat.S_IMODE(info.st_mode)
                if not stat.S_ISREG(info.st_mode) or mode not in {0o644, 0o755}:
                    raise RuntimeError("Unsafe native app file type or mode")
                if info.st_size > 32 * 1024 * 1024 or len(app_files) >= 1000:
                    raise RuntimeError(f"{bundle_name} exceeds package limits")
                data = path.read_bytes()
                total += len(data)
                if total > 64 * 1024 * 1024:
                    raise RuntimeError(f"{bundle_name} exceeds package limits")
                member = f"native/{bundle_name}/" + path.relative_to(bundle).as_posix()
                app_files[member], app_modes[member] = data, mode
            binary = f"native/{bundle_name}/Contents/MacOS/{executable}"
            required = {
                binary,
                f"native/{bundle_name}/Contents/Info.plist",
                f"native/{bundle_name}/Contents/_CodeSignature/CodeResources",
            }
            if not required.issubset(app_files) or app_modes[binary] != 0o755:
                raise RuntimeError(f"Signed {bundle_name} files are incomplete")
            files.update(app_files)
            modes.update(app_modes)
            descriptor = {
                "schema": "kirabridge.native-app.v1",
                "path": f"native/{bundle_name}",
                "bundle_id": bundle_id,
                "executable": executable,
                "source_commit": commit,
                "binary_sha256": hashlib.sha256(app_files[binary]).hexdigest(),
                "signing": "ad-hoc",
                "architecture": architecture[0],
            }
            if app_id == "kirabridge":
                descriptor["protocol"] = 1
                native_app = {
                    key: descriptor[key]
                    for key in (
                        "schema",
                        "path",
                        "protocol",
                        "source_commit",
                        "binary_sha256",
                        "signing",
                        "architecture",
                    )
                }
            native_apps[app_id] = descriptor
        return files, modes, native_app, native_apps


def git_blob(commit, name):
    return subprocess.check_output(["git", "show", f"{commit}:{name}"])


def committed_versions(commit, version):
    """Validated version and Family pins of the commit, before any output or wheel step."""
    path = Path(__file__).resolve().parent / "release_version.py"
    spec = importlib.util.spec_from_file_location("_release_version", path)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    pins = tool.committed(lambda name: git_blob(commit, name), Path.cwd())
    if version != pins["version"]:
        raise SystemExit("Project and release manifest versions differ")
    return pins


def git_blobs(commit, names):
    """Read verified release blobs in one Git process on large source trees."""
    if len(names) < 32:
        return {name: git_blob(commit, name) for name in names}
    queries = "".join(f"{commit}:{name}\n" for name in names)
    raw = subprocess.check_output(["git", "cat-file", "--batch"], input=queries.encode())
    stream = io.BytesIO(raw)
    output = {}
    for name in names:
        header = stream.readline().split()
        if len(header) != 3 or header[1] != b"blob":
            raise ValueError(f"Expected Git blob for {name}")
        size = int(header[2])
        data = stream.read(size)
        if len(data) != size or stream.read(1) != b"\n":
            raise ValueError(f"Truncated Git blob for {name}")
        output[name] = data
    if stream.read(1):
        raise ValueError("Unexpected trailing Git bytes")
    return output


def threaddesk_library(repo, *, pin=None):
    """ThreadDesk sources from the pinned desktop dependency, including package metadata."""
    pin = pin or THREADDESK
    if git("-C", str(repo), "rev-parse", "--verify", pin + "^{commit}") != pin:
        raise SystemExit(f"ThreadDesk {pin} not in {repo}")
    paths = ["src", "pyproject.toml"]
    # Preserve the exact contents of pre-maintenance libraries under their existing pin.
    launcher = "src/threaddesk/storage/maintenance_launch.py"
    if git("-C", str(repo), "ls-tree", "--name-only", pin, "--", launcher):
        paths.append("scripts/agent_reports.py")
    archive = subprocess.check_output(
        ["git", "-C", str(repo), "archive", "--format=tar", pin, *paths]
    )
    files = {}
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for item in tar:
            if item.isdir():
                continue
            if not item.isfile():
                raise SystemExit("ThreadDesk archive member type refused: " + item.name)
            files["threaddesk/" + item.name] = tar.extractfile(item).read()
    return pin, files


def pinned_wheel(repo, commit, name, paths):
    """Wheel built from `git archive` of a pinned commit; reproducible via its commit time."""
    if git("-C", str(repo), "rev-parse", "--verify", commit + "^{commit}") != commit:
        raise SystemExit(f"{name} {commit} not in {repo}")
    archive = subprocess.check_output(
        ["git", "-C", str(repo), "archive", "--format=tar", commit, *paths]
    )
    epoch = git("-C", str(repo), "show", "-s", "--format=%ct", commit)
    with tempfile.TemporaryDirectory(prefix=f"{name}-build-") as temporary:
        source, out = Path(temporary) / "source", Path(temporary) / "wheel"
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(source, filter="data")
        subprocess.run(
            ["uv", "build", "--wheel", "--quiet", "--out-dir", str(out), str(source)],
            check=True,
            env=dict(os.environ, SOURCE_DATE_EPOCH=epoch),
        )
        (wheel,) = out.glob(f"{name}-*.whl")
        return {f"{name}/" + wheel.name: wheel.read_bytes()}


def kiros_wheel(repo, *, pin=None):
    return pinned_wheel(repo, pin or KIROS, "kiros", ("src", "pyproject.toml", "LICENSE"))


def tollgate_wheel(repo, *, pin=None):
    return pinned_wheel(
        repo, pin or TOLLGATE, "tollgate", ("src", "pyproject.toml", "LICENSE", "README.md")
    )


def presentation_for(commit):
    mapping = {
        "payload/src/kirabridge/terminal_design.py": "src/kirabridge/terminal_design.py",
        "payload/src/kirabridge/install_ui.py": "src/kirabridge/install_ui.py",
        "installer/presentation.py": "installer/presentation.py",
    }
    return {
        "schema": "kirabridge.installer.presentation.v1",
        "assets": {
            member: hashlib.sha256(git_blob(commit, source)).hexdigest()
            for member, source in mapping.items()
        },
        "palette": "#F06DB0",
        "output": "human-stderr-only",
    }


def server_install_page(version, language):
    english = language == "EN"
    command = "sh install.sh --yes" + (" --language en" if english else "")
    if english:
        text = f"""# KiraBridge {version} — Linux server

User-level systemd service, without sudo. This is not the macOS desktop build
and it is not ThreadDesk Server&Sync.

Verify with `sha256sum -c SHA256SUMS` in the extracted package.

```sh
{command}
```

Service: `systemctl --user restart kirabridge.service`.
The package includes the headless KirOS CLI at `{KIROS[:12]}`.
Rollback restores the managed launchers and unit. Configuration, credentials, tasks and
UNKNOWN states stay in place; a database backup is not written back over them.

HTTP MCP, bearer authentication and `bridge_health` are the server surface.
The macOS GUI, Terminal.app and native keyboard are unavailable. Clipboard
tools are optional and are not required. A macOS run is not Linux acceptance.

Details: [INSTALL-LINUX-SERVER.md](docs/INSTALL-LINUX-SERVER.md).
"""
    else:
        text = f"""# KiraBridge {version} — Linux-Server

Benutzerdienst unter systemd, ohne sudo. Das ist nicht die macOS-Desktopfassung
und nicht ThreadDesk Server&Sync.

Prüfung im entpackten Paket: `sha256sum -c SHA256SUMS`.

```sh
{command}
```

Dienst: `systemctl --user restart kirabridge.service`.
Das Paket enthält die KirOS-CLI ohne GUI auf Stand `{KIROS[:12]}`.
Rollback stellt die verwalteten Launcher und die Unit wieder her. Konfiguration, Zugangsdaten,
Tasks und UNKNOWN-Zustände bleiben liegen; ein Datenbankbackup wird nicht
darüber zurückgeschrieben.

HTTP-MCP, Bearer-Authentifizierung und `bridge_health` sind der Serverbetrieb.
macOS-GUI, Terminal.app und native Tastatur sind nicht verfügbar. Zwischenablage
ist optional und nicht erforderlich. Ein macOS-Lauf ist kein Linux-Nachweis.

Ausführlich: [INSTALL-LINUX-SERVER.de.md](docs/INSTALL-LINUX-SERVER.de.md).
"""
    return text.encode()


def linux_kiros_pin(commit, version):
    """Use the committed Family source, independently of desktop builder constants."""
    path = Path("src/kirabridge/release-versions.json")
    if path.read_bytes() != git_blob(commit, str(path)):
        raise SystemExit("Linux release source differs from commit")
    source = Path(__file__).resolve().parents[1] / "src/kirabridge/release_versions.py"
    spec = importlib.util.spec_from_file_location("_linux_versions", source)
    loader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loader)
    pins = loader.load_release_versions(path)
    project = tomllib.loads(git_blob(commit, "pyproject.toml").decode())["project"]
    packages = tomllib.loads(git_blob(commit, "uv.lock").decode())["package"]
    (host,) = [p for p in packages if p["name"] == "kirabridge"]
    if not pins["version"] == version == project["version"] == host["version"]:
        raise SystemExit("Linux release version mismatch")
    if (
        "pypdf>=6.19,<7" not in project["dependencies"]
        or {"name": "pypdf"} not in host["dependencies"]
        or not any(p["name"] == "pypdf" for p in packages)
    ):
        raise SystemExit("Missing Linux PDF runtime")
    return pins["KIROS"]


def write_linux_server_bundle(output, commit, version, license_fields, presentation, kiros_repo):
    """Linux source package with a pinned headless KirOS wheel."""
    linux_name = f"KiraBridge-{version}-Linux-x86_64"
    members = [
        name
        for name in git("ls-files").splitlines()
        if name.startswith(("src/", "docs/", "examples/", "tools/eos-dmx/src/"))
        or name in {"LICENSE", "pyproject.toml", "uv.lock"}
    ]
    linux_files = {"payload/" + name: data for name, data in git_blobs(commit, members).items()}
    pin = linux_kiros_pin(commit, version)
    for name in ("README.md", "prepare.py", "pyproject.toml", "serve.py", "uv.lock"):
        path = f"integrations/chat-events/{name}"
        content = git_blob(commit, path)
        if not content:
            raise SystemExit("Empty Events component: " + name)
        linux_files["payload/" + path] = content
    linux_files.update(
        {
            name.removeprefix("payload/"): data
            for name, data in list(linux_files.items())
            if name.startswith(("payload/docs/", "payload/examples/"))
        }
    )
    bootstrap = git_blob(commit, "scripts/release-install.sh")
    if bootstrap.count(b"@KIROS@") != 1:
        raise SystemExit("Missing or ambiguous Linux KirOS bootstrap")
    wheels = pinned_wheel(kiros_repo, pin, "kiros", ("src", "pyproject.toml", "LICENSE"))
    if len(wheels) != 1:
        raise SystemExit("Expected exactly one Linux KirOS wheel")
    (wheel,) = wheels
    if (
        not re.fullmatch(r"kiros/kiros-[A-Za-z0-9_.]+-py3-none-any\.whl", wheel)
        or not wheels[wheel]
    ):
        raise SystemExit("Invalid Linux KirOS wheel")
    linux_files.update(wheels)
    linux_files["install.sh"] = (
        bootstrap.replace(b"@KIROS@", pin.encode())
        .replace(b"@PLATFORM@", b"Linux-x86_64")
        .replace(b"@SOURCE_SHORT@", commit[:12].encode())
        .replace(b"@SOURCE@", commit.encode())
        .replace(b"@VERSION@", version.encode())
    )
    linux_files["LICENSE"] = Path("LICENSE").read_bytes()
    linux_files["installer/install.py"] = git_blob(commit, "installer/install.py")
    linux_files["installer/presentation.py"] = git_blob(commit, "installer/presentation.py")
    for language in ("DE", "EN"):
        linux_files[f"INSTALL-{language}.md"] = server_install_page(version, language)
    notes = Path(f"docs/RELEASE-{version}.md")
    if notes.is_file():
        linux_files["RELEASE-NOTES.md"] = notes.read_bytes()
    listed = {name: hashlib.sha256(data).hexdigest() for name, data in sorted(linux_files.items())}
    linux_files["release.json"] = (
        json.dumps(
            {
                "version": version,
                "commit": commit,
                "source_commit": commit,
                "platform": "Linux-x86_64",
                "role": "linux-server",
                "kiros": {"commit": pin, "wheel": wheel},
                "service": "systemd-user",
                "desktop_gui": "unavailable",
                "gui_parity": False,
                **license_fields,
                "presentation": presentation,
                "files": listed,
                "maturity": (
                    "source-pinned Linux server package; "
                    "native host acceptance is recorded separately"
                ),
            },
            indent=2,
        )
        + "\n"
    ).encode()
    linux_files["SHA256SUMS"] = "".join(
        hashlib.sha256(data).hexdigest() + "  " + name + "\n"
        for name, data in sorted(linux_files.items())
    ).encode()
    linux_bundle = output / (linux_name + ".tar.gz")
    with (
        linux_bundle.open("xb") as raw,
        gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as gz,
    ):
        with tarfile.open(fileobj=gz, mode="w") as archive:
            for name, data in sorted(linux_files.items()):
                item = tarfile.TarInfo(linux_name + "/" + name)
                item.size, item.mode, item.mtime = (
                    len(data),
                    0o755 if name == "install.sh" else 0o644,
                    0,
                )
                archive.addfile(item, io.BytesIO(data))
    digest = hashlib.sha256(linux_bundle.read_bytes()).hexdigest()
    (output / (linux_bundle.name + ".sha256")).write_text(digest + "  " + linux_bundle.name + "\n")
    return linux_bundle


MACOS_START = "KiraBridge.command"


def write_macos_files(archive, files, native_modes):
    # The native mode inventory must describe only files inside the two apps.
    for name, data in sorted(files.items()):
        item = tarfile.TarInfo("KiraBridge/" + name)
        item.size = len(data)
        item.mode = 0o755 if name == MACOS_START else native_modes.get(name, 0o644)
        archive.addfile(item, io.BytesIO(data))


def build(
    output,
    *,
    target=None,
    threaddesk_repo=None,
    kiros_repo=None,
    tollgate_repo=None,
    linked_tauri=None,
    atlas_repo=None,
    adapters_repo=None,
):
    if atlas_repo is not None or adapters_repo is not None:
        if atlas_repo is None or adapters_repo is None:
            raise SystemExit("Supply both the Atlas and public adapter repositories")
        if sys.platform != "darwin" or target == "linux-server":
            raise SystemExit("Bundled macOS cards require a macOS build")
    if linked_tauri is not None and (target == "linux-server" or sys.platform != "darwin"):
        raise SystemExit("A linked Tauri host can only be packaged in the macOS release")
    if output.is_symlink() or (output.exists() and any(output.iterdir())):
        raise SystemExit("Use a new empty output directory; existing artifacts are preserved")
    if git("status", "--porcelain"):
        raise SystemExit("Commit all source changes before building")
    commit = git("rev-parse", "HEAD")
    project = tomllib.loads(Path("pyproject.toml").read_text())["project"]
    version = project["version"]
    if sys.platform == "darwin" and target != "linux-server":
        desktop_pins = RELEASE_VERSIONS
        if macos_cpu() == "x86_64":
            desktop_pins = committed_versions(commit, version)
        elif version != RELEASE_VERSIONS["version"]:
            raise SystemExit("Project and desktop manifest versions differ")
    license_bytes = Path("LICENSE").read_bytes()
    license_fields = {
        "license": project["license"],
        "license_sha256": hashlib.sha256(license_bytes).hexdigest(),
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "LICENSE").write_bytes(license_bytes)
    if target == "linux-server":
        # Explicit server artifact. The default macOS release still returns
        # before any Linux bytes are written.
        presentation = presentation_for(commit)
        bundle = write_linux_server_bundle(
            output, commit, version, license_fields, presentation, kiros_repo
        )
        (output / "SHA256SUMS").write_text(
            hashlib.sha256(bundle.read_bytes()).hexdigest()
            + "  "
            + bundle.name
            + "\n"
            + hashlib.sha256(license_bytes).hexdigest()
            + "  LICENSE\n"
        )
        print(json.dumps({"version": version, "commit": commit, "bundle": str(bundle)}, indent=2))
        return
    epoch = git("show", "-s", "--format=%ct", commit)
    atlas = None
    if atlas_repo is not None:
        source = Path("scripts/atlas_bundle.py")
        if source.read_bytes() != git_blob(commit, str(source)):
            raise SystemExit("Atlas bundle builder differs from the release commit")
        spec = importlib.util.spec_from_file_location("_atlas_bundle", source)
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        atlas = builder.build_wheel(output, commit, epoch, atlas_repo, adapters_repo)
    else:
        subprocess.run(
            ["uv", "build", "--wheel", "--out-dir", str(output)],
            check=True,
            env=dict(os.environ, SOURCE_DATE_EPOCH=epoch),
        )
    wheel = next(output.glob("*.whl"))
    files = {"wheel/" + wheel.name: wheel.read_bytes()}
    file_modes, native_app, native_apps = {}, None, None
    if sys.platform == "darwin":
        linked = {} if linked_tauri is None else {"linked_tauri": linked_tauri}
        native_files, file_modes, native_app, native_apps = native_payload(
            output, commit, version, **linked
        )
        files.update(native_files)
        files[MACOS_START] = (ROOT / "scripts/start-macos.command").read_bytes()
    members = {}
    for name in git("ls-files").splitlines():
        if name.startswith(("src/", "docs/", "examples/", "tools/eos-dmx/src/")) or name in {
            "pyproject.toml",
            "uv.lock",
            "LICENSE",
            "integrations/chat-events/serve.py",  # Launchd sender runs from the release venv.
        }:
            member = name if name.startswith("docs/") else "payload/" + name
            members[name] = member
    for name, data in git_blobs(commit, list(members)).items():
        files[members[name]] = data
    threaddesk_pin = kiros = tollgate = None
    if sys.platform == "darwin":
        # The installer places this under PREFIX/shared/threaddesk-<pin> and selects it.
        threaddesk_pin, threaddesk_files = threaddesk_library(
            threaddesk_repo, pin=desktop_pins["THREADDESK"]
        )
        files.update(threaddesk_files)
        # Desktop only: installed --no-deps into the release venv, launcher `kiros`.
        kiros_files = kiros_wheel(kiros_repo, pin=desktop_pins["KIROS"])
        files.update(kiros_files)
        kiros = {"commit": KIROS, "wheel": next(iter(kiros_files))}
        tollgate_files = tollgate_wheel(tollgate_repo, pin=desktop_pins["TOLLGATE"])
        files.update(tollgate_files)
        tollgate = {"commit": TOLLGATE, "wheel": next(iter(tollgate_files))}
    for name in (
        "installer/install.py",
        "installer/desktop.py",
        "installer/presentation.py",
        "installer/visible_terminal.py",
    ):
        files[name] = subprocess.check_output(["git", "show", f"{commit}:{name}"])
    presentation_assets = {
        name: hashlib.sha256(files[name]).hexdigest()
        for name in (
            "payload/src/kirabridge/terminal_design.py",
            "payload/src/kirabridge/install_ui.py",
            "installer/presentation.py",
        )
    }
    presentation = {
        "schema": "kirabridge.installer.presentation.v1",
        "assets": presentation_assets,
        "palette": "#F06DB0",
        "output": "human-stderr-only",
    }
    files["INSTALL.md"] = (
        Path("docs/INSTALL-MACOS.md").read_bytes().replace(b"](CHATGPT.md)", b"](docs/CHATGPT.md)")
    )
    files["RELEASE-NOTES.md"] = (
        Path(f"docs/RELEASE-{version}.md")
        .read_bytes()
        .replace(b"](INSTALL-MACOS.md)", b"](docs/INSTALL-MACOS.md)")
        .replace(b"](ACCEPTANCE-MACOS-RC15.md)", b"](docs/ACCEPTANCE-MACOS-RC15.md)")
    )
    files["LICENSE"] = Path("LICENSE").read_bytes()
    files["install.sh"] = b"""#!/bin/sh
set -eu
[ "$(uname -s)" = Darwin ] || { echo 'macOS required' >&2; exit 1; }
case "$(uname -m)" in x86_64|arm64) ;; *) echo 'Unsupported CPU' >&2; exit 1;; esac
case "$(sw_vers -productVersion)" in
  15.*|26.*) ;;
  *) echo 'Requires macOS 15 or 26; older versions unverified' >&2; exit 1;;
esac
command -v uv >/dev/null || { echo 'Install uv 0.11.6 first; see INSTALL.md' >&2; exit 1; }
command -v python3.11 >/dev/null || {
  echo 'Install Python 3.11 first; see INSTALL.md' >&2; exit 1;
}
bundle=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
exec python3.11 "$bundle/installer/install.py" install --bundle "$bundle" "$@"
"""
    manifest = {
        "version": version,
        "commit": commit,
        "source_commit": commit,
        **license_fields,
        "platforms": ["Darwin-" + macos_cpu()],
        "wheel": "wheel/" + wheel.name,
        "files": {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())},
        "native_app_required": True,
        "presentation": presentation,
        "runtime": "Python 3.11, uv 0.11.6; dependencies from hash-locked uv.lock",
        "apple_signed": False,
        "maturity": "source-pinned artifact; acceptance and publication recorded separately",
    }
    if atlas is not None:
        manifest["app_atlas"] = atlas
    if native_app is not None:
        manifest.update(
            native_app=native_app,
            native_apps=native_apps,
            native_apps_required=True,
            file_modes=file_modes,
        )
    if threaddesk_pin is not None:
        manifest["threaddesk"] = threaddesk_pin
    if kiros is not None:
        manifest["kiros"] = kiros
    if tollgate is not None:
        manifest["tollgate"] = tollgate
    files["release.json"] = (json.dumps(manifest, indent=2) + "\n").encode()
    bundle = bootstrap = None
    if sys.platform == "darwin":
        bundle = output / "KiraBridge-macos.tar.gz"
        with (
            bundle.open("xb") as raw,
            gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as gz,
        ):
            with tarfile.open(fileobj=gz, mode="w") as archive:
                write_macos_files(archive, files, file_modes)
        for artifact in [bundle, wheel]:
            (output / (artifact.name + ".sha256")).write_text(
                hashlib.sha256(artifact.read_bytes()).hexdigest() + "  " + artifact.name + "\n"
            )
        bootstrap = output / "install-macos.sh"
        bootstrap.write_text(
            "#!/bin/sh\nset -eu\numask 077\n"
            'command -v gh >/dev/null || { echo "GitHub CLI/auth required" >&2; exit 1; }\n'
            'scratch=$(mktemp -d "${TMPDIR:-/tmp}/kirabridge-release.XXXXXXXX")\n'
            "trap 'rm -rf \"$scratch\"' EXIT\n"
            f"gh release download v{version} -R landjunge/KiraBridge "
            '-p KiraBridge-macos.tar.gz -D "$scratch"\n'
            f"printf '%s  %s\\n' {hashlib.sha256(bundle.read_bytes()).hexdigest()} "
            'KiraBridge-macos.tar.gz > "$scratch/expected.sha256"\n'
            '(cd "$scratch" && shasum -a 256 -c expected.sha256)\n'
            'tar -xpzf "$scratch/KiraBridge-macos.tar.gz" -C "$scratch"\n'
            'sh "$scratch/KiraBridge/install.sh" "$@"\n'
        )
        (output / "install-macos.sh.sha256").write_text(
            hashlib.sha256(bootstrap.read_bytes()).hexdigest() + "  install-macos.sh\n"
        )
    else:
        (output / (wheel.name + ".sha256")).write_text(
            hashlib.sha256(wheel.read_bytes()).hexdigest() + "  " + wheel.name + "\n"
        )
    # Build only the host platform. A local macOS release must not manufacture
    # untested Linux assets as a side effect.
    if sys.platform == "darwin":
        (output / "SHA256SUMS").write_text(
            "".join(
                hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name + "\n"
                for p in [bundle, wheel, bootstrap, output / "LICENSE"]
            )
        )
        print(json.dumps({"version": version, "commit": commit, "bundle": str(bundle)}, indent=2))
        return
    # Preserve the existing Linux route for builds performed on Linux.
    linux_bundle = write_linux_server_bundle(
        output, commit, version, license_fields, presentation, kiros_repo
    )
    (output / "SHA256SUMS").write_text(
        "".join(
            hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name + "\n"
            for p in [bundle, wheel, bootstrap, linux_bundle, output / "LICENSE"]
            if p is not None
        )
    )
    print(
        json.dumps(
            {"version": version, "commit": commit, "bundle": str(bundle) if bundle else None},
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--target", choices=("host", "linux-server"), default="host")
    parser.add_argument("--atlas-repo", type=Path, help="Git checkout of the pinned App Atlas")
    parser.add_argument(
        "--adapters-repo", type=Path, help="Git checkout of the public app adapters"
    )
    parser.add_argument(
        "--tauri-linked-executable",
        type=Path,
        help="Use the local Tauri executable linked from this exact release commit",
    )
    parser.add_argument("--tauri-linked-sha256", help="SHA-256 of that executable before signing")
    parser.add_argument(
        "--threaddesk-repo",
        type=Path,
        default=Path.home() / "threaddesk",
        help="ThreadDesk Git checkout containing the pinned commit (only Git objects are read)",
    )
    parser.add_argument(
        "--kiros-repo",
        type=Path,
        default=Path.home() / "KirOS",
        help="KirOS Git checkout containing the KIROS commit (only Git objects are read)",
    )
    parser.add_argument(
        "--tollgate-repo",
        type=Path,
        default=Path.home() / "tollgate",
        help="TollGate Git checkout containing the TOLLGATE commit (only Git objects are read)",
    )
    args = parser.parse_args()
    if sys.platform == "darwin" and args.target == "host":
        cpu = platform.machine()
        if macos_cpu() != cpu:
            parser.error("Use a native build host for this release")
        if cpu == "x86_64":
            translated = subprocess.check_output(
                ["/usr/sbin/sysctl", "-in", "hw.optional.arm64"], text=True
            ).strip()
            if translated == "1" or os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS"):
                parser.error("Intel packages are built locally on Intel hardware")
        elif os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_ARCH") != "ARM64":
            parser.error("Apple Silicon packages require a native GitHub Actions runner")
    linked_tauri = (args.tauri_linked_executable, args.tauri_linked_sha256)
    if any(value is not None for value in linked_tauri) and any(
        value is None for value in linked_tauri
    ):
        parser.error("Provide the linked Tauri executable and its SHA-256 together")
    build(
        args.out.resolve(),
        target=None if args.target == "host" else args.target,
        threaddesk_repo=args.threaddesk_repo.expanduser().resolve(),
        kiros_repo=args.kiros_repo.expanduser().resolve(),
        tollgate_repo=args.tollgate_repo.expanduser().resolve(),
        atlas_repo=args.atlas_repo,
        adapters_repo=args.adapters_repo,
        linked_tauri=linked_tauri if all(value is not None for value in linked_tauri) else None,
    )
