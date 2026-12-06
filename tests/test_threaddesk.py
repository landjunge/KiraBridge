import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
from mcp.types import CallToolResult, TextContent
from pydantic import ValidationError

from kirabridge.bridge_core.config import ThreadDeskConfig
from kirabridge.bridge_core.models import (
    BridgeError,
    TaskRequest,
    ThreadDeskManageInput,
    ThreadDeskReadInput,
    UncertainExecution,
    digest,
)


def test_management_cannot_select_a_process_or_workspace():
    with pytest.raises(ValidationError):
        ThreadDeskManageInput(
            operation_id="x",
            action="create",
            expected_revision=0,
            data={"title": "test"},
            workspace="/elsewhere",
        )
    with pytest.raises(ValidationError):
        ThreadDeskReadInput(tool="thread_manage", arguments={})
    with pytest.raises(ValidationError):
        ThreadDeskManageInput(operation_id="x", action="delete", expected_revision=True)


def test_search_all_is_an_allowlisted_read_with_only_its_declared_arguments(bridge):
    args = ThreadDeskReadInput(
        tool="search_all",
        arguments={"query": "deployment marker", "limit": 100, "include_archived": False},
    )

    assert bridge.threaddesk.read_arguments("local", args) == {
        "query": "deployment marker",
        "limit": 100,
        "include_archived": False,
    }
    for arguments in (
        {"query": "deployment marker", "workspace": "/private"},
        {"query": "", "limit": 1},
        {"query": "deployment marker", "limit": 101},
    ):
        with pytest.raises(BridgeError):
            bridge.threaddesk.read_arguments(
                "local", ThreadDeskReadInput(tool="search_all", arguments=arguments)
            )


def test_authenticated_context_capability_requires_exact_v1(bridge):
    from types import SimpleNamespace

    manager = bridge.threaddesk
    manager.pool.initializations["threaddesk"] = SimpleNamespace(
        capabilities=SimpleNamespace(
            experimental={"threaddesk.kirabridge_auth": {"version": 1}}
        )
    )
    assert manager.supports_authenticated_context()

    manager.pool.initializations["threaddesk"] = SimpleNamespace(
        capabilities=SimpleNamespace(
            experimental={"threaddesk.kirabridge_auth": {"version": 2}}
        )
    )
    assert not manager.supports_authenticated_context()


@pytest.mark.asyncio
async def test_handoff_binding_refuses_legacy_peer_before_dispatch(bridge, monkeypatch):
    from unittest.mock import AsyncMock, Mock

    manager = bridge.threaddesk
    manager.available_tools = {"bind_handoff_run"}
    monkeypatch.setattr(manager, "connect", AsyncMock())
    monkeypatch.setattr(manager, "supports_authenticated_context", Mock(return_value=False))
    monkeypatch.setattr(manager.pool, "call", AsyncMock())

    with pytest.raises(BridgeError, match="cannot authenticate"):
        await bridge.handoffs.rpc(
            {"id": "bind-check", "principal": "local"},
            "bind_handoff_run",
            {"principal_ref": "untrusted"},
        )

    manager.pool.call.assert_not_awaited()


@pytest.mark.asyncio
async def test_handoff_binding_rejects_unverified_peer_receipt(bridge, monkeypatch):
    from unittest.mock import AsyncMock, Mock

    manager = bridge.threaddesk
    manager.available_tools = {"bind_handoff_run"}
    monkeypatch.setattr(manager, "connect", AsyncMock())
    monkeypatch.setattr(manager, "supports_authenticated_context", Mock(return_value=True))
    monkeypatch.setattr(
        manager,
        "authentication_meta",
        Mock(return_value={"kirabridge.auth.v1": {"test": "signed-envelope"}}),
    )
    monkeypatch.setattr(manager.pool, "call", AsyncMock())
    arguments = {"principal_ref": "unverified"}
    monkeypatch.setattr(
        manager,
        "decode",
        Mock(
            return_value=(
                True,
                {"binding": arguments, "binding_identity": {"status": "unverified"}},
            )
        ),
    )

    with pytest.raises(UncertainExecution, match="did not confirm"):
        await bridge.handoffs.rpc(
            {"id": "bind-check", "principal": "local"},
            "bind_handoff_run",
            arguments,
        )

    manager.pool.call.assert_awaited_once()


