"""Local ETC Eos OSC 1.1 client. TCP SLIP to ETCnomad's third-party port."""

from __future__ import annotations

import asyncio
import math
import re
import struct
import time
from dataclasses import dataclass

from kirabridge.bridge_core.models import UncertainExecution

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


async def request(
    messages: list[OSCMessage], *, timeout: float = 2.0, on_attempt=None
) -> list[OSCMessage]:
    """Query local ETCnomad only. TCP 3037 is ETC's third-party OSC port."""
    if not 0.1 <= timeout <= 10 or not messages:
        raise ValueError("invalid OSC request")
    reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", 3037), timeout)
    try:
        writer.write(b"".join(encode(item) for item in messages))
        if on_attempt is not None:
            on_attempt()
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


def _session(expected_show: str):
    """Open KiraBridge's own-user Eos session (see ``etc_session``)."""
    from kirabridge.etc_session import EosSession

    return EosSession(expected_show)


def _first_arg(replies: list[OSCMessage], address: str) -> object | None:
    return next((m.arguments[0] for m in replies if m.address == address and m.arguments), None)


def _group_state(replies: list[OSCMessage], group: int) -> dict:
    """Interpret ``/eos/get/group/<n>`` replies after joining split list packets."""
    from kirabridge.etc_session import assemble_lists

    records = assemble_lists(replies)
    metadata = records.get(f"/eos/out/get/group/{group}")
    members = records.get(f"/eos/out/get/group/{group}/channels")
    expression = None
    if members is not None and members.complete:
        expression = ", ".join(str(item) for item in members.arguments[2:])
    return {
        "exists": metadata is not None or members is not None,
        "complete": all(r.complete for r in (metadata, members) if r is not None),
        "has_metadata": metadata is not None and metadata.complete,
        "expression": expression,
    }


def _command_failure(feedback, **context) -> dict | None:
    if feedback is None:
        return {**context, "verified": False, "reason": "command_not_confirmed"}
    if feedback.error:
        return {
            **context,
            "verified": False,
            "reason": "command_rejected",
            "command_feedback": feedback.text,
        }
    return None


async def select_channel(channel: int, expected_show: str, *, on_attempt=None) -> dict:
    """Select one channel as KiraBridge's own Eos user without changing its level."""
    if isinstance(channel, bool) or not 1 <= channel <= 99999:
        raise ValueError("channel must be between 1 and 99999")
    if not expected_show or len(expected_show) > 160:
        raise ValueError("provide the exact current show name")
    before = await _require_show(expected_show)
    async with _session(expected_show) as session:
        if on_attempt is not None:
            on_attempt()
        feedback = await session.command(f"Chan {channel} Enter")
        if failure := _command_failure(feedback, channel=channel):
            return failure
        await _require_show(expected_show)
        # Selection belongs to the session's user, so read it on the same connection.
        selected = _first_arg(await session.get("chans"), "/eos/out/get/chans")
        user = session.user
    if selected is None:
        return {"verified": False, "channel": channel, "reason": "selection_readback_missing"}
    return {
        "verified": str(selected) == str(channel),
        "channel": channel,
        "selected_channels": str(selected),
        "show": before["show"],
        "eos_user": user,
        "command_feedback": feedback.text,
        "note": "Selection only; no level, cue or output command was sent.",
    }


