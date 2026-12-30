"""Offline preflight only. No Bridge, app, configured card sources or live host probes."""

import os
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from kirabridge.appcards import execute, finder, library, package, queries, runtime
from kirabridge.bridge_core.models import BridgeError
from kirabridge.filesystem_manager import PathScope

OP = "appcard.preflight"
FIRST = {"card_id": "macos.test", "action_id": "read", "params": {"note": "Test A"}}
SECOND = {**FIRST, "action_id": "delete", "params": {"note": "Test B"}}


def unexpected(*args, **kwargs):
    pytest.fail("Preflight attempted to execute, resolve a live object or sync the catalog")


@pytest.mark.skipif(os.name != "posix", reason="POSIX descriptor-relative filesystem")
def test_finder_snapshot_is_scoped_and_never_uses_app_or_spotlight(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    scope = PathScope([str(root)])
    target = root / "Beispiel.txt"
    target.write_bytes(b"fixture")
    monkeypatch.setattr(finder, "by_name", unexpected)
    monkeypatch.setattr(execute, "dispatch", unexpected)
    values = {"object": str(target)}
    plan = {
        "card_id": "macos.com.apple.finder",
        "version": 1,
        "action_id": "get.file.size",
        "card": {"app": {"id": "com.apple.finder"}},
        "kind": "apple_event",
        "status": "carried",
        "route_id": "test",
        "targets": values,
        "open": [],
        "action": {"effect": "read", "params": {"object": {"type": "app_object"}}},
    }
    monkeypatch.setattr(execute, "prepare", lambda *a, **k: plan)
    args = execute.AppCardRunInput(
        card_id=plan["card_id"], action_id=plan["action_id"], params=values
    )
    answer = execute.preflight(args, scope)
    (seen,) = answer["targets"]
    assert seen["source"] == "filesystem_stat" and seen["bytes"] == len(b"fixture")
    assert seen["modified_unix_s"] == target.stat().st_mtime and seen["name"] == target.name
    assert not answer["route_proven"] and answer["permission_status"] == "not_checked"
    assert not answer["executed"] and "fixture" not in repr(seen)
    assert "bytes" not in finder.snapshot(str(root), scope)
    assert finder.snapshot(str(root / "absent"), scope) == {"exists": False}
    with pytest.raises(BridgeError):
        finder.snapshot(str(root.parent), scope)
    target.unlink()
    target.symlink_to(root.parent)
    refused = execute.preflight(args, scope)
    assert not refused["ready"] and refused["targets"][0]["exists"] is None


@pytest.mark.parametrize("method", ["output_file", "exists", "unknown_provider_reply"])
def test_limited_checks_do_not_confirm_a_write(method):
    plan = {"action": {"effect": "write"}}
    result = {"success": True}
    review = execute.review_write(plan, result, method)
    assert review["result_confirmed"] is review["automatic_retry"] is False
    assert execute.result_state(plan, result, method) in {"partial", "unclear"}


@pytest.fixture
def installed(tmp_path, monkeypatch):
    card = {
        "format": "kb-appcard/1",
        "id": FIRST["card_id"],
        "version": 1,
        "platform": "macos",
        "app": {"id": "com.apple.Notes", "name": "Notes"},
        "compat": {
            "builds": [{"version": "1", "build": "2"}],
            "archs": ["x86_64"],
            "locales": ["de"],
        },
        "layers": [],
        "origin": {"author": "test", "sources": ["test"]},
        "actions": [
            {
                "id": op,
                "title": op,
                "effect": effect,
                "params": {"note": {"type": "app_object"}},
                "routes": [
                    {
                        "id": "notes",
                        "kind": "adapter",
                        "adapter": "macos.notes",
                        "operation": op,
                        "params": {"note": "{note}"},
                    }
                ],
            }
            for op, effect in (("read", "read"), ("delete", "destructive"))
        ],
    }
    library.add(tmp_path, package.build(card))
    monkeypatch.setattr(runtime, "store", lambda: tmp_path)
    monkeypatch.setattr(runtime, "host_platform", lambda: "macos")
    monkeypatch.setattr(runtime, "ranked", lambda item: ({"version": "1"}, {}))
    monkeypatch.setattr(runtime, "atlas_pathway", lambda: None)
    monkeypatch.setattr(
        runtime, "adapter_runner", lambda name: (None, SimpleNamespace(run=unexpected), None)
    )
    monkeypatch.setattr(runtime, "find", unexpected)
    monkeypatch.setattr(library, "sync", unexpected)
    monkeypatch.setattr(finder, "by_name", unexpected)
    monkeypatch.setattr(execute, "dispatch", unexpected)
    monkeypatch.setattr(execute, "execute_appcard", unexpected)
    return tmp_path


def check(*others):
    args = queries.INPUTS[OP].model_validate({**FIRST, "additional_steps": list(others)})
    return queries.answer(OP, args, PathScope([]))


def test_independent_actions_never_approve_a_workflow(installed):
    reply = check(SECOND)
    assert reply["scope"] == "independent_actions"
    assert not reply["executed"] and "ready" not in reply and not reply["blockers"]
    first, second = reply["steps"]
    assert [first["effect"], second["effect"]] == ["read", "destructive"]
    for number, (row, given) in enumerate(zip(reply["steps"], [FIRST, SECOND], strict=True), 1):
        assert row["step"] == number and row["ready"] and not row["executed"]
        assert (row["card_id"], row["action_id"]) == (given["card_id"], given["action_id"])
        assert row["targets"][0]["value"] == given["params"]["note"]
        assert not row["targets"][0]["checked"]


async def test_chatgpt_can_read_individual_blockers_over_mcp(installed, bridge, config):
    from mcp.shared.memory import create_connected_server_and_client_session as connect

    from kirabridge.mcp_gateway.server import create_server

    policy = config.principals["local"].model_copy(deep=True)
    policy.capabilities.append("accessibility.action")
    policy.permission_level = "medium"
    policy.client_type = "chatgpt"
    config.principals["chatgpt"] = policy
    arguments = {**FIRST, "additional_steps": [{**SECOND, "params": {}}]}
    async with connect(create_server(bridge, principal="chatgpt")._mcp_server) as client:
        response = await client.call_tool(
            "read_query", {"query": {"operation": OP, "arguments": arguments}}
        )
    result = response.structuredContent
    assert not result["executed"] and result["steps"][0]["ready"]
    assert result["blockers"][0]["step"] == 2 and not result["steps"][1]["ready"]


def test_scope_and_semantic_errors_are_numbered_and_do_not_stop_later_checks(installed):
    reply = check(
        {**FIRST, "card_id": "missing"},
        {**FIRST, "action_id": "unknown"},
        {**FIRST, "params": {"note": False}},
        {**FIRST, "params": {"note": "Test", "other": 1}},
        {**FIRST, "params": {"note": str(installed / "outside")}},
        {**FIRST, "params": {"note": " "}},
        SECOND,
    )
    assert [(b["step"], b["code"]) for b in reply["blockers"]] == [
        (2, "not_found"),
        (3, "not_found"),
        (4, "invalid_arguments"),
        (5, "invalid_arguments"),
        (6, "path_denied"),
        (7, "invalid_arguments"),
    ]
    assert [s["step"] for s in reply["steps"] if s["ready"]] == [1, 8]


def test_missing_or_unavailable_target_is_not_resolved_by_the_app(installed, monkeypatch):
    monkeypatch.setattr(runtime, "atlas_pathway", lambda: SimpleNamespace(may_omit=lambda *a: True))
    reply = check({**FIRST, "params": {}})
    assert reply["blockers"][0]["code"] == "invalid_arguments"
    monkeypatch.setattr(runtime, "ranked", lambda item: (None, {}))
    assert [b["code"] for b in check(SECOND)["blockers"]] == ["app_unavailable"] * 2


def test_local_probe_failure_is_not_an_action_or_an_implicit_retry(installed, monkeypatch):
    calls = []

    def ranked(item):
        calls.append(item["card"]["id"])
        if len(calls) == 1:
            raise OSError("private details")
        return {"version": "1"}, {}

    monkeypatch.setattr(runtime, "ranked", ranked)
    reply = check(SECOND)
    assert len(calls) == 2 and reply["steps"][1]["ready"]
    assert reply["blockers"][0]["code"] == "probe_failed"
    assert "private details" not in str(reply)


@pytest.mark.parametrize(
    "extra",
    [
        None,
        "delete",
        [SECOND] * 8,
        [{"app": "Notes", "intent": "delete"}],
        [{**SECOND, "card_id": "../other"}],
        [{**SECOND, "action_id": 1}],
        [{**SECOND, "focus": True}],
        [{**SECOND, "additional_steps": [SECOND]}],
        [{**SECOND, "params": {"note": ["nested"]}}],
        [{**SECOND, "params": {"note": 2.5}}],
        [{**SECOND, "params": {"note": "x" * 32768}}],
    ],
)
def test_malformed_steps_are_rejected_before_any_lookup(extra):
    with pytest.raises(ValidationError):
        queries.INPUTS[OP].model_validate({**FIRST, "additional_steps": extra})


def test_batch_requires_explicit_first_action_and_is_not_a_run_input():
    with pytest.raises(ValidationError):
        queries.INPUTS[OP].model_validate(
            {"app": "Notes", "intent": "read", "additional_steps": [SECOND]}
        )
    with pytest.raises(ValidationError):
        execute.AppCardRunInput.model_validate({**FIRST, "additional_steps": [SECOND]})


def test_single_action_and_intent_keep_existing_behavior(installed, monkeypatch):
    monkeypatch.setattr(runtime, "find", lambda name: library.card(installed, "macos", name))
    monkeypatch.setattr(execute.optimal, "spelled", lambda app, params: params)
    monkeypatch.setattr(execute.optimal, "identify", lambda *args: (FIRST["card_id"], "read"))
    old = execute.preflight(execute.AppCardRunInput(**FIRST), PathScope([]))
    assert old["ready"] and "steps" not in old
    assert old["package_sha256"] == library.card(installed, "macos", FIRST["card_id"])["sha256"]
    pinned = execute.AppCardRunInput(**FIRST, expected_package_sha256=old["package_sha256"])
    assert execute.preflight(pinned, PathScope([])) == old
    for given in (FIRST, {"app": "Notes", "intent": "read", "params": FIRST["params"]}):
        args = queries.INPUTS[OP].model_validate(given)
        assert queries.answer(OP, args, PathScope([])) == old
