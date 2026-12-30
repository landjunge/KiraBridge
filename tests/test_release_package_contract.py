"""Synthetic release contracts only: no uv build, installer, daemon or user setup."""

import hashlib
import importlib.util
import io
import json
import tarfile
import zipfile
from pathlib import Path

import pytest

LICENSE = b"Synthetic isolated license\n"
EXPRESSION = "LicenseRef-Netzwerkpunkt-Personal-Use-1.0"
COMMIT = "a" * 40
VERSION = "0.8.0rc17"


def script(name):
    source = Path(__file__).resolve().parents[1] / "scripts" / (name + ".py")
    spec = importlib.util.spec_from_file_location("contract_" + name, source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def wheel(path, *, license_bytes=LICENSE, version=VERSION):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            f"kirabridge-{version}.dist-info/METADATA",
            (f"Name: kirabridge\nVersion: {version}\nLicense-Expression: {EXPRESSION}\n"),
        )
        archive.writestr(f"kirabridge-{version}.dist-info/licenses/LICENSE", license_bytes)


def package(tmp_path, target, *, legacy=False):
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    wheel(artifacts / "kirabridge-0.8.0rc17-py3-none-any.whl")
    files = {
        "LICENSE": LICENSE,
        "payload/LICENSE": LICENSE,
        "payload/pyproject.toml": f'[project]\nlicense = "{EXPRESSION}"\n'.encode(),
        "install.sh": b"exit 99\n",
        "installer/install.py": b"raise SystemExit(99)\n",
    }
    pin = {
        "version": VERSION,
        "source_commit": COMMIT,
        "license": EXPRESSION,
        "license_sha256": hashlib.sha256(LICENSE).hexdigest(),
    }
    if target.startswith("Darwin"):
        name, root = "KiraBridge-macos.tar.gz", "KiraBridge"
        files["wheel/kirabridge-0.8.0rc17-py3-none-any.whl"] = next(
            artifacts.glob("*.whl")
        ).read_bytes()
        pin.update(
            commit=COMMIT,
            platforms=["Darwin-x86_64", "Darwin-arm64"],
            wheel="wheel/kirabridge-0.8.0rc17-py3-none-any.whl",
        )
    else:
        root = f"KiraBridge-{VERSION}-{target}"
        name = root + ".tar.gz"
        pin["platform"] = target
    if legacy:
        pin.pop("license")
        pin.pop("license_sha256")
    pin["files"] = {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}
    files["release.json"] = json.dumps(pin).encode()
    with tarfile.open(artifacts / name, "w:gz") as archive:
        for key, data in files.items():
            info = tarfile.TarInfo(root + "/" + key)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    if not legacy:
        (artifacts / "LICENSE").write_bytes(LICENSE)
    return artifacts


LINUX_PIN = json.loads(
    (Path(__file__).resolve().parents[1] / "src/kirabridge/release-versions.json").read_text()
)["repositories"]["KIROS"]


def linux_metadata(inputs, version=VERSION):
    root = Path(__file__).resolve().parents[1]
    path = "src/kirabridge/release-versions.json"
    source = json.loads((root / path).read_text())
    assert source["repositories"]["KIROS"] == LINUX_PIN
    inputs[path] = json.dumps({**source, "version": version}).encode()
    inputs["pyproject.toml"] += b'dependencies = ["pypdf>=6.19,<7"]\n'
    inputs["uv.lock"] = (
        f'[[package]]\nname = "kirabridge"\nversion = "{version}"\n'
        'dependencies = [{name = "pypdf"}]\n[[package]]\nname = "pypdf"\nversion = "6.21.4"\n'
    ).encode()
    inputs["scripts/release-install.sh"] = (root / "scripts/release-install.sh").read_bytes()


class Prepared(Exception):
    pass


@pytest.mark.parametrize("target", ["Linux-x86_64", "Darwin-x86_64", "Darwin-arm64"])
def test_smoke_reaches_correct_isolated_preparation_for_actual_bundle_layout(
    tmp_path, monkeypatch, target
):
    module = script("release_smoke")
    artifacts = package(tmp_path, target)
    system, machine = target.split("-")
    monkeypatch.setattr(module.platform, "system", lambda: system)
    monkeypatch.setattr(module.platform, "machine", lambda: machine)

    def prepare(argv, **kwargs):
        if system == "Darwin":
            assert "prepare" in argv and "--service" in argv and "none" in argv
            assert "--prepare-only" not in argv and "--install-dir" not in argv
        else:
            assert "--prepare-only" in argv and "--install-dir" in argv
        raise Prepared

    monkeypatch.setattr(module, "run", prepare)
    with pytest.raises(Prepared):
        module.smoke(artifacts)


