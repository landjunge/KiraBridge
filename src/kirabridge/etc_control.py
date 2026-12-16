"""Local ETC Eos OSC 1.1 client. TCP SLIP to ETCnomad's third-party port."""

from __future__ import annotations

import asyncio
import math
import re
import struct
from dataclasses import dataclass

MAX_PACKET = 65536
SLIP_END, SLIP_ESC, SLIP_ESC_END, SLIP_ESC_ESC = 0xC0, 0xDB, 0xDC, 0xDD


@dataclass(frozen=True)
class OSCMessage:
    address: str
    arguments: tuple[object, ...] = ()


def _padded(data: bytes) -> bytes:
    return data + b"\0" * (-len(data) % 4)


def encode(message: OSCMessage) -> bytes:
    if not message.address.startswith("/") or "\0" in message.address:
        raise ValueError("OSC address must begin with a slash")
    tags = [","]
    args = bytearray()
    for value in message.arguments:
        if isinstance(value, bool):
            tags.append("T" if value else "F")
        elif isinstance(value, int):
            if not -(2**31) <= value < 2**31:
                raise ValueError("OSC integer outside int32 range")
            tags.append("i")
            args.extend(struct.pack(">i", value))
        elif isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError("OSC float must be finite")
            tags.append("f")
            args.extend(struct.pack(">f", value))
        elif isinstance(value, str):
            tags.append("s")
            args.extend(_padded(value.encode("utf-8") + b"\0"))
        else:
            raise TypeError("OSC supports string, int32, float32 and bool arguments")
    packet = (
        _padded(message.address.encode() + b"\0") + _padded("".join(tags).encode() + b"\0") + args
    )
    if len(packet) > MAX_PACKET:
        raise ValueError("OSC packet exceeds limit")
    return (
        bytes([SLIP_END])
        + packet.replace(bytes([SLIP_ESC]), bytes([SLIP_ESC, SLIP_ESC_ESC])).replace(
            bytes([SLIP_END]), bytes([SLIP_ESC, SLIP_ESC_END])
        )
        + bytes([SLIP_END])
    )


def decode_slip(data: bytes) -> list[OSCMessage]:
    messages = []
    frame = bytearray()
    active = False
    i = 0
    while i < len(data):
        b = data[i]
        i += 1
        if b == SLIP_END:
            if active and frame:
                messages.append(_decode_osc(bytes(frame)))
            frame.clear()
            active = True
        elif active and b == SLIP_ESC:
            if i == len(data):
                break
            escaped = data[i]
            i += 1
            if escaped == SLIP_ESC_END:
                frame.append(SLIP_END)
            elif escaped == SLIP_ESC_ESC:
                frame.append(SLIP_ESC)
            else:
                raise ValueError("invalid SLIP escape")
        elif active:
            frame.append(b)
            if len(frame) > MAX_PACKET:
                raise ValueError("OSC packet exceeds limit")
    return messages


class SlipStreamDecoder:
    """Keep partial TCP frames between reads while bounding buffered input."""

    def __init__(self) -> None:
        self.pending = bytearray()
        self.active = False

    def feed(self, data: bytes) -> list[OSCMessage]:
        messages = []
        for byte in data:
            if byte == SLIP_END:
                if self.active and self.pending:
                    messages.extend(
                        decode_slip(bytes([SLIP_END]) + self.pending + bytes([SLIP_END]))
                    )
                self.pending.clear()
                self.active = True
            elif self.active:
                self.pending.append(byte)
                if len(self.pending) > MAX_PACKET * 2:
                    raise ValueError("incomplete SLIP frame exceeds limit")
        return messages


def _read_string(data: bytes, pos: int) -> tuple[str, int]:
    end = data.find(b"\0", pos)
    if end < 0:
        raise ValueError("unterminated OSC string")
    value = data[pos:end].decode("utf-8")
    return value, (end + 4) & ~3


