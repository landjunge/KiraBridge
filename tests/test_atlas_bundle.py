"""Check the service wheel's public inventory without invoking a build or network."""

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("atlas_bundle", ROOT / "scripts/atlas_bundle.py")
bundle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bundle)


def test_pinned_input_only():
    pins = json.loads((ROOT / bundle.PINS).read_bytes())
    for name in ("atlas", "adapters"):
        assert len(bytes.fromhex(pins[name])) == 20
    assert pins["macos_packages"] == 163
    for bad in ("HEAD", "v123", "a" * 39, "A" * 40, "--all"):
        with pytest.raises(ValueError, match="complete source pin"):
            bundle.archive(".", bad, "src")


def sample():
    digest = hashlib.sha256(b"package").hexdigest()
    row = {
        "package": "macos.test-1.kbcard",
        "package_sha256": digest,
        "search": "macos.test-1.json",
        "search_sha256": hashlib.sha256(b"search").hexdigest(),
    }
    return {
        row["package"]: b"package",
        "search/" + row["search"]: b"search",
        "search/index.json": json.dumps({"entries": [row]}).encode(),
        "SHA256SUMS": f"{digest}  {row['package']}\n".encode(),
    }


@pytest.mark.parametrize(
    "path", ["private", "SHA256SUMS", "macos.test-1.kbcard", "search/macos.test-1.json"]
)
def test_wheel_snapshot_completeness(path):
    files = sample()
    bundle.verify_catalog(files, 1)
    with pytest.raises(ValueError):
        bundle.verify_catalog(files, 2)
    files[path] = b"changed"
    with pytest.raises(ValueError):
        bundle.verify_catalog(files, 1)


def test_snapshot_rejects_mismatched_adapter_before_import(monkeypatch):
    def read(*args):
        return {"pyproject.toml": b"[project.optional-dependencies]\napple = []"}

    monkeypatch.setattr(bundle, "archive", read)
    with pytest.raises(ValueError, match="Adapter commit"):
        bundle.snapshot({"atlas": "a" * 40, "adapters": "b" * 40}, ".", ".")
