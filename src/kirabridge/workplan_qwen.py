"""Correlate native Qwen hooks before offering an exact visible-session continuation."""

from __future__ import annotations

import json
import os
import shlex
import stat
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from kirabridge.bridge_core.models import BridgeError, digest

_TAIL_BYTES = 262144
_EVENT_AGE_SECONDS = 15
_NATIVE_VERSION = "0.28.6"
_HOOK_FIELDS = (
    "hook_event_name",
    "session_id",
    "cwd",
    "transcript_path",
    "timestamp",
    "agent_id",
    "prompt_id",
    "stop_hook_active",
    "last_assistant_message",
    "notification_type",
)


class QwenWorkplanScope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    principal: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,40}$")
    host_session: str = Field(pattern=r"^qwen#[1-9][0-9]{0,6}$")
    native_session: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    workspace: str = Field(min_length=1, max_length=4096)
    transcript_path: str = Field(min_length=1, max_length=4096)
    pane_id: str = Field(pattern=r"^terminal:[0-9]+:ttys[0-9]+$")
    expected_pid: int = Field(gt=0)
    agent_pid: int = Field(gt=0)
    generation: str = Field(pattern=r"^[a-f0-9]{64}$")
    model: str = Field(pattern=r"^[A-Za-z0-9._:/-]{1,128}$")
    whiteboard_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    threaddesk_workspace: str = Field(min_length=1, max_length=4096)
    threaddesk_workspace_id: str = Field(pattern=r"^ws-[0-9a-f]{32}$")

    @model_validator(mode="after")
    def absolute_paths(self):
        if not all(
            Path(value).is_absolute()
            for value in (
                self.workspace,
                self.transcript_path,
                self.threaddesk_workspace,
            )
        ):
            raise ValueError("Qwen Workplan paths must be absolute")
        return self


def resolve_binding(bridge, principal, host_session):
    """Resolve the opt-in from private operator config and the authenticated HTTP session."""
    from kirabridge.session_identity import sessions

    scope = bridge.config.workplan_loop.qwen
    terminal = bridge.config.visible_handoffs.bindings.get("qwen")
    owner = bridge.config.threaddesk
    if (
        scope is None
        or (scope.principal, scope.host_session) != (principal, host_session)
        or terminal is None
        or not owner.enabled
        or owner.storage not in ("json", "sqlite")
        or owner.workspace != scope.threaddesk_workspace
        or (terminal.pane_id, terminal.expected_pid, terminal.agent_pid)
        != (scope.pane_id, scope.expected_pid, scope.agent_pid)
        or not any(
            row["id"] == host_session and row["agent"] == "qwen" and row["state"] == "active"
            for row in sessions(bridge.store, principal)
        )
    ):
        raise BridgeError("workplan_hook_binding", "No matching authenticated Qwen Workplan scope")
    for capability in ("session.inspect", "threaddesk.read"):
        bridge.security.principal(principal, capability)
    if binding_generation(bridge, terminal) != scope.generation:
        raise BridgeError("workplan_hook_binding", "Assigned Qwen process generation changed")
    workspace = Path(scope.workspace)
    transcript = Path(scope.transcript_path)
    if workspace.resolve(strict=True) != workspace or transcript.resolve(strict=True) != transcript:
        raise BridgeError("workplan_hook_binding", "Assigned Qwen paths changed")
    return QwenWorkplanBinding(
        scope.principal,
        scope.host_session,
        scope.native_session,
        scope.workspace,
        scope.transcript_path,
        scope.pane_id,
        scope.expected_pid,
        scope.agent_pid,
        scope.generation,
        scope.whiteboard_id,
        scope.model,
        scope.threaddesk_workspace,
        scope.threaddesk_workspace_id,
        owner.storage,
    )


def binding_generation(bridge, terminal):
    recorded = bridge.visible_handoffs.recorded_generations(terminal, "qwen")
    current = bridge.visible_handoffs.fresh_pair(terminal)
    if not recorded or current != recorded:
        raise BridgeError(
            "workplan_hook_binding", "Assigned Qwen process generation is unavailable"
        )
    return digest(recorded)


def hook_payload(raw):
    if len(raw) > _TAIL_BYTES:
        raise BridgeError("workplan_hook_invalid", "Qwen hook input exceeds its byte budget")
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        raise BridgeError("workplan_hook_invalid", "Qwen hook must carry one JSON object") from None
    if not isinstance(value, dict) or value.get("hook_event_name") not in (
        "UserPromptSubmit",
        "Stop",
        "StopFailure",
        "Notification",
    ):
        raise BridgeError("workplan_hook_invalid", "Unsupported Qwen hook type")
    result = {key: value[key] for key in _HOOK_FIELDS if key in value}
    if len(json.dumps(result, ensure_ascii=False).encode()) > 60_000:
        raise BridgeError("workplan_hook_invalid", "Qwen hook proof exceeds its byte budget")
    return result