def _decode_osc(data: bytes) -> OSCMessage:
    address, pos = _read_string(data, 0)
    tags, pos = _read_string(data, pos)
    if not address.startswith("/") or not tags.startswith(","):
        raise ValueError("invalid OSC message")
    values = []
    for tag in tags[1:]:
        if tag in "ifs":
            if tag == "s":
                value, pos = _read_string(data, pos)
            else:
                if pos + 4 > len(data):
                    raise ValueError("truncated OSC argument")
                value = struct.unpack_from(">i" if tag == "i" else ">f", data, pos)[0]
                pos += 4
            values.append(value)
        elif tag in "TF":
            values.append(tag == "T")
        elif tag == "b":
            if pos + 4 > len(data):
                raise ValueError("truncated OSC blob")
            n = struct.unpack_from(">i", data, pos)[0]
            pos += 4
            if n < 0 or n > MAX_PACKET or pos + n > len(data):
                raise ValueError("invalid OSC blob")
            values.append(data[pos : pos + n])
            pos = (pos + n + 3) & ~3
        else:
            raise ValueError(f"unsupported OSC type tag {tag!r}")
    if pos != len(data):
        raise ValueError("trailing OSC data")
    return OSCMessage(address, tuple(values))


def _channel_set(expression: str) -> set[int]:
    channels = set()
    for first, last in re.findall(r"(?<!\d)(\d+)(?:-(\d+))?", expression):
        start, end = int(first), int(last or first)
        if end >= start and end - start <= 99999:
            channels.update(range(start, end + 1))
    return channels


async def request(messages: list[OSCMessage], *, timeout: float = 2.0) -> list[OSCMessage]:
    """Query local ETCnomad only. TCP 3037 is ETC's third-party OSC port."""
    if not 0.1 <= timeout <= 10 or not messages:
        raise ValueError("invalid OSC request")
    reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", 3037), timeout)
    try:
        writer.write(b"".join(encode(item) for item in messages))
        await writer.drain()
        replies = []
        decoder = SlipStreamDecoder()
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            try:
                chunk = await asyncio.wait_for(
                    reader.read(8192), max(0.05, deadline - asyncio.get_running_loop().time())
                )
            except asyncio.TimeoutError:
                break
            if not chunk:
                break
            replies.extend(decoder.feed(chunk))
        return replies
    finally:
        writer.close()
        await writer.wait_closed()


async def status() -> dict:
    replies = await request([OSCMessage("/eos/ping"), OSCMessage("/eos/get/version")])
    version = next(
        (
            str(m.arguments[0])
            for m in replies
            if m.address == "/eos/out/get/version" and m.arguments
        ),
        None,
    )
    show = next(
        (str(m.arguments[0]) for m in replies if m.address == "/eos/out/show/name" and m.arguments),
        None,
    )
    user = next(
        (m.arguments[0] for m in replies if m.address == "/eos/out/user" and m.arguments), None
    )
    return {
        "connected": any(m.address == "/eos/out/ping" for m in replies),
        "version": version,
        "show": show,
        "user": user,
        "messages_received": len(replies),
        "host": "127.0.0.1",
        "port": 3037,
    }


async def _require_show(expected_show: str) -> dict:
    current = await status()
    if not current["connected"]:
        raise ConnectionError("ETCnomad did not answer OSC ping")
    if current["show"] != expected_show:
        raise ValueError("ETC show changed; inspect etc_status and retry deliberately")
    return current


