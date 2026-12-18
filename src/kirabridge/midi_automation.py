"""Fader automation curves and the planner that turns them into timed fader moves.

A curve is a named list of `(time_ms, value)` points with values from 0.0 to 1.0. It does
not know which fader it drives or how many faders exist: a run binds a curve to a global
fader index (0-31, 32 = master) when it is played, and one pass can move any number of
faders in the same timeline. Nothing here sends MIDI; the runtime executes the plan.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from kirabridge.mcu import FADER_MAX

CURVE_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,47}$")
MAX_POINTS = 2000
MAX_DURATION_MS = 3_600_000
MAX_STEPS = 200_000
MAX_FADER = 32  # 0-31 are strips, 32 is the master fader
INTERPOLATIONS = ("linear", "step")


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


@dataclass(frozen=True, slots=True)
class Curve:
    name: str
    points: tuple[tuple[int, float], ...]
    interpolation: str = "linear"

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not CURVE_NAME.match(self.name):
            raise ValueError("Curve name must be 1-48 chars of a-z, 0-9, '.', '_' or '-'")
        if self.interpolation not in INTERPOLATIONS:
            raise ValueError(f"Curve interpolation must be one of {list(INTERPOLATIONS)}")
        if not isinstance(self.points, tuple) or not 2 <= len(self.points) <= MAX_POINTS:
            raise ValueError(f"Curve needs 2 to {MAX_POINTS} points")
        last = -1
        for point in self.points:
            if not isinstance(point, tuple) or len(point) != 2:
                raise ValueError("Curve points must be (time_ms, value) pairs")
            at, value = point
            if type(at) is not int or at < 0 or at <= last:
                raise ValueError("Curve times must be strictly increasing whole milliseconds >= 0")
            if not _number(value) or not 0.0 <= value <= 1.0:
                raise ValueError("Curve values must be numbers from 0.0 to 1.0")
            last = at
        if self.points[-1][0] - self.points[0][0] > MAX_DURATION_MS:
            raise ValueError("Curve must not be longer than one hour")

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> Curve:
        if not isinstance(value, dict) or set(value) - {"name", "points", "interpolation"}:
            raise ValueError("Curve must be an object with name, points and interpolation")
        points = value.get("points")
        if not isinstance(points, (list, tuple)) or any(
            not isinstance(p, (list, tuple)) for p in points
        ):
            raise ValueError("Curve points must be a list of [time_ms, value] pairs")
        return cls(
            value.get("name"),
            tuple((p[0], p[1]) if len(p) == 2 else (None, None) for p in points),
            value.get("interpolation", "linear"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "interpolation": self.interpolation,
            "points": [list(p) for p in self.points],
        }

    @property
    def duration_ms(self) -> int:
        return self.points[-1][0] - self.points[0][0]

    def value_at(self, t_ms: float) -> float:
        """Value `t_ms` after the first point; held at the first/last value outside."""
        t = t_ms + self.points[0][0]
        if t <= self.points[0][0]:
            return float(self.points[0][1])
        for (t0, v0), (t1, v1) in zip(self.points, self.points[1:], strict=False):
            if t <= t1:
                if self.interpolation == "step":
                    return float(v0) if t < t1 else float(v1)
                return v0 + (v1 - v0) * (t - t0) / (t1 - t0)
        return float(self.points[-1][1])


@dataclass(frozen=True, slots=True)
class FaderRun:
    fader: int  # global index: 0-31, 32 = master
    curve: str
    offset_ms: int = 0

    def __post_init__(self) -> None:
        if type(self.fader) is not int or not 0 <= self.fader <= MAX_FADER:
            raise ValueError("Fader must be an integer from 0 to 31, or 32 for master")
        if not isinstance(self.curve, str) or not self.curve:
            raise ValueError("Run needs a curve name")
        if type(self.offset_ms) is not int or not 0 <= self.offset_ms <= MAX_DURATION_MS:
            raise ValueError("Run offset must be whole milliseconds from 0 to one hour")


@dataclass(frozen=True, slots=True)
class Step:
    t_ms: int
    fader: int
    kind: str  # touch_on | move | touch_off
    value: float | None = None


def quantize(value: float) -> int:
    return round(value * FADER_MAX)


def plan(
    curves: dict[str, Curve], runs: list[FaderRun], *, rate_hz: int = 50, touch: bool = True
) -> list[Step]:
    """One timeline for every run. `touch` brackets each run with touch on/off so Logic's
    Touch mode records the movement as an editable automation curve."""
    if not isinstance(runs, list) or not runs:
        raise ValueError("A pass needs at least one fader run")
    if type(rate_hz) is not int or not 1 <= rate_hz <= 100:
        raise ValueError("Rate must be a whole number from 1 to 100 steps per second")
    if len({run.fader for run in runs}) != len(runs):
        raise ValueError("A fader can appear only once per pass")
    period = 1000 / rate_hz
    steps: list[Step] = []
    for run in runs:
        curve = curves.get(run.curve)
        if curve is None:
            raise ValueError(f"Curve {run.curve!r} does not exist")
        duration = curve.duration_ms
        count = int(duration // period)
        times = [round(i * period) for i in range(count + 1)]
        if times[-1] != duration:
            times.append(duration)
        if touch:
            steps.append(Step(run.offset_ms, run.fader, "touch_on"))
        last = None
        for t in times:
            value = curve.value_at(t)
            level = quantize(value)
            if level != last:
                steps.append(Step(run.offset_ms + t, run.fader, "move", value))
                last = level
        if touch:
            steps.append(Step(run.offset_ms + duration, run.fader, "touch_off"))
        if len(steps) > MAX_STEPS:
            raise ValueError("This pass has too many steps; shorten it or lower the rate")
    order = {"touch_on": 0, "move": 1, "touch_off": 2}
    steps.sort(key=lambda s: (s.t_ms, order[s.kind], s.fader))
    return steps
