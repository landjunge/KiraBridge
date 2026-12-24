"""Batches against a synthetic surface and against the real MCU bank with a synthetic host."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from kirabridge import mcu, mcu_batch
from kirabridge.midi_mcu_bank import McuBank

EXAMPLE = Path(__file__).parents[1] / "docs/examples/mcu-batch-leerkanaele.json"


def batch(*steps, dry_run=False, channels=None):
    return mcu_batch.Batch.model_validate(
        {
            "format": mcu_batch.FORMAT,
            "id": "t",
            "dry_run": dry_run,
            "channels": channels or {"a": {"number": 1, "name": "Test 1"}},
            "steps": list(steps),
        }
    )


FADER = {"op": "fader", "channel": "a", "value": 0.5}


@pytest.mark.parametrize(
    "step",
    [
        {"op": "eval", "channel": "a", "code": "1"},
        {"op": "fader", "channel": "a", "value": 1.2},
        {"op": "fader", "channel": "a", "value": "0.5"},
        {"op": "mute", "channel": "a", "value": 1},
        {"op": "pan", "channel": "a", "value": 64},
        {"op": "fader", "channel": "a", "value": 0.5, "repeat": 3},
        {"op": "read", "channel": "other"},
    ],
)
def test_only_the_declared_operations_and_ranges_exist(step):
    with pytest.raises(ValidationError):
        batch(step)


def test_the_format_version_and_limits_are_fixed():
    with pytest.raises(ValidationError):
        batch(*[FADER] * (mcu_batch.MAX_STEPS + 1))
    with pytest.raises(ValidationError):
        batch(FADER, channels={"a": {"number": 1, "name": "x"}, "b": {"number": 1, "name": "y"}})
    with pytest.raises(ValidationError):
        mcu_batch.Batch.model_validate({**batch(FADER).model_dump(), "format": "x/2"})


class Clock:
    now = 100.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Synthetic:
    """Every operation, with a host that answers at once unless told otherwise."""

    def __init__(self, clock, answer=lambda value: value):
        self.clock, self.answer, self.writes = clock, answer, []
        self.names = ["Test 1", "Test 2"]
        self.values = {(0, "fader"): 0.75, (0, "pan"): 0, (0, "plugin"): 0.1}
        self.reported = {}

    def supports(self, op):
        return True

    def labels(self):
        return [mcu_batch.label(n) for n in self.names]

    def recording(self):
        return False

    def value(self, strip, step, since=0.0):
        op = "fader" if step.op == "read" else step.op
        if self.reported.get((strip, op), 0) < since:
            return None
        return self.values.get((strip, op))

    def write(self, strip, step):
        self.writes.append(step.op)
        found = self.answer(step.value)
        if found is not None:
            self.values[(strip, step.op)] = found
            self.reported[(strip, step.op)] = self.clock()


def run(wanted, surface, clock):
    return mcu_batch.run(wanted, surface, clock=clock, sleep=clock.sleep)


def test_a_batch_reports_before_target_and_after_for_each_step():
    clock = Clock()
    surface = Synthetic(clock)
    result = run(
        batch(
            FADER,
            {"op": "pan", "channel": "a", "value": -12},
            {"op": "plugin", "channel": "a", "plugin": "EQ", "parameter": "Gain", "value": 0.2},
            FADER,
        ),
        surface,
        clock,
    )
    assert result["status"] == "completed"
    assert [r["state"] for r in result["steps"]] == ["verified"] * 3 + ["unchanged"]
    assert result["steps"][0] | {"ms": 0} == {
        "index": 0,
        "op": "fader",
        "channel": "a",
        "number": 1,
        "name": "Test 1",
        "before": 0.75,
        "target": 0.5,
        "after": 0.5,
        "state": "verified",
        "ms": 0,
    }


@pytest.mark.parametrize(
    ("answer", "state"), [(lambda _: 0.9, "mismatch"), (lambda _: None, "no_feedback")]
)
def test_a_deviation_stops_the_batch_without_repeating(answer, state):
    clock = Clock()
    surface = Synthetic(clock, answer)
    result = run(batch(FADER, FADER, FADER), surface, clock)
    assert (result["status"], result["steps"][0]["state"], result["not_run"]) == (
        "aborted",
        state,
        2,
    )
    assert surface.writes == ["fader"]
    assert result["ms"] <= (mcu_batch.STEP_TIMEOUT + 0.05) * 1000


def test_a_wrong_name_refuses_before_any_write():
    clock = Clock()
    surface = Synthetic(clock)
    surface.names = ["Piano", "Test 2"]
    result = run(batch(FADER), surface, clock)
    assert result["status"] == "refused" and surface.writes == [] and result["steps"] == []


class Port:
    def __init__(self, on_send=None):
        self.on_send = on_send

    def send_message(self, message):
        if self.on_send:
            self.on_send(message)

    def is_port_open(self):
        return False


class Host:
    """Stands in for the DAW: it names the strips and echoes faders and switches."""

    def __init__(self):
        self.devices, self.written = [], []
        self.muted = set()

    def open_virtual_output(self, name):
        return Port(lambda message: self.hear(name, message))

    def open_virtual_input(self, name, sysex=False):
        return Port()

    def add(self, key, handle, callback):
        pass

    def remove(self, key):
        pass

    def start(self, bank):
        self.devices = bank.devices
        for device in bank.devices:
            surface = device.surface
            surface.handshake = "confirmed"
            names = "".join(f"Test {device.block * 8 + i + 1}"[:6].ljust(7) for i in range(8))
            surface.receive(mcu.sysex(mcu.CMD_LCD, [0, *names.encode()], surface.device_id))
            for strip in range(8):
                surface.receive([0xE0 | strip, 0, 96])
                surface.receive([0x90, mcu.BUTTONS[f"mute{strip + 1}"], 0])

    def hear(self, name, message):
        device = next((d for d in self.devices if d.name == name), None)
        if device is None:
            return
        if message[0] & 0xF0 == 0xE0:
            self.written.append((name, "fader", message[0] & 0x0F))
            device.surface.receive(list(message))
        elif message[0] == 0x90 and message[2] and 16 <= message[1] < 24:
            self.written.append((name, "mute", message[1] - 16))
            self.muted ^= {(name, message[1])}
            device.surface.receive(
                [0x90, message[1], 127 if (name, message[1]) in self.muted else 0]
            )


def example(**changes):
    found = mcu_batch.Batch.model_validate_json(EXAMPLE.read_bytes())
    return found.model_copy(update=changes)


def test_the_example_simulates_and_then_runs_over_two_blocks():
    host = Host()
    bank = McuBank(host, host, "Test MCU", 2)
    host.start(bank)
    route = mcu_batch.McuSurfaceRoute(bank, sleep=lambda _: None)

    planned = mcu_batch.run(example(), route)
    assert planned["status"] == "simulated" and host.written == []
    assert [r["state"] for r in planned["steps"]] == ["read"] * 3 + ["would_change"] * 3

    done = mcu_batch.run(example(dry_run=False), route)
    assert done["status"] == "completed", done["reason"]
    assert host.written == [
        ("Test MCU", "fader", 0),
        ("Test MCU XT 1", "fader", 0),
        ("Test MCU", "mute", 1),
    ]


def test_a_declared_display_text_matches_the_hosts_own_abbreviation():
    clock = Clock()
    surface = Synthetic(clock)
    surface.names = ["ThFiLe"]
    long_name = {"a": {"number": 1, "name": "The Final Lead"}}
    assert run(batch(FADER, channels=long_name), surface, clock)["status"] == "refused"
    long_name["a"]["display"] = "ThFiLe"
    assert run(batch(FADER, channels=long_name), surface, clock)["status"] == "completed"


class PanHost(Host):
    """A host in pan view that moves by at most `limit` per message."""

    limit = 7

    def start(self, bank):
        super().start(bank)
        self.pans = [0] * 8
        surface = self.devices[0].surface
        surface.receive([0x90, mcu.BUTTONS["assign_pan"], 127])
        self.show(surface)

    def show(self, surface):
        text = "".join(f"{v:+d}".ljust(7) for v in self.pans)
        surface.receive(mcu.sysex(mcu.CMD_LCD, [56, *text.encode()], surface.device_id))

    def hear(self, name, message):
        if self.devices and message[0] == 0xB0:
            strip, raw = message[1] - 0x10, message[2]
            ticks = -(raw & 0x3F) if raw & 0x40 else raw
            self.written.append((name, "pan", ticks))
            self.pans[strip] += max(-self.limit, min(self.limit, ticks))
            self.show(self.devices[0].surface)
        else:
            super().hear(name, message)


@pytest.mark.parametrize(("limit", "status"), [(7, "completed"), (0, "aborted")])
def test_pan_moves_until_the_display_reports_the_target(limit, status):
    host = PanHost()
    host.limit = limit
    bank = McuBank(host, host, "Test MCU", 1)
    host.start(bank)
    route = mcu_batch.McuSurfaceRoute(bank, sleep=lambda _: None)
    result = mcu_batch.run(batch({"op": "pan", "channel": "a", "value": -20}), route)
    assert result["status"] == status, result["reason"]
    assert result["steps"][0]["after"] == (-20 if limit else None)
    assert len(host.written) == (3 if limit else 1)


def test_the_live_route_refuses_plugins_hidden_pan_and_an_unconnected_surface():
    host = Host()
    bank = McuBank(host, host, "Test MCU", 1)
    route = mcu_batch.McuSurfaceRoute(bank, sleep=lambda _: None)
    assert "no confirmed connection" in mcu_batch.run(batch(FADER), route)["reason"]
    plugin = batch(
        {"op": "plugin", "channel": "a", "plugin": "EQ", "parameter": "Gain", "value": 0.2}
    )
    assert "no confirmed route for: plugin" in mcu_batch.run(plugin, route)["reason"]
    host.start(bank)
    hidden = batch({"op": "pan", "channel": "a", "value": 1})
    assert "has not reported pan" in mcu_batch.run(hidden, route)["reason"]
    assert host.written == []
