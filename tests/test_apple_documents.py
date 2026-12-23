"""Synthetic fixtures only, without invoking Launch Services or opening apps."""

import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from kirabridge.app_controls import documents as docs


def test_single_batch_and_disposable_generated_inputs(monkeypatch, tmp_path):
    paths = []
    calls = []

    def handlers(queries):
        calls.append(len(queries))
        for query in queries:
            path = Path(query["file"])
            paths.append(path)
            assert path.parent != tmp_path
            if path.suffix == ".mov":
                assert not path.exists()  # AVFoundation owns creation at native dispatch.
            else:
                assert path.exists()
            if path.suffix == ".vcf":
                assert b"@example.invalid" in path.read_bytes()
            if path.suffix == ".workflow":
                assert (path / "Contents" / "document.wflow").exists()
        return {q["bundle"]: "match" for q in queries}

    monkeypatch.setattr(docs, "_handlers", handlers)
    results = docs.probe_documents({b: tmp_path / "App.app" for b in docs.DOCUMENTS})
    assert calls == [len(docs.DOCUMENTS)]
    assert results.keys() == docs.DOCUMENTS.keys()
    assert all(r["status"] == "adapter" for r in results.values())
    assert all(not path.parent.exists() for path in paths)


def test_partial_results_and_unknown_bundle_are_isolated(monkeypatch, tmp_path):
    supported = {
        "com.apple.iCal": "handler",
        "com.apple.Console": "types",
        "com.apple.AddressBook": "fixture",
        "com.apple.Safari": "match",
    }
    monkeypatch.setattr(docs, "_handlers", lambda queries: supported)
    apps = {b: tmp_path / "A.app" for b in (*supported, "com.apple.Notes", "org.example")}
    result = docs.probe_documents(apps)
    assert "org.example" not in result
    assert {b for b, r in result.items() if r["status"] == "adapter"} == {"com.apple.Safari"}
    assert result["com.apple.Notes"]["status"] == "blocked"
    assert len({r["evidence"] for r in result.values()}) == 5


def test_invalid_fixture_does_not_skip_other_documents(monkeypatch, tmp_path):
    original = docs._fixture

    def create(path):
        if path.suffix == ".ics":
            raise ValueError()
        return original(path)

    monkeypatch.setattr(docs, "_fixture", create)
    handler = Mock(return_value={"com.apple.Safari": "match"})
    monkeypatch.setattr(docs, "_handlers", handler)
    result = docs.probe_documents({"com.apple.iCal": tmp_path, "com.apple.Safari": tmp_path})
    assert result["com.apple.iCal"]["status"] == "blocked"
    assert result["com.apple.Safari"]["status"] == "adapter"
    assert [q["bundle"] for q in handler.call_args.args[0]] == ["com.apple.Safari"]


@pytest.mark.parametrize("exc", [OSError(), subprocess.TimeoutExpired("swift", 40)])
def test_missing_workspace_cannot_pass_from_fixture_alone(monkeypatch, tmp_path, exc):
    monkeypatch.setattr(docs, "_handlers", Mock(side_effect=exc))
    assert (
        docs.probe_documents({"com.apple.Notes": tmp_path})["com.apple.Notes"]["status"]
        == "blocked"
    )
