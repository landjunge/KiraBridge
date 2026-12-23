from __future__ import annotations

import json
import time

import pytest
from pydantic import ValidationError

from kirabridge import mcu
from kirabridge.coremidi import MidiSystem
from kirabridge.midi_automation import Curve, FaderRun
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
        self.queue = []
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
        if self.backend.publish_virtuals:
            # a virtual destination (MidiIn) is an output to others, a virtual source an input
            listed = self.backend.outputs if self.kind == "in" else self.backend.inputs
            listed.append(name)

    def close_port(self):
        if self.open and self.virtual and self.backend.publish_virtuals:
            listed = self.backend.outputs if self.kind == "in" else self.backend.inputs
            listed.remove(self.virtual)
        self.open = False

    def send_message(self, message):
        if self.backend.fail_send:
            raise OSError("device gone")
        self.sent.append(list(message))

    def get_message(self):
        return (self.queue.pop(0), 0.0) if self.queue else None

    def ignore_types(self, sysex=True, timing=True, active_sense=True):
        self.ignored = (sysex, timing, active_sense)

    def fire(self, message):
        """Queue a message as CoreMIDI would, then wait until the poller delivered it."""
        self.queue.append(list(message))
        self.backend.flush()


class FakeBackend:
    API_MACOSX_CORE = 2

    def __init__(self, inputs=("Keys", "Pads"), outputs=("Synth", "Drums")):
        self.inputs, self.outputs = list(inputs), list(outputs)
        self.created, self.virtuals = [], []
        self.fail_send = False
        self.publish_virtuals = False  # CoreMIDI lists a virtual port in the opposite direction
        self.flush = lambda: None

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


@pytest.fixture
def make_runtime(request):
    def create(backend=None, state_file=None):
        backend = backend or FakeBackend()
        system = MidiSystem(backend)
        rt = MidiRuntime(lambda: system, state_file)
        request.addfinalizer(rt.stop)
        backend.flush = rt.poller.flush
        return backend, rt

    return create


def rule(**kw):
    return RouteRule(**{"id": "keys-synth", "source": "Keys", "target": "Synth", **kw})


def test_route_forwards_transformed_messages_and_counts(make_runtime):
    backend, rt = make_runtime()
    status = rt.set_rule(rule(transpose=12, channels=(1,)))
    assert status["open_inputs"] == ["Keys"] and status["open_outputs"] == ["Synth"]
    keys, synth = backend.input_for("Keys"), backend.output_for("Synth")
    keys.fire([0x90, 60, 100])
    keys.fire([0x91, 60, 100])  # other channel: filtered
    assert synth.sent == [[0x90, 72, 100]]
    assert rt.status()["rules"][0]["stats"]["forwarded"] == 1
    assert rt.status()["rules"][0]["stats"]["filtered"] == 1


def test_sysex_input_is_only_requested_for_routes_that_need_it_by_default_off(make_runtime):
    backend, rt = make_runtime()
    rt.set_rule(rule())
    assert backend.input_for("Keys").ignored == (True, True, True)


def test_input_is_opened_with_sysex_when_a_rule_lists_it_and_the_message_arrives_unchanged(
    make_runtime,
):
    """CoreMIDI drops SysEx at an input opened without sysex=True; a rule asking for
    "sysex" must therefore make the router open that input with it."""
    backend, rt = make_runtime()
    rt.set_rule(rule(kinds=("note", "sysex")))
    keys, synth = backend.input_for("Keys"), backend.output_for("Synth")
    assert keys.ignored == (False, True, True)
    reply = mcu.sysex(mcu.CMD_HOST_QUERY, [*mcu.SERIAL, 1, 2, 3, 4])
    keys.fire(reply)
    keys.fire([0x90, 60, 100])
    assert synth.sent == [reply, [0x90, 60, 100]]
    assert rt.status()["rules"][0]["stats"]["forwarded"] == 2


