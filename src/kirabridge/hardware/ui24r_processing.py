"""Typed Ui24R stock channel processing and FX operations."""

import asyncio
import math
from collections.abc import Mapping, Sequence
from typing import Annotated, Literal

from pydantic import Field, StrictBool, model_validator

from kirabridge.hardware.registry import HardwareObservation, HardwareWriteOperation
from kirabridge.hardware.ui24r_mix import (
    InputChannel,
    MixOptions,
    UnitValue,
    adjacent_keys,
    stereo_partner,
)
from kirabridge.hardware.ui24r_protocol import (
    CONNECTION_ERRORS,
    StateWatch,
    WireValue,
    apply_settings,
    connection,
    observe,
    observe_direct,
    setting_frame,
    websocket_uri,
    wire_equal,
)

Frequency = Annotated[float, Field(strict=True, ge=20, le=22_050, allow_inf_nan=False)]
Threshold = Annotated[float, Field(strict=True, ge=-90, le=6, allow_inf_nan=False)]
Ratio = Annotated[float, Field(strict=True, ge=1, le=60, allow_inf_nan=False)] | Literal["limiter"]
Attack = Annotated[float, Field(strict=True, ge=1, le=400, allow_inf_nan=False)]
FxSlot = Annotated[int, Field(strict=True, ge=1, le=4)]
FxType = Literal["reverb", "delay", "chorus", "room"]
FxSendSource = Literal["input", "line", "player", "subgroup"]
AfsBus = Literal["main"] | Annotated[int, Field(strict=True, ge=1, le=10)]

# Physical conversions and slot rules follow the stock 3.3 UI. The FX names and
# values describe engine parameters, independent of sends and return faders.
_EQ_BAND_FIELDS = ("freq", "q", "gain")
_EQ_FILTER_FIELDS = ("freq", "slope")
_DYNAMICS_FIELDS = ("threshold", "ratio", "attack", "release", "outgain", "softknee", "bypass")
_GATE_FIELDS = ("thresh", "attack", "hold", "release", "depth", "enabled", "bypass")
_DEESSER_FIELDS = ("enabled", "freq", "threshold", "ratio")
_FX_TYPES: dict[FxType, int] = {"reverb": 0, "delay": 1, "chorus": 2, "room": 3}
_FX_SLOTS = (
    frozenset(("reverb",)),
    frozenset(("reverb", "delay")),
    frozenset(("delay", "chorus")),
    frozenset(("room", "delay")),
)
_FX_PARAMETERS = {
    "reverb": frozenset(range(1, 7)),
    "delay": frozenset(range(1, 5)),
    "chorus": frozenset(range(1, 4)),
    "room": frozenset(range(1, 7)),
}
_FX_DEFAULTS = {
    "reverb": (0.5, 0.4, 0.5, 1, 0, 0),
    "delay": (0, 0.5, 0.3, 1, 0, 0),
    "chorus": (0.4, 0.5, 1, 0, 0, 0),
    "room": (0.5, 0.4, 0.5, 1, 0, 0),
}
_FX_PARAM_FIELDS = tuple(f"par{index}" for index in range(1, 7))
_FX_FIELDS = ("fxtype", "bpm", "bypass", "prmod", "prname", *_FX_PARAM_FIELDS)
_FX_SEND_SOURCES: dict[FxSendSource, tuple[str, int]] = {
    "input": ("i", 24),
    "line": ("l", 2),
    "player": ("p", 2),
    "subgroup": ("s", 6),
}
_FX_SEND_FIELDS = ("value", "mute", "post")
_FX_RETURN_FIELDS = ("mix", "mute", "solo", "pan", "mgmask", "forceunmute", "vca")
# Single Solo in the main mixer strip clears other non-VCA strips.
_SOLO_KEYS = tuple(
    f"{stem}.{index}.solo"
    for stem, count in (*_FX_SEND_SOURCES.values(), ("a", 10), ("f", 4))
    for index in range(count)
)
_VCA_MUTE_KEYS = tuple(
    f"v.{index}.{field}" for index in range(6) for field in ("mute", "forceunmute", "mgmask")
)
_MUTE_ALL_MASK = 1 << 23
_MUTE_FX_MASK = 1 << 22
_AFS_FIELDS = ("enabled", "sensitivity", "logic", "fmode")


