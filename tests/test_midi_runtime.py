from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from kirabridge import mcu
from kirabridge.coremidi import MidiSystem
from kirabridge.midi_operations import (
    MidiMcuActInput,
    MidiMcuControlInput,
    MidiOperations,
    MidiRouteSetInput,
)
from kirabridge.midi_router import RouteRule
from kirabridge.midi_runtime import MCU_PORT_NAME, MidiRuntime


class FakePort:
    def __init__(self, backend, kind):
        self.backend, self.kind = backend, kind
        self.open = False
        self.sent = []
        self.callback = None
        self.virtual = None
        self.index = None
        self.ignored = None

    def get_ports(self):
        return list(self.backend.inputs if self.kind == "in" else self.backend.outputs)

    def is_port_open(self):
        return self.open

    def open_port(self, index):
        self.open, self.index = True, index

    def open_virtual_port(self, name):
        self.open, self.virtual = True, name
        self.backend.virtuals.append(self)

    def close_port(self):
        self.open = False

    def send_message(self, message):
        if self.backend.fail_send:
            raise OSError("device gone")
        self.sent.append(list(message))

    def set_callback(self, callback):
        self.callback = callback
        self.backend.callbacks.append(self)

    def ignore_types(self, sysex=True, timing=True, active_sense=True):
        self.ignored = (sysex, timing, active_sense)

    def fire(self, message):
        self.callback((list(message), 0.0), None)


class FakeBackend:
    API_MACOSX_CORE = 2

    def __init__(self, inputs=("Keys", "Pads"), outputs=("Synth", "Drums")):
        self.inputs, self.outputs = list(inputs), list(outputs)
        self.created, self.virtuals, self.callbacks = [], [], []
        self.fail_send = False

    def get_compiled_api(self):
        return [self.API_MACOSX_CORE]

    def MidiIn(self, *_):
        port = FakePort(self, "in")
        self.created.append(port)
        return port

    def MidiOut(self, *_):
        port = FakePort(self, "out")
        self.created.append(port)
        return port

    def input_for(self, name):
        names = self.inputs
        return next(
            p
            for p in self.created
            if p.kind == "in" and p.open and p.index is not None and names[p.index] == name
        )

    def output_for(self, name):
        names = self.outputs
        return next(
            p
            for p in self.created
            if p.kind == "out" and p.open and p.index is not None and names[p.index] == name
        )

    def virtual(self, kind):
        return next(p for p in self.virtuals if p.kind == kind and p.open)


def runtime(backend=None, state_file=None):
    backend = backend or FakeBackend()
    system = MidiSystem(backend)
    return backend, MidiRuntime(lambda: system, state_file)


def rule(**kw):
    return RouteRule(**{"id": "keys-synth", "source": "Keys", "target": "Synth", **kw})


def test_route_forwards_transformed_messages_and_counts():
    backend, rt = runtime()
    status = rt.set_rule(rule(transpose=12, channels=(1,)))
    assert status["open_inputs"] == ["Keys"] and status["open_outputs"] == ["Synth"]
    keys, synth = backend.input_for("Keys"), backend.output_for("Synth")
    keys.fire([0x90, 60, 100])
    keys.fire([0x91, 60, 100])  # other channel: filtered
    assert synth.sent == [[0x90, 72, 100]]
    assert rt.status()["rules"][0]["stats"]["forwarded"] == 1
    assert rt.status()["rules"][0]["stats"]["filtered"] == 1


def test_sysex_input_is_only_requested_for_routes_that_need_it_by_default_off():
    backend, rt = runtime()
    rt.set_rule(rule())
    assert backend.input_for("Keys").ignored == (True, True, True)


def test_one_input_feeds_several_outputs_and_disabled_rules_close_ports():
    backend, rt = runtime()
    rt.set_rule(rule())
    rt.set_rule(rule(id="keys-drums", target="Drums", kinds=("note",)))
    backend.input_for("Keys").fire([0x90, 36, 100])
    backend.input_for("Keys").fire([0xB0, 1, 5])
    assert backend.output_for("Synth").sent == [[0x90, 36, 100], [0xB0, 1, 5]]
    assert backend.output_for("Drums").sent == [[0x90, 36, 100]]
    rt.set_rule(rule(id="keys-drums", target="Drums", enabled=False))
    assert rt.status()["open_outputs"] == ["Synth"]
    assert not any(p.open and p.kind == "out" and p.index == 1 for p in backend.created)


def test_remove_rule_releases_ports_and_unknown_rule_is_an_error():
    backend, rt = runtime()
    rt.set_rule(rule())
    assert rt.remove_rule("keys-synth")["open_inputs"] == []
    assert not any(p.open for p in backend.created)
    with pytest.raises(ValueError):
        rt.remove_rule("keys-synth")


