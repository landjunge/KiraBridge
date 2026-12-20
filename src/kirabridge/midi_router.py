"""Rule-based MIDI router: pure message transformation, no ports and no threads.

A rule connects one exact input port name to one exact output port name and may filter
by message kind, channel, note range or controller number, force a channel, and
transpose notes. The runtime in `midi_runtime` owns the ports; this module only decides
what to forward, so every decision is testable without a MIDI backend.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from kirabridge.mcu import is_sysex, validate_sysex

KINDS = ("note", "poly_pressure", "cc", "program", "pressure", "pitch_bend", "sysex")
DEFAULT_KINDS = KINDS[:-1]  # SysEx is forwarded only when a rule asks for it explicitly
_KIND_BY_STATUS = {
    0x80: "note",
    0x90: "note",
    0xA0: "poly_pressure",
    0xB0: "cc",
    0xC0: "program",
    0xD0: "pressure",
    0xE0: "pitch_bend",
}
RULE_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,47}$")


@dataclass(frozen=True, slots=True)
class RouteRule:
    id: str
    source: str
    target: str
    enabled: bool = True
    kinds: tuple[str, ...] = DEFAULT_KINDS
    channels: tuple[int, ...] = ()  # 1-16; empty means every channel
    to_channel: int | None = None  # 1-16: rewrite the channel of forwarded messages
    transpose: int = 0  # semitones, notes only
    note_low: int = 0
    note_high: int = 127
    cc_numbers: tuple[int, ...] = ()  # empty means every controller

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not RULE_ID.match(self.id):
            raise ValueError("Route id must be 1-48 chars of a-z, 0-9, '.', '_' or '-'")
        for label, value in (("source", self.source), ("target", self.target)):
            if not isinstance(value, str) or not 0 < len(value) <= 256:
                raise ValueError(f"Route {label} must be an exact MIDI port name")
        if self.source == self.target:
            raise ValueError("Route source and target must be different ports")
        if not isinstance(self.enabled, bool):
            raise ValueError("Route enabled must be true or false")
        if not self.kinds or any(kind not in KINDS for kind in self.kinds):
            raise ValueError(f"Route kinds must be a non-empty subset of {list(KINDS)}")
        if any(type(c) is not int or not 1 <= c <= 16 for c in self.channels):
            raise ValueError("Route channels must be integers from 1 to 16")
        if self.to_channel is not None and (
            type(self.to_channel) is not int or not 1 <= self.to_channel <= 16
        ):
            raise ValueError("Route to_channel must be an integer from 1 to 16")
        if type(self.transpose) is not int or not -48 <= self.transpose <= 48:
            raise ValueError("Route transpose must be an integer from -48 to 48")
        if not (
            type(self.note_low) is int
            and type(self.note_high) is int
            and 0 <= self.note_low <= self.note_high <= 127
        ):
            raise ValueError("Route note range must satisfy 0 <= low <= high <= 127")
        if any(type(c) is not int or not 0 <= c <= 127 for c in self.cc_numbers):
            raise ValueError("Route cc_numbers must be integers from 0 to 127")

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> RouteRule:
        if not isinstance(value, dict):
            raise ValueError("Route must be an object")
        unknown = set(value) - {f for f in cls.__dataclass_fields__}
        if unknown:
            raise ValueError(f"Unknown route fields: {sorted(unknown)}")
        fixed = dict(value)
        for key in ("kinds", "channels", "cc_numbers"):
            if key in fixed:
                if not isinstance(fixed[key], (list, tuple)):
                    raise ValueError(f"Route {key} must be a list")
                fixed[key] = tuple(fixed[key])
        return cls(**fixed)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        for key in ("kinds", "channels", "cc_numbers"):
            data[key] = list(data[key])
        return data

    def apply(self, data: list[int] | tuple[int, ...]) -> list[int] | None:
        """Return the message to forward, or None when this rule filters it out."""
        if not self.enabled or not data:
            return None
        if is_sysex(data):
            if "sysex" not in self.kinds:
                return None
            try:
                return list(validate_sysex(data))
            except ValueError:
                return None
        status = data[0]
        kind = _KIND_BY_STATUS.get(status & 0xF0)
        if kind is None or kind not in self.kinds:
            return None
        if len(data) != (2 if kind in ("program", "pressure") else 3):
            return None
        channel = (status & 0x0F) + 1
        if self.channels and channel not in self.channels:
            return None
        out = list(data)
        if kind == "note":
            note = out[1] + self.transpose
            if not self.note_low <= out[1] <= self.note_high or not 0 <= note <= 127:
                return None
            out[1] = note
        elif kind == "cc" and self.cc_numbers and out[1] not in self.cc_numbers:
            return None
        if self.to_channel is not None:
            out[0] = (status & 0xF0) | (self.to_channel - 1)
        return out


@dataclass
class RouteStats:
    forwarded: int = 0
    filtered: int = 0
    errors: int = 0
    last_error: str | None = None


@dataclass
class MidiRouter:
    """The rule set and its per-rule counters; the runtime applies the rules."""

    rules: dict[str, RouteRule] = field(default_factory=dict)
    stats: dict[str, RouteStats] = field(default_factory=dict)

    def set(self, rule: RouteRule) -> None:
        self.rules[rule.id] = rule
        self.stats.setdefault(rule.id, RouteStats())

    def remove(self, rule_id: str) -> bool:
        self.stats.pop(rule_id, None)
        return self.rules.pop(rule_id, None) is not None

    def describe(self) -> list[dict[str, Any]]:
        return [
            {**rule.to_dict(), "stats": asdict(self.stats.get(rule.id, RouteStats()))}
            for rule in self.rules.values()
        ]
