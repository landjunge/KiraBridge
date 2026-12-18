import asyncio

import pytest
from pydantic import ValidationError

from kirabridge.mcp_gateway.server import create_server
from kirabridge.midi_operations import MIDI_INPUTS, MidiOperations, MidiSendInput
from kirabridge.operations import OPERATIONS, READ_OPERATIONS


def test_midi_operations_are_permissioned_task_contracts():
    assert "midi.ports" in READ_OPERATIONS
    assert OPERATIONS["midi.ports"].effect == "read"
    assert OPERATIONS["midi.send"].effect == "write"
    assert MIDI_INPUTS["midi.send"] is MidiSendInput


@pytest.mark.parametrize(
    "args",
    [
        {"port_index": -1, "port_name": "Synth", "data": [0x90, 60, 100]},
        {"port_index": 0, "port_name": "", "data": [0x90, 60, 100]},
        {"port_index": 0, "port_name": "Synth", "data": [0x90, 60, 100, 1]},
        {"port_index": 0, "port_name": "Synth", "data": [0x90, True, 100]},
    ],
)
def test_midi_send_task_input_is_bounded_and_strict(args):
    with pytest.raises(ValidationError):
        MidiSendInput.model_validate(args)


def test_midi_send_task_input_rejects_non_channel_messages():
    with pytest.raises(ValidationError):
        MidiSendInput(port_index=0, port_name="Synth", data=[0xF0, 1, 0xF7])


def test_send_records_attempt_before_adapter_and_returns_transport_only():
    events = []

    class FakeSystem:
        def send(self, index, name, data):
            events.append(("send", index, name, data))
            return {"state": "sent", "message": data}

    async def running(event):
        events.append(("running", event))

    async def run():
        return await MidiOperations(FakeSystem()).send(
            {"id": "midi-task"},
            MidiSendInput(port_index=0, port_name="Synth", data=[0x90, 60, 100]),
            running,
        )

    result = asyncio.run(run())
    assert events[0][0] == "running"
    assert events[0][1]["evidence_type"] == "midi_send_attempt"
    assert events[0][1]["automatic_retry"] is False
    assert events[1] == ("send", 0, "Synth", [0x90, 60, 100])
    assert result["state"] == "sent"


async def test_midi_tools_are_published_with_distinct_read_and_send_annotations(bridge):
    tools = {tool.name: tool for tool in await create_server(bridge).list_tools()}
    assert tools["midi_ports"].annotations.readOnlyHint is True
    assert tools["midi_send"].annotations.readOnlyHint is False
    assert tools["midi_send"].annotations.idempotentHint is False
    assert tools["midi_send"].inputSchema["required"] == [
        "port_index",
        "port_name",
        "data",
        "task_id",
        "idempotency_key",
    ]


async def test_router_and_mcu_tools_are_published_with_honest_annotations(bridge):
    tools = {tool.name: tool for tool in await create_server(bridge).list_tools()}
    for name in (
        "midi_router_status",
        "midi_mcu_state",
        "midi_key_status",
        "midi_automation_status",
    ):
        assert tools[name].annotations.readOnlyHint is True
    for name in (
        "midi_router_set",
        "midi_router_remove",
        "midi_router_rescan",
        "midi_mcu_control",
        "midi_mcu_act",
        "midi_router_enable",
        "midi_key_set",
        "midi_key_remove",
        "midi_key_press",
        "midi_curve_set",
        "midi_curve_remove",
        "midi_automation_play",
        "midi_automation_stop",
    ):
        assert tools[name].annotations.readOnlyHint is False
        assert {"task_id", "idempotency_key"} <= set(tools[name].inputSchema["required"])
    assert tools["midi_mcu_act"].annotations.idempotentHint is False
    assert tools["midi_router_remove"].annotations.destructiveHint is True
    assert tools["midi_router_set"].annotations.idempotentHint is True


def test_router_and_mcu_operations_are_permissioned_task_contracts():
    for name in (
        "midi.router.status",
        "midi.mcu.status",
        "midi.key.status",
        "midi.automation.status",
    ):
        assert name in READ_OPERATIONS and OPERATIONS[name].effect == "read"
    for name in (
        "midi.router.set",
        "midi.router.remove",
        "midi.router.rescan",
        "midi.mcu.control",
        "midi.mcu.act",
        "midi.router.enable",
        "midi.key.set",
        "midi.key.remove",
        "midi.key.press",
        "midi.automation.curve_set",
        "midi.automation.curve_remove",
        "midi.automation.play",
    ):
        assert name not in READ_OPERATIONS and OPERATIONS[name].effect == "write"
        assert name in MIDI_INPUTS
    # Stopping a pass must never wait behind queued work.
    assert OPERATIONS["midi.automation.stop"].effect == "control"
    assert OPERATIONS["midi.automation.stop"].execution_class == "stop"


