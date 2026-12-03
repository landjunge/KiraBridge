# Imported fixtures are supplied by pytest.
# ruff: noqa: F811

import asyncio

import pytest
from test_native_codex_delivery import binding, delivery, visible  # noqa: F401
from test_workplan_loop import BOARD, DONE, PENDING, WorkplanProtocol, configure, decisions

from kirabridge.mcp_gateway.server import create_server
from kirabridge.workplan_loop import WorkplanLoop


def setup_arm(delivery, binding, tmp_path, *, principal="chatgpt"):
    bridge, _, direct, *_ = delivery
    binding, board = configure(delivery, binding, tmp_path)
    scope = bridge.config.workplan_loop.cli["codex"]
    bridge.config.workplan_loop.cli["codex"] = scope.model_copy(update={"arm_principal": principal})
    protocol = WorkplanProtocol(binding, board, [(PENDING, ["open"]), (DONE, ["completed"])])
    protocol.thread["status"] = {"type": "active", "activeFlags": []}
    protocol.reply_turns.append(
        {
            "id": "workplan-turn-1",
            "status": "inProgress",
            "items": [
                {"type": "userMessage", "content": [{"type": "text", "text": "External turn"}]},
                {"type": "agentMessage", "phase": "final_answer", "text": PENDING},
            ],
        }
    )
    direct.codex_host = protocol.host()
    return bridge, protocol


async def arm(bridge, principal="chatgpt"):
    _, result = await create_server(bridge, principal=principal).call_tool("workplan_loop_arm", {})
    return result


def complete_turn(protocol):
    protocol.write_status("open", 1, 0)
    protocol.thread["status"] = {"type": "idle"}
    protocol.reply_turns[0]["status"] = "completed"


async def test_arm_observes_one_exact_active_turn_then_reuses_workplan(delivery, binding, tmp_path):
    bridge, protocol = setup_arm(delivery, binding, tmp_path)
    try:
        assert await arm(bridge) == {
            "turn_id": "workplan-turn-1",
            "thread_id": binding.thread_id,
            "session_id": binding.session_id,
            "whiteboard_id": BOARD,
        }
        assert not protocol.inputs()
        assert (await arm(bridge))["error"]["code"] == "workplan_arm_busy"
        complete_turn(protocol)
        await asyncio.wait_for(bridge.workplan_loop._arm_task, 4)
        assert [req["params"]["input"][0]["text"] for req in protocol.inputs()] == ["Weitermachen"]
        assert decisions(bridge) == ["sent", "completed"]
        assert bridge.store.db.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0
        assert bridge.store.db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0
        assert not any(req["method"] == "thread/resume" for req in protocol.calls)
        assert (await arm(bridge))["error"]["code"] == "workplan_turn_not_active"
    finally:
        await bridge.workplan_loop.stop()


@pytest.mark.parametrize(
    ("cause", "code"),
    [
        ("missing_grant", "workplan_arm_denied"),
        ("wrong_principal", "workplan_arm_denied"),
        ("manual_policy", "approval_required"),
        ("input_buffer", "approval_required"),
        ("idle", "workplan_turn_not_active"),
    ],
)
async def test_arm_refuses_ungranted_or_inactive_turn(delivery, binding, tmp_path, cause, code):
    bridge, protocol = setup_arm(
        delivery, binding, tmp_path, principal=None if cause == "missing_grant" else "chatgpt"
    )
    if cause == "manual_policy":
        bridge.config.principals["chatgpt"].approval_mode = "manual"
    if cause == "input_buffer":
        bridge.config.session_input_policy.enabled = True
        bridge.config.session_input_policy.principals = ["chatgpt"]
    if cause == "idle":
        protocol.thread["status"] = {"type": "idle"}
        protocol.reply_turns[0]["status"] = "completed"
    assert (await arm(bridge, "grok" if cause == "wrong_principal" else "chatgpt"))["error"][
        "code"
    ] == code
    assert bridge.store.db.execute("SELECT COUNT(*) FROM workplan_arms").fetchone()[0] == 0
    assert not protocol.inputs()


@pytest.mark.parametrize(
    "cause",
    ["host_change", "scope_change", "replaced_turn", "ambiguous_turn", "input_buffer", "stopped"],
)
async def test_arm_never_replays_when_observation_changes(delivery, binding, tmp_path, cause):
    bridge, protocol = setup_arm(delivery, binding, tmp_path)
    try:
        assert (await arm(bridge))["turn_id"] == "workplan-turn-1"
        if cause == "stopped":
            await bridge.workplan_loop.stop()
            assert (await arm(bridge))["error"]["code"] == "workplan_arm_unavailable"
            bridge.workplan_loop = WorkplanLoop(bridge)
            assert (await arm(bridge))["error"]["code"] == "workplan_already_armed"
        else:
            if cause == "host_change":
                protocol.generation = "restarted-host"
            elif cause == "scope_change":
                bridge.config.workplan_loop.cli.clear()
            elif cause == "replaced_turn":
                protocol.reply_turns[0]["id"] = "replacement-turn"
            elif cause == "input_buffer":
                bridge.config.session_input_policy.enabled = True
                bridge.config.session_input_policy.principals = ["chatgpt"]
            else:
                protocol.reply_turns[0]["items"].insert(0, protocol.reply_turns[0]["items"][0])
            complete_turn(protocol)
            await asyncio.wait_for(bridge.workplan_loop._arm_task, 4)
        assert not protocol.inputs()
    finally:
        await bridge.workplan_loop.stop()