class _InputProcessingOptions(MixOptions):
    channel: InputChannel


class _InputPatchOptions(_InputProcessingOptions):
    @model_validator(mode="after")
    def require_setting(self):
        if not self.model_dump(exclude={"channel", "timeout"}, exclude_none=True):
            raise ValueError("Provide at least one processing setting")
        return self


class SetEqBandOptions(_InputProcessingOptions):
    band: Annotated[int, Field(strict=True, ge=1, le=4)]
    frequency_hz: Frequency | None = None
    q: Annotated[float, Field(strict=True, ge=0.05, le=15, allow_inf_nan=False)] | None = None
    gain_db: Annotated[float, Field(strict=True, ge=-20, le=20, allow_inf_nan=False)] | None = None

    @model_validator(mode="after")
    def require_setting(self):
        if self.frequency_hz is self.q is self.gain_db is None:
            raise ValueError("Provide a frequency, Q or gain for the EQ band")
        return self


class SetEqFilterOptions(_InputProcessingOptions):
    filter: Literal["hpf", "lpf"]
    frequency_hz: Frequency | None = None
    slope_db_per_octave: Literal[12, 24, 36] | None = None

    @model_validator(mode="after")
    def validate_filter_settings(self):
        if self.frequency_hz is self.slope_db_per_octave is None:
            raise ValueError("Provide a frequency or slope for the EQ filter")
        if self.frequency_hz is None:
            return self
        if self.filter == "hpf" and self.frequency_hz > 1000:
            raise ValueError("High-pass frequency must be within 20–1000 Hz (20 disables it)")
        if self.filter == "lpf" and self.frequency_hz < 1000:
            raise ValueError("Low-pass frequency must be within 1000–22050 Hz (22050 disables it)")
        return self


class SetEqBypassOptions(_InputProcessingOptions):
    bypass: StrictBool


class SetDynamicsOptions(_InputPatchOptions):
    threshold_db: Threshold | None = None
    ratio: Ratio | None = None
    attack_ms: Attack | None = None
    release_ms: Annotated[float, Field(strict=True, ge=10, le=2000, allow_inf_nan=False)] | None = (
        None
    )
    makeup_gain_db: (
        Annotated[float, Field(strict=True, ge=-24, le=48, allow_inf_nan=False)] | None
    ) = None
    soft_knee: StrictBool | None = None
    bypass: StrictBool | None = None


class SetGateOptions(_InputPatchOptions):
    threshold_db: Threshold | None = None
    attack_ms: Attack | None = None
    hold_ms: Annotated[float, Field(strict=True, ge=1, le=2000, allow_inf_nan=False)] | None = None
    release_ms: Annotated[float, Field(strict=True, ge=5, le=2000, allow_inf_nan=False)] | None = (
        None
    )
    depth_db: Annotated[float, Field(strict=True, ge=-60, le=0, allow_inf_nan=False)] | None = None
    bypass: StrictBool | None = None


class SetDeesserOptions(_InputPatchOptions):
    enabled: StrictBool | None = None
    frequency_hz: (
        Annotated[float, Field(strict=True, ge=2000, le=15_000, allow_inf_nan=False)] | None
    ) = None
    threshold_db: Threshold | None = None
    ratio: Ratio | None = None


class _FxOptions(MixOptions):
    slot: FxSlot


class SetFxSendOptions(_InputProcessingOptions):
    slot: FxSlot
    source: FxSendSource
    level: UnitValue | None = None
    muted: StrictBool | None = None
    post_fader: StrictBool | None = None

    @model_validator(mode="after")
    def validate_send(self):
        if self.channel > _FX_SEND_SOURCES[self.source][1]:
            raise ValueError(f"Channel is out of range for {self.source}")
        if self.level is self.muted is self.post_fader is None:
            raise ValueError("Provide at least one FX send setting")
        return self


class SetFxReturnOptions(_FxOptions):
    level: UnitValue | None = None
    muted: StrictBool | None = None
    solo: StrictBool | None = None
    pan: UnitValue | None = None

    @model_validator(mode="after")
    def require_setting(self):
        if self.level is self.muted is self.solo is self.pan is None:
            raise ValueError("Provide at least one FX return setting")
        return self


