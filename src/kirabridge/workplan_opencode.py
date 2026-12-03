"""Read a single native OpenCode 1.4.4 turn from an assigned live SSE channel."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import struct
import sys
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from kirabridge.agent_manager.opencode_http import OpenCodeHTTPAdapter, _credentials, _model
from kirabridge.bridge_core.models import BridgeError

_VERSION = "1.4.4"
_SESSION_ID = re.compile(r"ses_[A-Za-z0-9]{1,124}")
_MESSAGE_ID = re.compile(r"msg_[A-Za-z0-9]{1,124}")
_EVENT_LIMIT = 256 * 1024


@dataclass(frozen=True)
class OpenCodeTurn:
    session_id: str
    user_id: str
    assistant_id: str
    accepted_at: float
    completed_at: int
    final_text: str


def _object(value):
    return value if isinstance(value, dict) else {}


def _id(info, field):
    value = info.get(field)
    return value if isinstance(value, str) and _MESSAGE_ID.fullmatch(value) else None


class OpenCodeEventCursor:
    """Track only one live epoch. Server reconnects never resume a prior turn."""

    def __init__(self, session_id, directory, model):
        self.session_id = session_id
        self.directory = directory
        self.model = model
        self.connected = False
        self.user = None
        self.busy = False
        self.assistant = None
        self.conflict = False

    def _clear(self):
        self.user = None
        self.busy = False
        self.assistant = None
        self.conflict = False

    def accept(self, event):
        kind = event.get("type")
        if kind == "server.connected":
            if self.connected:
                raise BridgeError("workplan_opencode_stream", "OpenCode event stream restarted")
            self.connected = True
            return None
        if not self.connected:
            raise BridgeError(
                "workplan_opencode_stream", "OpenCode connection event was not observed"
            )
        properties = _object(event.get("properties"))
        if properties.get("sessionID") != self.session_id:
            return None
        if kind == "message.updated":
            self._message(_object(properties.get("info")))
        elif kind in ("session.error", "session.deleted", "message.removed"):
            self.conflict = True
        elif kind == "session.status":
            status = _object(properties.get("status")).get("type")
            if status == "retry":
                self.conflict = True
            elif status == "busy":
                self.busy = True
            elif status == "idle":
                proof = None
                if self.user and self.busy and self.assistant and not self.conflict:
                    completed = _object(self.assistant.get("time")).get("completed")
                    if self.assistant.get("finish") == "stop" and type(completed) is int:
                        proof = self.user, self.assistant
                self._clear()
                return proof
        return None

    def _message(self, info):
        message_id = _id(info, "id")
        created = _object(info.get("time")).get("created")
        if (
            info.get("sessionID") != self.session_id
            or message_id is None
            or type(created) is not int
        ):
            self.conflict = True
            return
        if info.get("role") == "user":
            if self.user and message_id == self.user["id"]:
                if created != self.user["time"]["created"] or info.get("model") != self.model:
                    self.conflict = True
            elif self.user or self.busy or info.get("model") != self.model:
                self.conflict = True
            else:
                self.user = info
        elif info.get("role") == "assistant":
            if (
                not self.busy
                or self.user is None
                or info.get("parentID") != self.user["id"]
                or not assistant_matches(info, self.directory, self.model)
                or created < self.user["time"]["created"]
                or info.get("error")
            ):
                self.conflict = True
            elif self.assistant is None or created > self.assistant["time"]["created"]:
                self.assistant = info
            elif (
                created == self.assistant["time"]["created"] and message_id == self.assistant["id"]
            ):
                self.assistant = info
            else:
                self.conflict = True


def assistant_matches(info, directory, model):
    return _object(info.get("path")).get("cwd") == directory and all(
        info.get(key) == value for key, value in model.items()
    )


def confirmed_turn(session_id, directory, model, proof, messages):
    """Read back the ordered native tail against the exact event-correlated IDs."""
    user, assistant = proof
    if not isinstance(messages, list) or not all(isinstance(row, dict) for row in messages):
        return None
    if not messages:
        return None
    metadata = [_object(row.get("info")) for row in messages]
    latest_user = next((info for info in reversed(metadata) if info.get("role") == "user"), {})
    latest_assistant = metadata[-1]
    if (
        latest_user.get("id") != user["id"]
        or latest_assistant.get("role") != "assistant"
        or latest_assistant.get("id") != assistant["id"]
        or latest_assistant.get("parentID") != user["id"]
        or latest_assistant.get("finish") != "stop"
        or latest_assistant.get("error")
        or not assistant_matches(latest_assistant, directory, model)
        or any(info.get("sessionID") != session_id for info in (latest_user, latest_assistant))
        or latest_user.get("model") != model
        or latest_user.get("time") != user["time"]
        or latest_assistant.get("time") != assistant.get("time")
    ):
        return None
    parts = messages[-1].get("parts")
    if not isinstance(parts, list) or not all(
        isinstance(part, dict)
        and part.get("sessionID") == session_id
        and part.get("messageID") == assistant["id"]
        for part in parts
    ):
        return None
    texts = [
        part.get("text")
        for part in parts
        if part.get("type") == "text" and not part.get("synthetic") and not part.get("ignored")
    ]
    if (
        len(texts) != 1
        or not isinstance(texts[0], str)
        or not texts[0]
        or len(texts[0]) > _EVENT_LIMIT
    ):
        return None
    return OpenCodeTurn(
        session_id,
        user["id"],
        assistant["id"],
        user["time"]["created"] / 1000,
        assistant["time"]["completed"],
        texts[0],
    )


async def _event_frames(response):
    """Only native single-line SSE events, with a bounded undecoded buffer."""
    pending = bytearray()
    async for chunk in response.aiter_bytes():
        lines = chunk.split(b"\n")
        for line in lines[:-1]:
            pending.extend(line)
            if len(pending) > _EVENT_LIMIT:
                raise BridgeError(
                    "workplan_opencode_stream", "OpenCode event exceeds its byte budget"
                )
            if pending.startswith(b"data:"):
                try:
                    event = json.loads(pending[5:])
                except (ValueError, RecursionError):
                    raise BridgeError(
                        "workplan_opencode_stream", "OpenCode sent invalid event JSON"
                    ) from None
                if not isinstance(event, dict):
                    raise BridgeError("workplan_opencode_stream", "OpenCode sent an invalid event")
                yield event
            pending.clear()
        pending.extend(lines[-1])
        if len(pending) > _EVENT_LIMIT:
            raise BridgeError("workplan_opencode_stream", "OpenCode event exceeds its byte budget")


async def observe_turn(
    config,
    session_id,
    directory,
    backend_is_current,
    *,
    timeout=60,
    transport=None,
    on_connected=None,
    on_active=None,
    on_turn=None,
):
    """Read one turn on a preassigned, authenticated V1 server. No session or input writes.

    The caller supplies its native listener generation attestation. This read
    proves the server-side turn and idle boundary. The visible composer still
    needs an independent session identity and readiness witness before input.
    """
    endpoint = urlsplit(config.server_url or "")
    if (
        endpoint.scheme != "http"
        or endpoint.hostname not in ("127.0.0.1", "::1")
        or not endpoint.port
        or endpoint.username
        or endpoint.password
        or endpoint.path not in ("", "/")
        or endpoint.query
        or endpoint.fragment
        or not isinstance(session_id, str)
        or not _SESSION_ID.fullmatch(session_id)
        or str(Path(directory).resolve(strict=True)) != directory
        or not backend_is_current()
    ):
        raise BridgeError("workplan_opencode_scope", "OpenCode backend scope is not pinned")
    model = _model(config)
    reader = OpenCodeHTTPAdapter()
    args = {"directory": directory}

    def guard():
        if not backend_is_current():
            raise BridgeError("workplan_opencode_scope", "OpenCode backend generation changed")

    async with (
        asyncio.timeout(timeout),
        httpx.AsyncClient(
            base_url=config.server_url.rstrip("/"),
            auth=_credentials(config),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
            timeout=httpx.Timeout(timeout, connect=min(5, timeout) if timeout is not None else 5),
        ) as client,
    ):
        response = await reader._request(client, "GET", f"/session/{session_id}", params=args)
        session = _object(await reader._json(response, "session"))
        if (session.get("id"), session.get("directory"), session.get("version")) != (
            session_id,
            directory,
            _VERSION,
        ):
            raise BridgeError(
                "workplan_opencode_scope", "OpenCode session, directory or version changed"
            )
        guard()
        cursor = OpenCodeEventCursor(session_id, directory, model)
        prior_user = None
        position = 0
        worker = None

        async def submit_candidate(proof, captured):
            def current():
                return position == captured and backend_is_current()

            response = await reader._request(
                client,
                "GET",
                f"/session/{session_id}/message",
                params={**args, "limit": 20},
            )
            found = confirmed_turn(
                session_id, directory, model, proof, await reader._json(response, "messages")
            )
            response = await reader._request(client, "GET", "/session/status", params=args)
            statuses = await reader._json(response, "status")
            guard()
            if not isinstance(statuses, dict) or statuses.get(session_id, {"type": "idle"}) != {
                "type": "idle"
            }:
                return None
            if on_turn is None:
                return found
            if found is not None and current():
                await on_turn(found, current)
            return None

        async with (
            asyncio.TaskGroup() if on_turn is not None else nullcontext() as deliveries,
            client.stream(
                "GET",
                "/event",
                params=args,
                headers={"Accept": "text/event-stream"},
            ) as stream,
        ):
            if stream.status_code != 200 or not stream.headers.get("content-type", "").startswith(
                "text/event-stream"
            ):
                raise BridgeError(
                    "workplan_opencode_stream", "OpenCode event stream was not accepted"
                )
            async for event in _event_frames(stream):
                guard()
                kind = event.get("type")
                properties = _object(event.get("properties"))
                if properties.get("sessionID") == session_id and kind in (
                    "message.updated",
                    "message.removed",
                    "session.status",
                    "session.error",
                    "session.deleted",
                ):
                    if kind == "message.updated" and prior_user is not None:
                        info = _object(properties.get("info"))
                        if (
                            info.get("role") == "user"
                            and info.get("sessionID") == session_id
                            and info.get("id") == prior_user["id"]
                            and info.get("model") == prior_user["model"]
                            and _object(info.get("time")).get("created")
                            == prior_user["time"]["created"]
                        ):
                            # OpenCode 1.4.4 emits a follow-up update for the same
                            # user after idle. It cannot open a new turn.
                            continue
                    position += 1
                proof = cursor.accept(event)
                if kind == "server.connected" and on_connected:
                    on_connected()
                if on_active:
                    on_active(
                        cursor.user["id"]
                        if cursor.user and cursor.busy and not cursor.conflict
                        else None
                    )
                if proof is not None:
                    prior_user = proof[0]
                    if on_turn is None:
                        return await submit_candidate(proof, position)
                    if worker is not None and not worker.done():
                        # The newer cursor invalidates the older observation.
                        # Any already attempted transport remains consumed.
                        worker.cancel()
                    worker = deliveries.create_task(submit_candidate(proof, position))
            if worker is not None:
                worker.cancel()
    return None


def _wire_tag(key, fields):
    body = json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode()
    return hmac.new(key, body, hashlib.sha256).hexdigest()


def _peer_pid(stream):
    connection = stream.get_extra_info("socket")
    if sys.platform == "darwin":
        # Darwin LOCAL_PEERPID: the PID of the process that owns the other endpoint.
        return struct.unpack("i", connection.getsockopt(0, 2, struct.calcsize("i")))[0]
    raise BridgeError("workplan_opencode_scope", "OpenCode native peer identity is unsupported")


def _private(path, predicate):
    info = path.lstat()
    return info.st_uid == os.getuid() and not info.st_mode & 0o077 and predicate(info.st_mode)


def _native_scope(scope_path, session_id):
    path = Path(scope_path)
    if (
        not path.is_absolute()
        or path.resolve(strict=True) != path
        or not _private(path.parent, stat.S_ISDIR)
        or not _private(path, stat.S_ISREG)
    ):
        raise BridgeError("workplan_opencode_scope", "OpenCode TUI scope is not private")
    with path.open("rb") as source:
        body = source.read(4097)
    if len(body) > 4096:
        raise BridgeError("workplan_opencode_scope", "OpenCode TUI scope exceeds its byte budget")
    try:
        scope = _object(json.loads(body))
        destination = Path(scope["socket"])
    except (ValueError, KeyError, TypeError):
        raise BridgeError("workplan_opencode_scope", "OpenCode TUI scope is malformed") from None
    key_text = scope.get("key")
    if (
        scope.get("session") != session_id
        or destination.parent != path.parent
        or not _private(destination, stat.S_ISSOCK)
        or not isinstance(key_text, str)
        or not re.fullmatch(r"[a-f0-9]{64}", key_text)
    ):
        raise BridgeError("workplan_opencode_scope", "OpenCode native Prompt scope changed")
    return destination, bytes.fromhex(key_text)


async def require_native_peer(scope_path, session_id, expected_pid):
    destination, _ = _native_scope(scope_path, session_id)
    async with asyncio.timeout(2):
        _, stream = await asyncio.open_unix_connection(destination, limit=1024)
        try:
            if _peer_pid(stream) != expected_pid:
                raise BridgeError("workplan_opencode_scope", "OpenCode native TUI process changed")
        finally:
            stream.close()
            await stream.wait_closed()


async def submit_native(scope_path, turn, expected_pid, is_current, before_submit, *, timeout=2):
    """Attempt once through the owned native Prompt ref. Consume before writing.

    The bridge caller verifies Board status and authorization, and reserves the
    durable turn decision in before_submit. There is no fallback transport.
    """
    destination, key = _native_scope(scope_path, turn.session_id)
    if not is_current() or not all(
        isinstance(value, str) and _MESSAGE_ID.fullmatch(value)
        for value in (turn.user_id, turn.assistant_id)
    ):
        raise BridgeError("workplan_opencode_scope", "OpenCode native Prompt cursor changed")
    nonce = secrets.token_hex(32)
    identity = [nonce, turn.session_id, turn.user_id, turn.assistant_id]
    request = {
        "nonce": nonce,
        "session": turn.session_id,
        "user": turn.user_id,
        "assistant": turn.assistant_id,
        "auth": _wire_tag(key, ["submit", *identity]),
    }
    async with asyncio.timeout(timeout):
        response, writer = await asyncio.open_unix_connection(destination, limit=1024)
        try:
            if _peer_pid(writer) != expected_pid or not is_current():
                raise BridgeError("workplan_opencode_scope", "OpenCode native TUI process changed")
            if not before_submit():
                raise BridgeError(
                    "workplan_already_decided", "OpenCode Workplan turn already decided"
                )
            writer.write(json.dumps(request, separators=(",", ":")).encode() + b"\n")
            await writer.drain()
            try:
                result = _object(json.loads(await response.readline()))
            except ValueError:
                raise BridgeError(
                    "workplan_opencode_submit", "Native OpenCode outcome is unconfirmed"
                ) from None
            state = result.get("state")
            tag = result.get("auth")
            if (
                state not in ("attempted", "refused")
                or not isinstance(tag, str)
                or not hmac.compare_digest(tag, _wire_tag(key, [state, *identity, expected_pid]))
            ):
                raise BridgeError(
                    "workplan_opencode_submit", "Native OpenCode outcome is unconfirmed"
                )
            return state
        finally:
            writer.close()
            await writer.wait_closed()
