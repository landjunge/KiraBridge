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


def wheel(path, *, license_bytes=LICENSE):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "kirabridge-0.8.0rc17.dist-info/METADATA",
            (f"Name: kirabridge\nVersion: {VERSION}\nLicense-Expression: {EXPRESSION}\n"),
        )
        archive.writestr("kirabridge-0.8.0rc17.dist-info/licenses/LICENSE", license_bytes)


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


@pytest.mark.parametrize("host", ["linux", "darwin"])
def test_builder_emits_license_asset_and_matching_manifest_for_host(tmp_path, monkeypatch, host):
    module = script("build_release")
    monkeypatch.setattr(module, "RELEASE_VERSIONS", {**module.RELEASE_VERSIONS, "version": VERSION})
    # This fixture exercises source/license packaging; native Darwin packaging
    # has its own signed-app fixture and must never invoke Swift here.
    monkeypatch.setattr(module.sys, "platform", host)
    monkeypatch.setattr(module, "native_payload", lambda *a: ({}, {}, {}, {}))
    library = {"threaddesk/pyproject.toml": b"[project]\n"}
    monkeypatch.setattr(module, "threaddesk_library", lambda *a: ("b" * 40, library))
    kiros = {"kiros/kiros-0.1.0-py3-none-any.whl": b"kiros wheel"}
    monkeypatch.setattr(module, "kiros_wheel", lambda repo: kiros)
    tollgate = {"tollgate/tollgate-1.0.12-py3-none-any.whl": b"tollgate wheel"}
    monkeypatch.setattr(module, "tollgate_wheel", lambda repo: tollgate)
    monkeypatch.chdir(tmp_path)
    inputs = {
        "LICENSE": LICENSE,
        "pyproject.toml": f'[project]\nversion = "{VERSION}"\nlicense = "{EXPRESSION}"\n'.encode(),
        "uv.lock": b"version = 1\n",
        "installer/install.py": b"# fixture\n",
        "installer/desktop.py": b"# isolated desktop transaction fixture\n",
        "installer/presentation.py": b"# isolated presentation fixture\n",
        "installer/visible_terminal.py": b"# isolated visibility fixture\n",
        "src/kirabridge/terminal_design.py": b"# isolated renderer fixture\n",
        "src/kirabridge/install_ui.py": b"# isolated UI fixture\n",
        "scripts/release-install.sh": b"# @PLATFORM@ @SOURCE@\n",
        "docs/INSTALL-MACOS.md": b"Fixture\n",
        f"docs/RELEASE-{VERSION}.md": b"Fixture\n",
    }
    if host == "linux":
        events = ("README.md", "prepare.py", "pyproject.toml", "serve.py", "uv.lock")
        inputs.update({f"integrations/chat-events/{name}": name.encode() for name in events})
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
        wheel(Path(argv[-1]) / "kirabridge-0.8.0rc17-py3-none-any.whl")

    monkeypatch.setattr(module, "git", git)
    monkeypatch.setattr(module.subprocess, "run", fake_uv)
    monkeypatch.setattr(
        module.subprocess, "check_output", lambda argv: inputs[argv[-1].split(":", 1)[1]]
    )
    output = tmp_path / "output"
    module.build(output)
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
            assert pin["threaddesk"] == "b" * 40
            assert (
                pin["files"]["threaddesk/pyproject.toml"]
                == hashlib.sha256(b"[project]\n").hexdigest()
            )
            assert pin["kiros"] == {"commit": module.KIROS, "wheel": next(iter(kiros))}
            assert pin["files"][next(iter(kiros))] == hashlib.sha256(b"kiros wheel").hexdigest()
            assert pin["tollgate"] == {"commit": module.TOLLGATE, "wheel": next(iter(tollgate))}
            assert (
                pin["files"][next(iter(tollgate))] == hashlib.sha256(b"tollgate wheel").hexdigest()
            )
        else:
            assert pin["kiros"] == {"commit": module.KIROS, "wheel": next(iter(kiros))}
            assert pin["files"][next(iter(kiros))] == hashlib.sha256(b"kiros wheel").hexdigest()
            assert "tollgate" not in pin and "native_apps" not in pin
        descriptor = pin["presentation"]
        assert descriptor["schema"] == "kirabridge.installer.presentation.v1"
        assert descriptor["palette"] == "#F06DB0"
        assert descriptor["output"] == "human-stderr-only"
        for name, expected in descriptor["assets"].items():
            with tarfile.open(path) as archive:
                member = next(item for item in archive if item.name.endswith("/" + name))
                data = archive.extractfile(member).read()
            assert hashlib.sha256(data).hexdigest() == expected
        if path.name == "KiraBridge-macos.tar.gz":
            assert "installer/visible_terminal.py" in pin["files"]