def test_disabled_endpoint_does_not_extend_file_rights(bridge):
    with pytest.raises(BridgeError, match="not enabled"):
        bridge.threaddesk.check_configuration()
    assert not bridge.threaddesk.pool.sessions


def test_operation_receipts_are_namespaced_by_identity_and_workspace(bridge):
    manager = bridge.threaddesk
    first = manager.operation_id("local", "original-op")
    assert first == manager.operation_id("local", "original-op")
    assert first != manager.operation_id("other", "original-op")
    manager.settings.workspace = "/different-operator-store"
    assert first != manager.operation_id("local", "original-op")


def test_read_cannot_smuggle_mutations_or_invalid_flags(bridge):
    for tool, values in [
        ("list_threads", {"include_archived": "true"}),
        ("get_thread", {"id": "abc", "action": "delete"}),
        ("get_thread", {}),
        ("current_thread", {"workspace": "/tmp"}),
    ]:
        with pytest.raises(BridgeError):
            bridge.threaddesk.read_arguments(
                "local", ThreadDeskReadInput(tool=tool, arguments=values)
            )


def test_remote_error_projection_does_not_copy_reflected_error_text(bridge):
    response = CallToolResult(
        isError=True,
        content=[
            TextContent(
                type="text",
                text=json.dumps(
                    {
                        "code": "revision_conflict",
                        "error": "synthetic-secret-not-for-output",
                        "details": {
                            "expected_revision": 1,
                            "actual_revision": 2,
                            "unexpected": "synthetic-secret-not-for-output",
                        },
                    }
                ),
            )
        ],
    )
    ok, value = bridge.threaddesk.decode(response, mutation=True)
    assert not ok and value["error"]["details"]["actual_revision"] == 2
    assert "synthetic-secret" not in json.dumps(value)


def test_unparseable_write_response_is_unknown_not_retryable_failure(bridge):
    result = CallToolResult(content=[TextContent(type="text", text="not-json")])
    with pytest.raises(UncertainExecution):
        bridge.threaddesk.decode(result, mutation=True)


@pytest.mark.parametrize(
    "change", [{}, {"operation_id": "foreign"}, {"thread_id": "foreign"}, {"revision": True}]
)
def test_mutation_receipt_is_complete_and_matches_the_actual_operation(bridge, change):
    expected = {"operation_id": "kb_op", "action": "update", "id": "thread_1"}
    value = (
        {
            "operation_id": "kb_op",
            "action": "update",
            "thread_id": "thread_1",
            "revision": 2,
            "duplicate": False,
            "deleted": False,
            "thread": {"id": "thread_1", "revision": 2},
        }
        if change
        else {}
    )
    value.update(change)
    result = CallToolResult(content=[], structuredContent=value)
    with pytest.raises(UncertainExecution):
        bridge.threaddesk.decode(result, mutation=True, expected=expected)