def qwen_hook_settings(cli_path, config_path):
    """Return a fragment for an explicitly selected project; do not edit settings."""
    if not all(Path(path).is_absolute() for path in (cli_path, config_path)):
        raise BridgeError("workplan_hook_binding", "Hook paths must be absolute")
    argv = [str(cli_path), "--config", str(config_path), "workplan-loop", "qwen-hook"]
    hook = {
        "name": "KiraBridge Workplan",
        "type": "command",
        "command": shlex.join(argv),
        "timeout": 12,
    }
    return {
        "hooks": {
            event: [
                {
                    **({"matcher": "^idle_prompt$"} if event == "Notification" else {}),
                    "hooks": [hook],
                }
            ]
            for event in ("UserPromptSubmit", "Stop", "StopFailure", "Notification")
        }
    }


async def relay_qwen_hook(config, raw):
    from kirabridge.local_runtime import peer
    from kirabridge.mcp_gateway.client import MCPClientPool
    from kirabridge.session_identity import header_from_environment

    scope = config.workplan_loop.qwen
    if scope is None:
        return
    credential = header_from_environment()
    if not credential or credential.partition(":")[0] != scope.host_session:
        return
    destination = peer(config, scope.principal)
    if destination.session != credential:
        raise BridgeError("workplan_hook_binding", "Assigned Qwen credential changed")
    event = hook_payload(raw)
    async with MCPClientPool(call_timeout=10) as pool:
        await pool.connect(destination)
        result = await pool.call("daemon", "workplan_qwen_hook", {"event": event})
        if result.isError or (result.structuredContent or {}).get("error") is not None:
            raise BridgeError(
                "workplan_hook_unconfirmed", "Qwen hook was not confirmed by KiraBridge"
            )


@dataclass(frozen=True)
class QwenWorkplanBinding:
    principal: str
    host_session: str
    native_session: str
    cwd: str
    transcript_path: str
    pane_id: str
    expected_pid: int
    agent_pid: int
    generation: str
    whiteboard_id: str
    model: str
    threaddesk_workspace: str = ""
    threaddesk_workspace_id: str | None = None
    _owner_backend: str | None = None

    @property
    def thread_id(self):
        return self.native_session

    @property
    def session_id(self):
        return "qwen-session-" + digest(self.host_session)


@dataclass(frozen=True)
class QwenTurn:
    binding: QwenWorkplanBinding
    prompt_id: str
    accepted_at: float
    native_time: float
    final_text: str | None = None

    @property
    def turn_id(self):
        return "qwen-" + digest([self.binding.native_session, self.prompt_id])


def _native_time(event):
    value = event.get("timestamp")
    if not isinstance(value, str) or len(value) > 40:
        raise BridgeError("workplan_hook_invalid", "Missing native event timestamp")
    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if timestamp.utcoffset() is not None:
            return timestamp.timestamp()
    except ValueError:
        pass
    raise BridgeError("workplan_hook_invalid", "Invalid native event timestamp")