async def record_group(
    channels: list[int], group: int, expected_show: str, *, on_attempt=None
) -> dict:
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
    await _require_show(expected_show)
    reads = (OSCMessage("/eos/get/group/count"), OSCMessage(f"/eos/get/group/{group}"))
    async with _session(expected_show) as session:
        existing = await session.exchange(*reads)
        old_count = _first_arg(existing, "/eos/out/get/group/count")
        state = _group_state(existing, group)
        if state["expression"] is not None:
            if _channel_set(state["expression"]) == set(channels):
                return {
                    "verified": True,
                    "created": False,
                    "show": expected_show,
                    "group": group,
                    "channels": channels,
                    "group_readback": state["expression"],
                }
            raise ValueError(
                "target group already exists with different channels; refusing overwrite"
            )
        if state["exists"]:
            raise ValueError("target group already exists without verifiable matching channels")
        if not isinstance(old_count, int) or isinstance(old_count, bool):
            raise ValueError("group inventory count was not confirmed; refusing to record")
        await _require_show(expected_show)
        chan_expression = " + ".join(str(c) for c in channels)
        if on_attempt is not None:
            on_attempt()
        feedback = await session.command(f"Chan {chan_expression} Record Group {group} Enter")
        if failure := _command_failure(feedback, group=group, channels=channels):
            return failure
        await _require_show(expected_show)
        after = await session.exchange(*reads)
    new_count = _first_arg(after, "/eos/out/get/group/count")
    created = _group_state(after, group)
    readback = created["expression"]
    members_verified = _channel_set(readback or "") == set(channels)
    verified = (
        new_count == old_count + 1
        and created["has_metadata"]
        and created["complete"]
        and members_verified
    )
    return {
        "verified": verified,
        "created": verified,
        "reason": None if verified else "group_creation_readback_incomplete",
        "show": expected_show,
        "group": group,
        "channels": channels,
        "previous_group_count": old_count,
        "group_count": new_count,
        "group_readback": readback,
        "command_feedback": feedback.text,
    }


async def read_group(group: int, expected_show: str) -> dict:
    """Read a group's stored channel expression and expand simple numeric ranges."""
    if isinstance(group, bool) or not 1 <= group <= 99999:
        raise ValueError("group must be between 1 and 99999")
    await _require_show(expected_show)
    replies = await request([OSCMessage(f"/eos/get/group/{group}")])
    state = _group_state(replies, group)
    if state["expression"] is None:
        return {
            "verified": False,
            "show": expected_show,
            "group": group,
            "reason": "group_readback_missing"
            if not state["exists"]
            else "group_readback_incomplete",
        }
    members = _channel_set(state["expression"])
    return {
        "verified": bool(members),
        "show": expected_show,
        "group": group,
        "channel_expression": state["expression"],
        "channels": sorted(members),
    }


async def select_group(group: int, expected_show: str, *, on_attempt=None) -> dict:
    """Select a stored group as KiraBridge's own user and confirm it on that user."""
    if isinstance(group, bool) or not 1 <= group <= 99999:
        raise ValueError("group must be between 1 and 99999")
    group_state = await read_group(group, expected_show)
    if not group_state["verified"]:
        return {
            "verified": False,
            "group": group,
            "reason": group_state.get("reason", "group_readback_missing"),
        }
    await _require_show(expected_show)
    async with _session(expected_show) as session:
        if on_attempt is not None:
            on_attempt()
        feedback = await session.command(f"Group {group} Enter")
        if failure := _command_failure(feedback, group=group):
            return failure
        await _require_show(expected_show)
        selected = _first_arg(await session.get("chans"), "/eos/out/get/chans")
        user = session.user
    return {
        "verified": selected is not None
        and _channel_set(str(selected)) == set(group_state["channels"]),
        "group": group,
        "selected_channels": None if selected is None else str(selected),
        "expected_channels": group_state["channels"],
        "show": expected_show,
        "eos_user": user,
        "command_feedback": feedback.text,
        "note": "Group selection only; no levels or cues were changed.",
    }


LISTABLE_KINDS = (
    "patch",
    "group",
    "cuelist",
    "cue",
    "macro",
    "sub",
    "ip",
    "fp",
    "cp",
    "bp",
    "preset",
    "fx",
    "snap",
    "curve",
)
MAX_LIST_RECORDS = 500


def _split_records(replies: list[OSCMessage], prefix: str) -> dict | None:
    """Group one index reply into its main record and named sub-lists."""
    from kirabridge.etc_session import assemble_lists

    records = {
        base: record for base, record in assemble_lists(replies).items() if base.startswith(prefix)
    }
    if not records:
        return None
    main_base = min(records, key=lambda base: (base.count("/"), base))
    main = records[main_base]
    sublists = {
        base.removeprefix(main_base + "/"): list(record.arguments)
        for base, record in records.items()
        if base != main_base and base.startswith(main_base + "/")
    }
    return {
        "id": main_base.removeprefix(prefix),
        "arguments": list(main.arguments),
        "sublists": sublists,
        "complete": all(record.complete for record in records.values()),
    }