async def show_inventory(expected_show: str) -> dict:
    """Read counts of key show-data collections without editing the show."""
    if not expected_show or len(expected_show) > 160:
        raise ValueError("provide the exact current show name")
    current = await status()
    if not current["connected"]:
        raise ConnectionError("ETCnomad did not answer OSC ping")
    if current["show"] != expected_show:
        raise ValueError("ETC show changed; inspect etc_status and retry deliberately")
    paths = (
        "patch/count",
        "group/count",
        "cuelist/count",
        "cue/1/count",
        "ip/count",
        "cp/count",
        "fp/count",
        "bp/count",
        "preset/count",
        "fx/count",
    )
    replies = await request([OSCMessage(f"/eos/get/{path}") for path in paths])
    counts = {}
    for path in paths:
        address = f"/eos/out/get/{path}"
        reply = next(
            (
                message
                for message in reversed(replies)
                if message.address == address and message.arguments
            ),
            None,
        )
        if reply is not None:
            counts[path.removesuffix("/count").replace("/", "_")] = reply.arguments[0]
    missing = [
        path for path in paths if path.removesuffix("/count").replace("/", "_") not in counts
    ]
    return {
        "verified": not missing,
        "show": expected_show,
        "version": current["version"],
        "counts": counts,
        "missing": missing,
    }


async def select_channel(channel: int, expected_show: str) -> dict:
    """Select one channel on the open local show without changing its level."""
    if isinstance(channel, bool) or not 1 <= channel <= 99999:
        raise ValueError("channel must be between 1 and 99999")
    if not expected_show or len(expected_show) > 160:
        raise ValueError("provide the exact current show name")
    before = await _require_show(expected_show)
    replies = await request([OSCMessage("/eos/newcmd", (f"Chan {channel} Enter",))])
    command = next(
        (m for m in reversed(replies) if m.address == "/eos/out/cmd" and m.arguments), None
    )
    if command is not None and len(command.arguments) > 1 and command.arguments[1] != 0:
        return {
            "verified": False,
            "channel": channel,
            "reason": "command_rejected",
            "command_feedback": str(command.arguments[0]),
        }
    await _require_show(expected_show)
    replies = await request([OSCMessage("/eos/get/chans")])
    selected = next(
        (str(m.arguments[0]) for m in replies if m.address == "/eos/out/get/chans" and m.arguments),
        None,
    )
    if selected is None:
        return {"verified": False, "channel": channel, "reason": "selection_readback_missing"}
    return {
        "verified": selected == str(channel),
        "channel": channel,
        "selected_channels": selected,
        "show": before["show"],
        "note": "Selection only; no level, cue or output command was sent.",
    }


async def record_group(channels: list[int], group: int, expected_show: str) -> dict:
    """Record a new channel group, refusing to overwrite an existing group list."""
    if not expected_show or len(expected_show) > 160:
        raise ValueError("provide the exact current show name")
    if isinstance(group, bool) or not 1 <= group <= 99999:
        raise ValueError("group must be between 1 and 99999")
    if (
        not channels
        or len(channels) > 64
        or any(
            isinstance(c, bool) or not isinstance(c, int) or not 1 <= c <= 99999 for c in channels
        )
        or len(set(channels)) != len(channels)
    ):
        raise ValueError("provide 1–64 unique channel numbers from 1 to 99999")
    current = await status()
    if not current["connected"]:
        raise ConnectionError("ETCnomad did not answer OSC ping")
    if current["show"] != expected_show:
        raise ValueError("ETC show changed; inspect etc_status and retry deliberately")
    existing = await request([OSCMessage(f"/eos/get/group/{group}")])
    existing_data = next(
        (m for m in existing if m.address.startswith(f"/eos/out/get/group/{group}/channels/")), None
    )
    if existing_data and existing_data.arguments:
        expression = str(existing_data.arguments[-1])
        existing_channels = _channel_set(expression)
        if existing_channels == set(channels):
            return {
                "verified": True,
                "created": False,
                "show": expected_show,
                "group": group,
                "channels": channels,
                "group_readback": expression,
            }
        raise ValueError("target group already exists with different channels; refusing overwrite")
    await _require_show(expected_show)
    chan_expression = " + ".join(str(c) for c in channels)
    command = f"Chan {chan_expression} Record Group {group} Enter"
    replies = await request([OSCMessage("/eos/newcmd", (command,))])
    feedback = next(
        (m for m in reversed(replies) if m.address == "/eos/out/cmd" and m.arguments), None
    )
    if feedback is None or (len(feedback.arguments) > 1 and feedback.arguments[1] != 0):
        return {
            "verified": False,
            "reason": "command_not_confirmed",
            "command_feedback": str(feedback.arguments[0]) if feedback else None,
        }
    await _require_show(expected_show)
    after = await request([OSCMessage("/eos/get/group/count")])
    new_count = next(
        (
            int(m.arguments[0])
            for m in after
            if m.address == "/eos/out/get/group/count" and m.arguments
        ),
        None,
    )
    group_replies = await request([OSCMessage(f"/eos/get/group/{group}")])
    group_data = next(
        (m for m in group_replies if m.address.startswith(f"/eos/out/get/group/{group}/channels/")),
        None,
    )
    readback = str(group_data.arguments[-1]) if group_data and group_data.arguments else None
    found = _channel_set(readback or "")
    members_verified = found == set(channels)
    return {
        "verified": new_count is not None and new_count > 0 and members_verified,
        "created": True,
        "show": expected_show,
        "group": group,
        "channels": channels,
        "group_count": new_count,
        "group_readback": readback,
        "command_feedback": feedback.arguments[0],
    }


