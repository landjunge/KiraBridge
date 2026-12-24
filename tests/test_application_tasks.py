"""Application-specific controls stay on KiraBridge's permissioned task path."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from kirabridge.application_tasks import (
    ETC_INPUTS,
    EtcPlayCueInput,
    EtcRecordGroupInput,
    EtcSelectChannelInput,
    LogicControlInput,
    execute_etc_control,
    execute_logic_control,
)
from kirabridge.mcp_gateway.server import create_server
from kirabridge.operations import OPERATIONS, capability_for


def test_logic_and_eos_actions_are_catalogued_as_permissioned_writes():
    assert set(ETC_INPUTS) == {
        "etc.select_channel",
        "etc.record_group",
        "etc.select_group",
        "etc.play_cue",
    }
    assert OPERATIONS["logic.control"].effect == "write"
    assert capability_for("logic.control") == "accessibility.action"
    assert all(OPERATIONS[name].effect == "write" for name in ETC_INPUTS)
    assert all(capability_for(name) == "admin.execute" for name in ETC_INPUTS)


def test_application_action_inputs_are_strict_and_bound_to_targets():
    logic = LogicControlInput(
        command="mute", project="Test.logicx - Tracks", track="Strings", request_id="mute-1"
    )
    assert logic.command == "mute"
    with pytest.raises(ValidationError):
        LogicControlInput(command="record", project="Test", track="Strings", request_id="bad")
    with pytest.raises(ValidationError):
        EtcSelectChannelInput(channel=True, expected_show="test")
    with pytest.raises(ValidationError):
        EtcRecordGroupInput(channels=[1, 1], group=2, expected_show="test")
    with pytest.raises(ValidationError):
        EtcPlayCueInput(cue=1, expected_show="test", allow_physical_output=1)


async def test_action_submit_catalog_advertises_exact_logic_and_eos_schemas(bridge):
    server = create_server(bridge)
    _, result = await server.call_tool(
        "operation_catalog",
        {
            "operations": [
                "logic.control",
                "etc.select_channel",
                "etc.record_group",
                "etc.select_group",
                "etc.play_cue",
            ],
            "compact": True,
        },
    )
    assert set(result["operations"]) == {
        "logic.control",
        "etc.select_channel",
        "etc.record_group",
        "etc.select_group",
        "etc.play_cue",
    }
    assert "command" in result["operations"]["logic.control"]["arguments"]["properties"]
    cue_properties = result["operations"]["etc.play_cue"]["arguments"]["properties"]
    assert "allow_physical_output" in cue_properties


async def test_logic_control_dispatches_each_write_through_native_guards(monkeypatch):
    events = []

    class FakeLogic:
        def __init__(self, read, submit, project, track, request_id, number):
            self.read, self.submit, self.steps = read, submit, ["logic-test-0"]

        async def run(self, *_args):
            assert await self.read("apps.list", {}) == {"applications": []}
            reply = await self.submit(
                "accessibility.action",
                {
                    "pid": 42,
                    "expected_started_at": 1.0,
                    "element_token": "a" * 32,
                    "helper_pid": 7,
                    "worker_generation": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                    "expected_revision": "b" * 64,
                    "action": "press",
                },
                "logic-test-0",
            )
            assert reply["state"] == "completed"
            return {"verified": True}

    monkeypatch.setattr("kirabridge.logic_control.Logic", FakeLogic)

    class Turn:
        def mark_attempted(self):
            events.append("attempted")

    @asynccontextmanager
    async def transaction():
        yield Turn()

    class Security:
        def authorize(self, principal, operation, **_kwargs):
            events.append(("authorized", principal, operation))

    async def running(event):
        events.append(("running", event["operation"], event["automatic_retry"]))

    async def native_read(principal, operation, arguments, *, max_bytes):
        assert (principal, operation, arguments, max_bytes) == ("chatgpt", "apps.list", {}, 524288)
        return {"result": {"applications": []}}

    async def native_execute(operation, arguments, *, principal, task_id):
        events.append(("native", operation, principal, task_id, arguments["action"]))
        return {"posted": True}

    bridge = SimpleNamespace(
        logic_lock=asyncio.Lock(),
        security=Security(),
        native_queries=SimpleNamespace(execute=native_read),
        system_modules=SimpleNamespace(execute=native_execute),
        desktop_input=SimpleNamespace(transaction=transaction),
    )
    args = LogicControlInput(
        command="mute", project="Test.logicx - Tracks", track="Strings", request_id="logic-test"
    )
    result = await execute_logic_control(
        bridge, {"principal": "chatgpt", "id": "task-1"}, args, running
    )

    assert result["verified"] and result["task_ids"] == ["logic-test-0"]
    assert ("authorized", "chatgpt", "accessibility.action") in events
    assert "attempted" in events
    assert ("native", "accessibility.action", "chatgpt", "logic-test-0", "press") in events


async def test_eos_action_tracks_the_actual_osc_attempt(monkeypatch):
    from kirabridge import etc_control

    events = []

    class Security:
        def authorize(self, principal, operation):
            events.append(("authorized", principal, operation))

    async def running(event):
        events.append(("running", event))

    async def select_channel(channel, show, *, on_attempt=None):
        assert (channel, show) == (5, "demo")
        on_attempt()
        return {"verified": True, "channel": channel}

    monkeypatch.setattr(etc_control, "select_channel", select_channel)
    result = await execute_etc_control(
        SimpleNamespace(security=Security()),
        {"principal": "chatgpt", "id": "etc-task"},
        "etc.select_channel",
        EtcSelectChannelInput(channel=5, expected_show="demo"),
        running,
    )

    assert result["verified"]
    assert ("authorized", "chatgpt", "etc.select_channel") in events
    assert any(
        event[0] == "running" and event[1].get("effect_attempted") is True for event in events
    )
