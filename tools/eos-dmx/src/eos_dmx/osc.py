"""Minimal OSC 1.1 client over TCP with SLIP framing.

Eos speaks OSC on TCP port 3037.  This module only implements what the
read-only patch reader needs: encode messages, SLIP-frame them, decode
incoming frames, and wait for a ping barrier.
"""

from __future__ import annotations

import socket
import struct
import time
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Union

SLIP_END = 0xC0
SLIP_ESC = 0xDB
SLIP_ESC_END = 0xDC
SLIP_ESC_ESC = 0xDD

OscArgument = Union[int, float, str, bytes, bool]


class OscError(ValueError):
    """Malformed OSC or SLIP data."""


def _pad4(data: bytes) -> bytes:
    return data + b"\x00" * (4 - (len(data) % 4))


def _osc_string(value: str) -> bytes:
    return _pad4(value.encode("utf-8"))


def slip_encode(payload: bytes) -> bytes:
    """Frame one OSC payload as SLIP, including the trailing END byte."""
    out = bytearray()
    for byte in payload:
        if byte == SLIP_END:
            out += bytes((SLIP_ESC, SLIP_ESC_END))
        elif byte == SLIP_ESC:
            out += bytes((SLIP_ESC, SLIP_ESC_ESC))
        else:
            out.append(byte)
    out.append(SLIP_END)
    return bytes(out)


class SlipDecoder:
    """Incremental SLIP decoder; safe across arbitrary TCP chunk boundaries."""

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._escaped = False

    def feed(self, data: bytes) -> list[bytes]:
        frames: list[bytes] = []
        for byte in data:
            if byte == SLIP_END:
                if self._buffer:
                    frames.append(bytes(self._buffer))
                    self._buffer.clear()
                self._escaped = False
                continue
            if self._escaped:
                if byte == SLIP_ESC_END:
                    self._buffer.append(SLIP_END)
                elif byte == SLIP_ESC_ESC:
                    self._buffer.append(SLIP_ESC)
                else:
                    self._buffer.append(byte)
                self._escaped = False
            elif byte == SLIP_ESC:
                self._escaped = True
            else:
                self._buffer.append(byte)
        return frames


def encode_message(address: str, args: Sequence[OscArgument] = ()) -> bytes:
    """Encode one OSC message (no bundles)."""
    if not address.startswith("/"):
        raise OscError("OSC address must start with '/'")
    tags = ","
    payload = bytearray()
    for arg in args:
        if isinstance(arg, bool):
            tags += "T" if arg else "F"
        elif isinstance(arg, int):
            tags += "i"
            payload += struct.pack(">i", arg)
        elif isinstance(arg, float):
            tags += "f"
            payload += struct.pack(">f", arg)
        elif isinstance(arg, str):
            tags += "s"
            payload += _osc_string(arg)
        elif isinstance(arg, (bytes, bytearray)):
            tags += "b"
            payload += struct.pack(">i", len(arg))
            payload += _pad4(bytes(arg))
        else:
            raise OscError(f"unsupported OSC argument type: {type(arg)!r}")
    return _osc_string(address) + _osc_string(tags) + bytes(payload)


