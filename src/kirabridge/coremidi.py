"""Small, shared MIDI port and message interface.

On macOS this uses python-rtmidi's native CoreMIDI API. Importing KiraBridge does
not import or initialize the native MIDI library; callers opt in by constructing
the system. Port indices are short-lived, so writes also require the exact port
name observed during enumeration.
"""

from __future__ import annotations

import platform
import time
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class MidiPort:
    direction: str
    index: int
    # Keep the exact backend string for endpoint matching; RtMidi may return it
    # with a MacRoman/UTF-8 decoding mismatch on macOS.
    name: str
    backend: str
    display_name: str


@dataclass(frozen=True, slots=True)
class MidiMessage:
    data: tuple[int, ...]
    timestamp: float | None = None


LIST_ATTEMPTS = 5


class MidiUnavailable(RuntimeError):
    """The native MIDI backend is not installed or cannot be initialized."""


class MidiSystem:
    """Enumerate, send to, and receive from explicitly selected local ports."""

    def __init__(self, module: Any | None = None) -> None:
        if module is None:
            try:
                import rtmidi as module  # type: ignore[no-redef]
            except ImportError as exc:
                raise MidiUnavailable(
                    "MIDI support requires the optional python-rtmidi package"
                ) from exc
        self._module = module
        self._api = self._coremidi_api(module) if platform.system() == "Darwin" else None

    @staticmethod
    def _coremidi_api(module: Any) -> int | None:
        apis = module.get_compiled_api()
        api = getattr(module, "API_MACOSX_CORE", None)
        if api is None or api not in apis:
            raise MidiUnavailable("python-rtmidi was built without the CoreMIDI backend")
        return api

    def _names(self, midi: Any) -> list[Any]:
        """List the endpoint names, retrying when one disappears while it is being read.

        CoreMIDI counts the endpoints first and reads each name afterwards; another process
        creating or removing an endpoint in between makes RtMidi raise InvalidPortError.
        A new listing is then consistent again. Other errors are not retried.
        """
        transient = getattr(self._module, "InvalidPortError", None)
        for attempt in range(LIST_ATTEMPTS):
            try:
                return midi.get_ports()
            except Exception as exc:  # noqa: BLE001 - narrowed below
                if (
                    not isinstance(transient, type)
                    or not isinstance(exc, transient)
                    or attempt == LIST_ATTEMPTS - 1
                ):
                    raise
                time.sleep(0.002 * (attempt + 1))
        raise AssertionError("unreachable")  # pragma: no cover

    def _port(self, direction: str, index: int, name: str) -> MidiPort:
        if direction == "input":
            midi = self._new_input()
        else:
            midi = self._new_output()
        try:
            names = self._names(midi)
        finally:
            midi.close_port() if midi.is_port_open() else None
            del midi
        if type(index) is not int or index < 0 or index >= len(names):
            raise ValueError(f"MIDI {direction} port index is no longer available")
        if not isinstance(name, str) or names[index] != name:
            raise ValueError(f"MIDI {direction} port changed; enumerate again before use")
        return MidiPort(
            direction,
            index,
            name,
            "CoreMIDI" if self._api is not None else "RtMidi",
            display_port_name(name),
        )

    def _new_input(self) -> Any:
        if self._api is None:
            return self._module.MidiIn()
        return self._module.MidiIn(self._api)

    def _new_output(self) -> Any:
        if self._api is None:
            return self._module.MidiOut()
        return self._module.MidiOut(self._api)

    def ports(self) -> list[dict[str, Any]]:
        result = []
        for direction, make in (("input", self._new_input), ("output", self._new_output)):
            midi = make()
            try:
                names = self._names(midi)
                backend = "CoreMIDI" if self._api is not None else "RtMidi"
                # CoreMIDI reports no name (None) for an endpoint that another process is
                # creating or removing right now. Skip it; the index of the others stays
                # their position in the backend list, so later send/open still match.
                result.extend(
                    asdict(MidiPort(direction, i, name, backend, display_port_name(name)))
                    for i, name in enumerate(names)
                    if isinstance(name, str)
                )
            finally:
                if midi.is_port_open():
                    midi.close_port()
        return result

    def send(self, index: int, name: str, data: list[int] | tuple[int, ...]) -> dict[str, Any]:
        message = validate_message(data)
        port = self._port("output", index, name)
        midi = self._new_output()
        try:
            midi.open_port(port.index)
            # Recheck after opening: a device can be unplugged/reordered between reads.
            opened = self._names(midi)
            if port.index >= len(opened) or opened[port.index] != port.name:
                raise ValueError("MIDI output changed while opening; message not sent")
            midi.send_message(list(message.data))
        finally:
            if midi.is_port_open():
                midi.close_port()
        return {"state": "sent", "port": asdict(port), "message": list(message.data)}

    def receive(self, index: int, name: str, callback: Any, *, sysex: bool = False) -> Any:
        """Open one exact input and pass its native message callback to the caller.

        RtMidi drops SysEx, timing and active-sensing messages by default; `sysex=True`
        keeps SysEx. The callback is `callback(event, data)` with `event == (bytes, delta)`.
        Without a callback the port queues messages for `get_message()`; prefer that for
        long-lived inputs (see `midi_poller`: callback mode can deadlock on open/close).
        """
        if callback is not None and not callable(callback):
            raise TypeError("callback must be callable")
        port = self._port("input", index, name)
        midi = self._new_input()
        try:
            midi.open_port(port.index)
            opened = self._names(midi)
            if port.index >= len(opened) or opened[port.index] != port.name:
                raise ValueError("MIDI input changed while opening")
            midi.ignore_types(sysex=not sysex, timing=True, active_sense=True)
            if callback is not None:
                midi.set_callback(callback)
        except BaseException:
            if midi.is_port_open():
                midi.close_port()
            raise
        return midi

    def resolve(self, direction: str, name: str) -> int:
        """Index of the one port with this exact name; ambiguity and absence are errors."""
        matches = [p for p in self.ports() if p["direction"] == direction and p["name"] == name]
        if not matches:
            raise ValueError(f"MIDI {direction} port {name!r} is not available")
        if len(matches) > 1:
            raise ValueError(f"MIDI {direction} port name {name!r} is ambiguous")
        return matches[0]["index"]

    def open_input(self, name: str, callback: Any = None, *, sysex: bool = False) -> Any:
        """Open the input called `name` and keep it open; the caller closes the handle."""
        return self.receive(self.resolve("input", name), name, callback, sysex=sysex)

    def open_output(self, name: str) -> Any:
        """Open the output called `name` and keep it open; the caller closes the handle."""
        port = self._port("output", self.resolve("output", name), name)
        midi = self._new_output()
        try:
            midi.open_port(port.index)
            opened = self._names(midi)
            if port.index >= len(opened) or opened[port.index] != port.name:
                raise ValueError("MIDI output changed while opening")
        except BaseException:
            if midi.is_port_open():
                midi.close_port()
            raise
        return midi

    def open_virtual_output(self, name: str) -> Any:
        """Publish a virtual MIDI *source* other applications can read from."""
        midi = self._new_output()
        try:
            midi.open_virtual_port(name)
        except BaseException:
            if midi.is_port_open():
                midi.close_port()
            raise
        return midi

    def open_virtual_input(self, name: str, callback: Any = None, *, sysex: bool = True) -> Any:
        """Publish a virtual MIDI *destination* other applications can send to."""
        if callback is not None and not callable(callback):
            raise TypeError("callback must be callable")
        midi = self._new_input()
        try:
            midi.open_virtual_port(name)
            midi.ignore_types(sysex=not sysex, timing=True, active_sense=True)
            if callback is not None:
                midi.set_callback(callback)
        except BaseException:
            if midi.is_port_open():
                midi.close_port()
            raise
        return midi


