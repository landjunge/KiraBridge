"""Verify Claude Code's native Workplan hook and main-session transcript."""

from __future__ import annotations

import json
import os
import stat
import time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from uuid import UUID

from pydantic import ConfigDict, Field, model_validator

from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.workplan_visible import VisibleOwnerScope

NATIVE_VERSION = "2.1.335"
HOOK_EVENTS = ("UserPromptSubmit", "Stop", "StopFailure", "Notification")
MAX_IDLE_AGE_SECONDS = 120
_EVENT_AGE_SECONDS = 15
_TAIL_BYTES = 262144
_HOOK_FIELDS = (
    "hook_event_name",
    "session_id",
    "cwd",
    "transcript_path",
    "agent_id",
    "prompt_id",
    "stop_hook_active",
    "last_assistant_message",
    "notification_type",
    "effort",
)


class ClaudeWorkplanScope(VisibleOwnerScope):
    model_config = ConfigDict(extra="forbid", frozen=True)

    principal: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,40}$")
    host_session: str = Field(pattern=r"^claude#[1-9][0-9]{0,6}$")
    native_session: str = Field(pattern=r"^[a-f0-9-]{36}$")
    workspace: str = Field(min_length=1, max_length=4096)
    transcript_path: str = Field(min_length=1, max_length=4096)
    pane_id: str = Field(pattern=r"^terminal:[0-9]+:ttys[0-9]+$")
    expected_pid: int = Field(gt=0)
    agent_pid: int = Field(gt=0)
    generation: str = Field(pattern=r"^[a-f0-9]{64}$")
    model: str = Field(pattern=r"^claude-sonnet-[A-Za-z0-9._-]{1,70}$")
    whiteboard_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    threaddesk_workspace: str = Field(min_length=1, max_length=4096)
    threaddesk_workspace_id: str = Field(pattern=r"^ws-[0-9a-f]{32}$")

    @model_validator(mode="after")
    def absolute_paths_and_native_session(self):
        if not _uuid(self.native_session) or not all(
            Path(value).is_absolute()
            for value in (self.workspace, self.transcript_path, self.threaddesk_workspace)
        ):
            raise ValueError(
                "Claude Workplan needs absolute paths and an exact native session UUID"
            )
        return self

    @property
    def cwd(self):
        return self.workspace

    @property
    def thread_id(self):
        return self.native_session

    @property
    def session_id(self):
        return "claude-session-" + digest(self.host_session)


@dataclass(frozen=True)
class ClaudeWorkplanTurn:
    binding: ClaudeWorkplanScope
    prompt_id: str
    accepted_at: float
    enabled_at: float
    final_text: str | None = None

    @property
    def turn_id(self):
        return self.prompt_id


def resolve_binding(bridge, principal, host_session):
    from kirabridge.session_identity import sessions

    scope = bridge.config.workplan_loop.claude
    terminal = bridge.config.visible_handoffs.bindings.get("local")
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
            row["id"] == host_session
            and row["agent"] == "claude"
            and row["state"] == "active"
            and row["lifecycle"] != "archived"
            for row in sessions(bridge.store, principal)
        )
    ):
        raise BridgeError(
            "workplan_hook_binding", "No matching authenticated Claude Workplan scope"
        )
    for capability in ("session.inspect", "threaddesk.read"):
        bridge.security.principal(principal, capability)
    if binding_generation(bridge, terminal) != scope.generation:
        raise BridgeError("workplan_hook_binding", "Assigned Claude process generation changed")
    workspace = Path(scope.workspace)
    transcript = Path(scope.transcript_path)
    if workspace.resolve(strict=True) != workspace or transcript.resolve(strict=True) != transcript:
        raise BridgeError("workplan_hook_binding", "Assigned Claude paths changed")
    return scope.with_owner_backend(owner.storage)


def binding_generation(bridge, terminal):
    handoff = bridge.visible_handoffs
    recorded = handoff.recorded_generations(terminal, "local")
    if not recorded or handoff.fresh_pair(terminal) != recorded:
        raise BridgeError(
            "workplan_hook_binding", "Assigned Claude process generation is unavailable"
        )
    return digest(recorded)


def claude_hook_settings(cli_path, config_path):
    """Return a fragment for an explicitly selected Claude session."""
    if not all(Path(path).is_absolute() for path in (cli_path, config_path)):
        raise BridgeError("workplan_hook_binding", "Hook paths must be absolute")
    hook = {
        "type": "command",
        "command": str(cli_path),
        "args": ["--config", str(config_path), "workplan-loop", "claude-hook"],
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
            for event in HOOK_EVENTS
        }
    }


