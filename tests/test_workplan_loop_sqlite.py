"""Workplan SQLite reads use one verified attached Owner response at each gate."""
# ruff: noqa: F811

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from mcp.types import CallToolResult, Tool, ToolAnnotations
from test_workplan_loop import (  # noqa: F401
    BOARD,
    DONE,
    PENDING,
    Protocol,
    WorkplanProtocol,
    binding,
    configure,
    decisions,
    delivery,
    send,
    visible,
)

from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.threaddesk_dynamic import read_workplan_status

WORKSPACE = "ws-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
TOOL = "td_whiteboard__workplan_ustatus"


class Owner:
    def __init__(self, protocol, mutation=None, *, backend="sqlite"):
        self.protocol = protocol
        self.mutation = mutation
        self.backend = backend
        self.calls = []
        self.sessions = {} if mutation == "cold" else {"threaddesk": object()}
        self.generation = ("owner", 1)
        self.rows = {}

    def _generation(self, peer):
        assert peer == "threaddesk"
        return self.generation

    def catalog_recovery_pending(self, peer):
        assert peer == "threaddesk"
        return False

    async def read_operation_catalog(self):
        if self.mutation == "cold":
            pytest.fail("A Workplan gate must not start a disconnected Owner")
        if self.mutation == "old_schema":
            return []
        return [
            Tool(
                name=TOOL,
                inputSchema={"type": "object"},
                _meta={
                    "threaddesk": {
                        "id": "whiteboard.workplan_status",
                        "workspace_id": "foreign"
                        if self.mutation == "wrong_catalog"
                        else WORKSPACE,
                        "effect": "read",
                        "scope": "workspace.read",
                        "version": 1,
                        "availability": "available",
                    }
                },
                annotations=ToolAnnotations(
                    readOnlyHint=True,
                    destructiveHint=False,
                    openWorldHint=False,
                ),
            )
        ]

    async def call(self, peer, tool, args):
        assert peer == "threaddesk"
        assert tool == TOOL
        native = self.protocol.binding
        latest = self.protocol.reply_turns[0]
        self.calls.append(args)
        expected = {
            "id": BOARD,
            "thread_id": native.thread_id,
            "session_id": native.session_id,
            "turn_id": latest["id"],
        }
        assert args == {"workspace_id": WORKSPACE, "arguments": expected}
        row = self.rows.setdefault(
            latest["id"],
            {
                "id": f"entry-{latest['id']}",
                "thread_id": BOARD,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "value": {
                    "version": 1,
                    "thread_id": native.thread_id,
                    "session_id": native.session_id,
                    "turn_id": latest["id"],
                    "state": "completed" if len(self.protocol.reply_turns) == 2 else "open",
                },
            },
        )
        result = {
            "schema": "threaddesk.whiteboard-workplan-status.v1",
            "backend": (
                ("json" if self.backend == "sqlite" else "sqlite")
                if self.mutation == "wrong_backend"
                else self.backend
            ),
            "status": "archived" if self.mutation == "archived" else "open",
            "thread_id": BOARD,
            "revision": len(self.calls) if self.mutation == "changed_revision" else 24,
            "complete": self.mutation != "partial",
            "metadata_entries": [row, row] if self.mutation == "duplicate_status" else [row],
        }
        value = {
            "schema": "threaddesk.command-result.v1",
            "command": "whiteboard.workplan_status",
            "workspace_id": "foreign-workspace"
            if self.mutation == "wrong_workspace"
            else WORKSPACE,
            "result": result,
            "result_digest": "" if self.mutation == "bad_digest" else digest(result),
            "next_offset": None,
        }
        if self.mutation == "replaced_peer":
            self.generation = ("owner", 2)
        return CallToolResult(content=[], structuredContent=value)