class SetFxParametersOptions(_FxOptions):
    effect: FxType
    par1: UnitValue | None = None
    par2: UnitValue | None = None
    par3: UnitValue | None = None
    par4: UnitValue | None = None
    par5: UnitValue | None = None
    par6: UnitValue | None = None
    bypass: StrictBool | None = None

    @model_validator(mode="after")
    def validate_active_parameters(self):
        if self.effect not in _FX_SLOTS[self.slot - 1]:
            raise ValueError("This effect type is unavailable in the selected slot")
        parameters = self.model_dump(exclude={"slot", "timeout", "effect"}, exclude_none=True)
        if not parameters:
            raise ValueError("Provide at least one FX parameter or bypass setting")
        if any(
            f"par{index}" in parameters
            for index in range(1, 7)
            if index not in _FX_PARAMETERS[self.effect]
        ):
            raise ValueError("Provide only parameters used by the selected effect")
        return self


class SetFxBpmOptions(_FxOptions):
    bpm: Annotated[int, Field(strict=True, ge=20, le=400)]


class SetFxTypeOptions(_FxOptions):
    effect: FxType

    @model_validator(mode="after")
    def validate_slot(self):
        if self.effect not in _FX_SLOTS[self.slot - 1]:
            raise ValueError("This effect type is unavailable in the selected slot")
        return self


class SetAfsGlobalOptions(MixOptions):
    enabled: StrictBool


class SetAfsBusOptions(MixOptions):
    bus: AfsBus
    enabled: StrictBool | None = None
    sensitivity_db: (
        Annotated[float, Field(strict=True, ge=-6, le=6, allow_inf_nan=False)] | None
    ) = None
    mode: Literal["fixed", "live", "lock"] | None = None

    @model_validator(mode="after")
    def require_setting(self):
        if self.enabled is self.sensitivity_db is self.mode is None:
            raise ValueError("Provide an AFS bus setting")
        return self


def processing_state_keys(channels: Sequence[int]) -> tuple[str, ...]:
    """The known processing profile. CLI channel and FX slot numbers are one-based."""
    input_fields = (
        "eq.bypass",
        "eq.prmod",
        "dyn.prmod",
        "gate.prmod",
        *(f"eq.b{band}.{field}" for band in range(1, 5) for field in _EQ_BAND_FIELDS),
        *(f"eq.{band}.{field}" for band in ("hpf", "lpf") for field in _EQ_FILTER_FIELDS),
        *(f"dyn.{field}" for field in _DYNAMICS_FIELDS),
        *(f"gate.{field}" for field in _GATE_FIELDS),
        *(f"deesser.{field}" for field in _DEESSER_FIELDS),
    )
    sends = tuple(f"fx.{slot}.{field}" for slot in range(4) for field in _FX_SEND_FIELDS)
    return (
        *(f"i.{channel - 1}.{field}" for channel in channels for field in input_fields),
        *(f"i.{channel - 1}.{field}" for channel in channels for field in ("stereoIndex", *sends)),
        *(
            f"{stem}.{index}.{field}"
            for source, (stem, count) in _FX_SEND_SOURCES.items()
            if source != "input"
            for index in range(count)
            for field in (sends if source == "subgroup" else ("stereoIndex", *sends))
        ),
        *(
            f"f.{index}.{field}"
            for index in range(4)
            for field in (*_FX_FIELDS, *_FX_RETURN_FIELDS)
        ),
        "mgmask",
        "settings.multiplesolo",
        "afs.enabled",
        *(
            f"{bus}.afs.{field}"
            for bus in ("m", *(f"a.{index}" for index in range(10)))
            for field in (*_AFS_FIELDS, *(f"eq.{index}" for index in range(12)))
        ),
    )


def _frequency(value: float | None) -> float | None:
    return math.log(value / 20) / math.log(1102.5) if value is not None else None


def _quadratic_time(value: float | None, minimum: float, factor: float) -> float | None:
    if value is None:
        return None
    return 1 - math.sqrt(max(0.0, 1 - math.log(value / minimum) / math.log(factor)))


def _ratio(value: float | Literal["limiter"] | None) -> float | None:
    if value is None:
        return None
    return 0.0 if value == "limiter" else 1 / value


def _linear(value: float | None, minimum: float, maximum: float) -> float | None:
    return (value - minimum) / (maximum - minimum) if value is not None else None


