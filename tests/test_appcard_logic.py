"""The `macos.logic` card route: project files are read, Logic Pro is never involved.

The reader is App Atlas code. These tests check what KiraBridge does around it with a
stand-in; the optional last test uses a real Atlas checkout and synthetic metadata.
"""

import os
import plistlib
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from kirabridge.appcards import execute, runtime, schema, search, status
from kirabridge.bridge_core.models import BridgeError
from kirabridge.filesystem_manager import PathScope

OPERATIONS = ("tempo", "key", "time_signature", "track_count", "sample_rate", "track_list")


def card(operation="tempo", effect="read", params=None):
    return {
        "format": "kb-appcard/2",
        "id": "macos.com.apple.logic10.project",
        "version": 2,
        "platform": "macos",
        "app": {"id": "com.apple.logic10", "name": "Logic Pro"},
        "compat": {
            "builds": [{"version": "12.2", "build": "6644"}],
            "archs": ["x86_64"],
            "locales": ["de"],
        },
        "layers": [],
        "origin": {"author": "test", "sources": ["synthetic"]},
        "actions": [
            {
                "id": operation.replace("_", "-"),
                "title": operation,
                "capability": "logic.project",
                "effect": effect,
                "params": {"project": {"type": "input_file", "kind": "directory"}},
                "routes": [
                    {
                        "id": "files",
                        "kind": "adapter",
                        "adapter": "macos.logic",
                        "operation": operation,
                        "params": params or {"project": "{project}"},
                    }
                ],
            }
        ],
    }


@pytest.mark.parametrize("operation", [*OPERATIONS, "missing_files"])
def test_the_read_contract_is_accepted(operation):
    assert schema.validate(card(operation))


@pytest.mark.parametrize(
    "change",
    [
        {"operation": "set_tempo"},
        {"effect": "write"},
        {"params": {"project": "/Users/someone/Song.logicx"}},
        {"params": {"project": "{project}", "track": "{project}"}},
    ],
)
def test_nothing_beyond_the_read_contract_is_accepted(change):
    with pytest.raises(schema.CardError):
        schema.validate(card(**change))


def reader(reply):
    class Blocked(Exception):
        pass

    seen = []

    def run(route, values):
        seen.append((route["operation"], dict(values)))
        return reply

    return SimpleNamespace(run=run, Blocked=Blocked, seen=seen)


def install(monkeypatch, module):
    data = card()
    monkeypatch.setattr(runtime, "find", lambda _: {"card": data})
    monkeypatch.setattr(runtime, "ranked", lambda _: ({"version": "12.2"}, {}))
    monkeypatch.setattr(runtime, "atlas_modules", lambda: (object(), object()))
    monkeypatch.setattr(runtime, "logic_reader", lambda: module)


def project(folder: Path) -> Path:
    found = folder / "Synthetic.logicx"
    (found / "Alternatives/000").mkdir(parents=True)
    (found / "Alternatives/000/MetaData.plist").write_bytes(
        plistlib.dumps({"BeatsPerMinute": 97.5, "NumberOfTracks": 2})
    )
    return found


def arguments(path):
    return execute.AppCardRunInput(
        card_id="macos.com.apple.logic10.project", action_id="tempo", params={"project": str(path)}
    )


posix = pytest.mark.skipif(os.name == "nt", reason="the card is a macOS card")


@posix
def test_a_project_inside_the_roots_is_read_by_the_logic_reader(tmp_path, monkeypatch):
    module = reader({"accepted": True, "value": 97.5, "error": None})
    install(monkeypatch, module)
    path = project(tmp_path.resolve())
    plan = execute.prepare(arguments(path), PathScope([tmp_path.resolve()]))
    assert execute.run_adapter(plan) == {"success": True, "value": 97.5}
    assert module.seen == [("tempo", {"project": str(path)})]


@posix
def test_a_refused_read_keeps_file_names_local(tmp_path, monkeypatch):
    module = reader({"accepted": False, "value": None, "error": "not readable: /secret/name"})
    install(monkeypatch, module)
    plan = execute.prepare(arguments(project(tmp_path.resolve())), PathScope([tmp_path.resolve()]))
    assert execute.run_adapter(plan) == {
        "success": False,
        "error": "not readable",
        "outcome": "rejected",
    }


@posix
def test_project_files_may_not_lead_out_of_the_roots(tmp_path, monkeypatch):
    module = reader({"accepted": True, "value": 1, "error": None})
    install(monkeypatch, module)
    allowed, outside = tmp_path.resolve() / "allowed", tmp_path.resolve() / "outside"
    path = project(allowed)
    outside.mkdir()
    metadata = path / "Alternatives/000/MetaData.plist"
    metadata.rename(outside / "MetaData.plist")
    metadata.symlink_to(outside / "MetaData.plist")
    with pytest.raises(BridgeError) as refused:
        execute.prepare(arguments(path), PathScope([allowed]))
    assert refused.value.code == "path_denied" and module.seen == []


def test_an_atlas_without_the_reader_is_named_as_missing(monkeypatch):
    monkeypatch.setattr(runtime, "atlas_modules", lambda: (object(), object()))
    monkeypatch.setattr(runtime, "logic_reader", lambda: None)
    action = card()["actions"][0]
    assert search.available({"version": "12.2"}, action) == (False, "logic_runner_missing")


def test_evidence_is_bound_to_the_logic_reader_and_its_path():
    data = card()
    route = data["actions"][0]["routes"][0]
    receipt = {"adapter": {"sha256": "reader"}, "path": "logic-path"}
    host = {
        "adapters": {"macos.logic": "reader"},
        "path": {"adapter": {"macos.photos": "photo-path", "macos.logic": "logic-path"}},
    }
    assert status.code_matches(receipt, data, route, host, False)
    host["path"]["adapter"]["macos.logic"] = "other"
    assert not status.code_matches(receipt, data, route, host, False)


@pytest.mark.skipif(
    not os.environ.get("KIRABRIDGE_ATLAS_ROOT"),
    reason="needs a checkout of the separate App Atlas project",
)
def test_real_atlas_reader_answers_from_synthetic_metadata(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "path", [os.environ["KIRABRIDGE_ATLAS_ROOT"], *sys.path])
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    module = pytest.importorskip("appatlas.logic")
    install(monkeypatch, module)
    plan = execute.prepare(arguments(project(tmp_path.resolve())), PathScope([tmp_path.resolve()]))
    assert execute.run_adapter(plan) == {"success": True, "value": 97.5}
