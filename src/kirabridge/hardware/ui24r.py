import asyncio
import math
import re
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StrictBool
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, WebSocketException

from kirabridge.hardware.registry import (
    HardwareAdapter,
    HardwareObservation,
    HardwareWriteOperation,
)

_SUPPORTED_IDENTITIES = {("ui24", "3.3.8293-ui24"), ("ui24", "3.5.8328-ui24")}
_KEEPALIVE = "3:::ALIVE"
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
InputChannel = Annotated[int, Field(strict=True, ge=1, le=24)]
ObservationTimeout = Annotated[float, Field(gt=0, allow_inf_nan=False)]


class ReadOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channels: list[InputChannel] = Field(
        default_factory=lambda: list(range(1, 25)), min_length=1, max_length=24
    )
    timeout: ObservationTimeout = 5.0


class SetMuteOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel: InputChannel
    muted: StrictBool
    timeout: ObservationTimeout = 5.0


class SetFadersOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channels: list[InputChannel] = Field(min_length=1, max_length=24)
    level: Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)]
    timeout: ObservationTimeout = 5.0


def _websocket_uri(target: str) -> str:
    uri = urlsplit(f"ws://{target}")
    port = uri.port
    if (
        not uri.hostname
        or port == 0
        or uri.username is not None
        or uri.path
        or uri.query
        or uri.fragment
    ):
        raise ValueError("Ui24R target must be a hostname or IP address, optionally with a port")
    return uri.geturl()


class _DirectConnection(connect):
    def process_redirect(self, exc: Exception) -> Exception:
        return exc


def _connection(uri: str, timeout: float) -> _DirectConnection:
    return _DirectConnection(
        uri, open_timeout=timeout, close_timeout=1, ping_interval=None, proxy=None
    )


class _MixerState:
    def __init__(self, channels: tuple[int, ...], parameters: tuple[str, ...] = ("mix", "mute")):
        self.channels = channels
        self.keys = {
            f"i.{channel - 1}.{parameter}": (channel, parameter)
            for channel in channels
            for parameter in parameters
        }
        self.identity: dict[str, str] = {}
        self.values: dict[tuple[int, str], float | int | bool] = {}

    @property
    def status(self) -> str:
        if len(self.identity) != 2:
            return "waiting_for_identity"
        if (self.identity["model"], self.identity["firmware"]) not in _SUPPORTED_IDENTITIES:
            return "unsupported_identity"
        return "ready" if len(self.values) == len(self.keys) else "waiting_for_state"

    def receive(self, payload: str | bytes) -> None:
        if not isinstance(payload, str) or not payload.startswith("3:::"):
            return
        for line in payload[4:].split("\n"):
            fields = line.rstrip("\r").split("^", 2)
            if len(fields) != 3:
                continue
            command, key, value = fields
            if command == "SETS" and key in ("model", "firmware") and value and "^" not in value:
                if key in self.identity and self.identity[key] != value:
                    self.values.clear()
                self.identity[key] = value
            elif command == "SETD" and key in self.keys:
                parameter = self.keys[key]
                if parameter[1] == "mute":
                    if value in ("0", "1"):
                        self.values[parameter] = value == "1"
                elif parameter[1] == "stereoIndex":
                    if value in ("-1", "0", "1"):
                        self.values[parameter] = int(value)
                elif _NUMBER.fullmatch(value):
                    number = float(value)
                    if math.isfinite(number) and 0 <= number <= 1:
                        self.values[parameter] = number

    def result(self, reason: str) -> HardwareObservation:
        status = self.status if reason != "connection_error" else "disconnected"
        confirmed = status in ("waiting_for_state", "ready")
        values = self.values if confirmed else {}
        data = {
            "end_reason": reason,
            "source": "websocket_inbound",
            "observed_identity": {
                "model": self.identity.get("model"),
                "firmware": self.identity.get("firmware"),
            },
            "channels": {
                str(channel): {
                    "fader_normalized": values.get((channel, "mix")),
                    "mute": values.get((channel, "mute")),
                }
                for channel in self.channels
            },
        }
        return HardwareObservation(status=status, data=data)


async def _observe(socket, state: _MixerState, timeout: float) -> str:
    loop = asyncio.get_running_loop()
    next_keepalive = loop.time() + 1
    try:
        async with asyncio.timeout(timeout):
            while state.status not in ("ready", "unsupported_identity"):
                until_keepalive = next_keepalive - loop.time()
                if until_keepalive <= 0:
                    await socket.send(_KEEPALIVE)
                    next_keepalive = loop.time() + 1
                    continue
                try:
                    payload = await asyncio.wait_for(socket.recv(), timeout=until_keepalive)
                except TimeoutError:
                    continue
                state.receive(payload)
    except TimeoutError:
        return "observation_timeout"
    except ConnectionClosed:
        return "peer_closed"
    return state.status


async def _observe_direct(uri: str, state: _MixerState, timeout: float) -> str:
    try:
        async with _connection(uri, timeout) as socket:
            return await _observe(socket, state, timeout)
    except (TimeoutError, OSError, WebSocketException):
        return "connection_error"


