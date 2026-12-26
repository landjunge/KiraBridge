"""Versioned, declarative batches for the virtual Mackie Control (`kirabridge.mcu-batch/1`).

A batch is data: named channels and a short list of operations from a fixed set. There are no
expressions, loops or code. A preview (dry run) sends nothing at all. A write needs an
independent observation of which tracks the strips really are and of the mixer modes; every
write is verified against what the host reports back, and the first deviation stops the batch.
Nothing here is wired to a tool yet; see docs/MCU-BATCH.md for what the live route can do.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, model_validator

from kirabridge import daw_profiles, mcu

FORMAT = "kirabridge.mcu-batch/1"
MAX_CHANNELS = 32  # one MCU and three XT blocks, no bank switching
MAX_STEPS = 32
STEP_TIMEOUT = 0.5  # seconds to wait for the host's report of one write
BATCH_TIMEOUT = 10.0  # no further step starts after this
LABEL = 6  # characters a strip's display cell holds
PAN_MOVES = 16  # encoder messages one pan step may take
PAN_TICKS = 15  # ticks in one of them


class _Data(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Channel(_Data):
    """Number and name together: the number addresses, the name has to agree.

    `display` is the text the strip really shows. The host abbreviates long names by its own
    rules (for example "ThFiLe"), so it cannot be derived; without it the first six characters
    of the name must be shown.
    """

    number: int = Field(ge=1, le=MAX_CHANNELS)
    name: str = Field(min_length=1, max_length=256)
    display: str | None = Field(default=None, min_length=1, max_length=LABEL)

    @property
    def shown(self) -> str:
        return self.display.rstrip() if self.display else label(self.name)


class _Step(_Data):
    channel: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")


class Read(_Step):
    op: Literal["read"]


class Fader(_Step):
    op: Literal["fader"]
    value: float = Field(ge=0.0, le=1.0)  # fader travel, not decibels


class Switch(_Step):
    op: Literal["mute", "solo"]
    value: StrictBool


class Pan(_Step):
    op: Literal["pan"]
    value: StrictInt = Field(ge=-64, le=63)


class Plugin(_Step):
    op: Literal["plugin"]
    plugin: str = Field(min_length=1, max_length=64)
    parameter: str = Field(min_length=1, max_length=64)
    value: float = Field(ge=0.0, le=1.0)


class Batch(_Data):
    format: Literal["kirabridge.mcu-batch/1"]
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    daw: Literal[tuple(daw_profiles.PROFILES)]  # evidence is per application, not per protocol
    dry_run: StrictBool = True
    channels: dict[str, Channel] = Field(min_length=1, max_length=MAX_CHANNELS)
    steps: list[Annotated[Read | Fader | Switch | Pan | Plugin, Field(discriminator="op")]] = Field(
        min_length=1, max_length=MAX_STEPS
    )

    @model_validator(mode="after")
    def channels_are_distinct_and_known(self):
        if len({c.number for c in self.channels.values()}) != len(self.channels):
            raise ValueError("each channel number may appear once")
        unknown = {s.channel for s in self.steps} - set(self.channels)
        if unknown:
            raise ValueError(f"steps name unknown channels: {sorted(unknown)}")
        return self


CAPABILITY = {"fader": "fader", "mute": "mute", "solo": "solo", "pan": "pan"}
CAPABILITY["plugin"] = "plugin_parameter"


QUIET_AUTOMATION = ("off", "read")  # modes in which moving a fader records nothing
LIVE_LEDS = ("write", "trim", "touch", "latch")


@dataclass(frozen=True)
class Strip:
    """One strip as seen independently of the surface display."""

    position: int  # in the whole mixer, so it also says which bank is shown
    name: str  # the full track name, not the display abbreviation
    automation: str  # "off", "read", "touch", "latch", "write", ...


@dataclass(frozen=True)
class Observation:
    flip: bool
    strips: dict[int, Strip]  # by strip of the surface, counted from 0


class Surface(Protocol):
    """What a control route has to offer. Values are only what the host reported."""

    def supports(self, op: str) -> bool: ...
    def labels(self) -> list[str]:
        """Display names of the strips, counted from the first bank."""

    def recording(self) -> bool: ...
    def hold(self, strip: int, channel: Channel) -> str | None:
        """Why this strip must not be written now, or None."""

    def value(self, strip: int, step: Any, since: float = 0.0) -> Any:
        """The reported value, or None when there is no report since `since`."""

    def write(self, strip: int, step: Any) -> None: ...


class Refused(Exception):
    """The surface cannot be used as it stands; nothing was written."""


def label(name: str) -> str:
    return name[:LABEL].rstrip()


def same(op: str, found: Any, wanted: Any) -> bool:
    if found is None:
        return False
    if op in ("fader", "plugin"):
        return abs(found - wanted) <= mcu.FADER_TOLERANCE
    return found == wanted


def run(
    batch: Batch,
    surface: Surface,
    *,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Check everything that can be checked first, then run the steps once, in order.

    With `dry_run` the surface is only read: no message is sent, so no bank, view or focus
    changes. `write_blockers` says what would keep the real run from writing.
    """
    started = clock()
    rows: list[dict[str, Any]] = []
    profile = daw_profiles.PROFILES[batch.daw]
    wanted = {"track_names"} | {
        CAPABILITY[s.op] for s in batch.steps if s.op in CAPABILITY
    }  # names are what binds a step to its channel
    unverified = sorted(c for c in wanted if profile.surface_status(c) != daw_profiles.OBSERVED)

    held: list[str] = []
    writes = [s for s in batch.steps if s.op != "read"]

    def holds(step: Any) -> str | None:
        channel = batch.channels[step.channel]
        return surface.hold(channel.number - 1, channel)

    def answer(status: str, reason: str | None = None) -> dict[str, Any]:
        return {
            "format": FORMAT,
            "id": batch.id,
            "daw": batch.daw,
            "unverified": unverified,
            "write_blockers": held,
            "status": status,
            "reason": reason,
            "steps": rows,
            "not_run": len(batch.steps) - len(rows),
            "ms": round((clock() - started) * 1000),
        }

    def identity() -> str | None:
        if surface.recording():
            return "recording"
        labels = surface.labels()
        for channel in batch.channels.values():
            strip = channel.number - 1
            if strip >= len(labels):
                return f"channel {channel.number} is not on the surface"
            if labels[strip] != channel.shown:
                return f"channel {channel.number} is not {channel.name!r}"
            if labels.count(labels[strip]) > 1:
                return f"the display name {labels[strip]!r} appears on more than one strip"
        return None

    def blocked() -> str | None:
        # The host briefly replaces the names with a message of its own; give it a moment.
        since = clock()
        while (reason := identity()) and reason != "recording":
            if clock() - since >= STEP_TIMEOUT:
                break
            sleep(0.02)
        return reason

    if profile.protocol != "mcu":
        return answer("refused", f"{profile.name} needs a {profile.protocol} profile")
    if unverified and not batch.dry_run:
        return answer("refused", f"not verified for {profile.name}: {', '.join(unverified)}")

    try:
        unsupported = sorted({s.op for s in batch.steps if not surface.supports(s.op)} - {"read"})
        if unsupported:
            return answer("refused", f"no confirmed route for: {', '.join(unsupported)}")
        if reason := blocked():
            return answer("refused", reason)
        # A batch never starts with a target whose current value is unknown.
        for step in batch.steps:
            strip = batch.channels[step.channel].number - 1
            if surface.value(strip, step) is None:
                return answer("refused", f"the host has not reported {step.op} of {step.channel}")
        held += sorted({reason for step in writes if (reason := holds(step))})
        if held and not batch.dry_run:
            return answer("refused", "; ".join(held))
    except Refused as exc:
        return answer("refused", str(exc))

    simulated: dict[tuple, Any] = {}
    for index, step in enumerate(batch.steps):
        channel = batch.channels[step.channel]
        strip, begun = channel.number - 1, clock()
        row: dict[str, Any] = {
            "index": index,
            "op": step.op,
            "channel": step.channel,
            "number": channel.number,
            "name": channel.name,
        }
        if begun - started > BATCH_TIMEOUT:
            return answer("aborted", "batch time limit reached")
        if reason := blocked():
            return answer("aborted", reason)
        key = (strip, step.op, getattr(step, "plugin", None), getattr(step, "parameter", None))
        before = simulated.get(key, surface.value(strip, step))
        rows.append(row)
        if step.op == "read":
            row.update(value=surface.value(strip, step), state="read")
        else:
            row.update(before=before, target=step.value)
            if before is None:
                row["state"] = "unreadable"
                return answer("aborted", "the current value is no longer reported")
            if same(step.op, before, step.value):
                row["state"] = "unchanged"
            elif batch.dry_run:
                simulated[key] = step.value
                row["state"] = "would_change"
            else:
                if reason := holds(step):
                    row["state"] = "held"
                    return answer("aborted", reason)
                found, last = None, before
                # A pan turns in relative ticks, so it may take several verified moves.
                for _ in range(PAN_MOVES if step.op == "pan" else 1):
                    sent = clock()
                    try:
                        surface.write(strip, step)
                    except Refused as exc:
                        row["state"] = "unreadable"
                        return answer("aborted", str(exc))
                    while True:
                        found = surface.value(strip, step, since=sent)
                        arrived = found is not None and (step.op == "pan" or found == step.value)
                        if arrived or same(step.op, found, step.value):
                            break
                        if clock() - sent >= STEP_TIMEOUT:
                            break
                        sleep(0.01)
                    if step.op != "pan" or found is None or same(step.op, found, step.value):
                        break
                    # Go on only while every move brings the value closer.
                    if abs(step.value - found) >= abs(step.value - last):
                        break
                    if clock() - started > BATCH_TIMEOUT:
                        break
                    last = found
                row["after"] = found
                if not same(step.op, found, step.value):
                    row["state"] = "no_feedback" if found is None else "mismatch"
                    return answer("aborted", f"step {index}: {row['state']}; not repeated")
                # The value only counts if it still belongs to the same track and mode.
                if reason := blocked() or holds(step):
                    row["state"] = "unconfirmed"
                    return answer("aborted", reason)
                row["state"] = "verified"
        row["ms"] = round((clock() - begun) * 1000)
    return answer("simulated" if batch.dry_run else "completed")