async def test_bridge_executes_router_and_mcu_tasks_through_validation_and_permission(bridge):
    from test_midi_runtime import FakeBackend

    from kirabridge.coremidi import MidiSystem
    from kirabridge.midi_operations import MidiOperations

    backend = FakeBackend()
    bridge.midi = MidiOperations(MidiSystem(backend))
    backend.flush = bridge.midi.runtime.poller.flush
    events = []

    async def running(event):
        events.append(event["evidence_type"])

    async def progress(*_):
        return None

    def task(operation, args):
        return {"operation": operation, "args": args, "principal": "local", "id": "t"}

    status = await bridge._execute_operation(
        task("midi.router.set", {"id": "a", "source": "Keys", "target": "Synth"}),
        running,
        progress,
    )
    assert status["open_inputs"] == ["Keys"]
    read = await bridge._execute_operation(task("midi.router.status", {}), running, progress)
    assert read["rules"][0]["id"] == "a"
    started = await bridge._execute_operation(
        task("midi.mcu.control", {"action": "start"}), running, progress
    )
    assert started["running"] is True
    sent = await bridge._execute_operation(
        task("midi.mcu.act", {"action": "button", "name": "play"}), running, progress
    )
    assert sent["state"] == "sent"
    state = await bridge._execute_operation(task("midi.mcu.status", {}), running, progress)
    assert state["blocks"][0]["handshake"] == "waiting"
    with pytest.raises(ValidationError):
        await bridge._execute_operation(
            task("midi.mcu.act", {"action": "button", "name": "nope"}), running, progress
        )
    await bridge._execute_operation(
        task("midi.router.enable", {"id": "a", "enabled": False}), running, progress
    )
    await bridge._execute_operation(task("midi.router.remove", {"id": "a"}), running, progress)

    run = bridge._execute_operation
    await run(
        task("midi.key.set", {"id": "sichern", "kind": "mcu", "button": "save"}), running, progress
    )
    await run(
        task("midi.key.set", {"id": "neu", "kind": "learn", "label": "Neues Projekt"}),
        running,
        progress,
    )
    pressed = await run(task("midi.key.press", {"id": "sichern"}), running, progress)
    assert pressed["messages"] == [[0x90, 80, 127], [0x90, 80, 0]]
    keys = await run(task("midi.key.status", {}), running, progress)
    assert [k["id"] for k in keys["keys"]] == ["sichern", "neu"]
    await run(
        task("midi.automation.curve_set", {"name": "swell", "points": [[0, 0.0], [40, 1.0]]}),
        running,
        progress,
    )
    played = await run(
        task("midi.automation.play", {"runs": [{"fader": 0, "curve": "swell"}], "rate_hz": 100}),
        running,
        progress,
    )
    assert played["pass"]["state"] in {"running", "finished"}
    await asyncio.sleep(0.3)
    final = await run(task("midi.automation.status", {}), running, progress)
    assert final["pass"]["state"] == "finished" and final["curves"][0]["name"] == "swell"
    stopped = await run(task("midi.automation.stop", {}), running, progress)
    assert stopped["pass"]["state"] == "finished"
    await run(task("midi.automation.curve_remove", {"name": "swell"}), running, progress)
    await run(task("midi.key.remove", {"id": "neu"}), running, progress)
    for bad_operation, bad_args in (
        ("midi.key.set", {"id": "x", "kind": "mcu", "button": "nope"}),
        ("midi.key.set", {"id": "x", "kind": "learn", "button": "save"}),
        ("midi.automation.curve_set", {"name": "c", "points": [[10, 0.0], [5, 1.0]]}),
        (
            "midi.automation.play",
            {"runs": [{"fader": 0, "curve": "a"}, {"fader": 0, "curve": "a"}]},
        ),
        ("midi.automation.play", {"runs": []}),
    ):
        with pytest.raises(ValidationError):
            await run(task(bad_operation, bad_args), running, progress)
    await bridge.midi.stop()