async def _apply_channel_settings(
    target: str,
    config: _InputProcessingOptions,
    group: str,
    fields: Mapping[str, WireValue | None],
    *,
    preset_fields: tuple[str, ...] = (),
    source: FxSendSource = "input",
) -> HardwareObservation:
    stem, count = _FX_SEND_SOURCES[source]
    index = config.channel - 1
    values = {f"{group}.{key}": value for key, value in fields.items() if value is not None}
    requested = {f"{stem}.{index}.{key}": value for key, value in values.items()}
    if source == "subgroup":
        # A subgroup is one stereo bus, without linked neighboring subgroups.
        return await apply_settings(target, config.timeout, requested)
    modified_key = f"{group}.prmod"
    mark_modified = any(f"{group}.{key}" in values for key in preset_fields)
    watched = ("stereoIndex", *values, *((modified_key,) if mark_modified else ()))
    required = (
        f"{stem}.{index}.stereoIndex",
        *((f"{stem}.{index}.{modified_key}",) if mark_modified else ()),
        *adjacent_keys(stem, index, count, watched),
    )

    def plan(state: StateWatch) -> dict[str, WireValue] | str:
        try:
            partner = stereo_partner(state, stem, index, count)
        except ValueError as exc:
            return str(exc)
        channels = (index,) if partner is None else (index, partner)
        selected = {
            f"{stem}.{channel}.{key}": value
            for channel in channels
            for key, value in values.items()
        }
        preset_changed = any(
            key in preset_fields
            and not wire_equal(state.values[f"{stem}.{channel}.{group}.{key}"], value)
            for channel in channels
            for key, value in fields.items()
            if value is not None
        )
        if preset_changed:
            selected.update({f"{stem}.{channel}.{modified_key}": 1 for channel in channels})
        return selected

    return await apply_settings(target, config.timeout, requested, required=required, plan=plan)


async def set_eq_band(target: str, config: SetEqBandOptions) -> HardwareObservation:
    band = f"b{config.band}"
    return await _apply_channel_settings(
        target,
        config,
        "eq",
        {
            f"{band}.freq": _frequency(config.frequency_hz),
            f"{band}.q": (
                math.log(config.q / 0.05) / math.log(300) if config.q is not None else None
            ),
            f"{band}.gain": _linear(config.gain_db, -20, 20),
        },
        preset_fields=tuple(f"{band}.{field}" for field in _EQ_BAND_FIELDS),
    )


async def set_eq_filter(target: str, config: SetEqFilterOptions) -> HardwareObservation:
    band = config.filter
    return await _apply_channel_settings(
        target,
        config,
        "eq",
        {
            f"{band}.freq": _frequency(config.frequency_hz),
            f"{band}.slope": (
                (12, 24, 36).index(config.slope_db_per_octave)
                if config.slope_db_per_octave is not None
                else None
            ),
        },
        preset_fields=tuple(f"{band}.{field}" for field in _EQ_FILTER_FIELDS),
    )


async def set_eq_bypass(target: str, config: SetEqBypassOptions) -> HardwareObservation:
    return await _apply_channel_settings(target, config, "eq", {"bypass": config.bypass})


async def set_dynamics(target: str, config: SetDynamicsOptions) -> HardwareObservation:
    return await _apply_channel_settings(
        target,
        config,
        "dyn",
        {
            "threshold": _linear(config.threshold_db, -90, 6),
            "ratio": _ratio(config.ratio),
            "attack": _quadratic_time(config.attack_ms, 1, 400),
            "release": _quadratic_time(config.release_ms, 10, 200),
            "outgain": _linear(config.makeup_gain_db, -24, 48),
            "softknee": config.soft_knee,
            "bypass": config.bypass,
        },
        preset_fields=tuple(field for field in _DYNAMICS_FIELDS if field != "bypass"),
    )


async def set_gate(target: str, config: SetGateOptions) -> HardwareObservation:
    return await _apply_channel_settings(
        target,
        config,
        "gate",
        {
            "thresh": _linear(config.threshold_db, -90, 6),
            "attack": _quadratic_time(config.attack_ms, 1, 400),
            "hold": _quadratic_time(config.hold_ms, 1, 2000),
            "release": _quadratic_time(config.release_ms, 5, 400),
            "depth": _linear(config.depth_db, -60, 0),
            "bypass": config.bypass,
        },
        preset_fields=tuple(field for field in _GATE_FIELDS if field not in ("enabled", "bypass")),
    )