async def scenario(delivery, binding, tmp_path, monkeypatch, mutation=None):
    bridge, *_ = delivery
    binding, board = configure(delivery, binding, tmp_path)
    protocol = WorkplanProtocol(binding, board, [(PENDING, []), (DONE, [])])
    owner = Owner(protocol, mutation)
    bridge.config.threaddesk.storage = "sqlite"
    bridge.config.threaddesk.dynamic_read_proxy = True
    scope = bridge.config.workplan_loop.cli["codex"]
    bridge.config.workplan_loop.cli["codex"] = scope.model_copy(
        update={
            "threaddesk_workspace_id": WORKSPACE,
        }
    )
    monkeypatch.setattr(bridge.threaddesk, "pool", owner)
    monkeypatch.setattr(bridge.threaddesk, "read_operation_catalog", owner.read_operation_catalog)
    monkeypatch.setattr(bridge.threaddesk, "authentication_meta", lambda *args, **kwargs: None)

    async def forbidden(*args, **kwargs):
        pytest.fail("Workplan SQLite cannot launch an Owner or use the JSON reader")

    monkeypatch.setattr(bridge.threaddesk, "connect", forbidden)
    monkeypatch.setattr(bridge.threaddesk, "read_workplan_status_entries", forbidden)
    bodies = await send(delivery, protocol)
    return bodies, decisions(bridge), owner.calls


async def test_sqlite_owner_policy_and_each_current_turn(delivery, binding, tmp_path, monkeypatch):
    bodies, states, calls = await scenario(delivery, binding, tmp_path, monkeypatch)
    assert bodies == ["One newly authorized test request", "Weitermachen"]
    assert states == ["sent", "completed"]
    assert [call["arguments"]["turn_id"] for call in calls] == [
        "workplan-turn-1",
        "workplan-turn-1",
        "workplan-turn-2",
    ]


@pytest.mark.parametrize(
    ("mutation", "expected_state", "requests"),
    [
        ("cold", "status_unknown", 0),
        ("old_schema", "status_unknown", 0),
        ("wrong_catalog", "status_unknown", 0),
        ("wrong_backend", "status_unknown", 1),
        ("wrong_workspace", "status_unknown", 1),
        ("archived", "status_unknown", 1),
        ("partial", "status_unknown", 1),
        ("duplicate_status", "status_unknown", 1),
        ("bad_digest", "status_unknown", 1),
        ("replaced_peer", "status_unknown", 1),
        ("changed_revision", "input_unavailable", 2),
    ],
)
async def test_sqlite_uncertain_owner_evidence_is_consumed(
    delivery,
    binding,
    tmp_path,
    monkeypatch,
    mutation,
    expected_state,
    requests,
):
    bodies, states, calls = await scenario(delivery, binding, tmp_path, monkeypatch, mutation)
    assert bodies == ["One newly authorized test request"]
    assert states == [expected_state]
    assert len(calls) == requests


@pytest.mark.parametrize(
    ("mutation", "message", "calls"),
    [
        ("cold", "owner is unavailable", 0),
        ("replaced_peer", "connection changed", 1),
        ("wrong_backend", "result is incomplete", 1),
        ("bad_digest", "result is incomplete", 1),
    ],
)
async def test_json_owner_fails_closed(
    delivery, binding, tmp_path, monkeypatch, mutation, message, calls
):
    bridge, *_ = delivery
    binding, board = configure(delivery, binding, tmp_path)
    protocol = WorkplanProtocol(binding, board, [(PENDING, [])])
    owner = Owner(protocol, mutation, backend="json")
    bridge.config.threaddesk.dynamic_read_proxy = True
    scope = bridge.config.workplan_loop.cli["codex"].model_copy(
        update={"threaddesk_workspace_id": WORKSPACE}
    )
    monkeypatch.setattr(bridge.threaddesk, "pool", owner)
    monkeypatch.setattr(bridge.threaddesk, "read_operation_catalog", owner.read_operation_catalog)
    monkeypatch.setattr(bridge.threaddesk, "authentication_meta", lambda *args, **kwargs: None)
    protocol.reply_turns.append({"id": "exact-native-turn"})
    with pytest.raises(BridgeError, match=message):
        await read_workplan_status(bridge, "chatgpt", scope, "exact-native-turn", backend="json")
    assert len(owner.calls) == calls