async def list_records(kind: str, expected_show: str, cue_list: int = 1, limit: int = 100) -> dict:
    """Read every stored object of one kind by count and index, without changing the show.

    Each record keeps Eos' raw argument order; only cue metadata is decoded elsewhere.
    ``verified`` requires a confirmed count and a complete record for every index.
    """
    if kind not in LISTABLE_KINDS:
        raise ValueError(f"kind must be one of {', '.join(LISTABLE_KINDS)}")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIST_RECORDS:
        raise ValueError(f"limit must be between 1 and {MAX_LIST_RECORDS}")
    if kind == "cue":
        _validate_cue(cue_list, 1, expected_show)
        path = f"cue/{cue_list}"
    else:
        path = kind
    await _require_show(expected_show)
    prefix = f"/eos/out/get/{path}/"
    async with _session(expected_show) as session:
        count = _first_arg(await session.get(f"{path}/count"), f"/eos/out/get/{path}/count")
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            return {"verified": False, "kind": kind, "reason": "count_unavailable"}
        records, missing, incomplete = [], [], []
        for index in range(min(count, limit)):
            record = _split_records(await session.get(f"{path}/index/{index}"), prefix)
            if record is None:
                missing.append(index)
                continue
            if not record["complete"]:
                incomplete.append(index)
            records.append({"index": index, **record})
    await _require_show(expected_show)
    truncated = count > limit
    result = {
        "verified": not missing and not incomplete and not truncated,
        "show": expected_show,
        "kind": kind,
        "count": count,
        "records": records,
        "truncated": truncated,
        "missing_indexes": missing,
        "incomplete_indexes": incomplete,
        "note": "Raw Eos argument order; read-only.",
    }
    if kind == "cue":
        result["cue_list"] = cue_list
    return result


def _validate_cue(cue_list: int, cue: int, expected_show: str) -> None:
    if isinstance(cue_list, bool) or not isinstance(cue_list, int) or not 1 <= cue_list <= 999:
        raise ValueError("cue list must be an integer between 1 and 999")
    if isinstance(cue, bool) or not isinstance(cue, int) or not 1 <= cue <= 99999:
        raise ValueError("cue must be an integer between 1 and 99999")
    if not expected_show or len(expected_show) > 160:
        raise ValueError("provide the exact current show name")


def _cue_metadata(message: OSCMessage) -> dict[str, object] | None:
    """Decode ETC's documented cue packet; cue channel levels are not in this packet."""
    prefix = "/eos/out/get/cue/"
    if not message.address.startswith(prefix) or "/list/" not in message.address:
        return None
    path = message.address[len(prefix) :].split("/")
    if len(path) != 6 or path[3] != "list" or len(message.arguments) < 31:
        return None
    try:
        cue_list, cue, part = map(int, path[:3])
    except ValueError:
        return None
    args = message.arguments
    return {
        "cue_list": cue_list,
        "cue": cue,
        "part": part,
        "uid": str(args[1]),
        "label": str(args[2]),
        "up_time_ms": args[3],
        "up_delay_ms": args[4],
        "down_time_ms": args[5],
        "down_delay_ms": args[6],
        "focus_time_ms": args[7],
        "focus_delay_ms": args[8],
        "color_time_ms": args[9],
        "color_delay_ms": args[10],
        "beam_time_ms": args[11],
        "beam_delay_ms": args[12],
        "preheat": args[13],
        "curve": args[14],
        "rate": args[15],
        "mark": args[16],
        "block": args[17],
        "assert": args[18],
        "link": args[19],
        "follow_time_ms": args[20],
        "hang_time_ms": args[21],
        "all_fade": args[22],
        "loop": args[23],
        "solo": args[24],
        "timecode": args[25],
        "part_count": args[26],
        "notes": args[27],
        "scene": args[28],
        "scene_end": args[29],
    }


