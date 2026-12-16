"""Ui24R preamps and the routing grid exposed by the stock browser."""

from typing import Annotated, Literal

from pydantic import Field, StrictBool, model_validator

from kirabridge.hardware.registry import HardwareObservation, HardwareWriteOperation
from kirabridge.hardware.ui24r_mix import InputChannel, MixOptions
from kirabridge.hardware.ui24r_protocol import StateWatch, WireValue, apply_settings

PatchSourceKind = Literal[
    "hardware_input",
    "line_input",
    "usb_media",
    "daw_return",
    "cascade_return",
    "main",
    "aux",
    "headphones",
    "unassigned",
    "blank",
]
PatchDestinationKind = Literal[
    "input",
    "line",
    "soundcheck_input",
    "soundcheck_line",
    "main_output",
    "aux_output",
    "headphone_output",
    "cascade_output",
]
PatchChannel = Annotated[int, Field(strict=True, ge=1, le=32)]
HardwareInput = Annotated[int, Field(strict=True, ge=1, le=20)]
GainDB = Annotated[float, Field(strict=True, ge=-6, le=57, allow_inf_nan=False)]

_SOURCE_BANKS: dict[str, tuple[str, int]] = {
    "hardware_input": ("hw", 20),
    "line_input": ("li", 2),
    "usb_media": ("ua", 22),
    "daw_return": ("ub", 32),
    "cascade_return": ("cs", 32),
    "main": ("m", 2),
    "aux": ("a", 10),
    "headphones": ("hp", 4),
}
_DESTINATIONS: dict[str, tuple[str, str, int]] = {
    "input": ("i", "src", 24),
    "line": ("l", "src", 2),
    "soundcheck_input": ("i", "scsrc", 24),
    "soundcheck_line": ("l", "scsrc", 2),
    "main_output": ("hwoutm", "src", 2),
    "aux_output": ("hwoutaux", "src", 8),
    "headphone_output": ("hwouthp", "src", 4),
    "cascade_output": ("casc", "src", 32),
}
_USB_MEDIA_TARGETS = {"input", "line", "soundcheck_input", "soundcheck_line"}
_MTK_STATE = ("var.mtk.currentState", "var.mtk.rec.currentState", "var.mtk.rec.busy")


class SetPatchOptions(MixOptions):
    destination_kind: PatchDestinationKind
    destination_channel: PatchChannel
    source_kind: PatchSourceKind
    source_channel: PatchChannel | None = None
    expected_source: str | None = Field(
        default=None,
        max_length=32,
        description="Exact current wire source from routing state; an empty string is distinct.",
    )

    @model_validator(mode="after")
    def validate_route(self):
        if self.destination_channel > _DESTINATIONS[self.destination_kind][2]:
            raise ValueError("Destination channel is outside the selected bank")
        if self.source_kind in _SOURCE_BANKS:
            limit = _SOURCE_BANKS[self.source_kind][1]
            if self.source_channel is None or self.source_channel > limit:
                raise ValueError("Provide a source channel within the selected bank")
        elif self.source_channel is not None:
            raise ValueError("An unassigned source has no channel number")
        if self.source_kind == "usb_media" and self.destination_kind not in _USB_MEDIA_TARGETS:
            raise ValueError("USB-A media routes only to channels and soundcheck")
        if self.source_kind == "blank" and self.destination_kind != "cascade_output":
            raise ValueError("The blank source is used by the stock Cascade reset")
        return self

    @property
    def destination(self) -> str:
        stem, suffix, _ = _DESTINATIONS[self.destination_kind]
        return f"{stem}.{self.destination_channel - 1}.{suffix}"

    @property
    def source(self) -> str:
        if self.source_channel is not None:
            return f"{_SOURCE_BANKS[self.source_kind][0]}.{self.source_channel - 1}"
        return "none" if self.source_kind == "unassigned" else ""


class SetPreampOptions(MixOptions):
    socket: HardwareInput
    gain_db: GainDB | None = None
    phantom: StrictBool | None = None
    high_impedance: StrictBool | None = None

    @model_validator(mode="after")
    def validate_controls(self):
        if all(value is None for value in (self.gain_db, self.phantom, self.high_impedance)):
            raise ValueError("Provide gain, phantom power or high impedance")
        if self.high_impedance is not None and self.socket > 2:
            raise ValueError("High impedance is available on inputs 1 and 2")
        if self.phantom and self.high_impedance:
            raise ValueError("Phantom power and high impedance cannot both be active")
        return self


class SetPolarityOptions(MixOptions):
    channel: InputChannel
    inverted: StrictBool


def routing_state_keys() -> tuple[str, ...]:
    patch_targets = tuple(
        f"{stem}.{index}.{suffix}"
        for stem, suffix, count in _DESTINATIONS.values()
        for index in range(count)
    )
    preamp_keys = tuple(
        f"hw.{index}.{field}" for index in range(20) for field in ("gain", "phantom")
    )
    observed_only = (
        *(f"usbdaw.{index}.src" for index in range(32)),
        *(f"hwouthpdsp.{index}.src" for index in range(4)),
    )
    return (
        *patch_targets,
        *preamp_keys,
        *observed_only,
        "hw.0.hiz",
        "hw.1.hiz",
        "var.mtk.soundcheck",
        *_MTK_STATE,
    )


async def set_patch(target: str, config: SetPatchOptions) -> HardwareObservation:
    requested = {config.destination: config.source}

    def plan(state: StateWatch) -> dict[str, WireValue] | str:
        baseline = state.values[config.destination]
        if config.expected_source is not None and baseline != config.expected_source:
            return "source_changed"
        if baseline != config.source and any(state.values[key] != 0 for key in _MTK_STATE):
            return "multitrack_busy"
        return requested

    return await apply_settings(target, config.timeout, requested, required=_MTK_STATE, plan=plan)


async def set_preamp(target: str, config: SetPreampOptions) -> HardwareObservation:
    stem = f"hw.{config.socket - 1}"
    values = {
        f"{stem}.gain": (config.gain_db + 6) / 63 if config.gain_db is not None else None,
        f"{stem}.phantom": config.phantom,
        f"{stem}.hiz": config.high_impedance,
    }
    requested = {key: value for key, value in values.items() if value is not None}
    incompatible = None
    if config.high_impedance:
        incompatible = f"{stem}.phantom"
    if config.phantom and config.socket <= 2:
        incompatible = f"{stem}.hiz"
    if incompatible is None:
        return await apply_settings(target, config.timeout, requested)

    def plan(state: StateWatch) -> dict[str, WireValue] | str:
        if state.values[incompatible] != 0:
            return "incompatible_preamp_mode_active"
        return requested

    return await apply_settings(
        target,
        config.timeout,
        requested,
        required=(incompatible,),
        plan=plan,
    )


async def set_polarity(target: str, config: SetPolarityOptions) -> HardwareObservation:
    return await apply_settings(
        target,
        config.timeout,
        {f"i.{config.channel - 1}.invert": config.inverted},
    )


ROUTING_OPERATIONS = (
    HardwareWriteOperation(
        "mixer.patch.set", "Set an input or output patch edge", SetPatchOptions, set_patch
    ),
    HardwareWriteOperation(
        "mixer.preamp.set", "Set physical preamp controls", SetPreampOptions, set_preamp
    ),
    HardwareWriteOperation(
        "mixer.input.polarity.set", "Set input polarity", SetPolarityOptions, set_polarity
    ),
)