@pytest.mark.skipif(
    not (
        os.environ.get("KIRABRIDGE_TEST_SQLITE_WORKPLAN_SOURCE")
        or os.environ.get("KIRABRIDGE_TEST_WORKPLAN_SERVER")
    ),
    reason="Pinned ThreadDesk Owner source with whiteboard.workplan_status required",
)
@pytest.mark.parametrize("backend", ["json", "sqlite"])
async def test_real_owner_routes_exact_status_read(delivery, binding, tmp_path, backend):
    bridge, *_ = delivery
    binding, _ = configure(delivery, binding, tmp_path)
    settings = bridge.config.threaddesk
    server = os.environ.get("KIRABRIDGE_TEST_WORKPLAN_SERVER")
    if server:
        settings.command = server
        settings.args = ["--mcp"]
    else:
        source_root = Path(os.environ["KIRABRIDGE_TEST_SQLITE_WORKPLAN_SOURCE"]).resolve()
        assert (source_root / "threaddesk/ui/mcp_stdio.py").is_file()
        settings.source_root = str(source_root)
        settings.command = os.environ.get("KIRABRIDGE_TEST_SQLITE_WORKPLAN_PYTHON", sys.executable)
        settings.args = ["-m", "threaddesk.ui.mcp_stdio"]
    settings.storage = backend
    settings.dynamic_read_proxy = True
    manager = bridge.threaddesk

    async def owner(tool, args):
        wire = await manager.pool.call("threaddesk", tool, args)
        ok, value = manager.decode(wire, mutation=False)
        assert ok, value
        return value

    try:
        # Fixture setup explicitly connects its own Owner. The Workplan gate
        # only operates after this ordinary connection exists.
        await manager.connect()
        workspace_id = (await owner("command_catalog", {"limit": 1}))["workspace_id"]
        parent = await owner(
            "td_whiteboard__create",
            {
                "workspace_id": workspace_id,
                "operation_id": "fixture-create-board",
                "expected_revision": 0,
                "arguments": {"title": "Workplan owner fixture"},
            },
        )
        thread = parent["result"]["thread"]
        board_id = thread["id"]
        scope = bridge.config.workplan_loop.cli["codex"].model_copy(
            update={
                "whiteboard_id": board_id,
                "threaddesk_workspace_id": workspace_id,
            }
        )
        bridge.config.workplan_loop.cli["codex"] = scope
        status_metas = []
        pool_call = manager.pool.call

        async def capture_status_meta(peer, tool, args, **kwargs):
            if tool == TOOL:
                status_metas.append(kwargs.get("meta"))
            return await pool_call(peer, tool, args, **kwargs)

        manager.pool.call = capture_status_meta
        written = await owner(
            "td_whiteboard__append",
            {
                "workspace_id": workspace_id,
                "operation_id": "fixture-confirm-open",
                "expected_revision": thread["revision"],
                "arguments": {
                    "id": board_id,
                    "actor": "Workplan fixture",
                    "actor_type": "codex",
                    "entry_type": "note",
                    "content": "Fixture publishes a structured status.",
                    "metadata": {
                        "workplan_loop": {
                            "version": 1,
                            "thread_id": binding.thread_id,
                            "session_id": binding.session_id,
                            "turn_id": "exact-native-turn",
                            "state": "open",
                        }
                    },
                },
            },
        )
        response = await read_workplan_status(
            bridge, "chatgpt", scope, "exact-native-turn", backend=backend
        )
        other = await read_workplan_status(
            bridge, "chatgpt", scope, "neighbor-turn", backend=backend
        )
        assert len(status_metas) == 2
        assert all(
            isinstance(meta, dict) and "kirabridge.auth.v1" in meta
            for meta in status_metas
        )
        assert response["backend"] == backend
        assert response["status"] == "open"
        assert [x["id"] for x in response["metadata_entries"]] == [written["result"]["entry"]["id"]]
        assert other["metadata_entries"] == []
        # The workspace ID is path-derived and does not attest the store type.
        # Keep the actual connected owner and flip only the client's configuration.
        mismatched_backend = "sqlite" if backend == "json" else "json"
        settings.storage = mismatched_backend
        with pytest.raises(BridgeError, match="owner result is incomplete"):
            await read_workplan_status(
                bridge, "chatgpt", scope, "exact-native-turn", backend=mismatched_backend
            )
        with pytest.raises(BridgeError, match="owner is unavailable"):
            await read_workplan_status(
                bridge, "chatgpt", scope, "exact-native-turn", backend=backend
            )
    finally:
        await manager.close()