def test_changing_whether_a_rule_wants_sysex_reopens_the_input(make_runtime):
    backend, rt = make_runtime()
    rt.set_rule(rule())
    first = backend.input_for("Keys")
    assert first.ignored == (True, True, True)
    rt.set_rule(rule(kinds=("note", "sysex")))
    second = backend.input_for("Keys")
    assert second is not first and not first.open
    assert second.ignored == (False, True, True)
    rt.set_rule(rule())
    third = backend.input_for("Keys")
    assert third is not second and not second.open
    assert third.ignored == (True, True, True)


def test_one_input_with_a_sysex_rule_and_a_plain_rule_keeps_each_rules_filter(make_runtime):
    backend, rt = make_runtime()
    rt.set_rule(rule(id="plain", target="Synth"))
    rt.set_rule(rule(id="with-sysex", target="Drums", kinds=("sysex",)))
    keys = backend.input_for("Keys")
    assert keys.ignored == (False, True, True)
    query = mcu.sysex(mcu.CMD_DEVICE_QUERY)
    keys.fire(query)
    assert backend.output_for("Drums").sent == [query]
    assert backend.output_for("Synth").sent == []  # the plain rule still drops SysEx
    stats = {r["id"]: r["stats"] for r in rt.status()["rules"]}
    assert stats["with-sysex"]["forwarded"] == 1 and stats["plain"]["filtered"] == 1


def test_one_input_feeds_several_outputs_and_disabled_rules_close_ports(make_runtime):
    backend, rt = make_runtime()
    rt.set_rule(rule())
    rt.set_rule(rule(id="keys-drums", target="Drums", kinds=("note",)))
    backend.input_for("Keys").fire([0x90, 36, 100])
    backend.input_for("Keys").fire([0xB0, 1, 5])
    assert backend.output_for("Synth").sent == [[0x90, 36, 100], [0xB0, 1, 5]]
    assert backend.output_for("Drums").sent == [[0x90, 36, 100]]
    rt.set_rule(rule(id="keys-drums", target="Drums", enabled=False))
    assert rt.status()["open_outputs"] == ["Synth"]
    assert not any(p.open and p.kind == "out" and p.index == 1 for p in backend.created)


def test_remove_rule_releases_ports_and_unknown_rule_is_an_error(make_runtime):
    backend, rt = make_runtime()
    rt.set_rule(rule())
    assert rt.remove_rule("keys-synth")["open_inputs"] == []
    assert not any(p.open for p in backend.created)
    with pytest.raises(ValueError):
        rt.remove_rule("keys-synth")


def test_missing_and_ambiguous_ports_are_reported_not_raised(make_runtime):
    backend, rt = make_runtime(FakeBackend(inputs=("Keys", "Dup", "Dup")))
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


def test_send_failure_is_counted_and_callback_never_raises(make_runtime):
    backend, rt = make_runtime()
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


def test_rules_and_mcu_choice_survive_a_restart(make_runtime, tmp_path):
    state = tmp_path / "midi" / "runtime.json"
    backend, first = make_runtime(state_file=state)
    first.set_rule(rule(transpose=-12))
    first.mcu_start("Surface A")
    assert oct(state.stat().st_mode & 0o777) == "0o600"
    first.stop()
    backend2, second = make_runtime(state_file=state)
    status = second.start()
    assert status["rules"][0]["transpose"] == -12 and status["open_inputs"] == ["Keys"]
    assert status["mcu"]["running"] is True and status["mcu"]["name"] == "Surface A"
    backend2.input_for("Keys").fire([0x90, 60, 1])
    assert backend2.output_for("Synth").sent == [[0x90, 48, 1]]


def own_port_rule():
    return rule(id="keys-pult", target=MCU_PORT_NAME, kinds=("note",))


def test_saved_rule_to_the_surfaces_own_port_is_live_after_start(make_runtime, tmp_path):
    """The surface's virtual port does not exist until the MCU opens; the router must pick it
    up then instead of keeping a rule without an output."""
    state = tmp_path / "runtime.json"
    first_backend = FakeBackend()
    first_backend.publish_virtuals = True
    system = MidiSystem(first_backend)
    first = MidiRuntime(lambda: system, state)
    first.mcu_start()
    first.set_rule(own_port_rule())
    first.stop()

    backend, second = make_runtime(FakeBackend(), state)
    backend.publish_virtuals = True
    status = second.start()
    assert status["problems"] == {} and MCU_PORT_NAME in status["open_outputs"]
    backend.input_for("Keys").fire([0x90, 60, 100])
    assert backend.output_for(MCU_PORT_NAME).sent == [[0x90, 60, 100]]
    stats = second.status()["rules"][0]["stats"]
    assert stats["forwarded"] == 1 and stats["errors"] == 0