@pytest.mark.skipif(
    not os.environ.get("KIRABRIDGE_TEST_THREADDESK_SOURCE"),
    reason="Pinned external ThreadDesk source required for real integration",
)
async def test_real_threaddesk_roundtrip_and_reconnect(bridge, config, tmp_path):
    workspace = (tmp_path / "thread-workspace").resolve()
    workspace.mkdir(mode=0o700)
    source = Path(os.environ["KIRABRIDGE_TEST_THREADDESK_SOURCE"]).resolve()
    assert (source / "threaddesk/ui/mcp_stdio.py").is_file()
    settings = ThreadDeskConfig(
        enabled=True,
        command=sys.executable,
        args=["-m", "threaddesk.ui.mcp_stdio"],
        workspace=str(workspace),
        source_root=str(source),
    )
    bridge.threaddesk.settings = settings
    config.threaddesk.dynamic_read_proxy = True
    for policy in config.principals.values():
        policy.approval_mode = "automatic"
    index = 0

    async def call(operation, arguments, expected="completed"):
        nonlocal index
        index += 1
        tid = f"td-bridge-{index}"
        request = TaskRequest(
            task_id=tid, idempotency_key=tid, operation=operation, arguments=arguments
        )
        bridge.prepare("local", request)
        for _ in range(200):
            task = bridge.task("local", tid)
            if task["state"] not in {"created", "queued", "accepted", "running"}:
                break
            await asyncio.sleep(0.025)
        assert task["state"] == expected, task
        assert task["attempt"] == 1
        return task["result"]["value"]

    async with bridge:
        create = {
            "operation_id": "once-create",
            "action": "create",
            "expected_revision": 0,
            "data": {"title": "Synthetic integration thread", "parent_thread_id": None},
        }
        original = await call("threaddesk.manage", create)
        assert bridge.threaddesk.supports_authenticated_context()
        thread_id, revision = original["thread_id"], original["revision"]
        replay = await call("threaddesk.manage", create)
        assert replay["duplicate"] and replay["thread_id"] == thread_id
        conflict = await call(
            "threaddesk.manage",
            {**create, "data": {"title": "changed", "parent_thread_id": None}},
            expected="failed",
        )
        assert conflict["error"]["code"] == "operation_conflict"
        second = await call(
            "threaddesk.manage",
            {
                "operation_id": "parent-create",
                "action": "create",
                "expected_revision": 0,
                "data": {"title": "Synthetic parent for organization", "parent_thread_id": None},
            },
        )
        for action, data in [
            (
                "update",
                {
                    "title": "Updated synthetic thread",
                    "description": "Synthetic description",
                    "status": "paused",
                },
            ),
            ("set_note", {"text": "Synthetic note"}),
            ("add_file", {"path": "synthetic-reference.txt"}),
            ("remove_file", {"path": "synthetic-reference.txt"}),
            (
                "organize",
                {
                    "parent_thread_id": second["thread_id"],
                    "related_thread_ids": [second["thread_id"]],
                },
            ),
            ("archive", {}),
            ("unarchive", {}),
        ]:
            changed = await call(
                "threaddesk.manage",
                {
                    "operation_id": "op-" + action,
                    "action": action,
                    "id": thread_id,
                    "expected_revision": revision,
                    "data": data,
                },
            )
            assert changed["revision"] > revision
            revision = changed["revision"]
        stale = await call(
            "threaddesk.manage",
            {
                "operation_id": "stale",
                "action": "update",
                "id": thread_id,
                "expected_revision": 0,
                "data": {"title": "must not overwrite"},
            },
            expected="failed",
        )
        assert stale["error"]["code"] == "revision_conflict"
        read = await call("threaddesk.read", {"tool": "get_thread", "arguments": {"id": thread_id}})
        assert read["title"] == "Updated synthetic thread" and "Synthetic note" in read["notes"]
        assert "Synthetic description" in read["description"] and not read["files"]
        switched = await call(
            "threaddesk.manage",
            {
                "operation_id": "switch",
                "action": "switch",
                "id": thread_id,
                "expected_revision": revision,
            },
        )
        assert switched["thread_id"] == thread_id
        current = await call("threaddesk.read", {"tool": "current_thread"})
        assert current["id"] == thread_id
        listing = await call(
            "threaddesk.read", {"tool": "list_threads", "arguments": {"include_archived": True}}
        )
        assert {thread_id, second["thread_id"]}.issubset({r["id"] for r in listing})
        old_auth_key = bridge.threaddesk._auth_key
        old_auth_connection = bridge.threaddesk._auth_connection
        await bridge.threaddesk.pool.disconnect("threaddesk")
        receipt = await call(
            "threaddesk.read",
            {"tool": "thread_operation_status", "arguments": {"operation_id": "once-create"}},
        )
        assert bridge.threaddesk._auth_key != old_auth_key
        assert bridge.threaddesk._auth_connection != old_auth_connection
        assert receipt["found"] and receipt["result"]["thread_id"] == thread_id
        archived = await call(
            "threaddesk.manage",
            {
                "operation_id": "last-archive",
                "action": "archive",
                "id": thread_id,
                "expected_revision": revision,
                "data": {},
            },
        )
        deleted = await call(
            "threaddesk.manage",
            {
                "operation_id": "delete",
                "action": "delete",
                "id": thread_id,
                "expected_revision": archived["revision"],
                "data": {},
            },
            expected="failed",
        )
        # ThreadDesk 0.2 refuses the legacy permanent delete (trash.move/trash.purge instead).
        assert deleted["error"]["code"] == "threaddesk_rejected"
        parent_archived = await call(
            "threaddesk.manage",
            {
                "operation_id": "parent-archive",
                "action": "archive",
                "id": second["thread_id"],
                "expected_revision": second["revision"],
            },
        )
        parent_deleted = await call(
            "threaddesk.manage",
            {
                "operation_id": "parent-delete",
                "action": "delete",
                "id": second["thread_id"],
                "expected_revision": parent_archived["revision"],
            },
            expected="failed",
        )
        assert parent_deleted["error"]["code"] == "threaddesk_rejected"
        from kirabridge.whiteboard_read import append_whiteboard

        seeded = await asyncio.to_thread(
            append_whiteboard,
            str(workspace),
            thread_id,
            actor="ChatGPT",
            actor_type="chatgpt",
            entry_type="note",
            content="kb-search-all-marker",
            external_key="search-all-seed",
        )
        static_search = await call(
            "threaddesk.read",
            {
                "tool": "search_all",
                "arguments": {
                    "query": "kb-search-all-marker",
                    "limit": 10,
                    "include_archived": True,
                },
            },
        )
        assert any(
            hit["source"] == "entries" and hit["entry_id"] == seeded["id"]
            for hit in static_search["hits"]
        )
        from kirabridge.threaddesk_dynamic import call as dynamic_read

        search = await dynamic_read(
            bridge,
            "local",
            "search_all",
            {"query": "kb-search-all-marker", "limit": 10, "include_archived": True},
        )
        assert search["success"] and search["scope"] == "threaddesk_dynamic_read"
        assert any(
            hit["source"] == "entries" and hit["entry_id"] == seeded["id"]
            for hit in search["value"]["hits"]
        )
        entry = await call(
            "threaddesk.read",
            {
                "tool": "whiteboard_get",
                "arguments": {"id": thread_id, "entry_id": seeded["id"]},
            },
        )
        assert "kb-search-all-marker" in entry["entry"]["content"]

        config.threaddesk.dynamic_tool_proxy = True
        identity_thread = await call(
            "threaddesk.manage",
            {
                "operation_id": "identity-thread",
                "action": "create",
                "expected_revision": 0,
                "data": {"title": "Authenticated principal integration", "parent_thread_id": None},
            },
        )
        from kirabridge.threaddesk_dynamic import call as dynamic_call

        issued = await dynamic_call(
            bridge,
            "local",
            "issue_handoff",
            {
                "operation_id": "issue-authenticated-principal",
                "id": identity_thread["thread_id"],
                "expected_revision": identity_thread["revision"],
                "target": "codex",
            },
            operation_id="issue-authenticated-principal",
        )
        assert issued["success"]
        handoff = issued["value"]
        run_arguments = {
            "handoff_id": handoff["handoff_id"],
            "handoff_revision": handoff["revision"],
            "task_id": handoff["task_id"],
            "bridge_task_id": issued["task"]["id"],
            "run_id": "authenticated-principal-run",
            "worker": "codex",
            "expected_thread_revision": handoff["source"]["thread_revision"],
            "principal_ref": digest("local"),
            "operator_scope": digest(str(workspace)),
            "request_hash": digest({"run_id": "authenticated-principal-run"}),
            "actor_claim": "claimed-codex-agent",
        }
        binding_task = bridge.store.get(issued["task"]["id"], "local")
        bound = await bridge.handoffs.rpc(binding_task, "bind_handoff_run", run_arguments)
        assert bound["binding_identity"]["status"] == "verified_transport_principal"
        assert bound["binding_identity"]["principal_ref"] == digest("local")
        saved = await dynamic_call(
            bridge,
            "local",
            "get_issued_handoff",
            {"handoff_id": handoff["handoff_id"]},
        )
        binding = saved["value"]["issued"]["binding"]
        identity = saved["value"]["issued"]["binding_identity"]
        assert binding["actor_claim"] == "claimed-codex-agent"
        assert identity["status"] == "verified_transport_principal"
        assert identity["source"] == "kirabridge_hmac_v1"
        assert "actor_claim" not in identity
        config.principals["other"].capabilities.remove("threaddesk.manage")
        with pytest.raises(BridgeError):
            bridge.prepare(
                "other",
                TaskRequest(
                    task_id="denied",
                    idempotency_key="denied",
                    operation="threaddesk.manage",
                    arguments=create,
                ),
            )
