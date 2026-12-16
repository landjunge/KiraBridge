"""Ui24R monitor buses, routing groups, and Automix controls."""

from collections.abc import Mapping
from typing import Annotated, Literal

from pydantic import Field, StrictBool, model_validator

from kirabridge.hardware.registry import HardwareObservation, HardwareWriteOperation
from kirabridge.hardware.ui24r_mix import (
    DelayMs,
    InputChannel,
    MixOptions,
    UnitValue,
    stereo_partner,
)
from kirabridge.hardware.ui24r_protocol import StateWatch, WireValue, apply_settings

AuxNumber = Annotated[int, Field(strict=True, ge=1, le=10)]
GroupNumber = Annotated[int, Field(strict=True, ge=1, le=6)]
GroupAssignment = Annotated[int, Field(strict=True, ge=0, le=6)]
SendSource = Literal["input", "line", "player", "fx"]
MembershipSource = Literal["input", "line", "player", "fx", "aux", "subgroup", "vca"]
AutomixGroup = Literal["a", "b"]

_CHANNEL_TYPES = {
    "input": ("i", 24),
    "line": ("l", 2),
    "player": ("p", 2),
    "fx": ("f", 4),
    "aux": ("a", 10),
    "subgroup": ("s", 6),
    "vca": ("v", 6),
    "main": ("m", 1),
}
_LINKABLE = {"i", "l", "p", "a"}
_SEND_FIELDS = {
    "value": "level",
    "mute": "muted",
    "pan": "pan",
    "postproc": "post_processing",
}
_AUX_SEND_FIELDS = {**_SEND_FIELDS, "post": "post_fader"}
_AUX_FIELDS = {
    "mix": "level",
    "mute": "muted",
    "solo": "solo",
    "delay": "delay_ms",
    "matrix": "matrix",
    "stereoIndex": "stereo_index",
    "link2master": "linked_to_main",
}
_GROUP_FIELDS = {"mix": "level", "mute": "muted", "solo": "solo"}
_SUB_FIELDS = {**_GROUP_FIELDS, "pan": "pan", "exclude": "exclude_from_main"}
_INPUT_GROUP_FIELDS = {
    "vca": "vca_index",
    "subgroup": "subgroup_index",
    "mgmask": "mute_group_mask",
    "amixgroup": "automix_group_index",
    "amix": "automix_weight",
}
_AUTOMIX_FIELDS = {
    "automix.a.on": "a_enabled",
    "automix.b.on": "b_enabled",
    "automix.time": "response_time",
}


def _validate_channel(source: str, channel: int) -> None:
    if channel > _CHANNEL_TYPES[source][1]:
        raise ValueError(f"Channel is out of range for {source}")


def _settings(config: MixOptions, fields: Mapping[str, str]) -> dict[str, WireValue]:
    return {
        key: value for key, name in fields.items() if (value := getattr(config, name)) is not None
    }


class SendOptions(MixOptions):
    bus: AuxNumber
    level: UnitValue | None = None
    muted: StrictBool | None = None
    pan: UnitValue | None = None
    post_processing: StrictBool | None = None


class SetAuxSendOptions(SendOptions):
    source: SendSource
    channel: InputChannel
    post_fader: StrictBool | None = None

    @model_validator(mode="after")
    def validate_send(self):
        _validate_channel(self.source, self.channel)
        if not _settings(self, _AUX_SEND_FIELDS):
            raise ValueError("Provide at least one Aux send setting")
        return self


class SetMatrixSendOptions(SendOptions):
    source: Literal["aux", "subgroup", "main"]
    channel: InputChannel | None = None

    @model_validator(mode="after")
    def validate_send(self):
        if self.source == "main":
            if self.channel is not None:
                raise ValueError("The Main source has no channel number")
        elif self.channel is None:
            raise ValueError("Provide the source channel")
        else:
            _validate_channel(self.source, self.channel)
        if not _settings(self, _SEND_FIELDS):
            raise ValueError("Provide at least one Matrix send setting")
        return self


class SetAuxModeOptions(MixOptions):
    bus: AuxNumber
    mode: Literal["aux", "matrix"]


class SetAuxOutputOptions(MixOptions):
    bus: AuxNumber
    level: UnitValue | None = None
    muted: StrictBool | None = None
    solo: StrictBool | None = None
    delay_ms: DelayMs | None = None

    @model_validator(mode="after")
    def validate_output(self):
        if all(value is None for value in (self.level, self.muted, self.solo, self.delay_ms)):
            raise ValueError("Provide at least one Aux or Matrix output setting")
        return self


