"""One write to a synthetic peer, read-only confirmation and durable replay."""

from __future__ import annotations

import json

import pytest
from mcp.types import CallToolResult, TextContent
from test_ops_dynamic_receipts import arguments, envelope, wrapper
from test_threaddesk_dynamic_lifecycle import configured, fake_peer, manage_contract, result

from kirabridge.bridge_core.bridge import Bridge
from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.threaddesk_dynamic import call


@pytest.mark.parametrize("modern", [True, False])
async def test_exact_cas_rejection_is_final_and_safe(config, modern):
    configured(config)
    name = "td_thread_umanage" if modern else "thread_manage"
    tools = [wrapper(name)] if modern else manage_contract()
    values = arguments()
    if modern:
        values = {
            "workspace_id": "ws",
            "operation_id": values.pop("operation_id"),
            "expected_revision": values.pop("expected_revision"),
            "arguments": values,
        }
    details = {"expected_revision": 3, "actual_revision": 4}
    payload = {"error": "SECRET peer text", "code": "revision_conflict", "details": details}

    async def peer(*args, **kwargs):
        return CallToolResult(
            isError=True, content=[TextContent(type="text", text=json.dumps(payload))]
        )

    async with Bridge(config) as bridge:
        pool = fake_peer(bridge, tools, peer)
        first = await call(bridge, "local", name, values, "outer", compact_response=True)
        again = await call(bridge, "local", name, values, "outer", compact_response=True)
        assert not first["success"] and first["outcome"] == "rejected"
        assert first["error"] == {"code": "revision_conflict", "details": details}
        assert first["response_received"] and not first["effect_confirmed"]
        assert not first["compact_response"]["applied"] and not first["automatic_retry"]
        assert "SECRET" not in json.dumps(first)
        assert first["task"] == again["task"] and first["error"] == again["error"]
        assert first["task"]["state"] == "failed" and pool.call.await_count == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"expected_revision": 4},
        {"actual_revision": 3},
        {"actual_revision": True},
        {"expected_revision": None},
        {"actual_revision": -1},
        {"operation_id": "wrong"},
        {"thread_id": "wrong"},
        {"applied": True},
    ],
)
async def test_incomplete_or_contradictory_rejection_stays_unknown(config, changes):
    configured(config)
    details = {"expected_revision": 3, "actual_revision": 6, **changes}

    async def peer(_, name, values, **kwargs):
        if name == "thread_operation_status":
            return result({"operation_id": "note-1", "found": False, "result": None})
        return CallToolResult(
            isError=True,
            content=[],
            structuredContent={"code": "revision_conflict", "details": details},
        )

    async with Bridge(config) as bridge:
        fake_peer(bridge, manage_contract(), peer)
        out = await call(bridge, "local", "thread_manage", arguments(), "outer")
        assert out["task"]["state"] == "unknown" and not out["automatic_retry"]


def trash(action):
    row = {
        "version": 1,
        "trash_id": "thread-t1-g2",
        "object_id": "t1",
        "kind": "thread",
        "revision": 1 if action == "move" else 2,
        "generation": 2,
        "title": "PRIVATE",
        "state": {"move": "trashed", "restore": "restored", "purge": "purged"}[action],
        "object_revision": 3,
        "workspace_id": "a" * 32,
        "object_digest": "b" * 64,
        "reference_digest": "c" * 64,
        "deleted_at": "2026-01-01T00:00:00Z",
    }
    args = (
        {"kind": "thread", "object_id": "t1"}
        if action == "move"
        else {"trash_id": row["trash_id"], "generation": 2}
    )
    if action == "restore":
        row["restored_at"] = row["deleted_at"]
    if action == "purge":
        row["purged_at"] = row["deleted_at"]
        args.update(reference_digest="d" * 64, confirmation="DELETE thread-t1-g2 " + "d" * 64)
    request = {
        "workspace_id": "ws1",
        "arguments": args,
        "operation_id": "peer-op",
        "expected_revision": 3 if action == "move" else 1,
    }
    receipt = {"operation_id": "peer-op", "duplicate": False, "entry": row}
    if action == "restore":
        receipt["unresolved_references"] = [{"kind": "parent_thread", "object_id": "p"}]
    if action == "purge":
        receipt["external_originals_preserved"] = True
    reply = envelope(
        "trash." + action,
        receipt,
        operation_id="peer-op",
        duplicate=False,
        result_digest=digest(receipt),
    )
    return request, reply


