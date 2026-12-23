"""Workplan loops use the existing native route and an isolated ThreadDesk board."""
# ruff: noqa: F811

import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone

import pytest
from test_native_codex_delivery import (  # noqa: F401
    Protocol,
    binding,
    delivery,
    job,
    new_message,
    settled,
    visible,
)

from kirabridge.bridge_core.bridge import Bridge
from kirabridge.bridge_core.config import WorkplanScope
from kirabridge.bridge_core.models import BridgeError

BOARD = "explicit-plan-board"
PENDING = "Kurzer Stand\nAuftrag nicht abgearbeitet"
DONE = "Abgenommen\nAuftrag erledigt"


class WorkplanProtocol(Protocol):
    def __init__(self, binding, board, turns, *, failure=None):
        super().__init__(binding)
        self.thread["status"] = {"type": "idle"}
        self.board = board
        self.turns = turns
        self.mutation = failure
        self.status_written = set()

    def response(self, request):
        method, params = request["method"], request.get("params", {})
        if method == "thread/turns/list":
            if params["itemsView"] == "summary" and self.reply_turns:
                self.calls.append(request)
                if self.mutation == "newer_turn":
                    return {"data": [{"id": "other-turn", "status": "completed"}]}
                return {"data": [self.reply_turns[0]]}
            if params["itemsView"] == "full" and self.reply_turns:
                ordinal = len(self.reply_turns)
                if ordinal not in self.status_written:
                    self.status_written.add(ordinal)
                    for index, state in enumerate(self.turns[ordinal - 1][1]):
                        self.write_status(state, ordinal, index)
                    if self.mutation == "host_changed":
                        self.generation = "restarted-host"
                    if self.mutation == "unloaded":
                        self.thread["status"] = {"type": "notLoaded"}
        result = super().response(request)
        if method == "turn/start":
            ordinal = len(self.reply_turns) + 1
            if ordinal == 2 and self.mutation == "disconnect":
                raise ConnectionError("input attempted with no result")
            identifier = f"workplan-turn-{ordinal}"
            self.reply_turns.insert(
                0,
                {
                    "id": identifier,
                    "status": "completed",
                    "items": [
                        {"type": "userMessage", "content": params["input"]},
                        {
                            "type": "agentMessage",
                            "phase": "final_answer",
                            "text": self.turns[ordinal - 1][0],
                        },
                    ],
                },
            )
            return {"turn": {"id": identifier}}
        return result

    def write_status(self, state, ordinal, index):
        entry_id = f"status-{ordinal}-{index}"
        created = datetime.now(timezone.utc)
        if state == "stale":
            created -= timedelta(days=1)
            state = "open"
        status = {
            "version": 1,
            "state": state,
            "thread_id": self.binding.thread_id,
            "session_id": self.binding.session_id,
            "turn_id": f"workplan-turn-{ordinal}",
        }
        if state == "foreign":
            status.update(state="open", session_id="unrelated-session")
        if state == "previous_turn":
            status.update(state="open", turn_id="previous-native-turn")
        (self.board / f"{entry_id}.json").write_text(
            json.dumps(
                {
                    "id": entry_id,
                    "thread_id": BOARD,
                    "ordinal": 10 * ordinal + index,
                    "created_at": created.isoformat(),
                    "metadata": {"workplan_loop": status},
                }
            )
        )


def configure(delivery, binding, tmp_path):
    bridge, *_ = delivery
    workspace = tmp_path / "threaddesk"
    board = workspace / "whiteboard" / BOARD
    board.mkdir(parents=True)
    (workspace / "threads").mkdir()
    (workspace / "threads" / f"{BOARD}.json").write_text(
        json.dumps({"id": BOARD, "title": "Test Plan", "status": "active"})
    )
    bridge.config.visible_handoffs.native_codex = binding.model_copy(
        update={"protocol_version": "0.173.0"}
    )
    bridge.config.threaddesk.enabled = True
    bridge.config.threaddesk.command = sys.executable
    bridge.config.threaddesk.workspace = str(workspace)
    bridge.config.workplan_loop.cli["codex"] = WorkplanScope(
        workspace=binding.codex_home,
        threaddesk_workspace=str(workspace),
        whiteboard_id=BOARD,
        thread_id=binding.thread_id,
        session_id=binding.session_id,
    )
    bridge.config.principals["chatgpt"].capabilities += [
        "session.input",
        "threaddesk.read",
    ]
    return bridge.config.visible_handoffs.native_codex, board


