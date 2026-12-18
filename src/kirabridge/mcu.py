"""Mackie Control Universal (MCU) protocol model for a virtual control surface.

KiraBridge plays the *device*: the DAW (Logic Pro) is the host and sends LED, display,
fader and meter messages to it; the surface sends button, fader, V-Pot and jog messages
back. This module only encodes, decodes and tracks state. It opens no MIDI port.

Protocol reference: the public reverse-engineering notes at
https://github.com/NicoG60/TouchMCU (doc/mackie_control_protocol.md) and the Emagic Logic
Control documentation they derive from. Behavior that was not checked against a live
host is listed in docs/MIDI-ROUTER-MCU.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

SYSEX_START, SYSEX_END = 0xF0, 0xF7
HEADER = (0x00, 0x00, 0x66, 0x14)  # Mackie Designs, device ID 0x14: Mackie Control
STRIPS = 8
FADERS = 9  # eight strips plus master
FADER_MAX = 16383
LCD_COLUMNS = 56
LCD_SIZE = 112
SERIAL = b"KIRABR1"  # exactly 7 ASCII bytes; identifies this virtual surface to the host

CMD_DEVICE_QUERY = 0x00
CMD_HOST_QUERY = 0x01
CMD_HOST_REPLY = 0x02
CMD_HOST_CONFIRM = 0x03
CMD_LCD = 0x12
CMD_RESET = 0x63

BUTTONS: dict[str, int] = {}


def _add(prefix: str, first: int, count: int = STRIPS) -> None:
    for i in range(count):
        BUTTONS[f"{prefix}{i + 1}"] = first + i


_add("rec", 0)
_add("solo", 8)
_add("mute", 16)
_add("select", 24)
_add("vpot", 32)
for _note, _name in enumerate(
    (
        "assign_track assign_send assign_pan assign_plugin assign_eq assign_instrument "
        "bank_left bank_right channel_left channel_right flip global name_value smpte_beats "
        "f1 f2 f3 f4 f5 f6 f7 f8 midi_tracks inputs audio_tracks audio_instruments aux busses "
        "outputs user shift option control alt read_off write trim touch latch group save undo "
        "cancel enter markers nudge cycle drop replace click solo_global rewind fast_forward stop "
        "play record up down left right zoom scrub"
    ).split(),
    start=40,
):
    BUTTONS[_name] = _note
_add("fader_touch", 104, FADERS)
BUTTON_NAMES = {note: name for name, note in BUTTONS.items()}

LED_STATES = {0: "off", 127: "on"}


def led_state(velocity: int) -> str:
    """Velocity 0 is off, 127 is solid, any other value is blinking."""
    return LED_STATES.get(velocity, "blink")


def sysex(command: int, payload: bytes | tuple[int, ...] = ()) -> list[int]:
    return [SYSEX_START, *HEADER, command, *payload, SYSEX_END]


def button_message(name: str, pressed: bool) -> list[int]:
    if name not in BUTTONS:
        raise ValueError(f"Unknown MCU button {name!r}")
    return [0x90, BUTTONS[name], 0x7F if pressed else 0x00]


def fader_messages(strip: int, position: float) -> list[list[int]]:
    """Touch, move and release one fader. `strip` is 0-7, or 8 for master."""
    if type(strip) is not int or not 0 <= strip < FADERS:
        raise ValueError("MCU fader strip must be 0-7 or 8 for master")
    if isinstance(position, bool) or not isinstance(position, (int, float)):
        raise ValueError("MCU fader position must be a number from 0.0 to 1.0")
    if not 0.0 <= position <= 1.0:
        raise ValueError("MCU fader position must be a number from 0.0 to 1.0")
    value = round(position * FADER_MAX)
    return [
        [0x90, BUTTONS[f"fader_touch{strip + 1}"], 0x7F],
        [0xE0 | strip, value & 0x7F, value >> 7],
        [0x90, BUTTONS[f"fader_touch{strip + 1}"], 0x00],
    ]


def encoder_message(controller: int, delta: int) -> list[int]:
    """Relative encoder step: bit 6 is the direction, bits 0-5 the amount (1-63)."""
    if type(delta) is not int or delta == 0 or abs(delta) > 63:
        raise ValueError("MCU encoder delta must be a non-zero integer from -63 to 63")
    return [0xB0, controller, delta if delta > 0 else 0x40 | -delta]


def vpot_message(strip: int, delta: int) -> list[int]:
    if type(strip) is not int or not 0 <= strip < STRIPS:
        raise ValueError("MCU V-Pot strip must be 0-7")
    return encoder_message(0x10 + strip, delta)


def jog_message(delta: int) -> list[int]:
    return encoder_message(0x3C, delta)


def is_sysex(data: list[int] | tuple[int, ...]) -> bool:
    return bool(data) and data[0] == SYSEX_START


def validate_sysex(data: list[int] | tuple[int, ...]) -> tuple[int, ...]:
    """A complete SysEx message with 7-bit payload; used by the MCU and the router."""
    if not isinstance(data, (list, tuple)) or len(data) < 3:
        raise ValueError("SysEx message is too short")
    if any(type(byte) is not int or not 0 <= byte <= 255 for byte in data):
        raise ValueError("MIDI bytes must be integers from 0 to 255")
    if data[0] != SYSEX_START or data[-1] != SYSEX_END:
        raise ValueError("SysEx must start with 0xF0 and end with 0xF7")
    if any(byte > 0x7F for byte in data[1:-1]):
        raise ValueError("SysEx payload bytes must be 7-bit values")
    return tuple(data)


@dataclass
class McuSurface:
    """State of the virtual surface as last told by the host, plus its handshake."""

    revision: int = 0
    handshake: str = "waiting"  # waiting -> query_sent -> confirmed
    faders: list[int] = field(default_factory=lambda: [0] * FADERS)
    leds: dict[int, int] = field(default_factory=dict)
    rings: list[dict[str, Any]] = field(
        default_factory=lambda: [{"mode": 0, "value": 0, "dot": False} for _ in range(STRIPS)]
    )
    meters: list[int] = field(default_factory=lambda: [0] * STRIPS)
    overload: list[bool] = field(default_factory=lambda: [False] * STRIPS)
    lcd: list[str] = field(default_factory=lambda: [" "] * LCD_SIZE)
    timecode: list[int] = field(default_factory=lambda: [0x20] * 12)
    counters: dict[str, int] = field(
        default_factory=lambda: {"received": 0, "ignored": 0, "sysex_unhandled": 0}
    )
    challenge: tuple[int, ...] = (0x31, 0x25, 0x4B, 0x07)

    def _changed(self) -> None:
        self.revision += 1

    def receive(self, data: list[int] | tuple[int, ...]) -> list[list[int]]:
        """Apply one message from the host. Returns replies the surface must send back."""
        self.counters["received"] += 1
        if not data:
            self.counters["ignored"] += 1
            return []
        if data[0] == SYSEX_START:
            return self._receive_sysex(data)
        status, kind = data[0], data[0] & 0xF0
        channel = status & 0x0F
        if kind in (0x90, 0x80) and len(data) == 3 and channel == 0:
            self.leds[data[1]] = 0 if kind == 0x80 else data[2]
            self._changed()
        elif kind == 0xE0 and len(data) == 3 and channel < FADERS:
            self.faders[channel] = data[1] | (data[2] << 7)
            self._changed()
        elif kind == 0xB0 and len(data) == 3:
            self._receive_control(channel, data[1], data[2])
        elif kind == 0xD0 and len(data) == 2 and data[1] >> 4 < STRIPS:
            strip, level = data[1] >> 4, data[1] & 0x0F
            if level in (0x0E, 0x0F):
                self.overload[strip] = level == 0x0E
            else:
                self.meters[strip] = level
            self._changed()
        else:
            self.counters["ignored"] += 1
        return []

    def _receive_control(self, channel: int, controller: int, value: int) -> None:
        if 0x30 <= controller <= 0x37:
            self.rings[controller - 0x30] = {
                "mode": (value >> 4) & 0x03,
                "value": value & 0x0F,
                "dot": bool(value & 0x40),
            }
        elif 0x40 <= controller <= 0x4B and channel in (0, 15):
            self.timecode[controller - 0x40] = value
        else:
            self.counters["ignored"] += 1
            return
        self._changed()

    def _receive_sysex(self, data: list[int] | tuple[int, ...]) -> list[list[int]]:
        try:
            body = validate_sysex(data)[1:-1]
        except ValueError:
            self.counters["ignored"] += 1
            return []
        if tuple(body[:4]) != HEADER:
            self.counters["ignored"] += 1
            return []
        command, payload = body[4] if len(body) > 4 else None, body[5:]
        if command == CMD_DEVICE_QUERY:
            self.handshake = "query_sent"
            self._changed()
            return [sysex(CMD_HOST_QUERY, [*SERIAL, *self.challenge])]
        if command == CMD_HOST_REPLY and len(payload) == 11 and bytes(payload[:7]) == SERIAL:
            # The response code is not verified: hosts are known to accept any confirmation,
            # and this virtual surface has no security reason to refuse a host.
            self.handshake = "confirmed"
            self._changed()
            return [sysex(CMD_HOST_CONFIRM, SERIAL)]
        if command == CMD_LCD and payload:
            offset = payload[0]
            text = bytes(payload[1:]).decode("ascii", "replace")
            for i, char in enumerate(text):
                if offset + i < LCD_SIZE:
                    self.lcd[offset + i] = char
            self._changed()
            return []
        if command == CMD_RESET:
            self.reset()
            return []
        self.counters["sysex_unhandled"] += 1
        return []

    def reset(self) -> None:
        keep = (self.handshake, self.revision, self.counters)
        fresh = McuSurface()
        self.__dict__.update(fresh.__dict__)
        self.handshake, self.revision, self.counters = keep
        self._changed()

    def display(self) -> dict[str, Any]:
        upper, lower = "".join(self.lcd[:LCD_COLUMNS]), "".join(self.lcd[LCD_COLUMNS:])
        cells = lambda line: [line[i * 7 : i * 7 + 6].rstrip() for i in range(STRIPS)]  # noqa: E731
        return {
            "upper": upper.rstrip(),
            "lower": lower.rstrip(),
            "strip_upper": cells(upper),
            "strip_lower": cells(lower),
        }

    def timecode_text(self) -> str:
        # Digit 0 (CC 0x40) is the rightmost one; bit 6 adds a dot after the character.
        out = []
        for value in reversed(self.timecode):
            code = value & 0x3F
            char = chr(code + 0x40 if code < 0x20 else code)
            out.append(char + ("." if value & 0x40 else ""))
        return "".join(out).strip()

    def snapshot(self) -> dict[str, Any]:
        lit = {
            BUTTON_NAMES.get(note, f"note_{note}"): led_state(vel)
            for note, vel in sorted(self.leds.items())
            if vel
        }
        return {
            "revision": self.revision,
            "handshake": self.handshake,
            "faders": [round(v / FADER_MAX, 4) for v in self.faders],
            "leds": lit,
            "rings": [dict(r) for r in self.rings],
            "meters": list(self.meters),
            "overload": list(self.overload),
            "display": self.display(),
            "timecode": self.timecode_text(),
            "counters": dict(self.counters),
        }