class QwenWorkplanHooks:
    """Keep only the most recent in-memory event of each explicitly armed session.

    The caller obtains the binding from the authenticated hook transport and current
    process observation. Payload fields only confirm that binding.
    """

    def __init__(self):
        self.enabled = False
        self._enabled_at = 0.0
        self._active: dict[str, QwenTurn] = {}
        self._last_seen: dict[str, float] = {}

    def set_enabled(self, enabled):
        if self.enabled and not enabled:
            self._active.clear()
            self._last_seen.clear()
        if enabled and not self.enabled:
            self._enabled_at = time.time()
        self.enabled = enabled

    def accept(self, binding, event, *, received_at):
        if not (
            event.get("session_id") == binding.native_session
            and event.get("cwd") == binding.cwd
            and event.get("transcript_path") == binding.transcript_path
            and event.get("agent_id") in (None, "")
        ):
            raise BridgeError(
                "workplan_hook_binding", "Hook does not match the assigned Qwen session"
            )
        key = binding.host_session
        stamp = _native_time(event)
        if (
            not 0 <= received_at - stamp <= _EVENT_AGE_SECONDS
            or stamp < self._enabled_at
            or stamp <= self._last_seen.get(key, 0)
        ):
            return None
        self._last_seen[key] = stamp
        event_name = event.get("hook_event_name")
        current = self._active.get(key)
        if current is not None and current.binding != binding:
            self._active.pop(key, None)
            current = None
        prompt = event.get("prompt_id")
        if event_name == "UserPromptSubmit":
            self._active.pop(key, None)
            if (
                isinstance(prompt, str)
                and 1 <= len(prompt) <= 512
                and (current is None or current.prompt_id != prompt)
            ):
                self._active[key] = QwenTurn(binding, prompt, received_at, stamp)
            return None
        if event_name == "Stop":
            self._active.pop(key, None)
            final = event.get("last_assistant_message")
            if (
                current is not None
                and current.prompt_id == prompt
                and current.final_text is None
                and event.get("stop_hook_active") is False
                and isinstance(final, str)
                and 0 < len(final) <= _TAIL_BYTES
            ):
                self._active[key] = QwenTurn(binding, prompt, current.accepted_at, stamp, final)
            return None
        if event_name == "StopFailure":
            self._active.pop(key, None)
        if (
            event_name == "Notification"
            and event.get("notification_type") == "idle_prompt"
            and current is not None
            and current.final_text is not None
        ):
            self._active.pop(key, None)
            if prompt in (None, "", current.prompt_id):
                return current
        return None

    def context(self, binding, prompt_id=None):
        current = self._active.get(binding.host_session)
        if (
            current is None
            or current.binding != binding
            or current.final_text is not None
            or prompt_id is not None
            and current.prompt_id != prompt_id
        ):
            raise BridgeError("workplan_hook_binding", "No active Qwen turn matches this context")
        return {
            "thread_id": binding.thread_id,
            "session_id": binding.session_id,
            "turn_id": current.turn_id,
            "whiteboard_id": binding.whiteboard_id,
        }

    def unchanged(self, turn, idle_event):
        """A newer native event invalidates a decision while the owner read is in flight."""
        key = turn.binding.host_session
        return key not in self._active and self._last_seen.get(key) == _native_time(idle_event)

    async def finish_idle(self, bridge, turn, idle_event, assigned_binding):
        """Offer the consumed, still-current idle observation to the visible route."""
        from kirabridge.workplan_visible import finish_visible

        return await finish_visible(
            bridge,
            "qwen",
            turn,
            assigned_binding,
            lambda: (
                self.unchanged(turn, idle_event)
                and 0 <= time.time() - _native_time(idle_event) <= _EVENT_AGE_SECONDS
            ),
            lambda: transcript_tip_matches(turn),
        )


def transcript_tip_matches(turn):
    """Prove that the stopped prompt still owns the latest terminal transcript reply."""
    path = Path(turn.binding.transcript_path)
    if not path.is_absolute() or path.resolve(strict=True) != path:
        return False
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as transcript:
        before = os.fstat(transcript.fileno())
        if not stat.S_ISREG(before.st_mode):
            return False
        offset = max(0, before.st_size - _TAIL_BYTES)
        transcript.seek(offset)
        tail = transcript.read(_TAIL_BYTES)
        fingerprint = _fingerprint(before)
        if (
            _fingerprint(os.fstat(transcript.fileno())) != fingerprint
            or _fingerprint(path.stat(follow_symlinks=False)) != fingerprint
        ):
            return False
    if not tail.endswith(b"\n"):
        return False
    lines = tail.splitlines()
    if offset:
        lines = lines[1:]
    last_user = None
    last_assistant = None
    for line in lines:
        row = json.loads(line)
        if (
            row.get("sessionId") != turn.binding.native_session
            or row.get("cwd") != turn.binding.cwd
            or row.get("version") != _NATIVE_VERSION
        ):
            return False
        if row.get("type") == "user":
            last_user = row.get("promptId")
            last_assistant = None
        elif row.get("type") == "assistant":
            last_assistant = row
        elif row.get("type") == "tool_result":
            last_assistant = None
    if (
        last_user != turn.prompt_id
        or last_assistant is None
        or last_assistant.get("backgroundTurn")
        or last_assistant.get("model") != turn.binding.model
    ):
        return False
    parts = last_assistant.get("message", {}).get("parts", [])
    if not isinstance(parts, list) or not all(isinstance(part, dict) for part in parts):
        return False
    if any("functionCall" in part for part in parts):
        return False
    texts = [
        part["text"]
        for part in parts
        if not part.get("thought") and isinstance(part.get("text"), str)
    ]
    return bool(texts) and "".join(texts) == turn.final_text


def _fingerprint(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns
