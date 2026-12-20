from __future__ import annotations

import pytest

from kirabridge import coremidi


class FakePort:
    def __init__(self, names):
        self.names = names
        self.open = False
        self.sent = []
        self.callback = None

    def get_ports(self):
        return list(self.names)

    def is_port_open(self):
        return self.open

    def open_port(self, index):
        self.open = True
        self.opened_index = index

    def close_port(self):
        self.open = False

    def send_message(self, message):
        self.sent.append(message)

    def set_callback(self, callback):
        self.callback = callback

    def ignore_types(self, sysex=True, timing=True, active_sense=True):
        self.ignored = (sysex, timing, active_sense)


class FakeRtMidi:
    API_MACOSX_CORE = 2

    def __init__(self):
        self.inputs = []
        self.outputs = []

    def get_compiled_api(self):
        return [self.API_MACOSX_CORE]

    def MidiIn(self, *_):
        port = FakePort(["Keyboard In"])
        self.inputs.append(port)
        return port

    def MidiOut(self, *_):
        port = FakePort(["Synth Out"])
        self.outputs.append(port)
        return port


def test_ports_and_send_are_scoped_to_named_endpoint(monkeypatch):
    monkeypatch.setattr(coremidi.platform, "system", lambda: "Darwin")
    module = FakeRtMidi()
    system = coremidi.MidiSystem(module)

    assert system.ports() == [
        {
            "direction": "input",
            "index": 0,
            "name": "Keyboard In",
            "backend": "CoreMIDI",
            "display_name": "Keyboard In",
        },
        {
            "direction": "output",
            "index": 0,
            "name": "Synth Out",
            "backend": "CoreMIDI",
            "display_name": "Synth Out",
        },
    ]
    result = system.send(0, "Synth Out", [0x90, 60, 100])
    assert result["state"] == "sent"
    assert module.outputs[-1].sent == [[0x90, 60, 100]]
    assert not module.outputs[-1].is_port_open()


def test_port_change_stops_send(monkeypatch):
    monkeypatch.setattr(coremidi.platform, "system", lambda: "Darwin")
    module = FakeRtMidi()
    system = coremidi.MidiSystem(module)
    with pytest.raises(ValueError, match="changed"):
        system.send(0, "Different Device", [0xB0, 1, 2])
    assert module.outputs[-1].sent == []


def test_receive_returns_open_input_with_callback(monkeypatch):
    monkeypatch.setattr(coremidi.platform, "system", lambda: "Darwin")
    module = FakeRtMidi()
    system = coremidi.MidiSystem(module)

    def callback(message, timestamp):
        return None

    port = system.receive(0, "Keyboard In", callback)
    assert port.is_port_open()
    assert port.callback is callback
    port.close_port()


@pytest.mark.parametrize(
    "message",
    [[], [0x90, 60], [0x90, 60, 128], [0xF0, 1, 0xF7], [0xC0, 1, 2], [0x90, True, 2]],
)
def test_invalid_or_unsupported_messages_are_rejected(message):
    with pytest.raises(ValueError):
        coremidi.validate_message(message)


def test_program_change_message_is_valid():
    assert coremidi.validate_message([0xC0, 7]).data == (0xC0, 7)


def test_display_name_repairs_macroman_decoded_utf8_but_keeps_exact_selector():
    raw = "Logic Pro ‚Äì virtueller Ausgang"
    assert coremidi.display_port_name(raw) == "Logic Pro – virtueller Ausgang"
    assert raw != coremidi.display_port_name(raw)
    icon_name = "iCON iControls_Pro(M) V1.04"
    assert coremidi.display_port_name(icon_name) == icon_name


class NamelessModule(FakeRtMidi):
    """Backend whose endpoint list contains one half-created endpoint without a name."""

    def MidiIn(self, *_):
        port = FakePort([None, "Keyboard In"])
        self.inputs.append(port)
        return port

    def MidiOut(self, *_):
        port = FakePort(["Synth Out", None])
        self.outputs.append(port)
        return port


def test_endpoint_without_a_name_is_skipped_and_other_indices_are_kept(monkeypatch):
    monkeypatch.setattr(coremidi.platform, "system", lambda: "Darwin")
    module = NamelessModule()
    system = coremidi.MidiSystem(module)

    listed = [(p["direction"], p["index"], p["name"]) for p in system.ports()]
    assert listed == [("input", 1, "Keyboard In"), ("output", 0, "Synth Out")]
    assert system.resolve("input", "Keyboard In") == 1
    system.send(0, "Synth Out", [0x90, 60, 100])
    handle = system.open_input("Keyboard In")
    assert handle.opened_index == 1


def test_nameless_endpoint_cannot_be_selected_by_index_or_name(monkeypatch):
    monkeypatch.setattr(coremidi.platform, "system", lambda: "Darwin")
    module = NamelessModule()
    system = coremidi.MidiSystem(module)
    with pytest.raises(ValueError):
        system.send(1, None, [0x90, 60, 100])  # the nameless output
    with pytest.raises(ValueError, match="changed"):
        system.send(1, "Synth Out", [0x90, 60, 100])
    with pytest.raises(ValueError, match="not available"):
        system.resolve("output", None)
    assert module.outputs[-1].sent == []


class InvalidPortError(Exception):
    """Stands in for rtmidi.InvalidPortError."""


class FlakyListPort(FakePort):
    def __init__(self, names, failures, error):
        super().__init__(names)
        self.failures, self.error, self.calls = failures, error, 0

    def get_ports(self):
        self.calls += 1
        if self.calls <= self.failures:
            raise self.error("endpoint vanished while listing")
        return list(self.names)


class FlakyModule(FakeRtMidi):
    InvalidPortError = InvalidPortError

    def __init__(self, failures, error=InvalidPortError):
        super().__init__()
        self.failures, self.error = failures, error

    def MidiIn(self, *_):
        port = FlakyListPort(["Keyboard In"], self.failures, self.error)
        self.inputs.append(port)
        return port

    def MidiOut(self, *_):
        port = FlakyListPort(["Synth Out"], self.failures, self.error)
        self.outputs.append(port)
        return port


def test_listing_is_retried_when_an_endpoint_vanishes_while_names_are_read(monkeypatch):
    monkeypatch.setattr(coremidi.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(coremidi.time, "sleep", lambda _s: None)
    module = FlakyModule(failures=3)
    system = coremidi.MidiSystem(module)

    assert [p["name"] for p in system.ports()] == ["Keyboard In", "Synth Out"]
    assert module.inputs[-1].calls == 4  # three transient failures, then a clean listing
    assert system.resolve("output", "Synth Out") == 0
    assert system.send(0, "Synth Out", [0x90, 60, 100])["state"] == "sent"


def test_listing_gives_up_after_the_attempt_limit_and_raises_the_original_error(monkeypatch):
    monkeypatch.setattr(coremidi.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(coremidi.time, "sleep", lambda _s: None)
    module = FlakyModule(failures=10**6)
    system = coremidi.MidiSystem(module)
    with pytest.raises(InvalidPortError):
        system.ports()
    assert module.inputs[-1].calls == coremidi.LIST_ATTEMPTS


def test_other_listing_errors_are_not_retried(monkeypatch):
    monkeypatch.setattr(coremidi.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(coremidi.time, "sleep", lambda _s: None)
    module = FlakyModule(failures=1, error=RuntimeError)
    system = coremidi.MidiSystem(module)
    with pytest.raises(RuntimeError):
        system.ports()
    assert module.inputs[-1].calls == 1