class SetGroupOutputOptions(MixOptions):
    kind: Literal["subgroup", "vca"]
    group: GroupNumber
    level: UnitValue | None = None
    muted: StrictBool | None = None
    solo: StrictBool | None = None
    pan: UnitValue | None = None
    exclude_from_main: StrictBool | None = None

    @model_validator(mode="after")
    def validate_output(self):
        if self.kind == "vca" and (self.pan is not None or self.exclude_from_main is not None):
            raise ValueError("Pan and exclusion from Main are subgroup settings")
        if not _settings(self, _SUB_FIELDS):
            raise ValueError("Provide at least one group output setting")
        return self


class SetGroupAssignmentOptions(MixOptions):
    source: Literal["input", "line", "player", "fx", "aux"]
    channel: InputChannel
    subgroup: GroupAssignment | None = Field(default=None, description="0 removes the assignment")
    vca: GroupAssignment | None = Field(default=None, description="0 removes the assignment")

    @model_validator(mode="after")
    def validate_assignment(self):
        _validate_channel(self.source, self.channel)
        if self.source == "aux" and self.subgroup is not None:
            raise ValueError("Aux outputs cannot be assigned to subgroups")
        if self.subgroup is None and self.vca is None:
            raise ValueError("Provide a subgroup or VCA assignment")
        return self


class SetMuteGroupOptions(MixOptions):
    group: GroupNumber | Literal["all", "fx"]
    active: StrictBool


class SetMuteGroupMembershipOptions(MixOptions):
    source: MembershipSource
    channel: InputChannel
    group: GroupNumber
    member: StrictBool

    @model_validator(mode="after")
    def validate_membership(self):
        _validate_channel(self.source, self.channel)
        return self


class SetAutomixOptions(MixOptions):
    a_enabled: StrictBool | None = None
    b_enabled: StrictBool | None = None
    response_time: UnitValue | None = Field(default=None, description="Normalized response time")

    @model_validator(mode="after")
    def validate_automix(self):
        if not _settings(self, _AUTOMIX_FIELDS):
            raise ValueError("Provide at least one Automix setting")
        return self


class SetAutomixInputOptions(MixOptions):
    channel: InputChannel
    group: AutomixGroup | Literal["none"] | None = None
    weight: UnitValue | None = None

    @model_validator(mode="after")
    def validate_input(self):
        if self.group is None and self.weight is None:
            raise ValueError("Provide an Automix group or weight")
        return self


def _candidate_indices(stem: str, index: int, count: int) -> tuple[int, ...]:
    if stem not in _LINKABLE:
        return (index,)
    return (index, *(peer for peer in (index - 1, index + 1) if 0 <= peer < count))


def _paired_indices(state: StateWatch, stem: str, index: int, count: int) -> tuple[int, ...]:
    partner = stereo_partner(state, stem, index, count) if stem in _LINKABLE else None
    return (index,) if partner is None else (index, partner)


def _topology_keys(stem: str, indices: tuple[int, ...]) -> tuple[str, ...]:
    return tuple(f"{stem}.{index}.stereoIndex" for index in indices) if stem in _LINKABLE else ()


def _prefixed(prefix: str, fields: Mapping[str, WireValue]) -> dict[str, WireValue]:
    return {f"{prefix}.{key}": value for key, value in fields.items()}


def _wire_flag(state: StateWatch, key: str) -> bool:
    value = state.values.get(key)
    if value not in (0, 1):
        raise ValueError("invalid_baseline")
    return bool(value)


def _rounded_pan(fields: dict[str, WireValue]) -> dict[str, WireValue]:
    if "pan" in fields:
        # Match the browser's positive half-up rounding to a thousandth.
        fields["pan"] = int(float(fields["pan"]) * 1000 + 0.5) / 1000
    return fields


async def _set_send(
    target: str,
    config: SetAuxSendOptions | SetMatrixSendOptions,
    *,
    matrix: bool,
) -> HardwareObservation:
    stem, count = _CHANNEL_TYPES[config.source]
    source = (config.channel or 1) - 1
    bus = config.bus - 1
    kind = "mtx" if matrix else "aux"
    fields = _rounded_pan(_settings(config, _SEND_FIELDS if matrix else _AUX_SEND_FIELDS))
    # Pan follows the destination pair, with independent values on linked source sides.
    mirror_source = any(field != "pan" for field in fields)
    source_candidates = _candidate_indices(stem, source, count) if mirror_source else (source,)
    bus_candidates = _candidate_indices("a", bus, 10)

    def send_key(src: int, dst: int, field: str) -> str:
        prefix = stem if stem == "m" else f"{stem}.{src}"
        return f"{prefix}.{kind}.{dst}.{field}"

    required = {
        *_topology_keys("a", bus_candidates),
        *(f"a.{dst}.matrix" for dst in bus_candidates),
        *(
            send_key(src, dst, field)
            for src in source_candidates
            for dst in bus_candidates
            for field in fields
            if src == source or field != "pan"
        ),
    }
    if mirror_source:
        required.update(_topology_keys(stem, source_candidates))
    if matrix and stem == "a":
        required.update(f"a.{src}.matrix" for src in source_candidates)
    requested = {send_key(source, bus, field): value for field, value in fields.items()}

    def plan(state: StateWatch) -> dict[str, WireValue] | str:
        try:
            sources = _paired_indices(state, stem, source, count) if mirror_source else (source,)
            buses = _paired_indices(state, "a", bus, 10)
            if any(_wire_flag(state, f"a.{dst}.matrix") != matrix for dst in buses):
                return "unexpected_bus_mode"
            if (
                matrix
                and stem == "a"
                and any(_wire_flag(state, f"a.{src}.matrix") for src in sources)
            ):
                return "matrix_source_is_not_aux"
        except ValueError as exc:
            return str(exc)
        if "pan" in fields and len(buses) == 1:
            return "pan_requires_stereo_bus"
        return {
            send_key(src, dst, field): value
            for src in sources
            for dst in buses
            for field, value in fields.items()
            if src == source or field != "pan"
        }

    return await apply_settings(target, config.timeout, requested, required=required, plan=plan)