def test_explicit_linux_server_includes_only_pinned_headless_wheel(tmp_path, monkeypatch):
    module = script("build_release")
    monkeypatch.setattr(module, "RELEASE_VERSIONS", {**module.RELEASE_VERSIONS, "version": VERSION})
    monkeypatch.setattr(module.sys, "platform", "darwin")
    monkeypatch.chdir(tmp_path)
    inputs = {
        "LICENSE": LICENSE,
        "pyproject.toml": f'[project]\nversion = "{VERSION}"\nlicense = "{EXPRESSION}"\n'.encode(),
        "uv.lock": b"version = 1\n",
        "installer/install.py": b"# installer\n",
        "installer/presentation.py": b"# presentation\n",
        "src/kirabridge/terminal_design.py": b"# design\n",
        "src/kirabridge/install_ui.py": b"# ui\n",
        "scripts/release-install.sh": (
            Path(__file__).resolve().parents[1] / "scripts/release-install.sh"
        ).read_bytes(),
        f"docs/RELEASE-{VERSION}.md": b"Fixture\n",
        "docs/INSTALL-LINUX-SERVER.de.md": b"de\n",
        "docs/INSTALL-LINUX-SERVER.md": b"en\n",
    }
    events = ("README.md", "prepare.py", "pyproject.toml", "serve.py", "uv.lock")
    inputs.update({f"integrations/chat-events/{name}": name.encode() for name in events})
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

    def fake_kiros(path):
        assert path == repo
        return {wheel_name: b"headless"}

    monkeypatch.setattr(module, "kiros_wheel", fake_kiros)
    module.build(output, target="linux-server", kiros_repo=repo)
    archive = output / f"KiraBridge-{VERSION}-Linux-x86_64.tar.gz"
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
    assert f"--linux-kiros '{module.KIROS}'" in bootstrap and "--linux-uv" in bootstrap
    assert "action=prepare" in bootstrap
    assert pin["kiros"] == {"commit": module.KIROS, "wheel": wheel_name}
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


def test_release_version_source_matches_python_and_uv_metadata():
    import tomllib

    module = script("build_release")
    root = Path(module.__file__).resolve().parents[1]
    expected = module.RELEASE_VERSIONS["version"]
    assert tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"] == expected
    lock = tomllib.loads((root / "uv.lock").read_text())
    package = next(item for item in lock["package"] if item["name"] == "kirabridge")
    assert package["version"] == expected
    init_source = (root / "src/kirabridge/__init__.py").read_text()
    assert 'load_release_versions()["version"]' in init_source
    package_config = tomllib.loads((root / "pyproject.toml").read_text())
    wheel_config = package_config["tool"]["hatch"]["build"]["targets"]["wheel"]
    assert "include" not in wheel_config
    from hatchling.builders.wheel import WheelBuilder

    wheel_paths = {
        item.distribution_path for item in WheelBuilder(str(root)).recurse_included_files()
    }
    assert {
        "kirabridge/cli.py",
        "kirabridge/__init__.py",
        "kirabridge/release-versions.json",
        "kirabridge/release_versions.py",
        "kirabridge/workplan_opencode_tui.mjs",
    } <= wheel_paths


def test_kiros_pin_workflow_updates_only_central_release_source():
    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github/workflows/kiros-pin.yml").read_text()
    assert 'source["repositories"]["KIROS"] = sys.argv[1]' in workflow
    assert "git add src/kirabridge/release-versions.json" in workflow
    assert "sed -i" not in workflow
    assert "git add scripts/build_release.py" not in workflow


def test_release_version_validator_matches_desktop_version_contract(tmp_path):
    import subprocess

    release = script("build_release")
    desktop = script("build_desktop_app")
    canonical = Path(release.__file__).resolve().parents[1] / "src/kirabridge/release-versions.json"
    expected = json.loads(canonical.read_text())
    version_source = tmp_path / "release-versions.json"
    repo = tmp_path / "source"
    repo.mkdir()
    env = {
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "HOME": str(tmp_path),
    }
    subprocess.run(["git", "init", "-q", str(repo)], check=True, env=env)
    project = repo / "pyproject.toml"
    for index, version in enumerate(("1.2.3", "1.2.3a1", "1.2.3b2", "1.2.3rc3")):
        project.write_text(f'[project]\nversion = "{version}"\n')
        subprocess.run(["git", "-C", str(repo), "add", "pyproject.toml"], check=True, env=env)
        subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "-c",
                "user.name=test",
                "-c",
                "user.email=test@example.invalid",
                "commit",
                "-qm",
                str(index),
            ],
            check=True,
            env=env,
        )
        version_source.write_text(json.dumps({**expected, "version": version}))
        assert release.load_release_versions(version_source)["version"] == version
        assert desktop._release_source(repo)[1] == version


def test_release_manifest_imports_from_an_isolated_installed_package_layout(tmp_path):
    import os
    import shutil
    import subprocess
    import sys

    module = script("build_release")
    root = Path(module.__file__).resolve().parents[1]
    installed = tmp_path / "site-packages"
    package = installed / "kirabridge"
    package.mkdir(parents=True)
    for name in ("__init__.py", "release_versions.py", "release-versions.json"):
        shutil.copy2(root / "src/kirabridge" / name, package / name)
    env = dict(os.environ, PYTHONPATH=str(installed), PYTHONNOUSERSITE="1")
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import json, kirabridge; "
            "from kirabridge.release_versions import VERSION_FILE, load_release_versions; "
            "print(json.dumps({'version': kirabridge.__version__, "
            "'manifest': VERSION_FILE.is_file(), 'pins': load_release_versions()['THREADDESK']}))",
        ],
        cwd=tmp_path,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    installed_result = json.loads(result.stdout)
    assert installed_result["manifest"] is True
    assert installed_result["version"] == module.RELEASE_VERSIONS["version"]
    assert installed_result["pins"] == module.THREADDESK