@pytest.mark.parametrize("action", ["move", "restore", "purge"])
@pytest.mark.parametrize("compact", [False, True])
async def test_trash_confirmed_only_after_same_generation_readback(config, action, compact):
    configured(config)
    tool = "td_trash__" + action
    request, reply = trash(action)
    entry = reply["result"]["entry"]
    seen = []

    async def peer(_, name, values, **kwargs):
        seen.append((name, values))
        if name == tool:
            return result(reply)
        return result(envelope("trash.get", entry, result_digest=digest(entry)))

    async with Bridge(config) as bridge:
        fake_peer(bridge, [wrapper(tool), wrapper("td_trash__get", True)], peer)
        out = await call(bridge, "local", tool, request, "outer", compact_response=compact)
        repeated = await call(bridge, "local", tool, request, "outer", compact_response=compact)
        assert out["task"] == repeated["task"] and out["effect_confirmed"]
        assert seen == [
            (tool, request),
            ("td_trash__get", {"workspace_id": "ws1", "arguments": {"trash_id": "thread-t1-g2"}}),
        ]
        if compact:
            assert out["compact_response"]["applied"] and "PRIVATE" not in json.dumps(out)
            assert out["value"]["original_result_digest"] == reply["result_digest"]
            assert out["value"]["result"]["readback"]["verified"]
            if action == "restore":
                assert out["value"]["result"]["unresolved_reference_count"] == 1
        else:
            assert out["value"] == reply


@pytest.mark.parametrize(
    "bad",
    [
        "workspace",
        "operation",
        "inner",
        "object",
        "revision",
        "digest",
        "not_readonly",
        "read_error",
        "later",
        "paged",
        "wrong_get",
    ],
)
async def test_unmatched_trash_never_confirmed_or_projected(config, bad):
    configured(config)
    tool = "td_trash__move"
    request, reply = trash("move")
    receipt = reply["result"]
    entry = receipt["entry"]
    if bad == "workspace":
        reply["workspace_id"] = "other"
    if bad == "operation":
        reply["operation_id"] = "other"
    if bad == "inner":
        receipt["operation_id"] = "other"
    if bad == "object":
        entry.update(object_id="other", trash_id="thread-other-g2")
    if bad == "revision":
        entry["object_revision"] = True
    reply["result_digest"] = "0" * 64 if bad == "digest" else digest(receipt)
    seen = []

    async def peer(_, name, values, **kwargs):
        seen.append(name)
        if name == tool:
            return result(reply)
        if bad == "read_error":
            raise BridgeError("peer_unknown", "lost")
        current = {**entry, "state": "restored"} if bad == "later" else entry
        read = envelope("trash.get", current, result_digest=digest(current))
        if bad == "paged":
            read["next_offset"] = 1
        if bad == "wrong_get":
            read["workspace_id"] = "other"
        return result(read)

    async with Bridge(config) as bridge:
        fake_peer(bridge, [wrapper(tool), wrapper("td_trash__get", bad != "not_readonly")], peer)
        out = await call(bridge, "local", tool, request, "outer", compact_response=True)
        assert not out["effect_confirmed"] and not out["compact_response"]["applied"]
        assert out["value"] == reply
        assert seen == (
            [tool, "td_trash__get"]
            if bad in {"read_error", "later", "paged", "wrong_get"}
            else [tool]
        )


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize(
    "extra",
    [
        {"kind": "node"},
        {"command": "trash.restore"},
        {"ok": True},
        {"duplicate": True},
        {"side_effect_possible": True},
        {"isError": False},
        {"result": {"entry": "PRIVATE"}},
        {"workspace_id": "elsewhere"},
        {"operation_id": "other"},
        {"unknown_effect": "PRIVATE"},
    ],
)
async def test_trash_conflict_with_other_bindings_or_effect_is_unknown(config, nested, extra):
    configured(config)
    name = "td_trash__move"
    request, _ = trash("move")
    payload = {
        "code": "revision_conflict",
        "details": {"expected_revision": 3, "actual_revision": 4},
    }
    (payload["details"] if nested else payload).update(extra)

    async def peer(*args, **kwargs):
        return CallToolResult(isError=True, content=[], structuredContent=payload)

    async with Bridge(config) as bridge:
        pool = fake_peer(bridge, [wrapper(name)], peer)
        out = await call(bridge, "local", name, request, "outer")
        assert out["task"]["state"] == "unknown" and not out["automatic_retry"]
        assert "PRIVATE" not in json.dumps(out)
        assert pool.call.await_count == 1


async def test_trash_conflict_bound_to_requested_object_is_final(config):
    configured(config)
    name = "td_trash__move"
    request, _ = trash("move")
    payload = {
        "code": "revision_conflict",
        "ok": False,
        "isError": True,
        "error": "PRIVATE",
        "command": "trash.move",
        "workspace_id": "ws1",
        "operation_id": "peer-op",
        "details": {
            "expected_revision": 3,
            "actual_revision": 4,
            "kind": "thread",
            "object_id": "t1",
        },
    }

    async def peer(*args, **kwargs):
        return CallToolResult(isError=True, content=[], structuredContent=payload)

    async with Bridge(config) as bridge:
        pool = fake_peer(bridge, [wrapper(name)], peer)
        out = await call(bridge, "local", name, request, "outer")
        assert out["task"]["state"] == "failed" and out["outcome"] == "rejected"
        assert out["evidence"]["side_effect_possible"] is False
        assert "PRIVATE" not in json.dumps(out)
        assert pool.call.await_count == 1
