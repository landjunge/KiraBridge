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
    }
    if result == "uncertain":
        with pytest.raises(UncertainExecution):
            execute.run_tool(plan)
    else:
        assert execute.run_tool(plan)["success"] is (result == "done")


@pytest.mark.parametrize("fmt", ["kb-appcard/1", "kb-appcard/2"])
def test_uses_exact_atlas_translation_when_installed(tmp_path, monkeypatch, fmt):
    subject = finder_card()
    subject["format"] = fmt
    action = subject["actions"][0]
    action["capability"] = "file.delete"
    route = action["routes"][0]
    path = str(tmp_path / "synthetic.txt")
    calls = []

    class Blocked(Exception):
        pass

    def translate(app_id, selected, values):
        assert app_id == subject["app"]["id"] and selected == route
        assert values == {"object": path}
        calls.append("atlas")
        return "delete", {"object": {"class": "file", "path": path}}

    def check_values(card, selected, values):
        assert card == subject and selected == route and values == {"object": path}
        calls.append("validate")

    def forbidden(*args, **kwargs):
        raise AssertionError("format 2 must never fall back to a different translator")

    shared = SimpleNamespace(AdapterError=ValueError)
    apple_events = SimpleNamespace(
        AppleEventsAdapter=SimpleNamespace(
            for_app=lambda bundle: SimpleNamespace(bundle_id=subject["app"]["id"])
        ),
        from_atlas_route=forbidden,
    )
    monkeypatch.setattr(runtime, "find", lambda card_id: {"card": subject})
    monkeypatch.setattr(runtime, "ranked", lambda item: ({"bundle": "/mock"}, {}))
    monkeypatch.setattr(runtime, "adapter_modules", lambda: (shared, apple_events))
    monkeypatch.setattr(
        runtime, "atlas_modules", lambda: (SimpleNamespace(check_values=check_values), None)
    )
    monkeypatch.setattr(
        runtime,
        "atlas_apple_translation",
        lambda: SimpleNamespace(translate=translate, Blocked=Blocked),
    )
    args = execute.AppCardRunInput(
        card_id=subject["id"], action_id=action["id"], params={"object": path}
    )
    plan = execute.prepare(args, PathScope([str(tmp_path)]))
    assert calls == ["validate", "atlas"]
    assert plan["steps"][-1] == ("delete", {"object": {"class": "file", "path": path}})
    monkeypatch.setattr(runtime, "atlas_apple_translation", lambda: None)
    if fmt == "kb-appcard/2":
        with pytest.raises(BridgeError) as error:
            execute.prepare(args, PathScope([str(tmp_path)]))
        assert error.value.code == "runner_unavailable"
    else:

        def legacy(selected, params):
            assert selected == route and params == {"object": path}
            return "delete", {"object": path}

        apple_events.from_atlas_route = legacy
        assert execute.prepare(args, PathScope([str(tmp_path)]))["steps"][-1] == (
            "delete",
            {"object": path},
        )


@pytest.mark.parametrize("value,kind", [(False, "boolean"), (7, "integer")])
def test_atlas_apple_translation_keeps_typed_values(value, kind, monkeypatch, tmp_path):
    card = finder_card()
    card["format"] = "kb-appcard/2"
    action = card["actions"][0]
    action.update(
        id="set.file.label-index",
        capability="file.label",
        effect="write",
        params={"object": {"type": "app_object"}, "value": {"type": kind}},
        routes=[
            {
                "id": "jxa",
                "kind": "apple_event",
                "command": "set",
                "class": "file",
                "property": "label index",
            }
        ],
    )
    fixture = str(tmp_path / "synthetic.txt")

    def translate(app, route, values):
        assert values["value"] is value
        return "set", {"value": values["value"]}

    monkeypatch.setattr(runtime, "find", lambda card_id: {"card": card})
    monkeypatch.setattr(runtime, "ranked", lambda item: ({"bundle": "/mock"}, {}))
    monkeypatch.setattr(
        runtime,
        "adapter_modules",
        lambda: (
            SimpleNamespace(AdapterError=ValueError),
            SimpleNamespace(
                AppleEventsAdapter=SimpleNamespace(
                    for_app=lambda bundle: SimpleNamespace(bundle_id=card["app"]["id"])
                )
            ),
        ),
    )
    monkeypatch.setattr(
        runtime, "atlas_modules", lambda: (SimpleNamespace(check_values=lambda *args: None), None)
    )
    monkeypatch.setattr(
        runtime,
        "atlas_apple_translation",
        lambda: SimpleNamespace(translate=translate, Blocked=ValueError),
    )
    args = execute.AppCardRunInput(
        card_id=card["id"], action_id=action["id"], params={"object": fixture, "value": value}
    )
    plan = execute.prepare(args, PathScope([str(tmp_path)]))
    assert plan["steps"][-1][1]["value"] is value


