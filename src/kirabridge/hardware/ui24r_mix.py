"""Ui24R input and output mixing controls."""

import math
from collections.abc import Iterable, Mapping
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from kirabridge.hardware.registry import HardwareObservation, HardwareWriteOperation
from kirabridge.hardware.ui24r_protocol import (
    StateWatch,
    WireValue,
    apply_settings,
    observe_direct,
    websocket_uri,
)

InputChannel = Annotated[int, Field(strict=True, ge=1, le=24)]
ObservationTimeout = Annotated[float, Field(gt=0, allow_inf_nan=False)]
UnitValue = Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)]
DelayMs = Annotated[float, Field(strict=True, ge=0, le=500, allow_inf_nan=False)]

_INPUT_FIELDS = {
    "mix": "fader_normalized",
    "mute": "mute",
    "pan": "pan",
    "solo": "solo",
    "stereoIndex": "stereo_index",
    "src": "patch_source",
}
_MAIN_FIELDS = {
    "mix": "fader_normalized",
    "pan": "pan",
    "dim": "dim",
    "delayL": "left_delay_ms",
    "delayR": "right_delay_ms",
    "l.invert": "left_inverted",
    "r.invert": "right_inverted",
    "safe": "recall_safe",
}
_SOLO_FIELDS = {
    "settings.soloMode": "routing",
    "settings.solotype": "type",
    "settings.multiplesolo": "multiple",
    "var.hpaux": "headphone_source",
    "settings.hpswap": "headphone_swap",
    "settings.solovol": "level",
}
_BOOLEAN_FIELDS = {
    "mute",
    "solo",
    "dim",
    "multiple",
    "recall_safe",
    "left_inverted",
    "right_inverted",
    "headphone_swap",
}


class MixOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timeout: ObservationTimeout = 5.0


class SetPanOptions(MixOptions):
    channel: InputChannel
    pan: UnitValue


class SetSoloOptions(MixOptions):
    channel: InputChannel
    solo: StrictBool
    include_stereo_partner: StrictBool = False


class SetMainOptions(MixOptions):
    level: UnitValue | None = None
    pan: UnitValue | None = None
    dim: StrictBool | None = None
    left_delay_ms: DelayMs | None = None
    right_delay_ms: DelayMs | None = None
    left_inverted: StrictBool | None = None
    right_inverted: StrictBool | None = None
    recall_safe: StrictBool | None = None

    @model_validator(mode="after")
    def require_setting(self):
        if all(value is None for value in self.model_dump(exclude={"timeout"}).values()):
            raise ValueError("Provide at least one main mix setting")
        return self


class SetSoloMonitorOptions(MixOptions):
    routing: Literal["headphones", "main"] | None = None
    monitor_type: Literal["afl", "pfl"] | None = None
    multiple: StrictBool | None = None
    headphone_source: Literal["main_solo", "aux"] | None = None
    headphone_swap: StrictBool | None = None
    level: UnitValue | None = None

    @model_validator(mode="after")
    def require_setting(self):
        if all(value is None for value in self.model_dump(exclude={"timeout"}).values()):
            raise ValueError("Provide at least one solo monitoring setting")
        return self


def _pan_wire(value: float) -> float:
    return math.floor(value * 1000 + 0.5) / 1000


def stereo_partner(state: StateWatch, stem: str, index: int, count: int) -> int | None:
    side = state.values.get(f"{stem}.{index}.stereoIndex")
    if side == -1:
        return None
    if side not in (0, 1):
        raise ValueError("invalid_stereo_topology")
    partner = index + (1 if side == 0 else -1)
    if not 0 <= partner < count:
        raise ValueError("invalid_stereo_topology")
    if state.values.get(f"{stem}.{partner}.stereoIndex") != 1 - side:
        raise ValueError("invalid_stereo_topology")
    return partner