async def read_cue(cue: int, expected_show: str, cue_list: int = 1) -> dict:
    """Read documented cue metadata. ETC OSC does not include stored channel levels here."""
    _validate_cue(cue_list, cue, expected_show)
    await _require_show(expected_show)
    replies = await request([OSCMessage(f"/eos/get/cue/{cue_list}/{cue}")])
    await _require_show(expected_show)
    parts = [item for message in replies if (item := _cue_metadata(message)) is not None]
    parts.sort(key=lambda item: int(item["part"]))
    if not parts or parts[0]["part"] != 0:
        return {
            "verified": False,
            "show": expected_show,
            "cue_list": cue_list,
            "cue": cue,
            "reason": "cue_metadata_readback_missing",
        }
    return {
        "verified": True,
        "show": expected_show,
        "cue_list": cue_list,
        "cue": cue,
        "parts": parts,
        "stored_channel_values_readable": False,
        "note": (
            "ETC OSC cue metadata readback; channel levels require another read path "
            "such as the Eos Blind display."
        ),
    }


async def play_cue(
    cue: int,
    expected_show: str,
    cue_list: int = 1,
    allow_physical_output: bool = False,
    on_attempt=None,
) -> dict:
    """Fire one cue through documented OSC; patched shows require explicit output consent."""
    _validate_cue(cue_list, cue, expected_show)
    if not isinstance(allow_physical_output, bool):
        raise ValueError("allow_physical_output must be true or false")
    await _require_show(expected_show)
    inventory = await show_inventory(expected_show)
    patch_count = inventory.get("counts", {}).get("patch")
    if (
        not inventory.get("verified")
        or isinstance(patch_count, bool)
        or not isinstance(patch_count, int)
    ):
        return {
            "verified": False,
            "show": expected_show,
            "cue_list": cue_list,
            "cue": cue,
            "reason": "patch_count_unavailable",
        }
    if patch_count > 0 and not allow_physical_output:
        return {
            "verified": False,
            "show": expected_show,
            "cue_list": cue_list,
            "cue": cue,
            "patch_count": patch_count,
            "reason": "physical_output_confirmation_required",
        }
    cue_state = await read_cue(cue, expected_show, cue_list)
    if not cue_state["verified"]:
        return {
            "verified": False,
            "show": expected_show,
            "cue_list": cue_list,
            "cue": cue,
            "reason": "cue_not_found_or_unreadable",
        }
    await _require_show(expected_show)
    attempted = False

    def mark_attempted():
        nonlocal attempted
        attempted = True
        if on_attempt is not None:
            on_attempt()

    try:
        replies = await request(
            [OSCMessage(f"/eos/cue/{cue_list}/{cue}/fire")], on_attempt=mark_attempted
        )
    except (OSError, TimeoutError):
        if attempted:
            raise UncertainExecution(
                "etc_cue_unknown", "Cue command may have reached Eos; inspect before retrying"
            ) from None
        raise
    event_address = f"/eos/out/event/cue/{cue_list}/{cue}/fire"
    event = next(
        (message for message in reversed(replies) if message.address == event_address), None
    )
    if event is None:
        return {
            "verified": False,
            "show": expected_show,
            "cue_list": cue_list,
            "cue": cue,
            "patch_count": patch_count,
            "reason": "cue_fire_feedback_missing",
        }
    await _require_show(expected_show)
    feedback = await request([OSCMessage(f"/eos/get/cue/{cue_list}/{cue}")])
    active_address = f"/eos/out/active/cue/{cue_list}/{cue}"
    active = next(
        (
            message
            for message in reversed(feedback)
            if message.address == active_address and message.arguments
        ),
        None,
    )
    current_text = next(
        (
            str(message.arguments[0])
            for message in reversed(feedback)
            if message.address == "/eos/out/active/cue/text" and message.arguments
        ),
        None,
    )
    await _require_show(expected_show)
    return {
        "verified": active is not None,
        "show": expected_show,
        "cue_list": cue_list,
        "cue": cue,
        "label": str(event.arguments[0]) if event.arguments else cue_state["parts"][0]["label"],
        "patch_count": patch_count,
        "active_feedback": list(active.arguments) if active else None,
        "active_cue_text": current_text,
        "verification_scope": (
            "Eos reports this cue active; not final channel levels or physical fixture output."
        ),
    }


