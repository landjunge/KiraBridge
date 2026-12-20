"""Task-facing MIDI operation contracts, kept separate from the native adapter."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from kirabridge.bridge_core.models import EmptyInput, Input
from kirabridge.coremidi import MidiSystem
from kirabridge.mcu import BUTTONS
from kirabridge.midi_automation import MAX_FADER, Curve, FaderRun
from kirabridge.midi_mcu_bank import MAX_BLOCKS, MCU_PORT_NAME
from kirabridge.midi_router import DEFAULT_KINDS, RouteRule
from kirabridge.midi_runtime import MidiRuntime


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


class MidiRouteEnableInput(Input):
    id: str = Field(min_length=1, max_length=48)
    enabled: bool


class MidiMcuControlInput(Input):
    action: Literal["start", "stop"]
    name: str = Field(default=MCU_PORT_NAME, min_length=1, max_length=64)
    blocks: int = Field(default=1, ge=1, le=MAX_BLOCKS)


class MidiMcuActInput(Input):
    """One gesture on the virtual surface, sent to the host (for example Logic Pro)."""

    action: Literal["button", "fader", "vpot", "jog"]
    name: str | None = Field(default=None, max_length=32)
    fader: int | None = Field(default=None, ge=0, le=MAX_FADER)
    block: int | None = Field(default=None, ge=0, le=MAX_BLOCKS - 1)
    position: float | None = Field(default=None, ge=0.0, le=1.0)
    delta: int | None = Field(default=None, ge=-63, le=63)

    @model_validator(mode="after")
    def required_for_action(self):
        need = {
            "button": ("name",),
            "fader": ("fader", "position"),
            "vpot": ("fader", "delta"),
            "jog": ("delta",),
        }[self.action]
        allowed = set(need) | ({"block"} if self.action == "button" else set())
        for field in ("name", "fader", "block", "position", "delta"):
            present = getattr(self, field) is not None
            if present and field not in allowed:
                raise ValueError(f"MCU action {self.action!r} does not take {field!r}")
            if field in need and not present:
                raise ValueError(f"MCU action {self.action!r} needs {list(need)}")
        if self.action == "button" and self.name not in BUTTONS:
            raise ValueError(f"Unknown MCU button {self.name!r}")
        if self.action == "vpot" and self.fader == MAX_FADER:
            raise ValueError("The master fader has no V-Pot")
        if self.action in {"vpot", "jog"} and self.delta == 0:
            raise ValueError("MCU encoder delta must not be 0")
        return self


class MidiKeySetInput(Input):
    id: str = Field(min_length=1, max_length=48)
    kind: Literal["mcu", "learn"]
    label: str = Field(default="", max_length=80)
    button: str | None = Field(default=None, max_length=32)

    @model_validator(mode="after")
    def valid_binding(self):
        from kirabridge.midi_keys import KeyBinding

        KeyBinding(self.id, self.kind, self.label, self.button, 0 if self.kind == "learn" else None)
        return self


class MidiKeyIdInput(Input):
    id: str = Field(min_length=1, max_length=48)


class MidiCurveSetInput(Input):
    name: str = Field(min_length=1, max_length=48)
    points: list[list[int | float]] = Field(min_length=2, max_length=2000)
    interpolation: Literal["linear", "step"] = "linear"

    def curve(self) -> Curve:
        return Curve.from_dict(
            {"name": self.name, "points": self.points, "interpolation": self.interpolation}
        )

    @model_validator(mode="after")
    def valid_curve(self):
        self.curve()
        return self


class MidiCurveRemoveInput(Input):
    name: str = Field(min_length=1, max_length=48)


class MidiFaderRunInput(Input):
    fader: int = Field(ge=0, le=MAX_FADER)
    curve: str = Field(min_length=1, max_length=48)
    offset_ms: int = Field(default=0, ge=0, le=3_600_000)


class MidiAutomationPlayInput(Input):
    runs: list[MidiFaderRunInput] = Field(min_length=1, max_length=MAX_FADER + 1)
    rate_hz: int = Field(default=50, ge=1, le=100)
    touch: bool = True

    def fader_runs(self) -> list[FaderRun]:
        return [FaderRun(r.fader, r.curve, r.offset_ms) for r in self.runs]

    @model_validator(mode="after")
    def distinct_faders(self):
        if len({r.fader for r in self.runs}) != len(self.runs):
            raise ValueError("A fader can appear only once per pass")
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

    async def router_enable(self, args, running):
        await running(
            {"evidence_type": "midi_router_enable", "route": args.id, "enabled": args.enabled}
        )
        return await asyncio.to_thread(self.runtime.enable_rule, args.id, args.enabled)

    async def mcu_control(self, args, running):
        await running(
            {"evidence_type": "midi_mcu_control", "action": args.action, "blocks": args.blocks}
        )
        if args.action == "start":
            return await asyncio.to_thread(self.runtime.mcu_start, args.name, args.blocks)
        return await asyncio.to_thread(self.runtime.mcu_stop)

    async def mcu_act(self, args, running):
        await running(
            {
                "evidence_type": "midi_mcu_act_attempt",
                "action": args.action,
                "automatic_retry": False,
            }
        )
        values = {k: getattr(args, k) for k in ("name", "fader", "block", "position", "delta")}
        return await asyncio.to_thread(
            self.runtime.mcu_act, args.action, **{k: v for k, v in values.items() if v is not None}
        )

    def key_status(self) -> dict[str, Any]:
        return self.runtime.key_status()

    def automation_status(self) -> dict[str, Any]:
        return self.runtime.automation_status()

    async def key_set(self, args, running):
        await running({"evidence_type": "midi_key_set", "key": args.id})
        return await asyncio.to_thread(
            self.runtime.key_set, args.id, args.kind, args.label, args.button
        )

    async def key_remove(self, args, running):
        await running({"evidence_type": "midi_key_remove", "key": args.id})
        return await asyncio.to_thread(self.runtime.key_remove, args.id)

    async def key_press(self, args, running):
        await running(
            {"evidence_type": "midi_key_press_attempt", "key": args.id, "automatic_retry": False}
        )
        return await asyncio.to_thread(self.runtime.key_press, args.id)

    async def curve_set(self, args, running):
        await running({"evidence_type": "midi_curve_set", "curve": args.name})
        return await asyncio.to_thread(self.runtime.curve_set, args.curve())

    async def curve_remove(self, args, running):
        await running({"evidence_type": "midi_curve_remove", "curve": args.name})
        return await asyncio.to_thread(self.runtime.curve_remove, args.name)

    async def automation_play(self, args, running):
        await running(
            {
                "evidence_type": "midi_automation_play_attempt",
                "runs": [r.model_dump() for r in args.runs],
                "touch": args.touch,
                "automatic_retry": False,
            }
        )
        return await asyncio.to_thread(
            self.runtime.automation_play, args.fader_runs(), rate_hz=args.rate_hz, touch=args.touch
        )

    async def automation_stop(self, running):
        await running({"evidence_type": "midi_automation_stop"})
        return await asyncio.to_thread(self.runtime.automation_stop)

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
    "midi.router.enable": MidiRouteEnableInput,
    "midi.mcu.status": EmptyInput,
    "midi.mcu.control": MidiMcuControlInput,
    "midi.mcu.act": MidiMcuActInput,
    "midi.key.status": EmptyInput,
    "midi.key.set": MidiKeySetInput,
    "midi.key.remove": MidiKeyIdInput,
    "midi.key.press": MidiKeyIdInput,
    "midi.automation.status": EmptyInput,
    "midi.automation.curve_set": MidiCurveSetInput,
    "midi.automation.curve_remove": MidiCurveRemoveInput,
    "midi.automation.play": MidiAutomationPlayInput,
    "midi.automation.stop": EmptyInput,
}