def uv_lock(version):
    return f'version = 1\n\n[[package]]\nname = "kirabridge"\nversion = "{version}"\n'.encode()


def version_sources(root, manifest, version):
    path = root / "src/kirabridge/release-versions.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(manifest)
    (root / "uv.lock").write_bytes(uv_lock(version))


@pytest.mark.parametrize("fault", ["manifest", "version"])
def test_intel_rejects_mismatched_pin_source_before_output(tmp_path, monkeypatch, fault):
    module = script("build_release")
    data = (Path(__file__).parents[1] / "src/kirabridge/release-versions.json").read_bytes()
    monkeypatch.setattr(module.sys, "platform", "darwin")
    monkeypatch.setattr(module.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(module, "git", lambda *args: "" if args[0] == "status" else COMMIT)
    monkeypatch.chdir(tmp_path)
    current = json.loads(data)["version"]
    version_sources(tmp_path, data, current)
    Path("pyproject.toml").write_text(
        f'[project]\nversion = "{VERSION if fault == "version" else current}"\n'
    )
    monkeypatch.setattr(
        module,
        "git_blob",
        lambda _, name: (tmp_path / name).read_bytes() + (b" " if fault == "manifest" else b""),
    )
    with pytest.raises(SystemExit, match="differ" if fault == "version" else "from the commit"):
        module.build(tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    "host,cpu", [("linux", "x86_64"), ("darwin", "arm64"), ("darwin", "x86_64")]
)
def test_builder_emits_license_asset_and_matching_manifest_for_host(
    tmp_path, monkeypatch, host, cpu
):
    module = script("build_release")
    monkeypatch.setattr(module, "RELEASE_VERSIONS", {**module.RELEASE_VERSIONS, "version": VERSION})
    # This fixture exercises source/license packaging; native Darwin packaging
    # has its own signed-app fixture and must never invoke Swift here.
    monkeypatch.setattr(module.sys, "platform", host)
    monkeypatch.setattr(module, "native_payload", lambda *a: ({}, {}, {}, {}))
    monkeypatch.setattr(module.platform, "machine", lambda: cpu)
    intel = host == "darwin" and cpu == "x86_64"
    manifest = "src/kirabridge/release-versions.json"
    data = (Path(__file__).parents[1] / manifest).read_bytes()
    version = json.loads(data)["version"] if intel else VERSION
    expected = (
        json.loads(data)["repositories"]
        if intel
        else {
            "THREADDESK": module.THREADDESK,
            "KIROS": module.KIROS,
            "TOLLGATE": module.TOLLGATE,
        }
    )
    selected = {}

    def pinned(name, value):
        def read(repo, *, pin):
            selected[name] = pin
            return value

        return read

    library = {"threaddesk/pyproject.toml": b"[project]\n"}
    monkeypatch.setattr(
        module, "threaddesk_library", pinned("THREADDESK", (expected["THREADDESK"], library))
    )
    kiros = {"kiros/kiros-0.1.0-py3-none-any.whl": b"kiros wheel"}
    monkeypatch.setattr(module, "kiros_wheel", pinned("KIROS", kiros))
    tollgate = {"tollgate/tollgate-1.0.12-py3-none-any.whl": b"tollgate wheel"}
    monkeypatch.setattr(module, "tollgate_wheel", pinned("TOLLGATE", tollgate))
    monkeypatch.chdir(tmp_path)
    inputs = {
        "LICENSE": LICENSE,
        "pyproject.toml": f'[project]\nversion = "{version}"\nlicense = "{EXPRESSION}"\n'.encode(),
        "uv.lock": b"version = 1\n",
        "installer/install.py": b"# fixture\n",
        "installer/desktop.py": b"# isolated desktop transaction fixture\n",
        "installer/presentation.py": b"# isolated presentation fixture\n",
        "installer/visible_terminal.py": b"# isolated visibility fixture\n",
        "src/kirabridge/terminal_design.py": b"# isolated renderer fixture\n",
        "src/kirabridge/install_ui.py": b"# isolated UI fixture\n",
        "scripts/release-install.sh": b"# @PLATFORM@ @SOURCE@\n",
        "docs/INSTALL-MACOS.md": b"Fixture\n",
        f"docs/RELEASE-{version}.md": b"Fixture\n",
    }
    if intel:
        inputs[manifest] = data
        inputs["uv.lock"] = uv_lock(version)
    if host == "linux":
        linux_metadata(inputs)
        for name in ("README.md", "prepare.py", "pyproject.toml", "serve.py", "uv.lock"):
            inputs[f"integrations/chat-events/{name}"] = name.encode()
        monkeypatch.setattr(module, "pinned_wheel", lambda *args: kiros)
    for name, data in inputs.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def git(*args):
        if args == ("status", "--porcelain"):
            return ""
        if args == ("rev-parse", "HEAD"):
            return COMMIT
        if args[0] == "show":
            return "1"
        assert args == ("ls-files",)
        return "\n".join(inputs)

    def fake_uv(argv, **kwargs):
        assert argv[:3] == ["uv", "build", "--wheel"]
        wheel(Path(argv[-1]) / f"kirabridge-{version}-py3-none-any.whl", version=version)

    monkeypatch.setattr(module, "git", git)
    monkeypatch.setattr(module.subprocess, "run", fake_uv)
    monkeypatch.setattr(
        module.subprocess, "check_output", lambda argv: inputs[argv[-1].split(":", 1)[1]]
    )
    output = tmp_path / "output"
    module.build(output)
    assert selected == (expected if host == "darwin" else {})
    if host == "darwin":
        assert [p.name for p in output.glob("*.tar.gz")] == ["KiraBridge-macos.tar.gz"]
    else:
        assert not (output / "KiraBridge-macos.tar.gz").exists()
    assert (output / "LICENSE").read_bytes() == LICENSE
    assert "  LICENSE\n" in (output / "SHA256SUMS").read_text()
    for path in output.glob("*.tar.gz"):
        with tarfile.open(path) as archive:
            pin = json.load(
                archive.extractfile(next(x for x in archive if x.name.endswith("/release.json")))
            )
        assert pin["license"] == EXPRESSION
        assert pin["license_sha256"] == hashlib.sha256(LICENSE).hexdigest()
        assert pin["source_commit"] == COMMIT
        if path.name == "KiraBridge-macos.tar.gz":
            assert pin["threaddesk"] == expected["THREADDESK"]
            assert (
                pin["files"]["threaddesk/pyproject.toml"]
                == hashlib.sha256(b"[project]\n").hexdigest()
            )
            assert pin["kiros"] == {"commit": expected["KIROS"], "wheel": next(iter(kiros))}
            assert pin["files"][next(iter(kiros))] == hashlib.sha256(b"kiros wheel").hexdigest()
            assert pin["tollgate"] == {
                "commit": expected["TOLLGATE"],
                "wheel": next(iter(tollgate)),
            }
            assert (
                pin["files"][next(iter(tollgate))] == hashlib.sha256(b"tollgate wheel").hexdigest()
            )
        else:
            assert pin["kiros"] == {"commit": LINUX_PIN, "wheel": next(iter(kiros))}
            assert pin["files"][next(iter(kiros))] == hashlib.sha256(b"kiros wheel").hexdigest()
            assert "tollgate" not in pin and "native_apps" not in pin
        descriptor = pin["presentation"]
        assert descriptor["schema"] == "kirabridge.installer.presentation.v1"
        assert descriptor["palette"] == "#F06DB0"
        assert descriptor["output"] == "human-stderr-only"
        for name, digest in descriptor["assets"].items():
            with tarfile.open(path) as archive:
                member = next(item for item in archive if item.name.endswith("/" + name))
                data = archive.extractfile(member).read()
            assert hashlib.sha256(data).hexdigest() == digest
        if path.name == "KiraBridge-macos.tar.gz":
            assert "installer/visible_terminal.py" in pin["files"]


def test_explicit_linux_server_includes_only_pinned_headless_wheel(tmp_path, monkeypatch):
    version = json.loads(
        (Path(__file__).parents[1] / "src/kirabridge/release-versions.json").read_text()
    )["version"]
    module = script("build_release")
    original_platform = module.sys.platform
    monkeypatch.setattr(module.sys, "platform", "darwin")
    monkeypatch.chdir(tmp_path)
    inputs = {
        "LICENSE": LICENSE,
        "pyproject.toml": f'[project]\nversion = "{version}"\nlicense = "{EXPRESSION}"\n'.encode(),
        "uv.lock": b"version = 1\n",
        "installer/install.py": b"# installer\n",
        "installer/presentation.py": b"# presentation\n",
        "src/kirabridge/terminal_design.py": b"# design\n",
        "src/kirabridge/install_ui.py": b"# ui\n",
        "scripts/release-install.sh": (
            Path(__file__).resolve().parents[1] / "scripts/release-install.sh"
        ).read_bytes(),
        f"docs/RELEASE-{version}.md": b"Fixture\n",
        "docs/INSTALL-LINUX-SERVER.de.md": b"de\n",
        "docs/INSTALL-LINUX-SERVER.md": b"en\n",
    }
    events = ("README.md", "prepare.py", "pyproject.toml", "serve.py", "uv.lock")
    inputs.update({f"integrations/chat-events/{name}": name.encode() for name in events})
    linux_metadata(inputs, version)
    inputs["integrations/chat-events/check_protocol.py"] = b"local test host"
    for name, data in inputs.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def git(*args):
        if args == ("status", "--porcelain"):
            return ""
        if args == ("rev-parse", "HEAD"):
            return COMMIT
        if args == ("ls-files",):
            return "\n".join(inputs)
        raise AssertionError(args)

    def fake_uv(*args, **kwargs):
        raise AssertionError("linux-server target must not build a wheel")

    monkeypatch.setattr(module, "git", git)
    monkeypatch.setattr(module.subprocess, "run", fake_uv)
    monkeypatch.setattr(
        module.subprocess,
        "check_output",
        lambda argv: inputs[argv[-1].split(":", 1)[1]],
    )
    output = tmp_path / "server-out"
    repo = tmp_path / "pinned-kiros"
    wheel_name = "kiros/kiros-0.1.0-py3-none-any.whl"

    def fake_kiros(path, pin, name, paths):
        assert (pin, name, paths) == (LINUX_PIN, "kiros", ("src", "pyproject.toml", "LICENSE"))
        assert path == repo
        return {wheel_name: b"headless"}

    monkeypatch.setattr(module, "pinned_wheel", fake_kiros)
    module.build(output, target="linux-server", kiros_repo=repo)
    archive = output / f"KiraBridge-{version}-Linux-x86_64.tar.gz"
    assert archive.is_file()
    assert not (output / "KiraBridge-macos.tar.gz").exists()
    sidecar = (output / (archive.name + ".sha256")).read_text().split()[0]
    assert sidecar == hashlib.sha256(archive.read_bytes()).hexdigest()
    with tarfile.open(archive) as packed:
        pin = json.load(
            packed.extractfile(next(item for item in packed if item.name.endswith("/release.json")))
        )
        names = {item.name.split("/", 1)[1] for item in packed.getmembers()}
        bootstrap = (
            packed.extractfile(archive.name.removesuffix(".tar.gz") + "/install.sh").read().decode()
        )
        for name, digest in pin["files"].items():
            member = packed.extractfile(archive.name.removesuffix(".tar.gz") + "/" + name)
            assert hashlib.sha256(member.read()).hexdigest() == digest
        packed.extractall(tmp_path / "extracted", filter="data")
    assert pin["version"] == version and pin["platform"] == "Linux-x86_64"
    assert pin["source_commit"] == pin["commit"] == COMMIT
    assert f"--linux-kiros '{LINUX_PIN}'" in bootstrap and "--linux-uv" in bootstrap
    assert "action=prepare" in bootstrap
    assert pin["kiros"] == {"commit": LINUX_PIN, "wheel": wheel_name}
    assert pin["files"][wheel_name] == hashlib.sha256(b"headless").hexdigest()
    for name in events:
        member = f"payload/integrations/chat-events/{name}"
        assert member in names
        assert pin["files"][member] == hashlib.sha256(name.encode()).hexdigest()
    assert "payload/integrations/chat-events/check_protocol.py" not in names
    assert [name for name in names if name.endswith(".whl")] == [wheel_name]
    assert not any(name.startswith(("native/", "tollgate/")) for name in names)
    assert pin["role"] == "linux-server"
    assert pin["gui_parity"] is False
    assert pin["service"] == "systemd-user"
    assert "installer/install.py" in names
    assert "INSTALL-DE.md" in names
    assert "INSTALL-EN.md" in names
    assert pin["files"]["installer/install.py"] == hashlib.sha256(b"# installer\n").hexdigest()
    monkeypatch.setattr(module.sys, "platform", original_platform)
    check_headless_receipt(
        tmp_path / "extracted" / archive.name.removesuffix(".tar.gz"), monkeypatch, pin
    )


def check_headless_receipt(bundle, monkeypatch, pin):
    """Feed the generated package to the installer parser with a stub interpreter and uv."""
    import shutil

    installer = script("../installer/install")
    monkeypatch.setattr(installer, "__file__", str(bundle / "installer/install.py"))
    root = bundle.parent / "runtime"
    shutil.copytree(bundle / "payload", root)
    binaries = root / ".venv/bin"
    binaries.mkdir(parents=True)
    (binaries / "python3").write_text("fixture")
    (root / ".kirabridge-source").write_text(COMMIT)
    installs = []

    def fake_run(argv, **kwargs):
        if argv[1:3] == ["pip", "install"]:
            assert argv[-1] == bundle / pin["kiros"]["wheel"]
            installs.append(argv)
            (binaries / "kiros").write_bytes(b"fixture")
        elif argv[-1] == "--version":
            return b"kiros 0.1.0"
        elif "kirabridge.__version__" in argv[-1]:
            return pin["version"].encode()
        elif "pypdf.__version__" in argv[-1]:
            return b"6.21.4"
        else:
            assert argv[-1] == "import kirabridge.kiros_api"

    prefix = bundle.parent / "unused"
    monkeypatch.setattr(installer, "run", fake_run)
    monkeypatch.setattr(installer.signal, "signal", lambda *a: None)
    monkeypatch.setattr(installer.os, "umask", lambda *_: None)
    argv = [
        "install.py",
        "prepare",
        "--release-root",
        str(root),
        "--prefix",
        str(prefix),
        "--service",
        "none",
        "--linux-kiros",
        LINUX_PIN,
        "--linux-uv",
        "/fixture/uv",
    ]
    monkeypatch.setattr(installer.sys, "argv", argv[:-2])
    with pytest.raises(SystemExit) as exc:
        installer._main()
    assert exc.value.code == 2 and not installs
    monkeypatch.setattr(installer.sys, "argv", argv)
    installer._main()
    receipt = json.loads((root / "release.json").read_text())
    assert len(installs) == 1 and not prefix.exists()
    assert receipt["kiros"] == LINUX_PIN
    assert receipt["kiros_wheel_sha256"] == pin["files"][pin["kiros"]["wheel"]]
    assert receipt["kiros_launcher_sha256"] == installer.sha(binaries / "kiros")


def rewrite_archive(artifacts, change):
    path = next(artifacts.glob("*.tar.gz"))
    with tarfile.open(path) as archive:
        files = {item.name: archive.extractfile(item).read() for item in archive}
    change(files)
    with tarfile.open(path, "w:gz") as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


@pytest.mark.parametrize(
    "target,old_name", [("Darwin-x86_64", False), ("Darwin-arm64", True), ("Linux-x86_64", False)]
)
def test_legacy_packages_require_pinned_license_copies_and_metadata(tmp_path, target, old_name):
    module = script("release_smoke")
    artifacts = package(tmp_path, target, legacy=True)
    if old_name:
        next(artifacts.glob("*.tar.gz")).rename(artifacts / f"KiraBridge-{VERSION}-{target}.tar.gz")
    if target.startswith("Linux"):

        def use_legacy_sums(files):
            key = next(name for name in files if name.endswith("/release.json"))
            pin = json.loads(files[key])
            entries = pin.pop("files")
            files[key] = json.dumps(pin).encode()
            root = key.rsplit("/", 1)[0]
            files[root + "/SHA256SUMS"] = "".join(
                digest + "  " + name + "\n" for name, digest in entries.items()
            ).encode()

        rewrite_archive(artifacts, use_legacy_sums)
    folder = tmp_path / "extracted"
    folder.mkdir()
    _, _, pin, separate = module.package_contract(artifacts, folder, target)
    assert pin["license"] == EXPRESSION and pin["source_commit"] == COMMIT
    assert not separate  # Old packages are never reported to have a separate asset.


@pytest.mark.parametrize("corruption", ["asset", "missing_asset", "wheel", "pin", "escape"])
def test_package_rejects_license_pin_and_archive_corruption_before_preparation(
    tmp_path, corruption
):
    module = script("release_smoke")
    artifacts = package(tmp_path, "Linux-x86_64")
    if corruption == "asset":
        (artifacts / "LICENSE").write_bytes(b"changed license")
    elif corruption == "missing_asset":
        (artifacts / "LICENSE").unlink()
    elif corruption == "wheel":
        wheel(next(artifacts.glob("*.whl")), license_bytes=b"changed license")
    else:

        def corrupt(files):
            if corruption == "escape":
                files["../must-not-exist"] = b"escape"
            else:
                key = next(name for name in files if name.endswith("/release.json"))
                pin = json.loads(files[key])
                pin["source_commit"] = "not-a-commit"
                files[key] = json.dumps(pin).encode()

        rewrite_archive(artifacts, corrupt)
    folder = tmp_path / "extracted"
    folder.mkdir()
    with pytest.raises((RuntimeError, AssertionError)):
        module.package_contract(artifacts, folder, "Linux-x86_64")
    assert not (tmp_path / "must-not-exist").exists()


def test_release_version_source_validates_exact_fields_and_full_pins(tmp_path):
    module = script("build_release")
    source = Path(module.__file__).resolve().parents[1] / "src/kirabridge/release-versions.json"
    expected = json.loads(source.read_text())
    loaded = module.load_release_versions(source)
    from kirabridge import __version__

    assert loaded["version"] == __version__
    assert set(loaded) == {"version", "THREADDESK", "KIROS", "TOLLGATE"}
    assert all(len(loaded[name]) == 40 for name in ("THREADDESK", "KIROS", "TOLLGATE"))
    cases = [
        "{broken",
        json.dumps({**expected, "unknown": True}),
        json.dumps({**expected, "version": "bad"}),
        json.dumps({**expected, "repositories": {"KIROS": "f" * 40}}),
        json.dumps({**expected, "repositories": {**expected["repositories"], "KIROS": "a" * 39}}),
        json.dumps(
            {**expected, "repositories": {**expected["repositories"], "THREADDESK": "0" * 40}}
        ),
        json.dumps(expected).replace(
            '"schema": "kirabridge.release-versions.v1",',
            '"schema": "kirabridge.release-versions.v1", '
            '"schema": "kirabridge.release-versions.v1",',
            1,
        ),
        json.dumps(expected).replace(
            json.dumps(expected["repositories"]),
            json.dumps(expected["repositories"])[:-1]
            + ', "KIROS": '
            + json.dumps(expected["repositories"]["KIROS"])
            + "}",
            1,
        ),
    ]
    for index, content in enumerate(cases):
        candidate = tmp_path / f"release-{index}.json"
        candidate.write_text(content)
        with pytest.raises(ValueError):
            module.load_release_versions(candidate)
    changed = {**expected, "version": "0.8.0rc90"}
    candidate = tmp_path / "release-changed.json"
    candidate.write_text(json.dumps(changed))
    assert module.load_release_versions(candidate)["version"] == changed["version"]
    for stable in ("1.2.3", "1.2.3a1", "1.2.3b2", "1.2.3rc3"):
        candidate.write_text(json.dumps({**expected, "version": stable}))
        assert module.load_release_versions(candidate)["version"] == stable


def test_desktop_wheel_sources_use_the_packaged_pins(monkeypatch):
    from unittest.mock import Mock, call

    module = script("build_release")
    source = Path(module.__file__).resolve().parents[1] / "src/kirabridge/release-versions.json"
    values = module.load_release_versions(source)
    assert (module.THREADDESK, module.KIROS, module.TOLLGATE) == (
        values["THREADDESK"],
        values["KIROS"],
        values["TOLLGATE"],
    )
    wheel_source = Mock()
    monkeypatch.setattr(module, "pinned_wheel", wheel_source)
    module.kiros_wheel(Path("KirOS"))
    module.tollgate_wheel(Path("TollGate"))
    assert wheel_source.call_args_list == [
        call(Path("KirOS"), module.KIROS, "kiros", ("src", "pyproject.toml", "LICENSE")),
        call(
            Path("TollGate"),
            module.TOLLGATE,
            "tollgate",
            ("src", "pyproject.toml", "LICENSE", "README.md"),
        ),
    ]


def test_builder_bundles_threaddesk_library_at_the_desktop_pin(tmp_path, monkeypatch):
    import subprocess

    module = script("build_release")
    assert module.THREADDESK == module.load_release_versions()["THREADDESK"]
    repo = tmp_path / "threaddesk"
    (repo / "src/threaddesk").mkdir(parents=True)
    (repo / "src/threaddesk/__init__.py").write_text("")
    (repo / "pyproject.toml").write_text("[project]\n")
    (repo / "tests").mkdir()
    (repo / "tests/test_x.py").write_text("")
    env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(tmp_path)}
    for argv in (
        ["init", "-q"],
        ["add", "."],
        ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"],
    ):
        subprocess.run(["git", "-C", str(repo), *argv], check=True, env=env)
    pin = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    monkeypatch.setattr(module, "THREADDESK", pin)
    assert module.threaddesk_library(repo) == (
        pin,
        {"threaddesk/pyproject.toml": b"[project]\n", "threaddesk/src/threaddesk/__init__.py": b""},
    )
    # The maintenance launcher resolves this one script relative to its pinned src.
    (repo / "src/threaddesk/storage").mkdir()
    (repo / "src/threaddesk/storage/maintenance_launch.py").touch()
    (repo / "scripts").mkdir()
    report = repo / "scripts/agent_reports.py"
    report.write_text("pinned")
    (repo / "scripts/other.py").touch()
    for argv in (
        ["add", "."],
        ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "td"],
    ):
        subprocess.run(["git", "-C", str(repo), *argv], check=True, env=env)
    head = module.git("-C", str(repo), "rev-parse", "HEAD")
    report.write_text("uncommitted")
    _, files = module.threaddesk_library(repo, pin=head)
    assert files["threaddesk/scripts/agent_reports.py"] == b"pinned"
    assert "threaddesk/scripts/other.py" not in files
    assert "threaddesk/scripts/agent_reports.py" not in module.threaddesk_library(repo, pin=pin)[1]
    monkeypatch.setattr(module, "THREADDESK", "c" * 40)
    with pytest.raises((SystemExit, subprocess.CalledProcessError)):
        module.threaddesk_library(repo)