# --- Read-only DMX diagnostics -------------------------------------------------
#
# The protocol codecs and the passive monitor live in the standalone toolkit
# under ``tools/eos-dmx``.  They are imported lazily so the ETC control module
# keeps working without the diagnostic tool installed.  Nothing in this
# section sends DMX; the monitor only listens.

MAX_DMX_UNIVERSES = 8
MAX_DMX_DURATION = 10.0
MAX_DMX_CHANGES = 4096

_DMX_TOOLKIT: object | None = None


def _dmx_toolkit():
    """Import ``eos_dmx`` from the repo toolkit when it is not installed."""
    global _DMX_TOOLKIT
    if _DMX_TOOLKIT is not None:
        return _DMX_TOOLKIT
    try:
        import eos_dmx
    except ModuleNotFoundError:
        import sys
        from pathlib import Path

        root = Path(__file__).resolve().parents[2]
        source = root / "tools" / "eos-dmx" / "src"
        if not (source / "eos_dmx" / "__init__.py").is_file():
            raise RuntimeError(
                "eos-dmx toolkit is not installed; expected tools/eos-dmx/src"
            ) from None
        sys.path.insert(0, str(source))
        import eos_dmx
    _DMX_TOOLKIT = eos_dmx
    return eos_dmx


def _dmx_universes(universes: list[int]) -> list[int]:
    if not isinstance(universes, list) or len(universes) > MAX_DMX_UNIVERSES:
        raise ValueError(f"universes must be a list of at most {MAX_DMX_UNIVERSES} entries")
    cleaned: list[int] = []
    for universe in universes:
        if isinstance(universe, bool) or not isinstance(universe, int):
            raise ValueError("each universe must be an integer")
        if not 1 <= universe <= 63999:
            raise ValueError("each universe must be between 1 and 63999")
        cleaned.append(universe)
    return sorted(set(cleaned))


def _dmx_duration(duration: float) -> float:
    if isinstance(duration, bool) or not isinstance(duration, (int, float)):
        raise ValueError("duration must be a number")
    if not 0.2 <= float(duration) <= MAX_DMX_DURATION:
        raise ValueError(f"duration must be between 0.2 and {MAX_DMX_DURATION} seconds")
    return float(duration)


async def read_patch_table(expected_show: str, *, user: int = 90, timeout: float = 5.0) -> dict:
    """Read the exact show's patch through OSC, without changing show data."""
    if not expected_show or len(expected_show) > 160:
        raise ValueError("expected_show must be a non-empty show name")
    if isinstance(user, bool) or not isinstance(user, int) or not 1 <= user <= 99:
        raise ValueError("user must be between 1 and 99")
    dmx = _dmx_toolkit()
    table = await asyncio.to_thread(
        dmx.read_patch,
        "127.0.0.1",
        3037,
        user=user,
        timeout=timeout,
        expected_show=expected_show,
    )
    entries = []
    for entry in table.entries:
        rng = entry.range
        entries.append(
            {
                "channel": entry.channel,
                "part": entry.part,
                "uid": entry.uid,
                "label": entry.label,
                "manufacturer": entry.manufacturer,
                "fixture_type": entry.fixture_type,
                "address": entry.address,
                "universe": rng.universe if rng else None,
                "offset": rng.offset if rng else None,
                "footprint": rng.footprint if rng else None,
                "intensity_address": entry.intensity_address,
                "level": entry.level,
                "gel": entry.gel,
                "part_count": entry.part_count,
                "end_address": entry.end_address,
            }
        )
    return {
        "verified": table.complete,
        "show": expected_show,
        "count": len(table.entries),
        "complete": table.complete,
        "missing_count": table.missing_count,
        "entries": entries,
        "note": "Read-only OSC; count includes channel parts.",
    }


