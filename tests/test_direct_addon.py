"""No credential, installation, service or network is needed for add-on checks."""

import subprocess
import tarfile
from pathlib import Path

import pytest


@pytest.fixture
def addon(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import build_direct_addon

    return build_direct_addon


def source(tmp_path, name, files):
    root = tmp_path / name
    root.mkdir()

    def git(*args):
        return subprocess.check_output(
            [
                "git",
                "-C",
                str(root),
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.invalid",
                "-c",
                "commit.gpgSign=false",
                *args,
            ],
            text=True,
        ).strip()

    git("init", "--quiet")
    for path in [*files, "LICENSE", "pyproject.toml"]:
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("# pinned fixture\n")
    git("add", ".")
    git("commit", "--quiet", "-m", "fixture")
    return root, git("rev-parse", "HEAD")


def test_portable_addon_is_pinned_reproducible_and_verified(tmp_path, addon):
    kiros, k = source(tmp_path, "kiros", [addon.STAGE, "src/kiros/direct.py"])
    td, t = source(tmp_path, "td", ["src/threaddesk/services/commands/worker.py"])
    pins = {"KIROS": k, "THREADDESK": t, "version": "1.0.0"}
    (kiros / addon.STAGE).write_text("raise AssertionError()\n")
    (td / "src/private").write_text("local file")
    first = addon.build(tmp_path / "first", kiros, td, pins)
    second = addon.build(tmp_path / "second", kiros, td, pins)
    assert first.read_bytes() == second.read_bytes()
    with tarfile.open(first) as tar:
        assert tar.extractfile("direct/kiros/" + addon.STAGE).read() == b"# pinned fixture\n"
        assert "direct/td/src/private" not in tar.getnames()
        assert all(m.isfile() and m.mode == 0o600 for m in tar)
    with pytest.raises(ValueError, match="pins"):
        addon.verify(first, {**pins, "KIROS": "a" * 40})
    first.write_bytes(first.read_bytes() + b"changed")
    with pytest.raises(ValueError, match="checksum"):
        addon.verify(first, pins)


def test_refuse_source_symlink(tmp_path, addon):
    root, _ = source(tmp_path, "td", ["src/module.py"])
    (root / "src/alias").symlink_to("module.py")
    subprocess.run(["git", "-C", str(root), "add", "src/alias"], check=True)
    tree = subprocess.check_output(["git", "-C", str(root), "write-tree"], text=True).strip()
    with pytest.raises(ValueError, match="Invalid source"):
        addon.sources(root, tree, "td")