def test_missing_and_ambiguous_ports_are_reported_not_raised():
    backend, rt = runtime(FakeBackend(inputs=("Keys", "Dup", "Dup")))
    status = rt.set_rule(rule(id="a", source="Absent"))
    assert "input:Absent" in status["problems"]
    status = rt.set_rule(rule(id="b", source="Dup"))
    assert "ambiguous" in status["problems"]["input:Dup"]
    backend.inputs = ["Keys", "Absent"]
    status = rt.rescan()
    assert "input:Absent" not in status["problems"]
    assert "input:Dup" in status["problems"]  # rule b no longer finds its port
    backend.input_for("Absent").fire([0x90, 1, 1])
    assert backend.output_for("Synth").sent == [[0x90, 1, 1]]


def test_send_failure_is_counted_and_callback_never_raises():
    backend, rt = runtime()
    rt.set_rule(rule())
    backend.fail_send = True
    backend.input_for("Keys").fire([0x90, 60, 1])
    stats = rt.status()["rules"][0]["stats"]
    assert stats["errors"] == 1 and "device gone" in stats["last_error"]


def test_missing_backend_is_a_problem_not_a_crash():
    def unavailable():
        raise RuntimeError("python-rtmidi is not installed")

    rt = MidiRuntime(unavailable)
    status = rt.set_rule(rule())
    assert "python-rtmidi" in status["problems"]["backend"]
    assert status["rules"][0]["id"] == "keys-synth"


def test_rules_and_mcu_choice_survive_a_restart(tmp_path):
    state = tmp_path / "midi" / "runtime.json"
    backend, first = runtime(state_file=state)
    first.set_rule(rule(transpose=-12))
    first.mcu_start("Surface A")
    assert oct(state.stat().st_mode & 0o777) == "0o600"
    first.stop()
    backend2, second = runtime(state_file=state)
    status = second.start()
    assert status["rules"][0]["transpose"] == -12 and status["open_inputs"] == ["Keys"]
    assert status["mcu"]["running"] is True and status["mcu"]["name"] == "Surface A"
    backend2.input_for("Keys").fire([0x90, 60, 1])
    assert backend2.output_for("Synth").sent == [[0x90, 48, 1]]


def test_unreadable_state_is_reported_and_left_untouched(tmp_path):
    state = tmp_path / "runtime.json"
    state.write_text("{not json")
    _, rt = runtime(state_file=state)
    status = rt.start()
    assert status["load_error"] and status["rules"] == []
    assert state.read_text() == "{not json"


def test_state_with_an_invalid_rule_loads_nothing(tmp_path):
    state = tmp_path / "runtime.json"
    state.write_text(json.dumps({"version": 1, "rules": [{"id": "x"}], "mcu": None}))
    _, rt = runtime(state_file=state)
    assert rt.start()["load_error"]


def test_failed_save_rolls_back_the_rule(tmp_path):
    blocker = tmp_path / "blocked"
    blocker.write_text("a file where a directory is needed")
    _, rt = runtime(state_file=blocker / "runtime.json")
    with pytest.raises(OSError):
        rt.set_rule(rule())
    assert rt.status()["rules"] == []


def test_mcu_publishes_virtual_ports_and_answers_the_handshake():
    backend, rt = runtime()
    status = rt.mcu_start()
    assert status["running"] and status["name"] == MCU_PORT_NAME
    source, destination = backend.virtual("out"), backend.virtual("in")
    assert source.virtual == destination.virtual == MCU_PORT_NAME
    assert destination.ignored[0] is False  # SysEx must reach the surface
    destination.fire(mcu.sysex(mcu.CMD_DEVICE_QUERY))
    assert source.sent[0][:6] == [0xF0, 0, 0, 0x66, 0x14, 0x01]
    destination.fire(mcu.sysex(mcu.CMD_HOST_REPLY, [*mcu.SERIAL, 1, 2, 3, 4]))
    assert source.sent[1] == mcu.sysex(mcu.CMD_HOST_CONFIRM, mcu.SERIAL)
    destination.fire([0x90, mcu.BUTTONS["play"], 0x7F])
    destination.fire(mcu.sysex(mcu.CMD_LCD, [0, *b"Kick"]))
    state = rt.mcu_status()
    assert state["handshake"] == "confirmed" and state["leds"] == {"play": "on"}
    assert state["display"]["strip_upper"][0] == "Kick"


def test_mcu_gestures_reach_the_host_and_are_validated():
    backend, rt = runtime()
    with pytest.raises(RuntimeError):
        rt.mcu_act("button", name="play")
    rt.mcu_start()
    source = backend.virtual("out")
    rt.mcu_act("button", name="play")
    rt.mcu_act("fader", strip=1, position=0.5)
    rt.mcu_act("vpot", strip=0, delta=-2)
    rt.mcu_act("jog", delta=3)
    assert source.sent == [
        [0x90, 94, 0x7F],
        [0x90, 94, 0x00],
        [0x90, 105, 0x7F],
        [0xE1, 0x00, 0x40],
        [0x90, 105, 0x00],
        [0xB0, 0x10, 0x42],
        [0xB0, 0x3C, 0x03],
    ]
    with pytest.raises(ValueError):
        rt.mcu_act("button", name="nope")
    with pytest.raises(ValueError):
        rt.mcu_act("unknown")


