from types import SimpleNamespace

import pytest

from kirabridge.appcards import execute, library, package, runtime
from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.filesystem_manager import PathScope
from kirabridge.operations import capability_for


def finder_card():
    return {
        "format": "kb-appcard/1",
        "id": "macos.com.apple.finder",
        "version": 1,
        "platform": "macos",
        "app": {"id": "com.apple.finder", "name": "Finder"},
        "compat": {
            "builds": [{"version": "1", "build": "2"}],
            "archs": ["x86_64"],
            "locales": ["de"],
        },
        "layers": [],
        "origin": {"author": "test", "sources": ["test"]},
        "actions": [
            {
                "id": "script.delete.file",
                "title": "Delete",
                "effect": "destructive",
                "params": {"object": {"type": "app_object"}},
                "routes": [
                    {"id": "jxa", "kind": "apple_event", "command": "delete", "class": "file"}
                ],
            }
        ],
    }


def test_finder_objects_stay_inside_the_callers_roots(tmp_path):
    card = finder_card()
    action = card["actions"][0]
    root = tmp_path.resolve() / "root"
    root.mkdir()
    (root / "link").symlink_to(tmp_path)
    scope = PathScope([str(root)])
    execute.check_params(card, action, {"object": str(root / "a.txt")}, scope)
    for value in (str(tmp_path / "a.txt"), "startup disk", str(root / "link" / "a.txt")):
        with pytest.raises(BridgeError):
            execute.check_params(card, action, {"object": value}, scope)
    with pytest.raises(BridgeError):
        execute.check_params(card, action, {}, scope)


@pytest.mark.parametrize("status", ["ok", "failed", "rejected", "unknown"])
def test_dispatch_never_turns_an_unclear_write_into_a_failure(status):
    calls = []

    def invoke(adapter, operation, params, *, timeout, grants):
        calls.append(operation)
        return SimpleNamespace(status=status, error="apple_event_error", data={"value": "x"})

    plan = {
        "shared": SimpleNamespace(invoke=invoke, permission=lambda a, op: op),
        "adapter": SimpleNamespace(operations={"launch": "launch", "delete": "delete"}),
        "steps": [("launch", {}), ("delete", {})],
    }
    if status == "unknown":
        with pytest.raises(UncertainExecution):
            execute.dispatch(plan)
    else:
        assert execute.dispatch(plan)["success"] is (status == "ok")
    assert calls == (["launch", "delete"] if status == "ok" else ["launch"])


async def test_missing_adapter_fails_before_anything_is_sent(bridge, monkeypatch, tmp_path):
    library.add(tmp_path, package.build(finder_card()))
    monkeypatch.setattr(runtime, "store", lambda: tmp_path)
    monkeypatch.setattr(runtime, "host_platform", lambda: "macos")
    monkeypatch.setattr(runtime, "ranked", lambda item: ({"bundle": "/x"}, {}))
    monkeypatch.setattr(runtime, "adapter_modules", lambda: None)
    target = bridge.config.principals["local"].roots[0] + "/a.txt"
    args = execute.AppCardRunInput(
        card_id="macos.com.apple.finder", action_id="script.delete.file", params={"object": target}
    )
    sent = []

    async def running(evidence):
        sent.append(evidence)

    scope = PathScope(bridge.config.principals["local"].roots)
    with pytest.raises(BridgeError) as error:
        await execute.execute_appcard(args, scope, running)
    assert error.value.code == "adapter_unavailable" and sent == []
    assert capability_for("appcard.run") == "accessibility.action"


def test_tool_arguments_stay_inside_the_callers_roots(tmp_path):
    root = tmp_path.resolve() / "root"
    root.mkdir()
    (tmp_path / "secret").write_text("x")
    (root / "leaf").symlink_to(tmp_path / "secret")
    scope = PathScope([str(root)])
    action = {
        "params": {"source": {"type": "input_file"}, "text": {"type": "text"}},
        "routes": [{"kind": "cli"}],
    }
    card = {"app": {"id": "com.apple.cp"}}
    good = {"source": str(root / "a"), "text": "Guten Tag"}
    execute.check_params(card, action, good, scope)
    for changes in (
        {"source": str(root / "leaf")},
        {"text": str(tmp_path / "secret")},
        {"text": "../secret"},
        {"text": "~/secret"},
    ):
        with pytest.raises(BridgeError):
            execute.check_params(card, action, {**good, **changes}, scope)
    assert execute.working_folder(action, good, scope) is None
    files = {"params": {"source": {"type": "input_file"}}}
    assert execute.working_folder(files, good, scope) == str(root)


@pytest.mark.parametrize("result", ["done", "failed", "blocked", "uncertain"])
def test_tool_outcomes_keep_an_unclear_call_unknown(result):
    class Blocked(Exception):
        pass

    class Uncertain(Exception):
        pass

    def run(card, route, values, cwd):
        assert cwd.is_dir()
        if result == "blocked":
            raise Blocked("tool not available: x")
        if result == "uncertain":
            raise Uncertain("timeout")
        return {"accepted": result == "done", "error": None}

    plan = {
        "runner": SimpleNamespace(run=run, Blocked=Blocked, Uncertain=Uncertain),
        "card": {},
        "route": {},
        "values": {},
        "cwd": None,
    }
    if result == "uncertain":
        with pytest.raises(UncertainExecution):
            execute.run_tool(plan)
    else:
        assert execute.run_tool(plan)["success"] is (result == "done")