def test_builder_builds_kiros_wheel_at_the_pin_reproducibly(tmp_path, monkeypatch):
    import subprocess

    module = script("build_release")
    repo = tmp_path / "kiros"
    (repo / "src/kiros").mkdir(parents=True)
    (repo / "src/kiros/cli.py").write_text("def main():\n    return 0\n")
    (repo / "pyproject.toml").write_text('[project]\nname = "kiros"\n')
    (repo / "LICENSE").write_text("license\n")
    (repo / "tests").mkdir()
    (repo / "tests/test_x.py").write_text("")
    env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(tmp_path)}
    for argv in (
        ["init", "-q"],
        ["add", "."],
        ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"],
    ):
        subprocess.run(["git", "-C", str(repo), *argv], check=True, env=env)
    pin = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    epoch = subprocess.check_output(
        ["git", "-C", str(repo), "show", "-s", "--format=%ct", pin], text=True
    ).strip()
    monkeypatch.setattr(module, "KIROS", pin)
    seen = []

    real_run = subprocess.run

    def fake_uv(argv, **kwargs):
        if argv[0] != "uv":
            return real_run(argv, **kwargs)
        env = kwargs["env"]
        source, out = Path(argv[-1]), Path(argv[argv.index("--out-dir") + 1])
        seen.append((sorted(p.relative_to(source).as_posix() for p in source.rglob("*")), env))
        out.mkdir()
        (out / "kiros-0.1.0-py3-none-any.whl").write_bytes(b"built")

    monkeypatch.setattr(module.subprocess, "run", fake_uv)
    assert module.kiros_wheel(repo) == {"kiros/kiros-0.1.0-py3-none-any.whl": b"built"}
    files, uv_env = seen[0]
    assert files == ["LICENSE", "pyproject.toml", "src", "src/kiros", "src/kiros/cli.py"]
    assert uv_env["SOURCE_DATE_EPOCH"] == epoch
    monkeypatch.setattr(module, "KIROS", "c" * 40)
    with pytest.raises((SystemExit, subprocess.CalledProcessError)):
        module.kiros_wheel(repo)