async def set_deesser(target: str, config: SetDeesserOptions) -> HardwareObservation:
    return await _apply_channel_settings(
        target,
        config,
        "deesser",
        {
            "enabled": config.enabled,
            "freq": (
                math.log(config.frequency_hz / 2000) / math.log(7.5)
                if config.frequency_hz is not None
                else None
            ),
            "threshold": _linear(config.threshold_db, -90, 6),
            "ratio": _ratio(config.ratio),
        },
    )


async def set_fx_send(target: str, config: SetFxSendOptions) -> HardwareObservation:
    return await _apply_channel_settings(
        target,
        config,
        f"fx.{config.slot - 1}",
        {"value": config.level, "mute": config.muted, "post": config.post_fader},
        source=config.source,
    )


def _wire_mask(value: WireValue) -> int:
    if not isinstance(value, (int, float)) or not 0 <= value < 2**24 or value != int(value):
        raise ValueError("invalid_mute_group_mask")
    return int(value)


def _fx_return_mute(
    state: StateWatch,
    prefix: str,
    muted: bool,
) -> dict[str, WireValue]:
    values = state.values
    active = _wire_mask(values["mgmask"])
    return_mask = _wire_mask(values[f"{prefix}.mgmask"])
    grouped = bool(active & (return_mask | _MUTE_FX_MASK | _MUTE_ALL_MASK))
    vca = values[f"{prefix}.vca"]
    if vca not in (-1, 0, 1, 2, 3, 4, 5):
        raise ValueError("invalid_fx_vca_assignment")
    if vca != -1 and not grouped:
        group = f"v.{int(vca)}"
        vca_mask = _wire_mask(values[f"{group}.mgmask"])
        if values[f"{group}.mute"] not in (0, 1) or values[f"{group}.forceunmute"] not in (0, 1):
            raise ValueError("invalid_vca_mute_state")
        grouped = not values[f"{group}.forceunmute"] and (
            bool(values[f"{group}.mute"]) or bool(active & (vca_mask | _MUTE_ALL_MASK))
        )
    if grouped:
        # A strip can override a group mute without editing its own mute setting.
        return {f"{prefix}.forceunmute": not muted}
    settings = {f"{prefix}.mute": muted}
    if muted:
        settings[f"{prefix}.forceunmute"] = False
    return settings


async def set_fx_return(target: str, config: SetFxReturnOptions) -> HardwareObservation:
    prefix = f"f.{config.slot - 1}"
    mute_key = f"{prefix}.mute"
    solo_key = f"{prefix}.solo"
    multiple_solo_key = "settings.multiplesolo"
    requested = {
        f"{prefix}.{key}": value
        for key, value in {
            "mix": config.level,
            "mute": config.muted,
            "solo": config.solo,
            "pan": math.floor(config.pan * 1000 + 0.5) / 1000 if config.pan is not None else None,
        }.items()
        if value is not None
    }
    other_solos = tuple(key for key in _SOLO_KEYS if key != solo_key)
    required = ()
    if config.muted is not None:
        required += (
            "mgmask",
            f"{prefix}.mgmask",
            f"{prefix}.forceunmute",
            f"{prefix}.vca",
            *_VCA_MUTE_KEYS,
        )
    if config.solo:
        required += (multiple_solo_key, *other_solos)

    def plan(state: StateWatch) -> dict[str, WireValue] | str:
        fields: dict[str, WireValue] = {}
        if config.solo:
            multiple = state.values[multiple_solo_key]
            if multiple not in (0, 1):
                return "invalid_solo_mode"
            if multiple == 0:
                fields.update({key: False for key in other_solos})
        fields.update({key: value for key, value in requested.items() if key != mute_key})
        if config.muted is not None:
            try:
                fields.update(_fx_return_mute(state, prefix, config.muted))
            except ValueError as exc:
                return str(exc)
        return fields

    return await apply_settings(target, config.timeout, requested, required=required, plan=plan)