def test_rule_to_the_surfaces_port_starts_working_when_the_surface_is_started_later(make_runtime):
    backend, rt = make_runtime()
    backend.publish_virtuals = True
    status = rt.set_rule(own_port_rule())
    assert f"output:{MCU_PORT_NAME}" in status["problems"]  # the port is not there yet
    status = rt.mcu_start()
    assert status["running"]
    assert rt.status()["problems"] == {} and MCU_PORT_NAME in rt.status()["open_outputs"]
    backend.input_for("Keys").fire([0x90, 60, 100])
    assert backend.output_for(MCU_PORT_NAME).sent == [[0x90, 60, 100]]
    assert rt.status()["rules"][0]["stats"]["errors"] == 0


@pytest.mark.parametrize("restart", [False, True], ids=["resize", "stop-start"])
def test_router_reconnects_only_recreated_surface_ports(make_runtime, restart):
    backend, rt = make_runtime()
    backend.publish_virtuals = True
    try:
        rt.mcu_start("Pult", blocks=2)
        rt.set_rule(rule(id="to-surface", target="Pult"))
        for name in ("Pult", "Pult XT 1", "Pult Keys"):
            rt.set_rule(rule(id=name.lower().replace(" ", "-"), source=name, kinds=("sysex",)))
        old_inputs = {name: backend.input_for(name) for name in ("Pult", "Pult XT 1", "Pult Keys")}
        old_output = backend.output_for("Pult")
        keys, synth = backend.input_for("Keys"), backend.output_for("Synth")
        if restart:
            rt.mcu_stop()
            assert rt.status()["open_inputs"] == ["Keys"]
            assert rt.status()["open_outputs"] == ["Synth"]
        rt.mcu_start("Pult", blocks=2 if restart else 3)
        assert not old_output.open and all(not port.open for port in old_inputs.values())
        assert keys is backend.input_for("Keys") and synth is backend.output_for("Synth")
        assert rt.status()["problems"] == {}
        keys.fire([0x90, 60, 100])
        assert backend.output_for("Pult").sent == [[0x90, 60, 100]]
        message = [0xF0, 0x7D, 1, 0xF7]
        for name in old_inputs:
            port = backend.input_for(name)
            assert port.ignored[0] is False
            port.fire(message)
        assert synth.sent == [message] * len(old_inputs)
    finally:
        rt.stop()


def test_unreadable_state_is_reported_and_left_untouched(make_runtime, tmp_path):
    state = tmp_path / "runtime.json"
    state.write_text("{not json")
    _, rt = make_runtime(state_file=state)
    status = rt.start()
    assert status["load_error"] and status["rules"] == []
    assert state.read_text() == "{not json"


def test_state_with_an_invalid_rule_loads_nothing(make_runtime, tmp_path):
    state = tmp_path / "runtime.json"
    state.write_text(json.dumps({"version": 1, "rules": [{"id": "x"}], "mcu": None}))
    _, rt = make_runtime(state_file=state)
    assert rt.start()["load_error"]


def test_failed_save_rolls_back_the_rule(make_runtime, tmp_path):
    blocker = tmp_path / "blocked"
    blocker.write_text("a file where a directory is needed")
    _, rt = make_runtime(state_file=blocker / "runtime.json")
    with pytest.raises(OSError):
        rt.set_rule(rule())
    assert rt.status()["rules"] == []


def first_block(state):
    return state["blocks"][0]


