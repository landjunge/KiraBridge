"""Ui24R channel strips on the main mix."""

from typing import Annotated, Literal

from pydantic import Field, StrictBool, field_validator, model_validator

from kirabridge.hardware.registry import HardwareObservation, HardwareWriteOperation
from kirabridge.hardware.ui24r_mix import (
    InputChannel,
    MixOptions,
    UnitValue,
    adjacent_keys,
    stereo_partner,
)
from kirabridge.hardware.ui24r_protocol import StateWatch, WireValue, apply_settings

_BANKS = {"input": ("i", 24), "line": ("l", 2), "player": ("p", 2)}
StripDelay = Annotated[float, Field(strict=True, ge=0, le=250, allow_inf_nan=False)]


class SetStripOptions(MixOptions):
    source: Literal["input", "line", "player"]
    channel: InputChannel
    level: UnitValue | None = None
    muted: StrictBool | None = None
    solo: StrictBool | None = None
    recall_safe: StrictBool | None = None
    delay_ms: StripDelay | None = None
    name: Annotated[str, Field(strict=True, max_length=32)] | None = None
    include_stereo_partner: StrictBool = False

    @field_validator("name")
    @classmethod
    def validate_name(cls, value):
        if value is not None and any(char == "^" or not char.isprintable() for char in value):
            raise ValueError("A channel name cannot contain framing or control characters")
        return value

    @model_validator(mode="after")
    def validate_strip(self):
        if self.channel > _BANKS[self.source][1]:
            raise ValueError("Channel is outside the chosen strip bank")
        if self.source == "player" and self.delay_ms is not None:
            raise ValueError("The player strip has no channel delay")
        if all(value is None for value in self.settings().values()):
            raise ValueError("Provide at least one channel setting")
        return self

    def settings(self) -> dict[str, WireValue | None]:
        return {
            "mix": self.level,
            "mute": self.muted,
            "solo": self.solo,
            "safe": self.recall_safe,
            "delay": self.delay_ms / 1000 if self.delay_ms is not None else None,
            "name": self.name,
        }


def strip_state_keys(channels: tuple[int, ...]) -> tuple[str, ...]:
    input_fields = ("name", "safe", "delay", "invert")
    line_fields = ("name", "mix", "mute", "pan", "solo", "stereoIndex", "safe", "delay", "invert")
    return (
        *(f"i.{channel - 1}.{field}" for channel in channels for field in input_fields),
        *(f"l.{i}.{field}" for i in range(2) for field in line_fields),
        *(
            f"p.{i}.{field}"
            for i in range(2)
            for field in line_fields
            if field
            not in (
                "delay",
                "invert",
            )
        ),
    )


async def set_strip(target: str, config: SetStripOptions) -> HardwareObservation:
    bank, count = _BANKS[config.source]
    index = config.channel - 1
    parameters = {key: value for key, value in config.settings().items() if value is not None}
    requested = {f"{bank}.{index}.{key}": value for key, value in parameters.items()}
    shared = {key: value for key, value in parameters.items() if key not in ("name", "delay")}
    if not shared:
        return await apply_settings(target, config.timeout, requested)

    topology = f"{bank}.{index}.stereoIndex"
    neighbors = adjacent_keys(bank, index, count, ("stereoIndex", *shared))

    def plan(state: StateWatch) -> dict[str, WireValue] | str:
        if state.values[topology] == -1:
            return requested
        if not config.include_stereo_partner:
            return "stereo_linked"
        try:
            partner = stereo_partner(state, bank, index, count)
        except ValueError as exc:
            return str(exc)
        return {**requested, **{f"{bank}.{partner}.{key}": value for key, value in shared.items()}}

    return await apply_settings(
        target,
        config.timeout,
        requested,
        required=(topology, *(neighbors if config.include_stereo_partner else ())),
        plan=plan,
    )


STRIP_OPERATIONS = (
    HardwareWriteOperation(
        "mixer.channel.set",
        "Set input, line or player strip settings",
        SetStripOptions,
        set_strip,
    ),
)