async def monitor_universes(
    universes: list[int],
    *,
    duration: float = 1.0,
    interface: str = "0.0.0.0",
    sacn: bool = True,
    artnet: bool = False,
    sacn_unicast_port: int = 0,
) -> dict:
    """Listen passively for sACN/Art-Net and return the latest universe state."""
    cleaned = _dmx_universes(universes)
    seconds = _dmx_duration(duration)
    if not isinstance(interface, str) or len(interface) > 64:
        raise ValueError("interface must be a short IPv4 address or 0.0.0.0")
    if not sacn and not artnet:
        raise ValueError("at least one of sacn or artnet must be enabled")
    port = None
    if sacn_unicast_port:
        if (
            isinstance(sacn_unicast_port, bool)
            or not isinstance(sacn_unicast_port, int)
            or not 1 <= sacn_unicast_port <= 65535
        ):
            raise ValueError("sacn_unicast_port must be 1..65535 or 0")
        port = sacn_unicast_port
    if sacn and not cleaned and port is None:
        raise ValueError("at least one universe or sacn_unicast_port is required")

    dmx = _dmx_toolkit()

    def run() -> tuple[dict, list[str]]:
        monitor = dmx.DmxMonitor(
            cleaned,
            sacn_enabled=sacn,
            artnet_enabled=artnet,
            interface=interface,
            sacn_unicast_port=port,
        )
        monitor.open()
        try:
            monitor.run(seconds)
        finally:
            monitor.stop()
        return monitor.snapshot(), list(monitor.errors)

    snapshot, errors = await asyncio.to_thread(run)
    received = bool(snapshot.get("sacn") or snapshot.get("artnet"))
    return {
        "verified": not errors,
        "received": received,
        "captured_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "universes": snapshot,
        "errors": errors,
        "note": "Passive listen only; no DMX is sent.",
    }


def _flatten_capture(snapshot: dict) -> dict[tuple[str, int], list[int]]:
    if not isinstance(snapshot, dict):
        raise ValueError("capture must be an object")
    universes = snapshot.get("universes", snapshot)
    if not isinstance(universes, dict):
        raise ValueError("capture.universes must be an object")
    flat: dict[tuple[str, int], list[int]] = {}
    for protocol, items in universes.items():
        if protocol not in ("sacn", "artnet") or not isinstance(items, dict):
            continue
        for universe, state in items.items():
            try:
                number = int(universe)
            except (TypeError, ValueError):
                continue
            slots = state.get("slots", []) if isinstance(state, dict) else []
            if not isinstance(slots, list):
                raise ValueError("capture slots must be a list")
            values = []
            for value in slots:
                if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 255:
                    raise ValueError("capture slots must contain integers 0..255")
                values.append(value)
            flat[(protocol, number)] = values
    return flat


def diff_captures(before: dict, after: dict) -> dict:
    """Compare two passive captures and report every changed address."""
    old = _flatten_capture(before)
    new = _flatten_capture(after)
    changes = []
    truncated = False
    for protocol, universe in sorted(set(old) | set(new)):
        left = old.get((protocol, universe), [])
        right = new.get((protocol, universe), [])
        for index in range(max(len(left), len(right))):
            old_value = left[index] if index < len(left) else 0
            new_value = right[index] if index < len(right) else 0
            if old_value == new_value:
                continue
            if len(changes) >= MAX_DMX_CHANGES:
                truncated = True
                break
            changes.append(
                {
                    "protocol": protocol,
                    "universe": universe,
                    "address": index + 1,
                    "before": old_value,
                    "after": new_value,
                }
            )
        if truncated:
            break
    return {
        "verified": True,
        "changes": changes,
        "count": len(changes),
        "truncated": truncated,
        "universes_compared": len(set(old) | set(new)),
    }
