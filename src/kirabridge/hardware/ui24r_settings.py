"""Ui24R show isolation and recorder format settings."""

from typing import Annotated, Literal

from pydantic import Field, model_validator

from kirabridge.hardware.registry import HardwareObservation, HardwareWriteOperation
from kirabridge.hardware.ui24r_mix import MixOptions
from kirabridge.hardware.ui24r_protocol import StateWatch, WireValue, apply_settings

_ISOLATION = {
    "channels": (
        "iso.ch",
        (
            "micgain",
            "48v",
            "phase",
            "delay",
            "names",
            "hpf",
            "digi",
            "eq",
            "deesser",
            "comp",
            "gate",
            "pan",
            "routing",
            "mutes",
            "mix",
            "fxsends",
            "auxmtxlvls",
        ),
    ),
    "buses": (
        "iso.bus",
        (
            "phase",
            "delay",
            "name",
            "geq",
            "comp",
            "gate",
            "mix",
            "pan",
            "buspoints",
            "mutes",
            "aux",
            "mtxcontrib",
            "mtxcontribpan",
        ),
    ),
    "main": ("iso.m", ("geq", "comp", "balpan", "mutes")),
    "effects": ("iso.fx", ("fx1", "fx2", "fx3", "fx4")),
    "groups": ("iso.gr", ("mg",)),
}
_FORMAT = {
    "stereo": (
        "settings.recordMode",
        ("32-bit", "24-bit", "16-bit"),
        ("var.isRecording", "var.recBusy"),
    ),
    "multitrack": (
        "settings.mtk.format",
        ("flac24", "flac16", "wav24", "wav16"),
        ("var.mtk.rec.currentState", "var.mtk.rec.busy", "var.mtk.currentState"),
    ),
}


class SetIsolationOptions(MixOptions):
    domain: Literal["channels", "buses", "main", "effects", "groups"]
    isolated: list[Annotated[str, Field(strict=True)]] = Field(
        max_length=17, description="Complete set of isolated controls in the selected domain."
    )

    @model_validator(mode="after")
    def validate_parameters(self):
        unknown = set(self.isolated) - set(_ISOLATION[self.domain][1])
        if unknown:
            raise ValueError(f"Unknown isolation controls: {', '.join(sorted(unknown))}")
        return self


class SetRecordFormatOptions(MixOptions):
    recorder: Literal["stereo", "multitrack"]
    format: Literal["32-bit", "24-bit", "16-bit", "flac24", "flac16", "wav24", "wav16"]

    @model_validator(mode="after")
    def validate_format(self):
        if self.format not in _FORMAT[self.recorder][1]:
            raise ValueError("Format is unavailable on the chosen recorder")
        return self


def settings_state_keys() -> tuple[str, ...]:
    return (
        *(entry[0] for entry in _ISOLATION.values()),
        "iso.mtx",
        "var.unsaved.chsafes",
        *(entry[0] for entry in _FORMAT.values()),
    )


async def set_isolation(target: str, config: SetIsolationOptions) -> HardwareObservation:
    key, supported = _ISOLATION[config.domain]
    chosen = set(config.isolated)
    desired = ",".join(name for name in supported if name in chosen)

    def plan(state: StateWatch) -> dict[str, WireValue] | str:
        previous = state.values[key]
        if not isinstance(previous, str):
            return "invalid_isolation_state"
        baseline = {name for name in previous.split(",") if name}
        if baseline - set(supported):
            return "unknown_existing_isolates"
        if chosen == baseline:
            return {key: previous}
        return {key: desired, "var.unsaved.chsafes": 1}

    return await apply_settings(
        target,
        config.timeout,
        {key: desired},
        required=("var.unsaved.chsafes",),
        plan=plan,
    )


async def set_record_format(target: str, config: SetRecordFormatOptions) -> HardwareObservation:
    key, formats, activity = _FORMAT[config.recorder]
    requested = {key: formats.index(config.format)}

    def plan(state: StateWatch) -> dict[str, WireValue] | str:
        busy = any(state.values[field] != 0 for field in activity)
        if state.values[key] != requested[key] and busy:
            return "recorder_or_player_active"
        return requested

    return await apply_settings(target, config.timeout, requested, required=activity, plan=plan)


SETTINGS_OPERATIONS = (
    HardwareWriteOperation(
        "mixer.recall.isolation.set",
        "Set recall isolation controls",
        SetIsolationOptions,
        set_isolation,
    ),
    HardwareWriteOperation(
        "mixer.recorder.format.set",
        "Set a recording format",
        SetRecordFormatOptions,
        set_record_format,
    ),
)