async def read(target: str, config: ReadOptions) -> HardwareObservation:
    uri = _websocket_uri(target)
    state = _MixerState(tuple(dict.fromkeys(config.channels)))
    reason = await _observe_direct(uri, state, config.timeout)
    return state.result(reason)


async def set_mute(target: str, config: SetMuteOptions) -> HardwareObservation:
    uri = _websocket_uri(target)
    channel = config.channel
    initial = _MixerState((channel,), ("mute", "stereoIndex"))
    scope = {"channel": channel, "requested_muted": config.muted}
    write_attempted = False
    try:
        async with _connection(uri, config.timeout) as socket:
            reason = await _observe(socket, initial, config.timeout)
            if reason != "ready":
                return HardwareObservation("not_sent", {**scope, "reason": reason})
            if initial.values[channel, "mute"] is config.muted:
                return HardwareObservation("already_set", {**scope, "muted": config.muted})
            if initial.values[channel, "stereoIndex"] != -1:
                return HardwareObservation("not_sent", {**scope, "reason": "stereo_linked"})
            write_attempted = True
            frame = f"3:::SETD^i.{channel - 1}.mute^{int(config.muted)}"
            await asyncio.wait_for(socket.send(frame), timeout=config.timeout)
    except (TimeoutError, OSError, WebSocketException):
        if not write_attempted:
            return HardwareObservation("not_sent", {**scope, "reason": "connection_error"})

    # A new connection supplies independent state even if sending or closing was uncertain.
    readback = _MixerState((channel,), ("mute", "stereoIndex"))
    reason = await _observe_direct(uri, readback, config.timeout)
    result = {**scope, "previous_muted": initial.values[channel, "mute"]}
    if reason != "ready":
        return HardwareObservation("unknown", {**result, "reason": reason})
    if readback.identity != initial.identity:
        return HardwareObservation("unknown", {**result, "reason": "identity_changed"})
    if readback.values[channel, "stereoIndex"] != -1:
        return HardwareObservation("unknown", {**result, "reason": "stereo_link_changed"})
    observed = readback.values[channel, "mute"]
    if observed is not config.muted:
        return HardwareObservation(
            "unknown", {**result, "reason": "readback_mismatch", "muted": observed}
        )
    return HardwareObservation("confirmed", {**result, "muted": observed})


async def set_faders(target: str, config: SetFadersOptions) -> HardwareObservation:
    uri = _websocket_uri(target)
    channels = tuple(dict.fromkeys(config.channels))
    initial = _MixerState(channels, ("mix", "stereoIndex"))
    scope = {"channels": list(channels), "requested_level": config.level}
    attempted: list[int] = []
    try:
        async with _connection(uri, config.timeout) as socket:
            reason = await _observe(socket, initial, config.timeout)
            if reason != "ready":
                return HardwareObservation("not_sent", {**scope, "reason": reason})
            changes = [
                channel for channel in channels if initial.values[channel, "mix"] != config.level
            ]
            if not changes:
                return HardwareObservation("already_set", scope)
            for channel in changes:
                stereo_index = initial.values[channel, "stereoIndex"]
                if stereo_index != -1:
                    partner = channel + (1 if stereo_index == 0 else -1)
                    if partner not in channels:
                        return HardwareObservation(
                            "not_sent", {**scope, "reason": "stereo_partner_outside_selection"}
                        )
            async with asyncio.timeout(config.timeout):
                for channel in changes:
                    attempted.append(channel)
                    await socket.send(f"3:::SETD^i.{channel - 1}.mix^{config.level}")
    except (TimeoutError, OSError, WebSocketException):
        if not attempted:
            return HardwareObservation("not_sent", {**scope, "reason": "connection_error"})

    result = {**scope, "attempted_channels": attempted}
    readback = _MixerState(channels, ("mix",))
    reason = await _observe_direct(uri, readback, config.timeout)
    if reason != "ready":
        return HardwareObservation("unknown", {**result, "reason": reason})
    if readback.identity != initial.identity:
        return HardwareObservation("unknown", {**result, "reason": "identity_changed"})
    values = {str(channel): readback.values[channel, "mix"] for channel in channels}
    result = {**result, "observed_levels": values}
    if any(
        not math.isclose(value, config.level, rel_tol=0, abs_tol=1e-6) for value in values.values()
    ):
        return HardwareObservation("unknown", {**result, "reason": "readback_mismatch"})
    return HardwareObservation("confirmed", result)


ADAPTER = HardwareAdapter(
    id="soundcraft-ui24r",
    name="Soundcraft Ui24R",
    transport="websocket",
    capabilities=(
        "device.identity.read",
        "mixer.input.fader.read",
        "mixer.input.mute.read",
        "mixer.input.mute.set",
        "mixer.input.fader.set",
    ),
    read_options=ReadOptions,
    reader=read,
    write_operations=(
        HardwareWriteOperation(
            id="mixer.input.mute.set",
            name="Set the mute of an unlinked input",
            options=SetMuteOptions,
            writer=set_mute,
        ),
        HardwareWriteOperation(
            id="mixer.input.fader.set",
            name="Set the fader level of selected inputs",
            options=SetFadersOptions,
            writer=set_faders,
        ),
    ),
)