def decisions(bridge):
    return [
        row[0]
        for row in bridge.store.db.execute("SELECT state FROM workplan_decisions ORDER BY created")
    ]


async def send(delivery, protocol):
    bridge, transport, direct, connected, _ = delivery
    direct.codex_host = protocol.host()
    sent = new_message(bridge, key="workplan-original", recipient="codex")
    assert direct.submit("chatgpt", sent["id"])
    await settled(direct)
    assert job(bridge, sent)["state"] == "completed"
    assert not direct.submit("chatgpt", sent["id"])
    assert not transport["calls"] and not connected
    assert bridge.store.db.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 1
    assert bridge.store.db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0
    return [record["params"]["input"][0]["text"] for record in protocol.inputs()]


async def test_live_native_completion_continues_each_open_turn_then_finishes(
    delivery,
    binding,
    tmp_path,
):
    binding, board = configure(delivery, binding, tmp_path)
    protocol = WorkplanProtocol(
        binding,
        board,
        [
            (PENDING + "\r\n", ["open"]),
            (PENDING, ["open"]),
            (DONE + "\n", ["completed"]),
        ],
    )
    assert await send(delivery, protocol) == [
        "One newly authorized test request",
        "Weitermachen",
        "Weitermachen",
    ]
    assert decisions(delivery[0]) == ["sent", "sent", "completed"]


async def test_codex_workplan_can_be_disabled_without_losing_binding(
    delivery, binding, tmp_path, monkeypatch
):
    bridge, *_ = delivery
    binding, board = configure(delivery, binding, tmp_path)
    monkeypatch.setattr("kirabridge.workplan_loop.sys.platform", "darwin")
    assert (
        bridge.health("chatgpt", include_diagnostics=False)["workplan_loop"]["codex"]
        == "configured"
    )
    scope = bridge.config.workplan_loop.cli["codex"]
    bridge.config.workplan_loop.cli["codex"] = scope.model_copy(update={"enabled": False})
    assert (
        bridge.health("chatgpt", include_diagnostics=False)["workplan_loop"]["codex"] == "disabled"
    )
    protocol = WorkplanProtocol(binding, board, [(PENDING, ["open"])])
    assert await send(delivery, protocol) == ["One newly authorized test request"]
    assert bridge.config.visible_handoffs.native_codex == binding
    assert decisions(bridge) == []


@pytest.mark.parametrize(
    ("footer", "statuses", "mutation", "decision"),
    [
        (PENDING, ["blocked"], None, "paused"),
        (PENDING, [], None, "status_unknown"),
        (PENDING, ["stale"], None, "status_unknown"),
        (PENDING, ["foreign"], None, "status_unknown"),
        (PENDING, ["previous_turn"], None, "status_unknown"),
        (PENDING, ["open", "blocked"], None, "status_unknown"),
        (PENDING + " ", ["open"], None, None),
        (PENDING + "\n\n", ["open"], None, None),
        ("**Auftrag nicht abgearbeitet**", ["open"], None, None),
        (DONE, ["open"], None, "status_conflict"),
        (PENDING, ["open"], "newer_turn", "input_unavailable"),
        (PENDING, ["open"], "host_changed", "input_unavailable"),
        (PENDING, ["open"], "unloaded", "input_unavailable"),
        (PENDING, ["open"], "disconnect", "attempt_unknown"),
    ],
)
async def test_workplan_fails_closed(
    delivery,
    binding,
    tmp_path,
    footer,
    statuses,
    mutation,
    decision,
):
    binding, board = configure(delivery, binding, tmp_path)
    protocol = WorkplanProtocol(binding, board, [(footer, statuses)], failure=mutation)
    bodies = await send(delivery, protocol)
    expected = ["One newly authorized test request"]
    if mutation == "disconnect":
        expected += ["Weitermachen"]
    assert bodies == expected
    assert decisions(delivery[0]) == ([decision] if decision else [])
    assert not [call for call in protocol.calls if call["method"] == "thread/resume"]


async def test_duplicate_completion_cannot_replay_unknown_attempt(delivery, binding, tmp_path):
    bridge, _, direct, _, _ = delivery
    binding, board = configure(delivery, binding, tmp_path)
    protocol = WorkplanProtocol(binding, board, [(PENDING, ["open"])], failure="disconnect")
    await send(delivery, protocol)
    message = new_message(bridge, key="workplan-original", recipient="codex")
    evidence = job(bridge, message)["evidence"]
    scope = bridge.config.workplan_loop.cli["codex"]

    reopened = Bridge(bridge.config)
    try:
        await asyncio.gather(
            *(
                instance.workplan_loop.completed(
                    "chatgpt", scope, binding, direct.codex_host, evidence, PENDING, 1
                )
                for instance in (bridge, reopened)
            )
        )
        assert len(protocol.inputs()) == 2
        assert decisions(reopened) == ["attempt_unknown"]
    finally:
        reopened.store.close()