class McuSurfaceRoute:
    """The running virtual Mackie Control, first bank only: fader, mute, solo and pan.

    The display cannot prove which tracks or which bank it shows. `observe` supplies that from
    an independent source; none exists yet, so without it this route only previews. It never
    switches banks or views itself.

    The routes were each observed once against Logic Pro 12.2 (App Atlas
    `kb-logicroutes/1`). Plug-in values were only seen on the surface display, not on screen,
    so they are refused. Record arm and transport do not exist here.
    """

    def __init__(self, bank: Any, *, observe: Callable[[], Observation | None] | None = None):
        self.bank, self._observe = bank, observe
        self._pan_before: dict[int, str] = {}

    def supports(self, op: str) -> bool:
        return op in ("read", "fader", "mute", "solo", "pan")

    def labels(self) -> list[str]:
        """Read only: what the displays show now."""
        found: list[str] = []
        for device in self.bank.devices:
            with device.lock:
                if device.surface.handshake != "confirmed":
                    raise Refused(f"{device.name} has no confirmed connection to the host")
                found += device.surface.display()["strip_upper"]
        return found

    def hold(self, strip: int, channel: Channel) -> str | None:
        main = self.bank.devices[0]
        with main.lock:
            for name in ("flip", *LIVE_LEDS):
                note = mcu.BUTTONS[name]
                if note not in main.surface.led_times:
                    return f"the host has not reported its {name} indicator"
                if main.surface.leds.get(note):
                    return f"{name} is on"
        try:
            seen = self._observe() if self._observe else None
        except Exception as exc:  # noqa: BLE001 - a failing observer means no observation
            return f"the observation failed ({type(exc).__name__})"
        if seen is None:
            return "no independent observation of bank and track identity"
        if seen.flip:
            return "flip is on"
        found = seen.strips.get(strip)
        if found is None:
            return f"channel {channel.number} was not observed"
        if found.position != channel.number:
            return f"another bank is shown: strip {strip + 1} is mixer position {found.position}"
        if found.name != channel.name:
            return f"mixer position {found.position} is not {channel.name!r}"
        if found.automation not in QUIET_AUTOMATION:
            return f"automation mode of channel {channel.number} is {found.automation!r}"
        return None

    def recording(self) -> bool:
        device = self.bank.devices[0]
        with device.lock:
            return bool(device.surface.leds.get(mcu.BUTTONS["record"]))

    def value(self, strip: int, step: Any, since: float = 0.0) -> Any:
        device = self.bank.devices[strip // mcu.STRIPS]
        local, op = strip % mcu.STRIPS, step.op
        with device.lock:
            surface = device.surface
            if op == "pan":
                # Readable only while the surface shows its pan view. It is not switched
                # from here: pressing the current view again leaves it.
                if surface.leds.get(mcu.BUTTONS["assign_pan"]) != 127:
                    return None
                text = surface.display()["strip_lower"][local].strip()
                if since and text == self._pan_before.get(strip):
                    return None
                return int(text) if re.fullmatch(r"[+-]?\d{1,2}", text) else None
            if op in ("read", "fader"):
                at = surface.reported_faders.get(local)
                if at is None or at < since:
                    return None
                return round(surface.faders[local] / mcu.FADER_MAX, 4)
            note = mcu.BUTTONS[f"{op}{local + 1}"]
            at = surface.led_times.get(note)
            if at is None or at < since:
                return None
            # Blinking means something else (for example muted by another solo).
            return {127: True, 0: False}.get(surface.leds.get(note, 0))

    def write(self, strip: int, step: Any) -> None:
        if step.op == "fader":
            self.bank.act("fader", fader=strip, position=step.value)
        elif step.op == "pan":
            current = self.value(strip, step)
            if current is None:
                raise Refused("the pan view is no longer shown")
            device = self.bank.devices[strip // mcu.STRIPS]
            with device.lock:
                lower = device.surface.display()["strip_lower"]
                self._pan_before[strip] = lower[strip % mcu.STRIPS].strip()
            delta = max(-PAN_TICKS, min(PAN_TICKS, step.value - current))
            self.bank.act("vpot", fader=strip, delta=delta)
        else:
            name = f"{step.op}{strip % mcu.STRIPS + 1}"
            self.bank.act("button", name=name, block=strip // mcu.STRIPS)