def _read_string(data: bytes, pos: int) -> tuple[str, int]:
    if pos >= len(data):
        raise OscError("truncated OSC string")
    end = data.find(b"\x00", pos)
    if end < 0:
        raise OscError("unterminated OSC string")
    text = data[pos:end].decode("utf-8", "replace")
    return text, (end // 4 + 1) * 4


@dataclass(frozen=True)
class OscMessage:
    address: str
    args: tuple = ()

    @property
    def arguments(self) -> tuple:
        return self.args


def decode_message(data: bytes) -> OscMessage:
    address, pos = _read_string(data, 0)
    tags, pos = _read_string(data, pos)
    if not tags.startswith(","):
        raise OscError("missing type tag string")
    args: list = []
    for tag in tags[1:]:
        if tag == "i":
            args.append(struct.unpack_from(">i", data, pos)[0])
            pos += 4
        elif tag == "f":
            args.append(struct.unpack_from(">f", data, pos)[0])
            pos += 4
        elif tag == "s":
            text, pos = _read_string(data, pos)
            args.append(text)
        elif tag == "b":
            size = struct.unpack_from(">i", data, pos)[0]
            pos += 4
            args.append(bytes(data[pos : pos + size]))
            pos += size + ((4 - size % 4) % 4)
        elif tag == "T":
            args.append(True)
        elif tag == "F":
            args.append(False)
        elif tag in "NIT":
            args.append(None)
        else:
            raise OscError(f"unsupported OSC type tag {tag!r}")
    if pos > len(data):
        raise OscError("truncated OSC arguments")
    return OscMessage(address, tuple(args))


class OscTcpClient:
    """Blocking OSC-over-TCP client with a ping barrier."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 3037,
        *,
        timeout: float = 3.0,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self._socket: socket.socket | None = None
        self._decoder = SlipDecoder()
        self.show_name: str | None = None

    def connect(self) -> None:
        if self._socket is not None:
            return
        self._socket = socket.create_connection((self.host, self.port), self.timeout)
        self._socket.settimeout(0.2)

    def close(self) -> None:
        if self._socket is not None:
            try:
                self._socket.close()
            finally:
                self._socket = None

    def __enter__(self) -> OscTcpClient:
        self.connect()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def send(self, address: str, *args: OscArgument) -> None:
        if self._socket is None:
            raise OscError("client is not connected")
        self._socket.sendall(slip_encode(encode_message(address, args)))

    def receive(self, timeout: float | None = None) -> list[OscMessage]:
        if self._socket is None:
            raise OscError("client is not connected")
        wait = self.timeout if timeout is None else timeout
        deadline = time.monotonic() + wait
        messages: list[OscMessage] = []
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            self._socket.settimeout(min(0.2, remaining))
            try:
                chunk = self._socket.recv(65535)
            except socket.timeout:
                continue
            if not chunk:
                break
            for frame in self._decoder.feed(chunk):
                try:
                    message = decode_message(frame)
                except OscError:
                    continue
                if (
                    message.address == "/eos/out/show/name"
                    and message.args
                    and self.show_name is None
                ):
                    self.show_name = str(message.args[0])
                messages.append(message)
        return messages

    def request_until_ping(
        self,
        address: str,
        *args: OscArgument,
        timeout: float | None = None,
    ) -> list[OscMessage]:
        """Send a request followed by a ping and return everything before the echo.

        Eos answers in send order; the ping echo with our unique token closes
        the answer set even when list packets arrive late.
        """
        token = uuid.uuid4().hex
        self.send(address, *args)
        self.send("/eos/ping", token)
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        collected: list[OscMessage] = []
        while time.monotonic() < deadline:
            for message in self.receive(timeout=0.2):
                if message.address == "/eos/out/ping" and any(
                    str(arg) == token for arg in message.args
                ):
                    return collected
                collected.append(message)
        raise TimeoutError(f"no ping echo for {address} within timeout")

    def request_batch_until_ping(
        self,
        requests: Iterable[tuple[str, tuple]],
        *,
        timeout: float | None = None,
    ) -> list[OscMessage]:
        """Send several requests, then one ping, and collect all replies."""
        token = uuid.uuid4().hex
        for address, args in requests:
            self.send(address, *args)
        self.send("/eos/ping", token)
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        collected: list[OscMessage] = []
        while time.monotonic() < deadline:
            for message in self.receive(timeout=0.2):
                if message.address == "/eos/out/ping" and any(
                    str(arg) == token for arg in message.args
                ):
                    return collected
                collected.append(message)
        raise TimeoutError("no ping echo for batch within timeout")

    def set_user(self, user: int) -> int:
        """Switch this connection to a dedicated Eos user and confirm it.

        Eos scopes ``/eos/user`` to the connection, so the operator's command
        line is untouched.  User 0 is the background user and is rejected.
        """
        if not 1 <= user <= 99:
            raise OscError("user must be between 1 and 99")
        replies = self.request_until_ping("/eos/user", user)
        for message in replies:
            if (
                message.address == "/eos/out/user"
                and message.args
                and message.args[0] == user
            ):
                return user
        raise OscError(f"Eos did not confirm user {user}")
