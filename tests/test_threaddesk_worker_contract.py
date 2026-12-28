"""Worker assignments use the existing protected ThreadDesk proxy and task ledger."""

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp.types import CallToolResult
from test_threaddesk_dynamic_lifecycle import configured, declared, fake_peer, result

from kirabridge.bridge_core.bridge import Bridge
from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.threaddesk_dynamic import _direct_receipt, call, read

EVENT = "td_worker__event"


def assignment(thread="thread1", workspace="ws-1", revision=3):
    return {
        "workspace_id": workspace,
        "operation_id": "worker-assign-1",
        "expected_revision": revision,
        "arguments": {
            "id": thread,
            "work_id": "work-1",
            "worker_id": "worker-1",
            "session_id": "host.local:123",
            "cli_session_id": "kiros#123",
            "generation": 1,
            "source_revision": revision,
            "event": "assigned",
            "content": " Ein isolierter Prüfauftrag ",
        },
    }


def receipt(request, **changes):
    entry = {
        **request["arguments"],
        "content": request["arguments"]["content"].strip(),
        "workspace_id": request["workspace_id"],
        "sequence": 1,
        "previous": None,
        "recorded_at": "2026-12-28T05:00:00Z",
        **changes,
    }
    entry["event_id"] = digest(entry)
    body = {"id": entry["id"], "revision": 4, "duplicate": False, "entry": entry}
    return {
        "schema": "threaddesk.command-result.v1",
        "command": "worker.event",
        "workspace_id": request["workspace_id"],
        "operation_id": request["operation_id"],
        "next_offset": None,
        "duplicate": False,
        "result": body,
        "result_digest": digest(body),
    }


@pytest.mark.parametrize(
    "key", [*assignment()["arguments"], "workspace_id", "previous", "sequence"]
)
def test_worker_confirmation_requires_the_original_binding_and_body(key):
    request = assignment()
    args = SimpleNamespace(name=EVENT, arguments=request)
    assert _direct_receipt(args, receipt(request))
    assert not _direct_receipt(args, receipt(request, **{key: "changed"}))
    assert not _direct_receipt(args, {**receipt(request), "operation_id": "other"})


async def test_worker_event_cannot_be_downgraded_to_a_read(config):
    configured(config)
    async with Bridge(config) as bridge:
        pool = fake_peer(bridge, [declared(EVENT, readonly=True)], None)
        with pytest.raises(BridgeError, match="read-only"):
            await read(bridge, "local", EVENT, {"id": "test"})
        pool.call.assert_not_awaited()


async def test_worker_projection_matches_one_event_and_keeps_cli_binding(config):
    configured(config)
    request = assignment()
    request["expected_revision"] = 4
    request["arguments"]["event"] = "delivered"
    write = declared(EVENT)
    write.inputSchema = {"type": "object"}

    async def peer(*args, **kwargs):
        value = receipt(request, sequence=2, previous="a" * 64)
        value["result"]["revision"] = 5
        value["result_digest"] = digest(value["result"])
        return result(value)

    async with Bridge(config) as bridge:
        fake_peer(bridge, [write], peer)
        outcome = await call(bridge, "local", EVENT, request, "once", compact_response=True)
    assert outcome["effect_confirmed"] and outcome["compact_response"]["applied"]
    body = outcome["value"]["result"]
    assert body["entry"]["cli_session_id"] == "kiros#123"
    assert body["readback"]["arguments"]["arguments"]["offset"] == 1
    assert "Prüfauftrag" not in str(body)


async def test_worker_uncertainty_reads_one_receipt_without_resending(config):
    configured(config)
    write, lookup = declared(EVENT), declared("td_command__operation", readonly=True)
    write.inputSchema = lookup.inputSchema = {"type": "object"}
    request = assignment()

    async def peer(_, name, arguments, **kwargs):
        if name == EVENT:
            return CallToolResult(
                content=[],
                isError=True,
                structuredContent={"code": "worker_conflict", "message": "PRIVATE"},
            )
        assert arguments == {
            "workspace_id": "ws-1",
            "arguments": {"operation_id": request["operation_id"]},
        }
        return result(
            {
                "schema": "threaddesk.command-result.v1",
                "workspace_id": "ws-1",
                "command": "command.operation",
                "next_offset": None,
                "result": {
                    "found": True,
                    "state": "complete",
                    "operation_id": request["operation_id"],
                    "result": receipt(request)["result"],
                },
            }
        )

    async with Bridge(config) as bridge:
        pool = fake_peer(bridge, [write, lookup], peer)
        outcome = await call(bridge, "local", EVENT, request, "once")
        assert [item.args[1] for item in pool.call.await_args_list] == [
            EVENT,
            "td_command__operation",
        ]
    assert outcome["task"]["state"] == "unknown" and not outcome["automatic_retry"]
    error = outcome["evidence"]["provider_error"]
    assert error["code"] == "worker_conflict" and error["operation_receipt_found"] is True
    assert "PRIVATE" not in str(outcome)


@pytest.mark.skipif(
    not os.environ.get("KIRABRIDGE_TEST_THREADDESK_SOURCE")
    or not (
        Path(os.environ["KIRABRIDGE_TEST_THREADDESK_SOURCE"])
        / "threaddesk/services/commands/worker.py"
    ).is_file(),
    reason="Requires the worker-capable desktop ThreadDesk pin, not the legacy CI peer",
)
async def test_packaged_worker_stdio_contract(config):
    configured(config)
    settings = config.threaddesk
    settings.source_root = str(Path(os.environ["KIRABRIDGE_TEST_THREADDESK_SOURCE"]).resolve())
    settings.args = ["-m", "threaddesk.ui.mcp_stdio"]
    settings.command = sys.executable
    settings.timeout = 20
    async with Bridge(config) as bridge:
        created = await call(
            bridge,
            "local",
            "thread_manage",
            {
                "action": "create",
                "operation_id": "thread-once",
                "expected_revision": 0,
                "data": {"title": "Synthetic worker test", "parent_thread_id": None},
            },
            "bridge-create",
        )
        thread = created["value"]["thread_id"]
        workspace = (await read(bridge, "local", "command_catalog", {"limit": 1}))["value"][
            "workspace_id"
        ]
        context = await read(
            bridge,
            "local",
            "td_worker__context",
            {
                "workspace_id": workspace,
                "arguments": {"id": thread},
            },
        )
        local = context["value"]["result"]
        assert (
            local["workspace_id"] == workspace
            and local["id"] == thread
            and local["mirror_id"] is None
        )
        request = assignment(thread, workspace, local["revision"])
        with pytest.raises(BridgeError, match="read-only"):
            await read(bridge, "local", EVENT, request)
        written = await call(bridge, "local", EVENT, request, "bind-once", compact_response=True)
        assert written["success"] and written["effect_confirmed"] and not written["automatic_retry"]
        assert written["compact_response"]["applied"] and "Prüfauftrag" not in str(written)
        duplicate = await call(bridge, "local", EVENT, request, "bind-once", compact_response=True)
        assert duplicate["task"] == written["task"]
        body = written["value"]["result"]
        check = body["readback"]
        status = await read(bridge, "local", check["tool"], check["arguments"])
        history = status["value"]["result"]
        assert history["owner"] and history["total"] == 1
        assert history["last"]["event_id"] == body["entry"]["event_id"]
        assert history["last"]["content"] == request["arguments"]["content"].strip()