@pytest.mark.parametrize(
    "name, field, answer, expected",
    [
        ("leer", "Size", "0", True),
        ("leer", "Size", "(null)", False),
        ("leer", "Size", "8", False),
        ("Ähre", "Name", "A\u0308hre", True),
        ("Ähre", "Name", "(null)", False),
        ("(null)", "Name", "(null)", True),
    ],
)
def test_spotlight_metadata(tmp_path, name, field, answer, expected):
    from pathlib import Path

    source, target = tmp_path / name, tmp_path / "out"
    source.touch()

    def run(card, route, values, cwd):
        output = Path(values["target"])
        assert output.parent == cwd
        output.write_bytes(answer.encode())
        return {"accepted": True}

    plan = {
        "card": {},
        "runner": SimpleNamespace(run=run),
        "route": {
            "tool": "mdls",
            "stdout": "{target}",
            "args": ["-raw", "-name", "kMDItemFS" + field, "{source}"],
        },
        "values": {"source": str(source), "target": str(target)},
    }
    assert execute.run_tool(plan)["success"] is expected
    assert target.exists() is expected
    target.write_bytes(b"unchanged")
    assert execute.run_tool(plan)["outcome"] == "rejected"
    assert target.read_bytes() == b"unchanged"


@pytest.mark.parametrize("fmt", ["xml", "binary", "json"])
@pytest.mark.parametrize(
    "part,valid", [("0", True), ("absent", False), ("-1", False), ("1", False), ("０", False)]
)
def test_plist_array_lookup(tmp_path, fmt, part, valid):
    import json
    import plistlib

    source = tmp_path / "source"
    data = {"rows": [{"name": "example"}]}
    raw = (
        json.dumps(data).encode()
        if fmt == "json"
        else plistlib.dumps(data, fmt=plistlib.FMT_XML if fmt == "xml" else plistlib.FMT_BINARY)
    )
    source.write_bytes(raw)
    calls = []

    def run(*args):
        calls.append(True)
        return {"accepted": True}

    plan = {
        "scope": PathScope([str(tmp_path)]),
        "runner": SimpleNamespace(run=run),
        "card": {},
        "route": {
            "tool": "plutil",
            "args": ["-extract", "{key}", "xml1", "-o", "{target}", "{source}"],
        },
        "values": {
            "key": "rows." + part + ".name",
            "source": str(source),
            "target": str(tmp_path / "out"),
        },
    }
    reply = execute.run_tool(plan)
    assert bool(calls) is valid
    assert reply["success"] is valid
    if not valid:
        assert reply["error"] == "invalid_plist_array_index"
    assert source.read_bytes() == raw and not (tmp_path / "out").exists()


@pytest.mark.parametrize("field", ["pixelWidth", "pixelHeight"])
@pytest.mark.parametrize("answer", ["123", "<nil>", "0", "00", "-1", "3.5", "", "2\nextra", "１２"])
def test_sips_dimension_requires_a_pixel_count(tmp_path, field, answer):
    from pathlib import Path

    source, target = tmp_path / "input", tmp_path / "report"
    source.touch()
    data = f"{source}\n  {field}: {answer}\n".encode()

    def run(card, route, values, cwd):
        output = Path(values["target"])
        assert output.parent == cwd
        output.write_bytes(data)
        return {"accepted": True}

    plan = {
        "card": {},
        "runner": SimpleNamespace(run=run),
        "route": {"tool": "sips", "stdout": "{target}", "args": ["-g", field, "{source}"]},
        "values": {"source": str(source), "target": str(target)},
        "scope": PathScope([str(tmp_path)]),
    }
    result = execute.run_tool(plan)
    if answer == "123":
        assert result["success"] and target.read_bytes() == data
    else:
        assert result["error"] == "image_dimension_unavailable"
        assert not target.exists()
    target.write_bytes(b"keep")
    assert execute.run_tool(plan)["outcome"] == "rejected"
    assert target.read_bytes() == b"keep"


@pytest.mark.parametrize("fmt", ["rtf", "txt"])
@pytest.mark.parametrize("written", [True, False])
def test_textutil_requires_result_even_on_zero_exit(tmp_path, fmt, written):
    target = tmp_path / ("result." + fmt)
    calls = []

    def run(card, route, values, cwd):
        calls.append(route["tool"])
        if written:
            target.write_bytes(b"fixture")
        return {"accepted": True}

    plan = {
        "card": {},
        "runner": SimpleNamespace(run=run),
        "route": {"tool": "textutil", "args": ["-convert", fmt, "-output", "{target}", "{source}"]},
        "values": {"source": str(tmp_path / "input"), "target": str(target)},
        "targets": {"target": str(target)},
        "action": {"params": {"target": {"type": "output_file"}}},
    }
    result = execute.run_tool(plan)
    assert calls == ["textutil"]
    assert result["success"] is written
    assert target.exists() is written
    if not written:
        assert result["error"] == "textutil_output_missing"
