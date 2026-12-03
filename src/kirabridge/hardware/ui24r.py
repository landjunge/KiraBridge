import asyncio
import math
import re
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, WebSocketException

from kirabridge.hardware.registry import HardwareAdapter, HardwareObservation

_SUPPORTED_IDENTITIES = {("ui24", "3.3.8293-ui24"), ("ui24", "3.5.8328-ui24")}
_KEEPALIVE = "3:::ALIVE"
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


class ReadOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channels: list[Annotated[int, Field(strict=True, ge=1, le=24)]] = Field(
        default_factory=lambda: list(range(1, 25)), min_length=1, max_length=24
    )
    timeout: Annotated[float, Field(gt=0, allow_inf_nan=False)] = 5.0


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


class _MixerState:
    def __init__(self, channels: tuple[int, ...]):
        self.channels = channels
        self.keys = {
            f"i.{channel - 1}.{parameter}": (channel, parameter)
            for channel in channels
            for parameter in ("mix", "mute")
        }
        self.identity: dict[str, str] = {}
        self.values: dict[tuple[int, str], float | bool] = {}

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


async def read(target: str, config: ReadOptions) -> HardwareObservation:
    uri = _websocket_uri(target)
    state = _MixerState(tuple(dict.fromkeys(config.channels)))
    try:
        async with _DirectConnection(
            uri, open_timeout=config.timeout, close_timeout=1, ping_interval=None, proxy=None
        ) as socket:
            reason = await _observe(socket, state, config.timeout)
    except (TimeoutError, OSError, WebSocketException):
        reason = "connection_error"
    return state.result(reason)


ADAPTER = HardwareAdapter(
    id="soundcraft-ui24r",
    name="Soundcraft Ui24R",
    transport="websocket",
    capabilities=("device.identity.read", "mixer.input.fader.read", "mixer.input.mute.read"),
    read_options=ReadOptions,
    reader=read,
)
