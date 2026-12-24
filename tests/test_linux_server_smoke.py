"""No builder, process, package installation or network needed."""

import hashlib
import io
import json
import shutil
import tarfile
import zipfile
from types import SimpleNamespace

import pytest
from test_release_package_contract import (
    COMMIT,
    EXPRESSION,
    LICENSE,
    LINUX_PIN,
    Prepared,
    linux_metadata,
    script,
)

TARGET = "Linux-x86_64"
VERSION = "0.8.0rc96"
WHEEL = "kiros/kiros-0.1.0-py3-none-any.whl"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def server(folder, fault=None):
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as archive:
        name = "kirabridge" if fault == "host-inside" else "kiros"
        archive.writestr("kiros-0.1.0.dist-info/METADATA", f"Name: {name}\nVersion: 0.1.0\n")
    inputs = {
        "pyproject.toml": f'[project]\nversion="{VERSION}"\nlicense="{EXPRESSION}"\n'.encode()
    }
    linux_metadata(inputs, VERSION)
    inputs.pop("scripts/release-install.sh")
    files = {"payload/" + k: v for k, v in inputs.items()}
    for member in ("README.md", "prepare.py", "pyproject.toml", "serve.py", "uv.lock"):
        if member != fault:
            files["payload/integrations/chat-events/" + member] = member.encode()
    files.update(
        {
            "LICENSE": LICENSE,
            "payload/LICENSE": LICENSE,
            WHEEL: raw.getvalue(),
            "installer/install.py": b"raise SystemExit(90)",
            "install.sh": f"exit 90 # --linux-kiros '{LINUX_PIN}'".encode(),
        }
    )
    if fault == "pdf":
        files["payload/uv.lock"] = files["payload/uv.lock"].replace(b"pypdf", b"other")
    pin = dict(
        version=VERSION,
        commit=COMMIT,
        source_commit=COMMIT,
        platform=TARGET,
        role="host" if fault == "role" else "linux-server",
        service="systemd-user",
        desktop_gui="unavailable",
        gui_parity=False,
        license=EXPRESSION,
        license_sha256=digest(LICENSE),
        kiros=dict(commit="b" * 40 if fault == "pin" else LINUX_PIN, wheel=WHEEL),
        files={n: digest(b) for n, b in files.items()},
    )
    files["release.json"] = json.dumps(pin).encode()
    files["SHA256SUMS"] = "".join(f"{digest(b)}  {n}\n" for n, b in sorted(files.items())).encode()
    if fault == "corrupt":
        files[WHEEL] += b"bad"
    root = f"KiraBridge-{VERSION}-{TARGET}"
    path = folder / (root + ".tar.gz")
    with tarfile.open(path, "w:gz") as archive:
        for n, b in files.items():
            entry = tarfile.TarInfo(root + "/" + n)
            entry.size = len(b)
            archive.addfile(entry, io.BytesIO(b))
    (folder / "LICENSE").write_bytes(LICENSE)
    line = f"{digest(path.read_bytes())}  {path.name}\n"
    (folder / (path.name + ".sha256")).write_text("bad" if fault == "sidecar" else line)
    if fault == "host-wheel":
        (folder / "kirabridge.whl").write_bytes(b"host")
    if fault == "host-index":
        line += f"{digest(b'host')}  kirabridge.whl\n"
    (folder / "SHA256SUMS").write_text(line + f"{digest(LICENSE)}  LICENSE\n")
    return pin


@pytest.mark.parametrize(
    "fault",
    [
        "host-wheel",
        "host-index",
        "host-inside",
        "sidecar",
        "role",
        "pin",
        "pdf",
        "corrupt",
        "README.md",
        "prepare.py",
        "pyproject.toml",
        "serve.py",
        "uv.lock",
    ],
)
def test_server_rejects_mixed_or_incomplete_archive(tmp_path, fault):
    module = script("release_smoke")
    server(tmp_path, fault)
    with pytest.raises(RuntimeError):
        module.package_contract(tmp_path, tmp_path / "unpack", TARGET, server=True)


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "kiros",
        "kiros_wheel_sha256",
        "kiros_launcher_sha256",
        "source_commit",
        "pdf",
        "events",
    ],
)
def test_server_checks_receipt_before_setup(tmp_path, monkeypatch, fault):
    module = script("release_smoke")
    pin = server(tmp_path)
    with pytest.raises(RuntimeError, match="Expected one release wheel"):
        module.package_contract(tmp_path, tmp_path / "host", TARGET)
    monkeypatch.setattr(module.platform, "system", lambda: "Linux")
    monkeypatch.setattr(module.platform, "machine", lambda: "x86_64")

    def stub(argv, **kwargs):
        if argv[0] == "sh":
            assert "--prepare-only" in argv
            root = module.Path(argv[-1])
            shutil.copytree(module.Path(argv[1]).parent / "payload", root)
            if fault == "events":
                (root / "integrations/chat-events/serve.py").write_text("wrong")
            launcher = root / ".venv/bin/kiros"
            launcher.parent.mkdir(parents=True)
            launcher.write_bytes(b"stub")
            saved = {
                **pin,
                "kiros": LINUX_PIN,
                "kiros_wheel_sha256": pin["files"][WHEEL],
                "kiros_launcher_sha256": digest(b"stub"),
            }
            if fault in saved:
                del saved[fault]
            (root / "release.json").write_text(json.dumps(saved))
        elif "-I" in argv:
            assert "import pypdf" in argv[-1]
            return SimpleNamespace(stdout="bad" if fault == "pdf" else "6.21.4")
        else:
            assert argv[2] == module.ISOLATED_SETUP
            raise Prepared

    monkeypatch.setattr(module, "run", stub)
    with pytest.raises(RuntimeError if fault else Prepared):
        module.smoke(tmp_path, server=True)