def test_release_runtime_includes_pdf_reader_without_tollgate_server():
    import tomllib

    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text())
    lock = tomllib.loads((root / "uv.lock").read_text())
    (host,) = (item for item in lock["package"] if item["name"] == "kirabridge")
    runtime = {item["name"] for item in host["dependencies"]}
    assert "pypdf>=6.19,<7" in project["project"]["dependencies"]
    assert "pypdf" in runtime
    assert {"name": "pypdf", "specifier": ">=6.19,<7"} in host["metadata"]["requires-dist"]
    assert "fastapi" not in runtime
    assert not any(
        "standard" in dep for dep in project["project"]["dependencies"] if dep.startswith("uvicorn")
    )


def test_pdf_reader_can_open_an_in_memory_document():
    from pypdf import PdfReader, PdfWriter

    document = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.write(document)
    document.seek(0)
    assert len(PdfReader(document).pages) == 1


@pytest.mark.parametrize("bad", ["pin", "pdf", "version", "lock"])
def test_linux_refuses_inconsistent_source_before_wheel(tmp_path, monkeypatch, bad):
    module = script("build_release")
    monkeypatch.chdir(tmp_path)
    inputs = {"pyproject.toml": f'[project]\nversion="{VERSION}"\n'.encode()}
    linux_metadata(inputs)
    path = Path("src/kirabridge/release-versions.json")
    path.parent.mkdir(parents=True)
    if bad == "pin":
        inputs[str(path)] = inputs[str(path)].replace(LINUX_PIN.encode(), b"0" * 40)
    elif bad == "pdf":
        inputs["pyproject.toml"] = inputs["pyproject.toml"].replace(b"pypdf", b"other")
    elif bad == "lock":
        inputs["uv.lock"] = inputs["uv.lock"].replace(b"pypdf", b"other")
    else:
        inputs[str(path)] = inputs[str(path)].replace(VERSION.encode(), b"9.9.9")
    path.write_bytes(inputs[str(path)])
    monkeypatch.setattr(module, "git_blob", lambda commit, key: inputs[key])
    with pytest.raises((SystemExit, ValueError)):
        module.linux_kiros_pin(COMMIT, VERSION)


