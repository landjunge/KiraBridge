"""Task-facing MIDI operation contracts, kept separate from the native adapter."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from kirabridge.bridge_core.models import EmptyInput, Input
from kirabridge.coremidi import MidiSystem
from kirabridge.mcu import BUTTONS, FADERS, STRIPS
from kirabridge.midi_router import DEFAULT_KINDS, RouteRule
from kirabridge.midi_runtime import MCU_PORT_NAME, MidiRuntime


class MidiSendInput(Input):
    port_index: int = Field(ge=0, le=1024)
    port_name: str = Field(min_length=1, max_length=256)
    data: list[int] = Field(min_length=2, max_length=3)

    @field_validator("data")
    @classmethod
    def valid_channel_message(cls, data):
        from kirabridge.coremidi import validate_message

        return list(validate_message(data).data)


class MidiRouteSetInput(Input):
    """Create or replace one route. Every field is validated by `RouteRule`."""

    id: str = Field(min_length=1, max_length=48)
    source: str = Field(min_length=1, max_length=256)
    target: str = Field(min_length=1, max_length=256)
    enabled: bool = True
    kinds: list[str] = Field(default_factory=lambda: list(DEFAULT_KINDS), max_length=7)
    channels: list[int] = Field(default_factory=list, max_length=16)
    to_channel: int | None = None
    transpose: int = 0
    note_low: int = 0
    note_high: int = 127
    cc_numbers: list[int] = Field(default_factory=list, max_length=128)

    def rule(self) -> RouteRule:
        return RouteRule.from_dict(self.model_dump())

    @model_validator(mode="after")
    def valid_rule(self):
        try:
            self.rule()
        except ValueError as exc:
            raise ValueError(str(exc)) from None
        return self


class MidiRouteRemoveInput(Input):
    id: str = Field(min_length=1, max_length=48)


class MidiMcuControlInput(Input):
    action: Literal["start", "stop"]
    name: str = Field(default=MCU_PORT_NAME, min_length=1, max_length=64)


class MidiMcuActInput(Input):
    """One gesture on the virtual surface, sent to the host (for example Logic Pro)."""

    action: Literal["button", "fader", "vpot", "jog"]
    name: str | None = Field(default=None, max_length=32)
    strip: int | None = Field(default=None, ge=0, le=FADERS - 1)
    position: float | None = Field(default=None, ge=0.0, le=1.0)
    delta: int | None = Field(default=None, ge=-63, le=63)

    @model_validator(mode="after")
    def required_for_action(self):
        need = {
            "button": ("name",),
            "fader": ("strip", "position"),
            "vpot": ("strip", "delta"),
            "jog": ("delta",),
        }[self.action]
        for field in ("name", "strip", "position", "delta"):
            present = getattr(self, field) is not None
            if present != (field in need):
                raise ValueError(f"MCU action {self.action!r} takes exactly {list(need)}")
        if self.action == "button" and self.name not in BUTTONS:
            raise ValueError(f"Unknown MCU button {self.name!r}")
        if self.action == "vpot" and self.strip >= STRIPS:
            raise ValueError("MCU V-Pot strip must be 0-7")
        if self.action in {"vpot", "jog"} and self.delta == 0:
            raise ValueError("MCU encoder delta must not be 0")
        return self


class MidiOperations:
    """Bridge execution adapter; it reports send completion, never device effect."""

    def __init__(self, system: MidiSystem | None = None, state_dir: Path | None = None):
        self.system = system
        self.lock = asyncio.Lock()
        self.runtime = MidiRuntime(
            self._system, None if state_dir is None else Path(state_dir) / "runtime.json"
        )

    def _system(self) -> MidiSystem:
        if self.system is None:
            self.system = MidiSystem()
        return self.system

    def ports(self) -> list[dict[str, Any]]:
        return self._system().ports()

    async def start(self) -> None:
        """Restore saved routes and the MCU surface. Problems are reported in status."""
        await asyncio.to_thread(self.runtime.start)

    async def stop(self) -> None:
        await asyncio.to_thread(self.runtime.stop)

    def router_status(self) -> dict[str, Any]:
        return self.runtime.status()

    def mcu_status(self) -> dict[str, Any]:
        return self.runtime.mcu_status()

    async def router_set(self, args, running):
        await running({"evidence_type": "midi_router_set", "route": args.id})
        return await asyncio.to_thread(self.runtime.set_rule, args.rule())

    async def router_remove(self, args, running):
        await running({"evidence_type": "midi_router_remove", "route": args.id})
        return await asyncio.to_thread(self.runtime.remove_rule, args.id)

    async def router_rescan(self, running):
        await running({"evidence_type": "midi_router_rescan"})
        return await asyncio.to_thread(self.runtime.rescan)

    async def mcu_control(self, args, running):
        await running({"evidence_type": "midi_mcu_control", "action": args.action})
        if args.action == "start":
            return await asyncio.to_thread(self.runtime.mcu_start, args.name)
        return await asyncio.to_thread(self.runtime.mcu_stop)

    async def mcu_act(self, args, running):
        await running(
            {
                "evidence_type": "midi_mcu_act_attempt",
                "action": args.action,
                "automatic_retry": False,
            }
        )
        values = {k: getattr(args, k) for k in ("name", "strip", "position", "delta")}
        return await asyncio.to_thread(
            self.runtime.mcu_act, args.action, **{k: v for k, v in values.items() if v is not None}
        )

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


MIDI_INPUTS = {
    "midi.ports": EmptyInput,
    "midi.send": MidiSendInput,
    "midi.router.status": EmptyInput,
    "midi.router.set": MidiRouteSetInput,
    "midi.router.remove": MidiRouteRemoveInput,
    "midi.router.rescan": EmptyInput,
    "midi.mcu.status": EmptyInput,
    "midi.mcu.control": MidiMcuControlInput,
    "midi.mcu.act": MidiMcuActInput,
}
