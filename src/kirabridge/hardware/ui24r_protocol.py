"""Transport and state readback shared by the Ui24R operations."""

import asyncio
import base64
import binascii
import math
import re
from collections.abc import Callable, Iterable, Mapping
from urllib.parse import urlsplit

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, WebSocketException

from kirabridge.hardware.registry import HardwareObservation

SUPPORTED_IDENTITIES = {("ui24", "3.3.8293-ui24"), ("ui24", "3.5.8328-ui24")}
KEEPALIVE = "3:::ALIVE"
CONNECTION_ERRORS = (TimeoutError, OSError, WebSocketException)
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
WireValue = float | int | bool | str

# Counts in the first seven bytes of an eight-byte header. Each channel
# record has additional gate, compressor or peak flags after its VU values.
_METER_LAYOUT = (
    ("input", 24, 6, ("pre", "post", "post_fader")),
    ("player", 2, 6, ("pre", "post", "post_fader")),
    ("subgroup", 6, 7, ("post_left", "post_right", "post_fader_left", "post_fader_right")),
    ("fx", 4, 7, ("post_left", "post_right", "post_fader_left", "post_fader_right")),
    ("aux", 10, 5, ("post", "post_fader")),
    ("main", 2, 5, ("post", "post_fader")),
    ("line", 2, 6, ("pre", "post", "post_fader")),
)
_VU_SCALE = 0.004167508166392142


def websocket_uri(target: str) -> str:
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


def connection(uri: str, timeout: float) -> _DirectConnection:
    return _DirectConnection(
        uri, open_timeout=timeout, close_timeout=1, ping_interval=None, proxy=None
    )


def _decode_meters(encoded: str) -> dict[str, list[dict[str, float]]] | None:
    try:
        packet = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        return None
    if packet[:7] != bytes(count for _, count, _, _ in _METER_LAYOUT):
        return None
    if len(packet) != 8 + sum(count * stride for _, count, stride, _ in _METER_LAYOUT):
        return None
    offset = 8
    groups = {}
    for group, count, stride, fields in _METER_LAYOUT:
        rows = []
        for _ in range(count):
            rows.append(
                {field: packet[offset + index] * _VU_SCALE for index, field in enumerate(fields)}
            )
            offset += stride
        groups[group] = rows
    return groups


class StateWatch:
    def __init__(self, keys: Iterable[str] = (), *, meters: bool = False):
        self.keys = frozenset(keys)
        self.with_meters = meters
        self.identity: dict[str, str] = {}
        self.values: dict[str, WireValue] = {}
        self.meters: dict[str, list[dict[str, float]]] | None = None

    @property
    def status(self) -> str:
        if len(self.identity) != 2:
            return "waiting_for_identity"
        if (self.identity["model"], self.identity["firmware"]) not in SUPPORTED_IDENTITIES:
            return "unsupported_identity"
        if self.keys <= self.values.keys() and (not self.with_meters or self.meters is not None):
            return "ready"
        return "waiting_for_state"

    def receive(self, payload: str | bytes) -> None:
        if not isinstance(payload, str) or not payload.startswith("3:::"):
            return
        for line in payload[4:].split("\n"):
            command, separator, body = line.rstrip("\r").partition("^")
            if not separator:
                continue
            if command == "VU2" and self.with_meters:
                self.meters = _decode_meters(body) or self.meters
                continue
            key, separator, value = body.partition("^")
            if not separator:
                continue
            if command == "SETS" and key in ("model", "firmware") and value and "^" not in value:
                if key in self.identity and self.identity[key] != value:
                    self.values.clear()
                    self.meters = None
                self.identity[key] = value
            elif key in self.keys and command in ("SETS", "SETD"):
                self.values.pop(key, None)
                if command == "SETS":
                    self.values[key] = value
                elif command == "SETD" and _NUMBER.fullmatch(value):
                    number = float(value)
                    if math.isfinite(number):
                        self.values[key] = number