async def set_aux_send(target: str, config: SetAuxSendOptions) -> HardwareObservation:
    return await _set_send(target, config, matrix=False)


async def set_matrix_send(target: str, config: SetMatrixSendOptions) -> HardwareObservation:
    return await _set_send(target, config, matrix=True)


async def _set_strip(
    target: str,
    timeout: float,
    stem: str,
    index: int,
    count: int,
    fields: Mapping[str, WireValue],
    *,
    independent: Mapping[str, WireValue] | None = None,
    check_main_link: bool = False,
) -> HardwareObservation:
    candidates = _candidate_indices(stem, index, count) if fields else (index,)
    requested = _prefixed(f"{stem}.{index}", {**fields, **(independent or {})})
    required = _topology_keys(stem, candidates) if fields else ()
    required += tuple(
        f"{stem}.{peer}.{field}" for peer in candidates if peer != index for field in fields
    )
    if check_main_link:
        required += tuple(f"a.{peer}.link2master" for peer in candidates)

    def plan(state: StateWatch) -> dict[str, WireValue] | str:
        try:
            indices = _paired_indices(state, stem, index, count) if fields else (index,)
            if check_main_link and any(
                _wire_flag(state, f"a.{peer}.link2master") for peer in indices
            ):
                return "output_fader_linked_to_main"
        except ValueError as exc:
            return str(exc)
        return {
            **requested,
            **{
                key: value
                for peer in indices
                if peer != index
                for key, value in _prefixed(f"{stem}.{peer}", fields).items()
            },
        }

    return await apply_settings(target, timeout, requested, required=required, plan=plan)


async def set_aux_mode(target: str, config: SetAuxModeOptions) -> HardwareObservation:
    return await _set_strip(
        target,
        config.timeout,
        "a",
        config.bus - 1,
        10,
        {"matrix": config.mode == "matrix"},
    )


async def set_aux_output(target: str, config: SetAuxOutputOptions) -> HardwareObservation:
    fields = _settings(config, _GROUP_FIELDS)
    # The stock browser's output delay is per side even on a linked bus.
    independent = {"delay": config.delay_ms} if config.delay_ms is not None else None
    return await _set_strip(
        target,
        config.timeout,
        "a",
        config.bus - 1,
        10,
        fields,
        independent=independent,
        check_main_link=config.level is not None,
    )


async def set_group_output(target: str, config: SetGroupOutputOptions) -> HardwareObservation:
    stem, _ = _CHANNEL_TYPES[config.kind]
    fields = _rounded_pan(_settings(config, _SUB_FIELDS))
    return await apply_settings(
        target, config.timeout, _prefixed(f"{stem}.{config.group - 1}", fields)
    )


async def set_group_assignment(
    target: str, config: SetGroupAssignmentOptions
) -> HardwareObservation:
    stem, count = _CHANNEL_TYPES[config.source]
    fields = {
        key: value - 1
        for key, value in (("subgroup", config.subgroup), ("vca", config.vca))
        if value is not None
    }
    return await _set_strip(target, config.timeout, stem, config.channel - 1, count, fields)


def _set_mask_bit(value: WireValue, bit: int, enabled: bool) -> int:
    if not isinstance(value, (int, float)) or not 0 <= value < 2**24 or value != int(value):
        raise ValueError("invalid_mute_group_mask")
    mask = int(value)
    flag = 1 << bit
    return mask | flag if enabled else mask & ~flag


