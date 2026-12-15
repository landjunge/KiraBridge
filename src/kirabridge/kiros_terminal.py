"""KiraBridge terminal operations for PTYs owned by the native KirOS workspace."""

import asyncio
import os
import stat

from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.kiros_workspace import _host_registry
from kirabridge.process_lifecycle import process_generation
from kirabridge.session_identity import SESSION_ID

PREFIX = "kiros:"


def _registry():
    registry = _host_registry()
    try:
        from kiros.host_overview import read_registry_strict
    except ImportError as cause:
        raise BridgeError("session_unavailable", "KirOS session registry is unavailable") from cause
    if not registry or not hasattr(registry, "client_request"):
        raise BridgeError("session_unavailable", "KirOS session registry is unavailable")
    return registry, read_registry_strict


def _live(record):
    session = record.get("id")
    pid = record.get("pid")
    if (
        record.get("state") != "running"
        or record.get("owner") != "swift"
        or record.get("owner_confirmed") is not True
        or not isinstance(session, str)
        or not SESSION_ID.fullmatch(session)
        or record.get("bridge_session") != session
        or type(pid) is not int
        or pid <= 1
    ):
        return None
    generation = process_generation(pid)
    if not generation or record.get("generation") != (
        f"{generation['boot']}:{pid}:{generation['birth']}"
    ):
        return None
    return generation


def _list_records(read):
    try:
        records = read()
        if not all(isinstance(record, dict) for record in records):
            raise ValueError("Invalid KirOS session record")
        return records
    except Exception as cause:
        raise BridgeError(
            "session_unavailable", "KirOS session registry could not be read"
        ) from cause


def _socket_available(registry, session):
    try:
        info = registry.socket_path(session).lstat()
    except OSError:
        return False
    return stat.S_ISSOCK(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o077


def catalog():
    registry, read_records = _registry()
    return [
        {
            "pane_id": PREFIX + row["id"],
            "session_id": row["id"],
            "expected_pid": row["pid"],
            "agent_pid": row["pid"],
            "generation": row["generation"],
            "cli": row["cli"],
            "workspace_id": row["team_id"],
            "member_id": row["member_id"],
            "transport": "kiros",
            "control_available": _socket_available(registry, row["id"]),
        }
        for row in _list_records(read_records)
        if _live(row)
    ]


def _select(pane, pid):
    registry, read_records = _registry()
    session = pane.removeprefix(PREFIX)
    matches = [
        row
        for row in _list_records(read_records)
        if row.get("id") == session and row.get("pid") == pid and _live(row)
    ]
    if len(matches) != 1:
        raise BridgeError(
            "session_selection_changed", "Current KirOS session could not be verified"
        )
    if not _socket_available(registry, session):
        raise BridgeError("session_unavailable", "KirOS terminal control is unavailable")
    return registry, matches[0]


def _request(registry, row, action, values, *, write=False):
    request = {
        "action": action,
        "session": row["id"],
        "expected_pid": row["pid"],
        "generation": row["generation"],
        **values,
    }
    try:
        response = registry.client_request(row["id"], request)
        if not isinstance(response, dict) or any(
            response.get(key) != request[key] for key in ("session", "expected_pid", "generation")
        ):
            raise ValueError("Unexpected KirOS response identity")
    except Exception as cause:
        if write:
            raise UncertainExecution(
                "kiros_input_unknown", "KirOS input outcome is unknown"
            ) from cause
        raise BridgeError("session_unavailable", "KirOS terminal could not be read") from cause
    if response.get("error"):
        code = response["error"]
        if code == "kiros_input_unknown":
            raise UncertainExecution(code, "KirOS input outcome is unknown")
        if code not in {
            "session_selection_changed",
            "session_busy",
            "visible_input_changed",
            "invalid_arguments",
            "session_unavailable",
        }:
            code = "session_unavailable"
        raise BridgeError(code, "KirOS terminal rejected the request")
    return response


async def read(pane, pid, max_bytes):
    registry, row = await asyncio.to_thread(_select, pane, pid)
    response = await asyncio.to_thread(_request, registry, row, "bridge.read", {"tail": max_bytes})
    if not isinstance(response.get("text"), str) or not isinstance(
        response.get("next_cursor"), str
    ):
        raise BridgeError("session_unavailable", "KirOS terminal returned an invalid read")
    return {
        **response,
        "pane_id": pane,
        "agent_pid": pid,
        "scope": "owned KirOS terminal output",
    }


async def send(args, before_transport):
    registry, row = await asyncio.to_thread(_select, args.pane_id, args.expected_pid)
    if (
        args.intent != "literal"
        or args.key == "escape"
        or args.expected_agent_pid not in (None, args.expected_pid)
        or (args.text and any((ord(c) < 32 and c != "\n") or ord(c) == 127 for c in args.text))
    ):
        raise BridgeError("invalid_arguments", "KirOS terminal accepts text or a bound Return")
    args = await before_transport(row["cli"])
    # The native endpoint checks its PID and generation again at the actual write.
    response = await asyncio.to_thread(
        _request,
        registry,
        row,
        "bridge.input",
        {"text": args.text, "submit": args.submit, "key": args.key, "cursor": args.expected_cursor},
        write=True,
    )
    if (
        response.get("paste_event_sent") is not (args.key is None)
        or response.get("return_sent") is not args.submit
    ):
        raise UncertainExecution("kiros_input_unknown", "KirOS input receipt is incomplete")
    return {
        **response,
        "input_handed_to_transport": True,
        "submitted": args.submit,
        "agent_processed": False,
        "execution_confirmed": False,
    }
