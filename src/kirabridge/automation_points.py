"""Contract for automation points at given time positions (`kirabridge.automation-points/1`).

Data only. No application has a confirmed route for this yet, so there is no executor; it is
separate from the live write modes of a control surface, which need playback.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from kirabridge import daw_profiles

FORMAT = "kirabridge.automation-points/1"
MAX_POINTS = 512

Value = Annotated[float, Field(ge=0.0, le=1.0)]  # of the parameter's travel, not a unit


class _Data(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Track(_Data):
    """A stable identifier where the application has one; number and name must still agree."""

    number: int = Field(ge=1, le=10_000)
    name: str = Field(min_length=1, max_length=256)
    stable_id: str | None = Field(default=None, min_length=1, max_length=128)


class Target(_Data):
    track: Track
    parameter: Literal["volume", "pan", "mute", "plugin"]
    plugin: str | None = Field(default=None, min_length=1, max_length=64)
    plugin_slot: int | None = Field(default=None, ge=1, le=64)
    plugin_parameter: str | None = Field(default=None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def plugin_fields_go_together(self):
        given = [self.plugin, self.plugin_slot, self.plugin_parameter]
        if self.parameter == "plugin" and any(v is None for v in given):
            raise ValueError("a plugin target needs plugin, plugin_slot and plugin_parameter")
        if self.parameter != "plugin" and any(v is not None for v in given):
            raise ValueError("only a plugin target names a plugin")
        return self


class Point(_Data):
    at: float = Field(ge=0.0, allow_inf_nan=False)  # in the request's time unit
    value: Value


class Edit(_Data):
    """An existing point, named by position and current value; a difference means stop."""

    at: float = Field(ge=0.0, allow_inf_nan=False)
    expect: Value
    value: Value


class _Request(_Data):
    format: Literal["kirabridge.automation-points/1"]
    daw: Literal[tuple(daw_profiles.PROFILES)]
    target: Target
    time_unit: Literal["seconds", "beats"]  # never guessed from the project
    dry_run: StrictBool = True


class ReadPoints(_Request):
    op: Literal["read"]
    start: float = Field(ge=0.0, allow_inf_nan=False)
    end: float = Field(gt=0.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def the_range_runs_forward(self):
        if self.end <= self.start:
            raise ValueError("end must be after start")
        return self


class CreatePoints(_Request):
    op: Literal["create"]
    points: list[Point] = Field(min_length=1, max_length=MAX_POINTS)

    @model_validator(mode="after")
    def positions_are_in_order(self):
        positions = [p.at for p in self.points]
        if positions != sorted(set(positions)):
            raise ValueError("points must be in ascending order, one per position")
        return self


class EditPoints(_Request):
    op: Literal["edit"]
    edits: list[Edit] = Field(min_length=1, max_length=MAX_POINTS)

    @model_validator(mode="after")
    def each_point_once(self):
        if len({e.at for e in self.edits}) != len(self.edits):
            raise ValueError("each position may be edited once")
        return self


REQUESTS = {"read": ReadPoints, "create": CreatePoints, "edit": EditPoints}


def check(data: dict[str, Any]) -> dict[str, Any]:
    """Validate a request and say why it does not run. Nothing is read or changed."""
    request = REQUESTS.get(data.get("op"))
    if request is None:
        raise ValueError(f"op must be one of {sorted(REQUESTS)}")
    wanted = request.model_validate(data)
    capability = f"automation_points_{wanted.op}"
    status = daw_profiles.PROFILES[wanted.daw].status(capability)
    return {
        "format": FORMAT,
        "status": "refused",
        "capability": capability,
        "evidence": status,
        "reason": f"{capability} is {status} for {wanted.daw}; there is no executor",
        "changed": False,
    }
