"""Freely assignable virtual keys.

A key either triggers an MCU function directly (`mcu`, for example `save`) or carries its
own MIDI message (`learn`) that Logic Pro can bind with *Learn New Assignment* in the Key
Commands window. A learn key owns one note on channel 16 of the separate keys port, so
learned keys never collide with MCU notes. A key sends a trigger; it never answers dialogs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from kirabridge.mcu import BUTTONS

KEY_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,47}$")
LEARN_CHANNEL = 15  # MIDI channel 16
KINDS = ("mcu", "learn")


@dataclass(frozen=True, slots=True)
class KeyBinding:
    id: str
    kind: str
    label: str = ""
    button: str | None = None  # kind "mcu": an MCU button name
    note: int | None = None  # kind "learn": the note Logic learns, on channel 16

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not KEY_ID.match(self.id):
            raise ValueError("Key id must be 1-48 chars of a-z, 0-9, '.', '_' or '-'")
        if self.kind not in KINDS:
            raise ValueError(f"Key kind must be one of {list(KINDS)}")
        if not isinstance(self.label, str) or len(self.label) > 80:
            raise ValueError("Key label must be text of at most 80 characters")
        if self.kind == "mcu":
            if self.button not in BUTTONS or self.note is not None:
                raise ValueError("An mcu key needs exactly a known MCU button name")
        elif self.button is not None or type(self.note) is not int or not 0 <= self.note <= 127:
            raise ValueError("A learn key needs exactly a note from 0 to 127")

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> KeyBinding:
        if not isinstance(value, dict) or set(value) - set(cls.__dataclass_fields__):
            raise ValueError("Key must be an object with known fields")
        return cls(**value)

    def to_dict(self) -> dict[str, Any]:
        return {f: getattr(self, f) for f in self.__dataclass_fields__}

    def messages(self, pressed: bool) -> tuple[str, list[int]]:
        """`(port, message)` where port is `mcu` (first MCU block) or `keys` (learn port)."""
        if self.kind == "mcu":
            return "mcu", [0x90, BUTTONS[self.button], 0x7F if pressed else 0x00]
        return "keys", [0x90 | LEARN_CHANNEL, self.note, 0x7F if pressed else 0x00]


class KeyMap:
    def __init__(self) -> None:
        self.keys: dict[str, KeyBinding] = {}

    def set(
        self, key_id: str, kind: str, *, label: str = "", button: str | None = None
    ) -> KeyBinding:
        """Create or replace a key. A learn key keeps its note, so Logic's assignment stays."""
        previous = self.keys.get(key_id)
        note = None
        if kind == "learn":
            if previous is not None and previous.kind == "learn":
                note = previous.note
            else:
                taken = {k.note for k in self.keys.values() if k.kind == "learn"}
                free = [n for n in range(128) if n not in taken]
                if not free:
                    raise ValueError("All 128 learn notes are in use")
                note = free[0]
        binding = KeyBinding(key_id, kind, label, button, note)
        self.keys[key_id] = binding
        return binding

    def load(self, binding: KeyBinding) -> None:
        taken = {k.note for k in self.keys.values() if k.kind == "learn" and k.id != binding.id}
        if binding.kind == "learn" and binding.note in taken:
            raise ValueError("Two learn keys must not share a note")
        self.keys[binding.id] = binding

    def remove(self, key_id: str) -> bool:
        return self.keys.pop(key_id, None) is not None

    def describe(self) -> list[dict[str, Any]]:
        return [binding.to_dict() for binding in self.keys.values()]