async def set_mute_group(target: str, config: SetMuteGroupOptions) -> HardwareObservation:
    group = config.group
    bit = group - 1 if isinstance(group, int) else {"fx": 22, "all": 23}[group]

    def plan(state: StateWatch) -> dict[str, WireValue] | str:
        try:
            return {"mgmask": _set_mask_bit(state.values["mgmask"], bit, config.active)}
        except ValueError as exc:
            return str(exc)

    return await apply_settings(target, config.timeout, {}, required=("mgmask",), plan=plan)


async def set_mute_group_membership(
    target: str,
    config: SetMuteGroupMembershipOptions,
) -> HardwareObservation:
    stem, count = _CHANNEL_TYPES[config.source]
    index = config.channel - 1
    candidates = _candidate_indices(stem, index, count)
    required = (*_topology_keys(stem, candidates), *(f"{stem}.{n}.mgmask" for n in candidates))

    def plan(state: StateWatch) -> dict[str, WireValue] | str:
        try:
            fields = (f"{stem}.{n}.mgmask" for n in _paired_indices(state, stem, index, count))
            return {
                key: _set_mask_bit(state.values[key], config.group - 1, config.member)
                for key in fields
            }
        except ValueError as exc:
            return str(exc)

    return await apply_settings(target, config.timeout, {}, required=required, plan=plan)


async def set_automix(target: str, config: SetAutomixOptions) -> HardwareObservation:
    return await apply_settings(target, config.timeout, _settings(config, _AUTOMIX_FIELDS))


async def set_automix_input(target: str, config: SetAutomixInputOptions) -> HardwareObservation:
    fields: dict[str, WireValue] = {}
    if config.group is not None:
        fields["amixgroup"] = {"none": -1, "a": 0, "b": 1}[config.group]
    if config.weight is not None:
        fields["amix"] = config.weight
    return await _set_strip(target, config.timeout, "i", config.channel - 1, 24, fields)


def monitor_state_keys(channels: tuple[int, ...]) -> frozenset[str]:
    """State for monitor sends and outputs, groups, and global monitor settings."""
    keys = {"settings.auxmutelink", "settings.mtxsendpoint", "mgmask", *_AUTOMIX_FIELDS}
    for stem, count, fields in (
        ("a", 10, _AUX_FIELDS),
        ("s", 6, _SUB_FIELDS),
        ("v", 6, _GROUP_FIELDS),
    ):
        keys.update(f"{stem}.{index}.{field}" for index in range(count) for field in fields)
    keys.update(f"i.{channel - 1}.{field}" for channel in channels for field in _INPUT_GROUP_FIELDS)
    aux_sources = (
        *(f"i.{channel - 1}" for channel in channels),
        *(
            f"{stem}.{index}"
            for stem, count in (("l", 2), ("p", 2), ("f", 4))
            for index in range(count)
        ),
    )
    matrix_sources = (
        "m",
        *(f"a.{index}" for index in range(10)),
        *(f"s.{index}" for index in range(6)),
    )
    keys.update(
        f"{src}.aux.{bus}.{field}"
        for src in aux_sources
        for bus in range(10)
        for field in _AUX_SEND_FIELDS
    )
    keys.update(
        f"{src}.mtx.{bus}.{field}"
        for src in matrix_sources
        for bus in range(10)
        for field in _SEND_FIELDS
    )
    return frozenset(keys)


MONITOR_OPERATIONS = (
    HardwareWriteOperation("mixer.aux.send.set", "Set Aux send", SetAuxSendOptions, set_aux_send),
    HardwareWriteOperation(
        "mixer.aux.mode.set", "Set Aux or Matrix mode", SetAuxModeOptions, set_aux_mode
    ),
    HardwareWriteOperation(
        "mixer.aux.output.set",
        "Set Aux or Matrix output",
        SetAuxOutputOptions,
        set_aux_output,
    ),
    HardwareWriteOperation(
        "mixer.matrix.send.set",
        "Set Matrix send",
        SetMatrixSendOptions,
        set_matrix_send,
    ),
    HardwareWriteOperation(
        "mixer.group.output.set",
        "Set subgroup or VCA output",
        SetGroupOutputOptions,
        set_group_output,
    ),
    HardwareWriteOperation(
        "mixer.group.assignment.set",
        "Set subgroup or VCA assignment",
        SetGroupAssignmentOptions,
        set_group_assignment,
    ),
    HardwareWriteOperation(
        "mixer.mute_group.set",
        "Set mute group mask bit",
        SetMuteGroupOptions,
        set_mute_group,
    ),
    HardwareWriteOperation(
        "mixer.mute_group.membership.set",
        "Set mute group membership",
        SetMuteGroupMembershipOptions,
        set_mute_group_membership,
    ),
    HardwareWriteOperation("mixer.automix.set", "Set Automix", SetAutomixOptions, set_automix),
    HardwareWriteOperation(
        "mixer.automix.input.set",
        "Set input Automix group or weight",
        SetAutomixInputOptions,
        set_automix_input,
    ),
)
