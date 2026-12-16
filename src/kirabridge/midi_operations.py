"""Task-facing MIDI operation contracts, kept separate from the native adapter."""

from __future__ import annotations

import asyncio
from typing import Any

from pydantic import Field, field_validator

from kirabridge.bridge_core.models import EmptyInput, Input
from kirabridge.coremidi import MidiSystem


class MidiSendInput(Input):
    port_index: int = Field(ge=0, le=1024)
    port_name: str = Field(min_length=1, max_length=256)
    data: list[int] = Field(min_length=2, max_length=3)

    @field_validator("data")
    @classmethod
    def valid_channel_message(cls, data):
        from kirabridge.coremidi import validate_message

        return list(validate_message(data).data)


class MidiOperations:
    """Bridge execution adapter; it reports send completion, never device effect."""

    def __init__(self, system: MidiSystem | None = None):
        self.system = system
        self.lock = asyncio.Lock()

    def _system(self) -> MidiSystem:
        if self.system is None:
            self.system = MidiSystem()
        return self.system

    def ports(self) -> list[dict[str, Any]]:
        return self._system().ports()

    async def send(self, task, args, running):
        async with self.lock:
            await running(
                {
                    "evidence_type": "midi_send_attempt",
                    "port_index": args.port_index,
                    "port_name": args.port_name,
                    "message": args.data,
                    "automatic_retry": False,
                }
            )
            return await asyncio.to_thread(
                self._system().send, args.port_index, args.port_name, args.data
            )


MIDI_INPUTS = {"midi.ports": EmptyInput, "midi.send": MidiSendInput}