def validate_message(data: list[int] | tuple[int, ...]) -> MidiMessage:
    """Validate one complete channel MIDI message (no system-common or SysEx)."""
    if not isinstance(data, (list, tuple)) or not data:
        raise ValueError("MIDI message must be a non-empty byte sequence")
    if any(type(byte) is not int or not 0 <= byte <= 255 for byte in data):
        raise ValueError("MIDI bytes must be integers from 0 to 255")
    status = data[0]
    if status < 0x80 or status >= 0xF0:
        raise ValueError("Running status and SysEx are not accepted by this message API")
    kind = status & 0xF0
    expected = 1 if kind in (0xC0, 0xD0) else 2
    if len(data) != expected + 1:
        raise ValueError("MIDI message has the wrong number of data bytes")
    if any(byte > 0x7F for byte in data[1:]):
        raise ValueError("MIDI data bytes must be 7-bit values")
    return MidiMessage(tuple(data))


def display_port_name(name: str) -> str:
    """Repair the common UTF-8 bytes decoded as MacRoman without changing identity."""
    if not any(marker in name for marker in ("‚", "Ä", "ì", "â", "€", "“", "”")):
        return name
    try:
        candidate = name.encode("mac_roman").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return name
    if candidate.encode("utf-8").decode("mac_roman") != name:
        return name
    return candidate