async def relay_claude_hook(config, raw):
    from kirabridge.local_runtime import peer
    from kirabridge.mcp_gateway.client import MCPClientPool
    from kirabridge.session_identity import header_from_environment

    scope = config.workplan_loop.claude
    credential = header_from_environment()
    if scope is None or not credential or credential.partition(":")[0] != scope.host_session:
        return
    destination = peer(config, scope.principal)
    if destination.session != credential:
        raise BridgeError("workplan_hook_binding", "Assigned Claude credential changed")
    async with MCPClientPool(call_timeout=10) as pool:
        await pool.connect(destination)
        result = await pool.call("daemon", "workplan_claude_hook", {"event": hook_payload(raw)})
        if result.isError or (result.structuredContent or {}).get("error") is not None:
            raise BridgeError(
                "workplan_hook_unconfirmed", "Claude hook was not confirmed by KiraBridge"
            )


class ClaudeWorkplanHooks:
    """Correlate the native Prompt/Stop/Idle events from a privately bound Claude."""

    def __init__(self):
        self.enabled = False
        self._enabled_at = 0.0
        self._active: dict[str, ClaudeWorkplanTurn] = {}
        self._last_prompt: dict[str, str] = {}
        self._last_seen: dict[str, float] = {}

    def set_enabled(self, enabled):
        if enabled and not self.enabled:
            self._enabled_at = time.time()
        if not enabled:
            self._active.clear()
            self._last_seen.clear()
        self.enabled = enabled

    def accept(self, binding, event, *, received_at):
        if not matches_binding(binding, event):
            raise BridgeError(
                "workplan_hook_binding", "Hook does not match the assigned Claude session"
            )
        if not self.enabled:
            return None
        key = binding.host_session
        if received_at <= self._last_seen.get(key, 0):
            return None
        self._last_seen[key] = received_at
        name, prompt = event.get("hook_event_name"), event["prompt_id"]
        current = self._active.get(key)
        if current is not None and current.binding != binding:
            del self._active[key]
            current = None
        if name == "UserPromptSubmit":
            self._active.pop(key, None)
            if self._last_prompt.get(key) != prompt:
                self._last_prompt[key] = prompt
                self._active[key] = ClaudeWorkplanTurn(
                    binding, prompt, received_at, self._enabled_at
                )
            return None
        if name in ("Stop", "StopFailure") or (
            name == "Notification" and event.get("notification_type") == "idle_prompt"
        ):
            self._active.pop(key, None)
        if current is None or current.prompt_id != prompt:
            return None
        if name == "Stop":
            text = stop_text(event)
            if text is not None and current.final_text is None:
                self._active[key] = replace(current, final_text=text)
        elif current.final_text is not None and matches_idle(current, event):
            return current
        return None

    def context(self, binding, prompt_id=None):
        current = self._active.get(binding.host_session)
        if (
            not self.enabled
            or current is None
            or current.binding != binding
            or current.final_text is not None
            or prompt_id is not None
            and current.prompt_id != prompt_id
        ):
            raise BridgeError("workplan_hook_binding", "No active Claude turn matches this context")
        return {
            "thread_id": binding.thread_id,
            "session_id": binding.session_id,
            "turn_id": current.turn_id,
            "whiteboard_id": binding.whiteboard_id,
        }

    async def finish_idle(self, bridge, turn, received_at, assigned_binding):
        from kirabridge.workplan_visible import finish_visible

        key = turn.binding.host_session
        return await finish_visible(
            bridge,
            "local",
            turn,
            assigned_binding,
            lambda: (
                self.enabled
                and key not in self._active
                and self._last_seen.get(key) == received_at
                and 0 <= time.time() - received_at <= _EVENT_AGE_SECONDS
            ),
            lambda: transcript_tip_matches(turn, received_at),
        )


def _uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def hook_payload(raw):
    """Keep only native fields required for a root turn; never forward prompt text."""
    try:
        value = json.loads(raw) if len(raw) <= _TAIL_BYTES else None
    except (ValueError, RecursionError):
        value = None
    if not isinstance(value, dict) or value.get("hook_event_name") not in HOOK_EVENTS:
        raise BridgeError("workplan_hook_invalid", "Unsupported Claude hook input")
    event = {key: value[key] for key in _HOOK_FIELDS if key in value}
    if len(json.dumps(event, ensure_ascii=False).encode()) > 60_000:
        raise BridgeError("workplan_hook_invalid", "Claude hook proof exceeds its byte budget")
    return event


def matches_binding(binding, event):
    """Confirm an independently assigned and authenticated root session."""
    return (
        _uuid(event.get("prompt_id"))
        and _uuid(binding.native_session)
        and event.get("session_id") == binding.native_session
        and event.get("cwd") == binding.cwd
        and event.get("transcript_path") == binding.transcript_path
        and event.get("agent_id") in (None, "")
    )


def stop_text(event):
    effort = event.get("effort")
    text = event.get("last_assistant_message")
    if (
        event.get("hook_event_name") == "Stop"
        and event.get("stop_hook_active") is False
        and isinstance(effort, dict)
        and effort.get("level") == "low"
        and isinstance(text, str)
        and text.strip()
    ):
        return text
    return None