@pytest.mark.parametrize(
    "reason", ["manual_approval", "input_buffer", "closed", "archived", "symlink"]
)
async def test_workplan_respects_current_authority_and_board_scope(
    delivery, binding, tmp_path, reason
):
    bridge, *_ = delivery
    binding, board = configure(delivery, binding, tmp_path)
    protocol = WorkplanProtocol(binding, board, [(PENDING, ["open"])])
    if reason == "manual_approval":
        protocol.on_input = lambda _: setattr(
            bridge.config.principals["chatgpt"], "approval_mode", "manual"
        )
    elif reason == "input_buffer":
        bridge.config.session_input_policy.enabled = True
        bridge.config.session_input_policy.principals = ["chatgpt"]
    elif reason == "symlink":
        (board / "untrusted.json").symlink_to(tmp_path / "outside.json")
        (tmp_path / "outside.json").write_text("{}")
    else:
        path = board.parent.parent / "threads" / f"{BOARD}.json"
        thread = json.loads(path.read_text())
        if reason == "archived":
            thread["status"] = "archived"
        else:
            thread["context"] = {"extra": {"whiteboard": {"version": 1, "state": "closed"}}}
        path.write_text(json.dumps(thread))

    assert await send(delivery, protocol) == ["One newly authorized test request"]
    assert decisions(bridge) == ["status_unknown"]


async def test_workplan_rechecks_permission_at_native_send(delivery, binding, tmp_path):
    bridge, *_ = delivery
    binding, board = configure(delivery, binding, tmp_path)
    protocol = WorkplanProtocol(binding, board, [(PENDING, ["open"])])

    def revoke(observed):
        if observed.reads == 4:
            policy = bridge.config.principals["chatgpt"]
            policy.capabilities = [cap for cap in policy.capabilities if cap != "session.input"]

    protocol.read_hook = revoke
    assert await send(delivery, protocol) == ["One newly authorized test request"]
    assert decisions(bridge) == ["input_unavailable"]


async def test_reply_recovery_does_not_activate_workplan(delivery, binding, tmp_path):
    bridge, _, direct, _, _ = delivery
    binding, board = configure(delivery, binding, tmp_path)
    scope = bridge.config.workplan_loop.cli.pop("codex")
    protocol = WorkplanProtocol(binding, board, [(PENDING, ["open"])])
    assert await send(delivery, protocol) == ["One newly authorized test request"]

    original = new_message(bridge, key="workplan-original", recipient="codex")
    receipt = job(bridge, original)["evidence"]
    message = bridge.messages.get("chatgpt", original["id"])
    bridge.config.workplan_loop.cli["codex"] = scope
    bridge.store.db.execute(
        "UPDATE message_jobs SET state='running' WHERE message_id=?", (original["id"],)
    )
    direct.recover_native_reply(
        {**message, "execution_cwd": bridge.config.messaging.receivers["codex"].cwd}, receipt
    )
    await settled(direct)

    result = job(bridge, original)
    assert result["state"] == "completed"
    assert result["evidence"]["reconciled_without_input"] is True
    assert len(protocol.inputs()) == 1
    assert decisions(bridge) == []


async def test_native_host_input_gate_rejects_a_competing_instance_without_wait(binding):
    protocol = Protocol(binding)
    protocol.thread["status"] = {"type": "idle"}
    primary, secondary = protocol.host(), protocol.host()
    prepared = await primary.prepare(binding)
    entered, release = asyncio.Event(), asyncio.Event()

    async def hold(_):
        entered.set()
        await release.wait()

    async with asyncio.TaskGroup() as group:
        owned = group.create_task(primary.deliver(binding, prepared, "primary", "first", hold))
        async with asyncio.timeout(1):
            await entered.wait()
            with pytest.raises(BridgeError) as rejected:
                await secondary.deliver(binding, prepared, "secondary", "second", hold)
        assert rejected.value.code == "native_codex_target_busy"
        assert not protocol.inputs()
        release.set()
    assert owned.result()["turn_id"] == "new-root-turn"
    assert len(protocol.inputs()) == 1