def test_mcu_start_twice_and_stop():
    backend, rt = runtime()
    rt.mcu_start()
    assert rt.mcu_start()["running"] is True  # same name: no second surface
    assert len([p for p in backend.virtuals if p.open]) == 2
    with pytest.raises(ValueError):
        rt.mcu_start("Other")
    assert rt.mcu_stop()["running"] is False
    assert not any(p.open for p in backend.virtuals)


def test_mcu_start_failure_is_reported_and_not_remembered(tmp_path):
    class Broken(FakeBackend):
        def MidiOut(self, *_):
            raise OSError("CoreMIDI refused")

    state = tmp_path / "runtime.json"
    _, rt = runtime(Broken(), state)
    with pytest.raises(RuntimeError, match="CoreMIDI refused"):
        rt.mcu_start()
    assert rt.mcu_status()["running"] is False
    assert not state.exists()


def test_router_can_use_the_mcu_ports_by_name():
    backend, rt = runtime()
    rt.mcu_start()
    backend.inputs.append(MCU_PORT_NAME)
    rt.set_rule(rule(id="mcu-tee", source=MCU_PORT_NAME, target="Drums", kinds=("note",)))
    backend.input_for(MCU_PORT_NAME).fire([0x90, 94, 127])
    assert backend.output_for("Drums").sent == [[0x90, 94, 127]]


# ---- task inputs --------------------------------------------------------------------------


def test_route_input_validates_through_the_rule():
    ok = MidiRouteSetInput(id="a", source="Keys", target="Synth", channels=[1, 2], transpose=3)
    assert ok.rule() == RouteRule(
        id="a", source="Keys", target="Synth", channels=(1, 2), transpose=3
    )
    for bad in (
        {"id": "A b", "source": "Keys", "target": "Synth"},
        {"id": "a", "source": "Keys", "target": "Keys"},
        {"id": "a", "source": "Keys", "target": "Synth", "kinds": ["x"]},
        {"id": "a", "source": "Keys", "target": "Synth", "extra": 1},
    ):
        with pytest.raises(ValidationError):
            MidiRouteSetInput(**bad)


@pytest.mark.parametrize(
    "args",
    [
        {"action": "button", "name": "play"},
        {"action": "fader", "strip": 8, "position": 1},
        {"action": "vpot", "strip": 0, "delta": 1},
        {"action": "jog", "delta": -5},
    ],
)
def test_mcu_act_input_accepts_each_gesture(args):
    assert MidiMcuActInput(**args).action == args["action"]


@pytest.mark.parametrize(
    "args",
    [
        {"action": "button"},
        {"action": "button", "name": "nope"},
        {"action": "button", "name": "play", "strip": 1},
        {"action": "fader", "strip": 9, "position": 0.5},
        {"action": "fader", "strip": 1},
        {"action": "fader", "strip": 1, "position": 1.5},
        {"action": "vpot", "strip": 8, "delta": 1},
        {"action": "vpot", "strip": 1, "delta": 0},
        {"action": "jog", "delta": 64},
        {"action": "dance"},
    ],
)
def test_mcu_act_input_rejects_malformed_gestures(args):
    with pytest.raises(ValidationError):
        MidiMcuActInput(**args)


def test_mcu_control_input():
    assert MidiMcuControlInput(action="start").name == MCU_PORT_NAME
    with pytest.raises(ValidationError):
        MidiMcuControlInput(action="restart")


async def test_operations_run_through_task_evidence(tmp_path):
    backend = FakeBackend()
    ops = MidiOperations(MidiSystem(backend), tmp_path)
    events = []

    async def running(event):
        events.append(event["evidence_type"])

    await ops.router_set(MidiRouteSetInput(id="a", source="Keys", target="Synth"), running)
    await ops.mcu_control(MidiMcuControlInput(action="start"), running)
    sent = await ops.mcu_act(MidiMcuActInput(action="button", name="stop"), running)
    assert sent["state"] == "sent" and sent["messages"] == [[0x90, 93, 127], [0x90, 93, 0]]
    assert ops.router_status()["open_inputs"] == ["Keys"]
    await ops.router_rescan(running)
    await ops.mcu_control(MidiMcuControlInput(action="stop"), running)
    await ops.stop()
    assert events == [
        "midi_router_set",
        "midi_mcu_control",
        "midi_mcu_act_attempt",
        "midi_router_rescan",
        "midi_mcu_control",
    ]