async def set_fx_parameters(target: str, config: SetFxParametersOptions) -> HardwareObservation:
    prefix = f"f.{config.slot - 1}"
    values = config.model_dump(exclude={"slot", "effect", "timeout"}, exclude_none=True)
    requested = {f"{prefix}.{key}": value for key, value in values.items()}
    effect_key = f"{prefix}.fxtype"

    def plan(state: StateWatch) -> dict[str, WireValue] | str:
        if state.values[effect_key] != _FX_TYPES[config.effect]:
            return "unexpected_fx_type"
        return requested

    return await apply_settings(
        target,
        config.timeout,
        requested,
        required=(effect_key,),
        plan=plan,
    )


async def set_fx_bpm(target: str, config: SetFxBpmOptions) -> HardwareObservation:
    prefix = f"f.{config.slot - 1}"
    return await apply_settings(
        target,
        config.timeout,
        {f"{prefix}.bpm": config.bpm},
    )


async def set_fx_type(target: str, config: SetFxTypeOptions) -> HardwareObservation:
    prefix = f"f.{config.slot - 1}"
    uri = websocket_uri(target)
    initial = StateWatch(f"{prefix}.{field}" for field in _FX_FIELDS)
    type_key = f"{prefix}.fxtype"
    bypass_key = f"{prefix}.bypass"
    bpm_key = f"{prefix}.bpm"
    result: dict = {"requested": {type_key: _FX_TYPES[config.effect]}, "attempted_fields": []}
    try:
        async with connection(uri, config.timeout) as socket:
            reason = await observe(socket, initial, config.timeout)
            if reason != "ready":
                return HardwareObservation("not_sent", {**result, "reason": reason})
            before = initial.values
            supported = {_FX_TYPES[effect] for effect in _FX_SLOTS[config.slot - 1]}
            if (
                before[type_key] not in supported
                or before[bypass_key] not in (0, 1)
                or not isinstance(before[f"{prefix}.prname"], str)
                or any(
                    not isinstance(before[f"{prefix}.{key}"], (int, float))
                    for key in ("bpm", "prmod", *_FX_PARAM_FIELDS)
                )
            ):
                return HardwareObservation("not_sent", {**result, "reason": "invalid_fx_baseline"})
            result["previous"] = before
            result["observed_identity"] = initial.identity
            if before[type_key] == _FX_TYPES[config.effect]:
                return HardwareObservation("already_set", result)
            defaults = {
                f"{prefix}.prmod": 0,
                f"{prefix}.prname": "",
                **{
                    f"{prefix}.{field}": value
                    for field, value in zip(
                        _FX_PARAM_FIELDS, _FX_DEFAULTS[config.effect], strict=True
                    )
                },
            }
            expected = {
                **defaults,
                **result["requested"],
                bypass_key: before[bypass_key],
                bpm_key: before[bpm_key],
            }
            result["requested"] = expected
            # The stock type switch detaches the old algorithm under bypass.
            sequence = (
                *(((bypass_key, 1),) if before[bypass_key] == 0 else ()),
                (type_key, -1),
                *defaults.items(),
                (type_key, expected[type_key]),
            )
            async with asyncio.timeout(config.timeout):
                for key, value in sequence:
                    result["attempted_fields"].append(key)
                    await socket.send(setting_frame(key, value))
    except CONNECTION_ERRORS:
        if not result["attempted_fields"]:
            return HardwareObservation("not_sent", {**result, "reason": "connection_error"})

    configured = {**expected, bypass_key: 1}
    readback = StateWatch(configured)
    reason = await observe_direct(
        uri,
        readback,
        config.timeout,
        lambda state: (
            state.identity != initial.identity
            or all(wire_equal(state.values.get(key), value) for key, value in configured.items())
        ),
    )
    result["observed"] = readback.values
    if len(readback.identity) == 2 and readback.identity != initial.identity:
        return HardwareObservation("unknown", {**result, "reason": "identity_changed"})
    if reason != "ready":
        if readback.status == "ready":
            reason = "readback_mismatch"
        return HardwareObservation("unknown", {**result, "reason": reason})
    if expected[bypass_key] == 1:
        return HardwareObservation("confirmed", result)

    def restore_plan(state: StateWatch) -> dict[str, WireValue] | str:
        if state.identity != initial.identity:
            return "identity_changed"
        if any(not wire_equal(state.values.get(key), value) for key, value in configured.items()):
            return "fx_changed_before_unbypass"
        return {bypass_key: 0}

    # Resume a previously active slot only after independent verification and a
    # current preflight. A partially applied type change remains bypassed.
    restored = await apply_settings(
        target,
        config.timeout,
        {bypass_key: 0},
        required=configured,
        plan=restore_plan,
    )
    result["attempted_fields"].extend(restored.data["attempted_fields"])
    result["observed"] = restored.data.get("observed", readback.values)
    if restored.status == "confirmed":
        return HardwareObservation("confirmed", result)
    return HardwareObservation("unknown", {**result, "reason": restored.data["reason"]})