async def read_group(group: int, expected_show: str) -> dict:
    """Read a group's stored channel expression and expand simple numeric ranges."""
    if isinstance(group, bool) or not 1 <= group <= 99999:
        raise ValueError("group must be between 1 and 99999")
    current = await status()
    if not current["connected"]:
        raise ConnectionError("ETCnomad did not answer OSC ping")
    if current["show"] != expected_show:
        raise ValueError("ETC show changed; inspect etc_status and retry deliberately")
    replies = await request([OSCMessage(f"/eos/get/group/{group}")])
    data = next(
        (m for m in replies if m.address.startswith(f"/eos/out/get/group/{group}/channels/")), None
    )
    if data is None or not data.arguments:
        return {
            "verified": False,
            "show": expected_show,
            "group": group,
            "reason": "group_readback_missing",
        }
    expression = str(data.arguments[-1])
    members = _channel_set(expression)
    return {
        "verified": bool(members),
        "show": expected_show,
        "group": group,
        "channel_expression": expression,
        "channels": sorted(members),
    }


async def select_group(group: int, expected_show: str) -> dict:
    """Select a stored group and confirm its channels in a separate readback."""
    if isinstance(group, bool) or not 1 <= group <= 99999:
        raise ValueError("group must be between 1 and 99999")
    current = await status()
    if not current["connected"]:
        raise ConnectionError("ETCnomad did not answer OSC ping")
    if current["show"] != expected_show:
        raise ValueError("ETC show changed; inspect etc_status and retry deliberately")
    group_state = await read_group(group, expected_show)
    if not group_state["verified"]:
        return {
            "verified": False,
            "group": group,
            "reason": group_state.get("reason", "group_readback_missing"),
        }
    await _require_show(expected_show)
    command = await request([OSCMessage("/eos/newcmd", (f"Group {group} Enter",))])
    feedback = next(
        (m for m in reversed(command) if m.address == "/eos/out/cmd" and m.arguments), None
    )
    if feedback is not None and len(feedback.arguments) > 1 and feedback.arguments[1] != 0:
        return {
            "verified": False,
            "group": group,
            "reason": "command_rejected",
            "command_feedback": str(feedback.arguments[0]),
        }
    await _require_show(expected_show)
    replies = await request([OSCMessage("/eos/get/chans")])
    selected = next(
        (str(m.arguments[0]) for m in replies if m.address == "/eos/out/get/chans" and m.arguments),
        None,
    )
    return {
        "verified": selected is not None and _channel_set(selected) == set(group_state["channels"]),
        "group": group,
        "selected_channels": selected,
        "expected_channels": group_state["channels"],
        "show": expected_show,
        "note": "Group selection only; no levels or cues were changed.",
    }