@pytest.mark.parametrize(
    ("version", "valid_hash", "accepted"),
    [
        ("uv 0.11.6", True, True),
        ("uv 0.11.6 (x86_64-unknown-linux-gnu)", True, True),
        ("uv 0.11.60 (x86_64-unknown-linux-gnu)", True, False),
        ("uv 0.11.6 (aarch64-unknown-linux-gnu)", True, False),
        ("uv 0.11.6 (x86_64-unknown-linux-gnu)", False, False),
    ],
)
def test_linux_bootstrap_hands_off_verified_pin_once(tmp_path, version, valid_hash, accepted):
    """Only shell control flow. Neither uv nor the release interpreter is real."""
    import os
    import platform
    import subprocess

    if platform.system() != "Linux" or platform.machine() != "x86_64" or os.getuid() == 0:
        pytest.skip("requires a non-root Linux x86_64 user")
    info = platform.freedesktop_os_release()
    if (info["ID"], info["VERSION_ID"]) not in {("debian", "13"), ("ubuntu", "24.04")}:
        pytest.skip("requires supported Linux userland")
    bundle = tmp_path / "fixture"
    tools = tmp_path / "tools"
    root = tmp_path / "runtime"
    tools.mkdir()
    (bundle / "installer").mkdir(parents=True)
    (bundle / "payload").mkdir()
    template = (Path(__file__).parents[1] / "scripts/release-install.sh").read_text()
    script_path = bundle / "install.sh"
    script_path.write_text(
        template.replace("@PLATFORM@", "Linux-x86_64")
        .replace("@SOURCE@", COMMIT)
        .replace("@VERSION@", VERSION)
        .replace("@KIROS@", LINUX_PIN)
    )
    (bundle / "installer/install.py").write_text("raise AssertionError")
    (bundle / "installer/presentation.py").write_text("pass")
    for name, body in {
        "curl": 'echo download >> "$HOME/trace"; exit 90',
        "python3": "exit 0",
        "uv": """if [ "$1" = --version ]; then echo "$TEST_VERSION"; exit; fi
test "$1" = sync
echo sync >> "$HOME/trace"
mkdir -p "$3/.venv/bin"
cp "$HOME/tools/stub" "$3/.venv/bin/python3"
""",
        "stub": """test -d "$HOME/runtime.installer-lock"
echo "$@" >> "$HOME/trace"
touch "$HOME/runtime/release.json"
""",
    }.items():
        tool = tools / name
        tool.write_text("#!/bin/sh\nset -eu\n" + body + "\n")
        tool.chmod(0o700)
    if valid_hash:
        # Bind the synthetic bootstrap to this stub instead of the release executable.
        script_path.write_text(
            script_path.read_text().replace(
                "c9f7ca00a5e1c4f2a6dd96db91097bec5b76a53a483818e8ee746e9c7440547a",
                hashlib.sha256((tools / "uv").read_bytes()).hexdigest(),
            )
        )
    (bundle / "SHA256SUMS").write_text(
        hashlib.sha256(script_path.read_bytes()).hexdigest() + "  install.sh\n"
    )
    env = dict(HOME=str(tmp_path), PATH=f"{tools}:/usr/bin:/bin", TMPDIR=str(tmp_path))
    command = [
        "/bin/sh",
        str(script_path),
        "--yes",
        "--service",
        "none",
        "--install-dir",
        str(root),
    ]
    env["TEST_VERSION"] = version
    if not accepted:
        result = subprocess.run(command, env=env, timeout=10, capture_output=True)
        assert result.returncode != 0 and not root.exists()
        assert (tmp_path / "trace").read_text().splitlines() == ["download"]
        assert not (tmp_path / "runtime.installer-lock").exists()
        return
    for action in (["--prepare-only"], []):
        subprocess.run(command + action, env=env, check=True, timeout=10, capture_output=True)
        assert not (tmp_path / "runtime.installer-lock").exists()
    trace = (tmp_path / "trace").read_text().splitlines()
    assert len(trace) == 3 and trace[0] == "sync"
    for line, action in zip(trace[1:], ("prepare", "install"), strict=True):
        assert line.startswith(f"-I {bundle}/installer/install.py {action} --release-root {root} ")
        assert f"--linux-kiros {LINUX_PIN} --linux-uv {tools}/uv" in line
    (root / "release.json").unlink()
    result = subprocess.run(command, env=env, timeout=10, capture_output=True)
    assert result.returncode != 0 and (tmp_path / "trace").read_text().splitlines() == trace