async def set_afs_global(target: str, config: SetAfsGlobalOptions) -> HardwareObservation:
    return await apply_settings(target, config.timeout, {"afs.enabled": config.enabled})


async def set_afs_bus(target: str, config: SetAfsBusOptions) -> HardwareObservation:
    prefix = "m.afs" if config.bus == "main" else f"a.{config.bus - 1}.afs"
    requested: dict[str, WireValue] = {}
    if config.enabled is not None:
        requested[f"{prefix}.enabled"] = config.enabled
    if config.sensitivity_db is not None:
        requested[f"{prefix}.sensitivity"] = (config.sensitivity_db + 6) / 12
    if config.mode is not None:
        requested[f"{prefix}.logic"] = config.mode != "lock"
        if config.mode != "lock":
            requested[f"{prefix}.fmode"] = int(config.mode == "live")
    required = (
        "afs.enabled",
        *(f"{prefix}.{field}" for field in ("logic", "fmode") if config.mode is not None),
    )

    def plan(state: StateWatch) -> dict[str, WireValue] | str:
        if config.enabled is not None and state.values["afs.enabled"] != 1:
            return "afs_globally_disabled"
        return requested

    return await apply_settings(
        target,
        config.timeout,
        requested,
        required=required,
        plan=plan,
    )


PROCESSING_OPERATIONS = (
    HardwareWriteOperation(
        "mixer.input.eq.band.set",
        "Set an input EQ bell band",
        SetEqBandOptions,
        set_eq_band,
    ),
    HardwareWriteOperation(
        "mixer.input.eq.filter.set",
        "Set an input high-pass or low-pass filter",
        SetEqFilterOptions,
        set_eq_filter,
    ),
    HardwareWriteOperation(
        "mixer.input.eq.bypass.set",
        "Set input EQ bypass",
        SetEqBypassOptions,
        set_eq_bypass,
    ),
    HardwareWriteOperation(
        "mixer.input.dynamics.set",
        "Set input compression",
        SetDynamicsOptions,
        set_dynamics,
    ),
    HardwareWriteOperation(
        "mixer.input.gate.set",
        "Set input gate",
        SetGateOptions,
        set_gate,
    ),
    HardwareWriteOperation(
        "mixer.input.deesser.set",
        "Set input de-esser",
        SetDeesserOptions,
        set_deesser,
    ),
    HardwareWriteOperation(
        "mixer.fx.send.set",
        "Set a channel's FX send level, mute or pre/post fader",
        SetFxSendOptions,
        set_fx_send,
    ),
    HardwareWriteOperation(
        "mixer.fx.return.set",
        "Set an FX return fader, mute, solo or pan",
        SetFxReturnOptions,
        set_fx_return,
    ),
    HardwareWriteOperation(
        "mixer.fx.parameters.set",
        "Set active stock FX parameters or bypass",
        SetFxParametersOptions,
        set_fx_parameters,
    ),
    HardwareWriteOperation(
        "mixer.fx.bpm.set",
        "Set stored FX BPM used by Delay",
        SetFxBpmOptions,
        set_fx_bpm,
    ),
    HardwareWriteOperation(
        "mixer.fx.type.set",
        "Change stock FX type and initialize its defaults",
        SetFxTypeOptions,
        set_fx_type,
    ),
    HardwareWriteOperation(
        "mixer.afs.global.set",
        "Set global feedback suppression",
        SetAfsGlobalOptions,
        set_afs_global,
    ),
    HardwareWriteOperation(
        "mixer.afs.bus.set",
        "Set feedback suppression on Main or an aux bus",
        SetAfsBusOptions,
        set_afs_bus,
    ),
)