def adjacent_keys(stem: str, index: int, count: int, fields: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(
        f"{stem}.{neighbor}.{field}"
        for neighbor in (index - 1, index + 1)
        if 0 <= neighbor < count
        for field in fields
    )


async def read_mix(
    target: str,
    channels: tuple[int, ...],
    timeout: float,
    *,
    meters: bool,
    mix_state: bool,
    sections: Mapping[str, Iterable[str]],
) -> HardwareObservation:
    input_fields = _INPUT_FIELDS if mix_state else {"mix": "fader_normalized", "mute": "mute"}
    input_keys = {
        channel: {f"i.{channel - 1}.{key}": name for key, name in input_fields.items()}
        for channel in channels
    }
    main_keys = {f"m.{key}": name for key, name in _MAIN_FIELDS.items()} if mix_state else {}
    solo_keys = _SOLO_FIELDS if mix_state else {}
    keys = {
        *main_keys,
        *solo_keys,
        *(key for row in input_keys.values() for key in row),
        *(key for section in sections.values() for key in section),
    }
    state = StateWatch(keys, meters=meters)

    def decode(name: str, raw: WireValue | None) -> WireValue | None:
        if name == "patch_source":
            return raw if isinstance(raw, str) else None
        if not isinstance(raw, (int, float)):
            return None
        if name in _BOOLEAN_FIELDS:
            return bool(raw) if raw in (0, 1) else None
        if name in ("left_delay_ms", "right_delay_ms"):
            return raw * 1000 if 0 <= raw <= 0.5 else None
        if name in ("pan", "fader_normalized", "level"):
            return raw if 0 <= raw <= 1 else None
        if name == "stereo_index":
            return int(raw) if raw in (-1, 0, 1) else None
        return raw

    typed = {
        **main_keys,
        **solo_keys,
        **{k: v for row in input_keys.values() for k, v in row.items()},
    }
    reason = await observe_direct(
        websocket_uri(target),
        state,
        timeout,
        lambda readback: all(
            decode(name, readback.values[key]) is not None for key, name in typed.items()
        ),
    )
    confirmed = state.status in ("ready", "waiting_for_state") and reason != "connection_error"

    def fields(mapping: dict[str, str]) -> dict[str, WireValue | None]:
        return {
            name: decode(name, state.values.get(key)) if confirmed else None
            for key, name in mapping.items()
        }

    data: dict = {
        "end_reason": reason,
        "source": "websocket_inbound",
        "observed_identity": {key: state.identity.get(key) for key in ("model", "firmware")},
        "channels": {str(channel): fields(mapping) for channel, mapping in input_keys.items()},
    }
    if mix_state:
        data["main"] = fields(main_keys)
        data["solo_monitor"] = fields(solo_keys)
    if sections:
        data["sections"] = {
            section: {key: state.values.get(key) if confirmed else None for key in section_keys}
            for section, section_keys in sections.items()
        }
    if meters:
        data["meters"] = None
        if confirmed and state.meters is not None:
            data["meters"] = {
                **state.meters,
                "input": {str(channel): state.meters["input"][channel - 1] for channel in channels},
                "main": dict(zip(("left", "right"), state.meters["main"], strict=True)),
            }
    status = "disconnected" if reason == "connection_error" else state.status
    if status == "ready" and reason != "ready":
        status = "waiting_for_state"
    return HardwareObservation(status, data)


async def set_pan(target: str, config: SetPanOptions) -> HardwareObservation:
    return await apply_settings(
        target, config.timeout, {f"i.{config.channel - 1}.pan": _pan_wire(config.pan)}
    )


async def set_solo(target: str, config: SetSoloOptions) -> HardwareObservation:
    index = config.channel - 1
    requested = {f"i.{index}.solo": config.solo}
    topology_key = f"i.{index}.stereoIndex"
    neighbors = adjacent_keys("i", index, 24, ("stereoIndex", "solo"))

    def plan(state: StateWatch) -> dict[str, WireValue] | str:
        if not config.include_stereo_partner:
            if state.values[topology_key] == -1:
                return requested
            return "stereo_linked"
        try:
            partner = stereo_partner(state, "i", index, 24)
        except ValueError as exc:
            return str(exc)
        if partner is None:
            return requested
        return {**requested, f"i.{partner}.solo": config.solo}

    return await apply_settings(
        target,
        config.timeout,
        requested,
        required=(topology_key, *(neighbors if config.include_stereo_partner else ())),
        plan=plan,
    )


async def set_main(target: str, config: SetMainOptions) -> HardwareObservation:
    values = {
        "m.mix": config.level,
        "m.pan": _pan_wire(config.pan) if config.pan is not None else None,
        "m.dim": config.dim,
        "m.delayL": config.left_delay_ms / 1000 if config.left_delay_ms is not None else None,
        "m.delayR": config.right_delay_ms / 1000 if config.right_delay_ms is not None else None,
        "m.l.invert": config.left_inverted,
        "m.r.invert": config.right_inverted,
        "m.safe": config.recall_safe,
    }
    return await apply_settings(
        target, config.timeout, {key: value for key, value in values.items() if value is not None}
    )


async def set_solo_monitor(target: str, config: SetSoloMonitorOptions) -> HardwareObservation:
    values = {
        "settings.soloMode": config.routing == "main" if config.routing is not None else None,
        "settings.solotype": (
            config.monitor_type == "pfl" if config.monitor_type is not None else None
        ),
        "settings.multiplesolo": config.multiple,
        "var.hpaux": (
            config.headphone_source == "aux" if config.headphone_source is not None else None
        ),
        "settings.hpswap": config.headphone_swap,
        "settings.solovol": config.level,
    }
    return await apply_settings(
        target, config.timeout, {key: value for key, value in values.items() if value is not None}
    )


MIX_OPERATIONS = (
    HardwareWriteOperation("mixer.input.pan.set", "Set input pan", SetPanOptions, set_pan),
    HardwareWriteOperation("mixer.input.solo.set", "Set input solo", SetSoloOptions, set_solo),
    HardwareWriteOperation(
        "mixer.main.set",
        "Set main fader, pan, dim, delay, polarity or safe",
        SetMainOptions,
        set_main,
    ),
    HardwareWriteOperation(
        "mixer.solo_monitor.set",
        "Set Solo and headphone routing",
        SetSoloMonitorOptions,
        set_solo_monitor,
    ),
)