def matches_idle(turn, event):
    return (
        matches_binding(turn.binding, event)
        and event.get("hook_event_name") == "Notification"
        and event.get("notification_type") == "idle_prompt"
        and event.get("prompt_id") == turn.prompt_id
    )


def _fingerprint(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _transcript_tail(path):
    if not path.is_absolute() or path.resolve(strict=True) != path:
        return None
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as transcript:
        before = os.fstat(transcript.fileno())
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.getuid()
            or before.st_mode & 0o022
        ):
            return None
        offset = max(0, before.st_size - _TAIL_BYTES)
        transcript.seek(offset)
        tail = transcript.read(_TAIL_BYTES)
        fingerprint = _fingerprint(before)
        if (
            _fingerprint(os.fstat(transcript.fileno())) != fingerprint
            or _fingerprint(path.stat(follow_symlinks=False)) != fingerprint
            or not tail.endswith(b"\n")
        ):
            return None
    return tail.splitlines()[bool(offset) :]


def _native_timestamp(record):
    value = datetime.fromisoformat(record["timestamp"])
    if value.utcoffset() is None:
        raise ValueError("Claude transcript timestamp has no timezone")
    return value.timestamp()


def _completed_text(row, model):
    message = row.get("message", {})
    if (
        row.get("type") != "assistant"
        or row.get("requestedModel") != model
        or row.get("perTurnEffort") != "low"
        or row.get("madeBy") != "model"
        or message.get("role") != "assistant"
        or message.get("model") != model
        or message.get("stop_reason") != "end_turn"
    ):
        return None
    content = message.get("content")
    if not isinstance(content, list) or not all(isinstance(part, dict) for part in content):
        return None
    text = []
    for part in content:
        if part.get("type") in ("thinking", "redacted_thinking"):
            continue
        if part.get("type") != "text" or not isinstance(part.get("text"), str):
            return None
        text.append(part["text"])
    return "".join(text)


def transcript_tip_matches(turn, idle_received_at):
    """Confirm the latest root turn, final text and native completion on one stable read."""
    binding = turn.binding
    try:
        path = Path(binding.transcript_path)
        if path.name != binding.native_session + ".jsonl" or not binding.model.startswith(
            "claude-sonnet-"
        ):
            return False
        tip = _transcript_tail(path)
        if not tip:
            return False
        chain = {}
        latest_prompt = None
        latest_row = None
        for line in tip:
            row = json.loads(line)
            if not isinstance(row, dict):
                return False
            if row.get("isSidechain") is not False or "uuid" not in row:
                continue
            if (
                row.get("sessionId") != binding.native_session
                or row.get("cwd") != binding.cwd
                or row.get("version") != NATIVE_VERSION
                or not _uuid(row["uuid"])
                or row["uuid"] in chain
            ):
                return False
            chain[row["uuid"]] = latest_row = row
            if row.get("type") == "user" and row.get("promptId") is not None:
                if "toolUseResult" in row:
                    source = chain.get(row.get("sourceToolAssistantUUID"), {})
                    if (
                        latest_prompt is None
                        or row.get("promptId") != latest_prompt.get("promptId")
                        or source.get("type") != "assistant"
                        or row.get("parentUuid") != source.get("uuid")
                    ):
                        return False
                    continue
                latest_prompt = row
        if (
            latest_prompt is None
            or latest_prompt.get("promptId") != turn.prompt_id
            or latest_prompt.get("turnPromptId") != turn.prompt_id
            or latest_prompt.get("message", {}).get("role") != "user"
            or latest_row is None
            or latest_row.get("type") != "system"
            or latest_row.get("subtype") != "turn_duration"
        ):
            return False
        started_at = _native_timestamp(latest_prompt)
        finished_at = _native_timestamp(latest_row)
        if not (
            max(turn.enabled_at, turn.accepted_at - _EVENT_AGE_SECONDS) <= started_at <= finished_at
            and turn.accepted_at <= finished_at
            and 0 <= idle_received_at - finished_at <= MAX_IDLE_AGE_SECONDS
        ):
            return False
        parent = chain.get(latest_row.get("parentUuid"), {})
        if (
            parent.get("type") != "system"
            or parent.get("subtype") != "stop_hook_summary"
            or parent.get("preventedContinuation") is not False
        ):
            return False
        verified_text = None
        for _ in range(len(chain)):
            parent = chain.get(parent.get("parentUuid"))
            if parent is None:
                return False
            if parent is latest_prompt:
                return bool(verified_text) and verified_text == turn.final_text
            if verified_text is None and parent.get("type") == "assistant":
                verified_text = _completed_text(parent, binding.model)
                if not verified_text:
                    return False
        return False
    except (OSError, KeyError, TypeError, ValueError, RecursionError, AttributeError):
        return False