def test_mcu_publishes_virtual_ports_and_answers_the_handshake(make_runtime):
    backend, rt = make_runtime()
    status = rt.mcu_start()
    assert status["running"] and status["name"] == MCU_PORT_NAME and status["block_count"] == 1
    outs = [p for p in backend.virtuals if p.kind == "out"]
    source, destination = backend.virtual("out"), backend.virtual("in")
    assert source.virtual == destination.virtual == MCU_PORT_NAME
    assert {p.virtual for p in outs} == {MCU_PORT_NAME, f"{MCU_PORT_NAME} Keys"}
    assert destination.ignored[0] is False  # SysEx must reach the surface
    destination.fire(mcu.sysex(mcu.CMD_DEVICE_QUERY))
    assert source.sent[0][:6] == [0xF0, 0, 0, 0x66, 0x14, 0x01]
    destination.fire(mcu.sysex(mcu.CMD_HOST_REPLY, [*mcu.SERIAL, 1, 2, 3, 4]))
    assert source.sent[1] == mcu.sysex(mcu.CMD_HOST_CONFIRM, mcu.SERIAL)
    destination.fire([0x90, mcu.BUTTONS["play"], 0x7F])
    destination.fire(mcu.sysex(mcu.CMD_LCD, [0, *b"Kick"]))
    block = first_block(rt.mcu_status())
    assert block["handshake"] == "confirmed" and block["leds"] == {"play": "on"}
    assert block["display"]["strip_upper"][0] == "Kick"


def ports_by_name(backend, kind):
    return {p.virtual: p for p in backend.virtuals if p.kind == kind and p.open}


def test_four_blocks_give_32_faders_with_xt_identity(make_runtime):
    backend, rt = make_runtime()
    status = rt.mcu_start("Pult", blocks=4)
    assert status["fader_count"] == 32 and status["block_count"] == 4
    names = ["Pult", "Pult XT 1", "Pult XT 2", "Pult XT 3"]
    ins, outs = ports_by_name(backend, "in"), ports_by_name(backend, "out")
    assert set(ins) == set(names) and set(outs) == {*names, "Pult Keys"}
    ins["Pult XT 2"].fire(mcu.sysex(mcu.CMD_DEVICE_QUERY, device=mcu.DEVICE_XT))
    query = outs["Pult XT 2"].sent[0]
    assert query[:6] == [0xF0, 0, 0, 0x66, 0x15, 0x01] and bytes(query[6:13]) == b"KIRABX2"
    ins["Pult XT 2"].fire(mcu.sysex(mcu.CMD_DEVICE_QUERY))  # MCU id on an XT port: ignored
    assert len(outs["Pult XT 2"].sent) == 1
    assert len(rt.mcu_status()["faders"]) == 33  # 32 strips plus master


def test_global_fader_numbers_map_to_blocks_without_the_caller_knowing(make_runtime):
    backend, rt = make_runtime()
    rt.mcu_start("Pult", blocks=4)
    outs = ports_by_name(backend, "out")
    rt.mcu_act("fader", fader=0, position=1.0)
    rt.mcu_act("fader", fader=8, position=0.0)
    rt.mcu_act("fader", fader=31, position=1.0)
    rt.mcu_act("fader", fader=32, position=1.0)
    assert outs["Pult"].sent[1] == [0xE0, 0x7F, 0x7F]
    assert outs["Pult XT 1"].sent[1] == [0xE0, 0, 0]
    assert outs["Pult XT 3"].sent[1] == [0xE7, 0x7F, 0x7F]
    assert outs["Pult"].sent[4] == [0xE8, 0x7F, 0x7F]  # master lives on the main block
    rt.mcu_act("vpot", fader=17, delta=2)
    assert outs["Pult XT 2"].sent[-1] == [0xB0, 0x11, 0x02]
    rt.mcu_act("button", name="mute1", block=3)
    assert outs["Pult XT 3"].sent[-2:] == [[0x90, 16, 0x7F], [0x90, 16, 0x00]]


def test_faders_beyond_the_running_blocks_are_refused(make_runtime):
    _, rt = make_runtime()
    rt.mcu_start("Pult", blocks=2)
    with pytest.raises(ValueError, match="block 2"):
        rt.mcu_act("fader", fader=16, position=0.5)
    with pytest.raises(ValueError):
        rt.mcu_act("vpot", fader=32, delta=1)
    with pytest.raises(ValueError, match="not running"):
        rt.mcu_act("button", name="play", block=2)


def test_changing_the_block_count_reopens_the_surface_and_is_saved(make_runtime, tmp_path):
    state = tmp_path / "runtime.json"
    backend, rt = make_runtime(state_file=state)
    rt.mcu_start("Pult", blocks=1)
    assert rt.mcu_start("Pult", blocks=1)["block_count"] == 1  # same layout: untouched
    assert rt.mcu_start("Pult", blocks=3)["block_count"] == 3
    assert len(ports_by_name(backend, "in")) == 3  # the old block was closed first
    assert json.loads(state.read_text())["mcu"] == {"name": "Pult", "blocks": 3}
    for bad in (0, 5, True):
        with pytest.raises(ValueError):
            rt.mcu_start("Pult", blocks=bad)
    assert rt.status()["mcu"]["block_count"] == 3  # a refused layout changes nothing


def test_mcu_gestures_reach_the_host_and_are_validated(make_runtime):
    backend, rt = make_runtime()
    with pytest.raises(RuntimeError):
        rt.mcu_act("button", name="play")
    rt.mcu_start()
    source = backend.virtual("out")
    rt.mcu_act("button", name="play")
    rt.mcu_act("fader", fader=1, position=0.5)
    rt.mcu_act("vpot", fader=0, delta=-2)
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


def test_sent_and_reported_are_shown_apart(make_runtime):
    backend, rt = make_runtime()
    rt.mcu_start()
    dest = backend.virtual("in")
    rt.mcu_act("fader", fader=2, position=0.5)
    rt.mcu_act("button", name="play")
    state = rt.mcu_status()
    fader = state["faders"][2]
    assert fader["sent"] == 0.5 and fader["reported"] is None
    assert fader["state"] == "sent_not_reported"
    assert state["blocks"][0]["feedback"]["buttons"]["play"]["state"] == "sent_no_led_change"
    dest.fire([0xE2, 0x00, 0x40])  # Logic reports the same position back
    dest.fire([0x90, mcu.BUTTONS["play"], 0x7F])  # and lights the Play LED
    state = rt.mcu_status()
    assert state["faders"][2]["state"] == "reported_same" and state["faders"][2]["reported"] == 0.5
    assert state["blocks"][0]["feedback"]["buttons"]["play"]["state"] == "led_reported_after_send"
    rt.mcu_act("fader", fader=2, position=1.0)
    assert rt.mcu_status()["faders"][2]["state"] == "sent_not_reported"  # new send, old report
    dest.fire([0xE2, 0x00, 0x20])  # Logic answers with a different value
    assert rt.mcu_status()["faders"][2]["state"] == "reported_different"


def test_mcu_start_twice_and_stop(make_runtime):
    backend, rt = make_runtime()
    rt.mcu_start()
    assert rt.mcu_start()["running"] is True
    assert len([p for p in backend.virtuals if p.open]) == 3  # in, out and the keys port
    assert rt.mcu_stop()["running"] is False
    assert not any(p.open for p in backend.virtuals)


def test_mcu_start_failure_is_reported_and_not_remembered(make_runtime, tmp_path):
    class Broken(FakeBackend):
        def MidiOut(self, *_):
            raise OSError("CoreMIDI refused")

    state = tmp_path / "runtime.json"
    _, rt = make_runtime(Broken(), state)
    with pytest.raises(RuntimeError, match="CoreMIDI refused"):
        rt.mcu_start()
    assert rt.mcu_status()["running"] is False
    assert not state.exists()


def test_router_can_use_the_mcu_ports_by_name(make_runtime):
    backend, rt = make_runtime()
    rt.mcu_start()
    backend.inputs.append(MCU_PORT_NAME)
    rt.set_rule(rule(id="mcu-tee", source=MCU_PORT_NAME, target="Drums", kinds=("note",)))
    backend.input_for(MCU_PORT_NAME).fire([0x90, 94, 127])
    assert backend.output_for("Drums").sent == [[0x90, 94, 127]]


def test_routes_switch_on_and_off_without_redefinition(make_runtime):
    backend, rt = make_runtime()
    rt.set_rule(rule(transpose=2))
    status = rt.enable_rule("keys-synth", False)
    assert status["rules"][0]["enabled"] is False and status["open_inputs"] == []
    status = rt.enable_rule("keys-synth", True)
    assert status["rules"][0]["transpose"] == 2 and status["open_inputs"] == ["Keys"]
    backend.input_for("Keys").fire([0x90, 60, 1])
    assert backend.output_for("Synth").sent == [[0x90, 62, 1]]
    with pytest.raises(ValueError):
        rt.enable_rule("absent", True)


def test_keys_trigger_mcu_functions_and_learned_messages(make_runtime):
    backend, rt = make_runtime()
    rt.key_set("sichern", "mcu", "Sichern", "save")
    learn = rt.key_set("neues-projekt", "learn", "Neues leeres Projekt")
    assert learn["note"] == 0
    with pytest.raises(RuntimeError):
        rt.key_press("sichern")  # surface not running
    rt.mcu_start()
    main, keys = (
        ports_by_name(backend, "out")[MCU_PORT_NAME],
        ports_by_name(backend, "out")[f"{MCU_PORT_NAME} Keys"],
    )
    assert rt.key_press("sichern")["port"] == "mcu"
    assert main.sent == [[0x90, 80, 0x7F], [0x90, 80, 0x00]]  # the MCU Save button, nothing else
    assert rt.key_press("neues-projekt")["port"] == "keys"
    assert keys.sent == [[0x9F, 0, 0x7F], [0x9F, 0, 0x00]]
    with pytest.raises(ValueError):
        rt.key_press("absent")
    assert rt.key_remove("sichern")["keys"][0]["id"] == "neues-projekt"
    with pytest.raises(ValueError):
        rt.key_remove("sichern")


def test_keys_curves_and_layout_survive_a_restart(make_runtime, tmp_path):
    state = tmp_path / "runtime.json"
    _, first = make_runtime(state_file=state)
    first.key_set("neues-projekt", "learn")
    first.curve_set(Curve("swell", ((0, 0.0), (1000, 1.0))))
    first.mcu_start("Pult", blocks=2)
    first.stop()
    _, second = make_runtime(state_file=state)
    status = second.start()
    assert status["mcu"]["block_count"] == 2
    assert second.key_status()["keys"][0]["note"] == 0
    assert second.automation_status()["curves"][0]["name"] == "swell"


def test_failed_saves_roll_back_keys_and_curves(make_runtime, tmp_path):
    blocker = tmp_path / "blocked"
    blocker.write_text("a file where a directory is needed")
    _, rt = make_runtime(state_file=blocker / "runtime.json")
    with pytest.raises(OSError):
        rt.key_set("k", "learn")
    with pytest.raises(OSError):
        rt.curve_set(Curve("c", ((0, 0.0), (10, 1.0))))
    assert rt.key_status()["keys"] == [] and rt.automation_status()["curves"] == []


def wait_for_pass(rt, state="finished", timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = rt.automation_status()["pass"]
        if status and status["state"] == state:
            return status
        time.sleep(0.01)
    raise AssertionError(rt.automation_status())


def test_a_pass_moves_several_faders_in_one_run_with_touch_brackets(make_runtime):
    backend, rt = make_runtime()
    rt.mcu_start("Pult", blocks=2)
    rt.curve_set(Curve("up", ((0, 0.0), (60, 1.0))))
    rt.curve_set(Curve("down", ((0, 1.0), (60, 0.0))))
    rt.automation_play(
        [FaderRun(1, "up"), FaderRun(9, "down", offset_ms=20)], rate_hz=100, touch=True
    )
    status = wait_for_pass(rt)
    assert status["steps_sent"] == status["steps_total"] and status["error"] is None
    outs = ports_by_name(backend, "out")
    main, xt = outs["Pult"].sent, outs["Pult XT 1"].sent
    assert main[0] == [0x90, 105, 0x7F] and main[-1] == [0x90, 105, 0x00]  # touch strip 1
    assert xt[0] == [0x90, 105, 0x7F] and xt[-1] == [0x90, 105, 0x00]  # fader 9 = XT1 strip 1
    ends = [m for m in main if m[0] == 0xE1][-1], [m for m in xt if m[0] == 0xE1][-1]
    assert ends == ([0xE1, 0x7F, 0x7F], [0xE1, 0, 0])
    assert rt.mcu_status()["faders"][1]["sent"] == 1.0  # sent value is tracked
    assert rt.mcu_status()["faders"][1]["state"] == "sent_not_reported"  # Logic said nothing


def test_a_pass_without_touch_sends_only_moves(make_runtime):
    backend, rt = make_runtime()
    rt.mcu_start()
    rt.curve_set(Curve("c", ((0, 0.0), (30, 1.0))))
    rt.automation_play([FaderRun(0, "c")], rate_hz=100, touch=False)
    wait_for_pass(rt)
    assert {m[0] for m in ports_by_name(backend, "out")[MCU_PORT_NAME].sent} == {0xE0}


def test_stopping_a_pass_releases_touched_faders(make_runtime):
    backend, rt = make_runtime()
    rt.mcu_start()
    rt.curve_set(Curve("slow", ((0, 0.0), (5000, 1.0))))
    rt.automation_play([FaderRun(0, "slow")], rate_hz=50)
    time.sleep(0.15)
    rt.automation_stop()
    status = rt.automation_status()["pass"]
    assert status["state"] == "stopped" and status["steps_sent"] < status["steps_total"]
    assert ports_by_name(backend, "out")[MCU_PORT_NAME].sent[-1] == [0x90, 104, 0x00]


def test_a_failed_pass_still_lifts_the_touch(make_runtime):
    backend, rt = make_runtime()
    rt.mcu_start()
    rt.curve_set(Curve("c", ((0, 0.0), (200, 1.0))))
    rt.automation_play([FaderRun(0, "c")], rate_hz=50)
    time.sleep(0.05)
    out = ports_by_name(backend, "out")[MCU_PORT_NAME]
    real = out.send_message

    def flaky(message):
        if message[0] == 0xE0:
            raise OSError("device gone")
        real(message)

    out.send_message = flaky
    status = wait_for_pass(rt, "failed")
    assert "device gone" in status["error"]
    assert out.sent[-1] == [0x90, 104, 0x00]


def test_pass_validation_and_single_pass_rule(make_runtime):
    _, rt = make_runtime()
    rt.curve_set(Curve("slow", ((0, 0.0), (5000, 1.0))))
    with pytest.raises(RuntimeError, match="not running"):
        rt.automation_play([FaderRun(0, "slow")])
    rt.mcu_start("Pult", blocks=1)
    with pytest.raises(ValueError, match="block 1"):
        rt.automation_play([FaderRun(8, "slow")])
    with pytest.raises(ValueError, match="does not exist"):
        rt.automation_play([FaderRun(0, "absent")])
    rt.automation_play([FaderRun(0, "slow")])
    with pytest.raises(RuntimeError, match="already running"):
        rt.automation_play([FaderRun(1, "slow")])
    with pytest.raises(RuntimeError, match="stop it"):
        rt.curve_remove("slow")
    rt.mcu_stop()  # stopping the surface also ends the pass
    assert rt.automation_status()["pass"]["state"] == "stopped"
    assert rt.curve_remove("slow")["curves"] == []


def test_curves_work_with_any_number_of_faders(make_runtime):
    backend, rt = make_runtime()
    rt.mcu_start("Pult", blocks=4)
    rt.curve_set(Curve("c", ((0, 0.0), (20, 1.0))))
    rt.automation_play([FaderRun(i, "c") for i in range(33)], rate_hz=100)
    status = wait_for_pass(rt)
    assert status["steps_sent"] == status["steps_total"]
    assert all(rt.mcu_status()["faders"][i]["sent"] == 1.0 for i in range(33))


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
        {"action": "fader", "fader": 32, "position": 1},
        {"action": "vpot", "fader": 31, "delta": 1},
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
        {"action": "button", "name": "play", "fader": 1},
        {"action": "fader", "fader": 33, "position": 0.5},
        {"action": "fader", "fader": 1},
        {"action": "fader", "fader": 1, "position": 1.5},
        {"action": "vpot", "fader": 32, "delta": 1},
        {"action": "vpot", "fader": 1, "delta": 0},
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
    backend.flush = ops.runtime.poller.flush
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