async def observe(
    socket,
    state: StateWatch,
    timeout: float,
    complete: Callable[[StateWatch], bool] | None = None,
) -> str:
    loop = asyncio.get_running_loop()
    next_keepalive = loop.time() + 1
    try:
        async with asyncio.timeout(timeout):
            while True:
                status = state.status
                if status == "unsupported_identity" or (
                    status == "ready" and (complete is None or complete(state))
                ):
                    return status
                until_keepalive = next_keepalive - loop.time()
                if until_keepalive <= 0:
                    await socket.send(KEEPALIVE)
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


async def observe_direct(
    uri: str,
    state: StateWatch,
    timeout: float,
    complete: Callable[[StateWatch], bool] | None = None,
) -> str:
    try:
        async with connection(uri, timeout) as socket:
            return await observe(socket, state, timeout, complete)
    except CONNECTION_ERRORS:
        return "connection_error"


def wire_equal(observed: WireValue | None, expected: WireValue) -> bool:
    if isinstance(expected, str):
        return observed == expected
    if not isinstance(observed, (int, float)):
        return False
    if isinstance(expected, (int, bool)):
        return observed == expected
    return math.isclose(observed, expected, abs_tol=1e-6, rel_tol=0)


def setting_frame(key: str, value: WireValue) -> str:
    if isinstance(value, str):
        return f"3:::SETS^{key}^{value}"
    if isinstance(value, bool):
        value = int(value)
    return f"3:::SETD^{key}^{value}"


async def apply_settings(
    target: str,
    timeout: float,
    requested: Mapping[str, WireValue],
    *,
    required: Iterable[str] = (),
    plan: Callable[[StateWatch], Mapping[str, WireValue] | str] | None = None,
) -> HardwareObservation:
    """Apply absolute values, optionally including topology discovered on the write session."""
    uri = websocket_uri(target)
    required = tuple(required)
    initial = StateWatch((*requested, *required))
    result: dict = {"requested": dict(requested), "attempted_fields": []}
    try:
        async with connection(uri, timeout) as socket:
            reason = await observe(socket, initial, timeout)
            if reason != "ready":
                return HardwareObservation("not_sent", {**result, "reason": reason})
            selected = plan(initial) if plan is not None else requested
            if isinstance(selected, str):
                return HardwareObservation("not_sent", {**result, "reason": selected})
            if not selected.keys() <= initial.values.keys():
                return HardwareObservation("not_sent", {**result, "reason": "missing_baseline"})
            if any(
                isinstance(value, str) != isinstance(initial.values[key], str)
                for key, value in selected.items()
            ):
                return HardwareObservation("not_sent", {**result, "reason": "invalid_baseline"})
            result["requested"] = dict(selected)
            result["previous"] = {key: initial.values[key] for key in selected}
            result["observed_identity"] = initial.identity
            to_send = {
                key: value
                for key, value in selected.items()
                if not wire_equal(initial.values[key], value)
            }
            if not to_send:
                return HardwareObservation("already_set", result)
            async with asyncio.timeout(timeout):
                for key, value in to_send.items():
                    result["attempted_fields"].append(key)
                    await socket.send(setting_frame(key, value))
    except CONNECTION_ERRORS:
        if not result["attempted_fields"]:
            return HardwareObservation("not_sent", {**result, "reason": "connection_error"})

    baseline = {key: initial.values[key] for key in required if key not in selected}
    expected = {**baseline, **selected}
    readback = StateWatch(expected)
    reason = await observe_direct(
        uri,
        readback,
        timeout,
        lambda state: (
            state.identity != initial.identity
            or all(wire_equal(state.values.get(key), value) for key, value in expected.items())
        ),
    )
    if readback.identity != initial.identity and len(readback.identity) == 2:
        return HardwareObservation("unknown", {**result, "reason": "identity_changed"})
    result["observed"] = readback.values
    if reason == "ready":
        return HardwareObservation("confirmed", result)
    if readback.status == "ready":
        reason = "readback_mismatch"
    return HardwareObservation("unknown", {**result, "reason": reason})
