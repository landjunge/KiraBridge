"""Verify native Grok Build 1.0.94 evidence for an independently assigned root."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
import time
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from uuid import UUID

from pydantic import ConfigDict, Field, model_validator

from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.cli_adapters._legacy_readiness import grok_input_state, input_view
from kirabridge.workplan_claude import _transcript_tail
from kirabridge.workplan_qwen import _native_time
from kirabridge.workplan_visible import VisibleOwnerScope

NATIVE_VERSION = "1.0.94"
HOOK_EVENTS = ("UserPromptSubmit", "Stop", "StopFailure", "StopCancelled", "Notification")
_MAX_HOOK_BYTES = 262144
_MAX_EVENT_AGE = 15
_MAX_IDLE_DELAY = 120
_HOOK_FIELDS = (
    "hookEventName",
    "sessionId",
    "cwd",
    "workspaceRoot",
    "transcriptPath",
    "promptId",
    "timestamp",
    "reason",
    "stopHookActive",
    "lastAssistantMessage",
    "subagentType",
    "notificationType",
    "backgroundTasks",
    "sessionCrons",
)
_EVENT_NAMES = {"user_prompt_submit", "stop", "stop_failure", "stop_cancelled", "notification"}


class GrokWorkplanBinding(VisibleOwnerScope):
    model_config = ConfigDict(extra="forbid", frozen=True)

    principal: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,40}$")
    host_session: str = Field(pattern=r"^grok#[1-9][0-9]{0,6}$")
    native_session: str = Field(pattern=r"^[a-f0-9-]{36}$")
    cwd: str = Field(min_length=1, max_length=4096)
    transcript_path: str = Field(min_length=1, max_length=4096)
    executable: str = Field(min_length=1, max_length=4096)
    pane_id: str = Field(pattern=r"^terminal:[0-9]+:ttys[0-9]+$")
    expected_pid: int = Field(gt=0)
    agent_pid: int = Field(gt=0)
    generation: str = Field(pattern=r"^[a-f0-9]{64}$")
    model: str = Field(pattern=r"^[A-Za-z0-9_.:/-]{1,128}$")
    whiteboard_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    threaddesk_workspace: str = Field(min_length=1, max_length=4096)
    threaddesk_workspace_id: str = Field(pattern=r"^ws-[0-9a-f]{32}$")

    @model_validator(mode="after")
    def bound_paths(self):
        if str(UUID(self.native_session)) != self.native_session or not all(
            Path(value).is_absolute()
            for value in (
                self.cwd,
                self.transcript_path,
                self.executable,
                self.threaddesk_workspace,
            )
        ):
            raise ValueError("Grok Workplan needs an exact session and absolute paths")
        return self

    @property
    def thread_id(self):
        return self.native_session

    @property
    def session_id(self):
        return "grok-session-" + digest(self.host_session)


_REVIEWED_BINARY = "2def1f317779c0803d761c4c7d33439d845a023c3a74eb0160703ad58ee51a75"


@lru_cache(maxsize=8)
def _binary_digest(path, identity):
    with open(path, "rb") as binary:
        current = os.fstat(binary.fileno())
        if _binary_identity(current) != identity:
            return None
        checksum = hashlib.file_digest(binary, "sha256").hexdigest()
        return checksum if _binary_identity(os.fstat(binary.fileno())) == identity else None


def _binary_identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns, info.st_mtime_ns


def _reviewed_process(scope):
    from kirabridge.platform_adapters.codex_host import _process_path

    path = Path(scope.executable)
    try:
        if path.resolve(strict=True) != path or _process_path(scope.agent_pid) != str(path):
            return False
        info = path.stat()
    except (OSError, BridgeError):
        return False
    return (
        stat.S_ISREG(info.st_mode)
        and not info.st_mode & 0o022
        and _binary_digest(path, _binary_identity(info)) == _REVIEWED_BINARY
    )


def binding_generation(bridge, terminal):
    handoff = bridge.visible_handoffs
    recorded = handoff.recorded_generations(terminal, "grok")
    if not recorded or handoff.fresh_pair(terminal) != recorded:
        raise BridgeError(
            "workplan_hook_binding", "Assigned Grok process generation is unavailable"
        )
    return digest(recorded)


def resolve_binding(bridge, principal, host_session):
    from kirabridge.session_identity import sessions

    scope = bridge.config.workplan_loop.grok
    terminal = bridge.config.visible_handoffs.bindings.get("grok")
    owner = bridge.config.threaddesk
    if (
        sys.platform != "darwin"
        or scope is None
        or (scope.principal, scope.host_session) != (principal, host_session)
        or terminal is None
        or not owner.enabled
        or owner.storage not in ("json", "sqlite")
        or owner.workspace != scope.threaddesk_workspace
        or (terminal.pane_id, terminal.expected_pid, terminal.agent_pid)
        != (scope.pane_id, scope.expected_pid, scope.agent_pid)
        or not any(
            row["id"] == host_session
            and row["agent"] == "grok"
            and row["state"] == "active"
            and row["lifecycle"] != "archived"
            for row in sessions(bridge.store, principal)
        )
    ):
        raise BridgeError("workplan_hook_binding", "No authenticated Grok Workplan binding")
    for capability in ("session.inspect", "threaddesk.read"):
        bridge.security.principal(principal, capability)
    if "grok" not in bridge.security.principal(principal, "agent.execute").agents:
        raise BridgeError("agent_denied", "Grok Build is not granted")
    if binding_generation(bridge, terminal) != scope.generation or not _reviewed_process(scope):
        raise BridgeError("workplan_hook_binding", "Assigned Grok Build 1.0.94 process changed")
    workspace = Path(scope.cwd)
    if workspace.resolve(strict=True) != workspace:
        raise BridgeError("workplan_hook_binding", "Assigned Grok workspace changed")
    return scope.with_owner_backend(owner.storage)


def grok_hook_settings(cli_path, config_path):
    """Generate an exec-argument hook fragment for the selected private project."""
    if not all(Path(path).is_absolute() for path in (cli_path, config_path)):
        raise BridgeError("workplan_hook_binding", "Hook paths must be absolute")
    hook = {
        "type": "command",
        "command": str(cli_path),
        "args": ["--config", str(config_path), "workplan-loop", "grok-hook"],
        "timeout": 12,
    }
    return {
        "hooks": {
            event: [
                {
                    **({"matcher": "idle_prompt"} if event == "Notification" else {}),
                    "hooks": [hook],
                }
            ]
            for event in HOOK_EVENTS
        }
    }


async def relay_grok_hook(config, raw):
    from kirabridge.local_runtime import peer
    from kirabridge.mcp_gateway.client import MCPClientPool
    from kirabridge.session_identity import header_from_environment

    scope = config.workplan_loop.grok
    credential = header_from_environment()
    if scope is None or not credential or credential.partition(":")[0] != scope.host_session:
        return
    destination = peer(config, scope.principal)
    if destination.session != credential:
        raise BridgeError("workplan_hook_binding", "Assigned Grok credential changed")
    async with MCPClientPool(call_timeout=10) as pool:
        await pool.connect(destination)
        result = await pool.call("daemon", "workplan_grok_hook", {"event": hook_payload(raw)})
        if result.isError or (result.structuredContent or {}).get("error") is not None:
            raise BridgeError("workplan_hook_unconfirmed", "Grok hook confirmation unavailable")


@dataclass(frozen=True)
class GrokWorkplanTurn:
    binding: GrokWorkplanBinding
    prompt_id: str
    accepted_at: float
    started: float
    stopped: float | None = None
    final_text: str | None = None

    @property
    def turn_id(self):
        return self.prompt_id


def _unique_json(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Duplicate Grok evidence field")
        value[key] = item
    return value


def hook_payload(raw):
    """Keep the native evidence needed by an authenticated relay."""
    try:
        value = (
            json.loads(raw, object_pairs_hook=_unique_json) if len(raw) <= _MAX_HOOK_BYTES else None
        )
    except (ValueError, RecursionError):
        value = None
    if (
        not isinstance(value, dict)
        or not isinstance(value.get("hookEventName"), str)
        or value["hookEventName"] not in _EVENT_NAMES
    ):
        raise BridgeError("workplan_hook_invalid", "Unsupported Grok hook input")
    event = {key: value[key] for key in _HOOK_FIELDS if key in value}
    if len(json.dumps(event, ensure_ascii=False).encode()) > 60_000:
        raise BridgeError("workplan_hook_invalid", "Grok hook proof exceeds its byte budget")
    return event


def _prompt_id(value):
    return isinstance(value, str) and re.fullmatch(r"[!-~]{1,256}", value) is not None


def _exact_empty_composer(screen):
    view = input_view("grok", screen)
    return (
        grok_input_state(view) is True
        and len(view.splitlines()) >= 3
        and re.fullmatch(r"\s*[│┃]\s*❯\s*[│┃]\s*", view.splitlines()[1]) is not None
    )


def _matching_root(binding, event):
    return (
        event.get("sessionId") == binding.native_session
        and event.get("cwd") == binding.cwd
        and event.get("workspaceRoot") == binding.cwd
        and "subagentType" not in event
    )


def _stop_text(event):
    text = event.get("lastAssistantMessage")
    if (
        event.get("reason") == "end_turn"
        and event.get("stopHookActive") is False
        and event.get("backgroundTasks") == []
        and event.get("sessionCrons") == []
        and isinstance(text, str)
        and 0 < len(text) < 32768
        and re.search(r"… \[\+\d+ chars\]$", text) is None
    ):
        return text
    return None


class GrokWorkplanHooks:
    """Consume only the newest root turn from the caller's authenticated binding."""

    def __init__(self):
        self.enabled = False
        self._enabled_at = 0.0
        self._turns: dict[str, GrokWorkplanTurn] = {}
        self._cursor: dict[str, float] = {}
        self._latest_prompt: dict[str, str] = {}
        self._idle: dict[str, tuple[GrokWorkplanTurn, float]] = {}

    def set_enabled(self, enabled):
        if enabled and not self.enabled:
            self._enabled_at = time.time()
        if not enabled:
            self._turns.clear()
            self._cursor.clear()
            self._idle.clear()
        self.enabled = enabled

    def accept(self, binding, event, *, received_at):
        name = event.get("hookEventName")
        prompt = event.get("promptId")
        path = event.get("transcriptPath")
        if not _matching_root(binding, event) or (
            path != binding.transcript_path and not (name == "user_prompt_submit" and path is None)
        ):
            raise BridgeError("workplan_hook_binding", "Hook does not match the assigned Grok root")
        if not self.enabled or not isinstance(name, str) or name not in _EVENT_NAMES:
            return None
        if name == "notification" and event.get("notificationType") != "idle_prompt":
            return None
        key = binding.host_session
        timestamp = _native_time(event)
        if (
            not 0 <= received_at - timestamp <= _MAX_EVENT_AGE
            or timestamp < self._enabled_at
            or timestamp < self._cursor.get(key, 0)
        ):
            return None
        if timestamp == self._cursor.get(key):
            self._turns.pop(key, None)
            self._idle.pop(key, None)
            return None
        self._cursor[key] = timestamp
        self._idle.pop(key, None)
        current = self._turns.pop(key, None)
        if name == "user_prompt_submit":
            if _prompt_id(prompt) and self._latest_prompt.get(key) != prompt:
                self._latest_prompt[key] = prompt
                self._turns[key] = GrokWorkplanTurn(binding, prompt, received_at, timestamp)
            return None
        if current is None or current.binding != binding:
            return None
        if name == "stop" and current.prompt_id == prompt and current.final_text is None:
            if (text := _stop_text(event)) is not None:
                self._turns[key] = replace(current, stopped=timestamp, final_text=text)
        if (
            name == "notification"
            and prompt is None
            and current.stopped is not None
            and 0 < timestamp - current.stopped <= _MAX_IDLE_DELAY
            and transcript_tip_matches(current, timestamp)
        ):
            self._idle[key] = current, timestamp
            return current
        return None

    def context(self, binding):
        turn = self._turns.get(binding.host_session)
        if not self.enabled or turn is None or turn.binding != binding or turn.stopped is not None:
            raise BridgeError("workplan_hook_binding", "No active Grok turn matches this context")
        return {
            "thread_id": binding.thread_id,
            "session_id": binding.session_id,
            "turn_id": turn.turn_id,
            "whiteboard_id": binding.whiteboard_id,
        }

    async def finish_idle(self, bridge, turn, idle_event, assigned_binding):
        from kirabridge.workplan_visible import finish_visible

        key = turn.binding.host_session
        stamp = _native_time(idle_event)
        if (
            not _matching_root(turn.binding, idle_event)
            or idle_event.get("hookEventName") != "notification"
            or idle_event.get("notificationType") != "idle_prompt"
            or idle_event.get("promptId") is not None
            or idle_event.get("transcriptPath") != turn.binding.transcript_path
        ):
            return None

        def event_current():
            return (
                self.enabled
                and self._idle.get(key) == (turn, stamp)
                and self._cursor.get(key) == stamp
                and key not in self._turns
                and 0 <= time.time() - stamp <= _MAX_EVENT_AGE
            )

        return await finish_visible(
            bridge,
            "grok",
            turn,
            assigned_binding,
            event_current,
            lambda: transcript_tip_matches(turn, stamp),
            exact_empty=_exact_empty_composer,
        )


def transcript_tip_matches(turn, idle_stamp):
    """Check the latest successful root turn and exact reply in a stable native read."""
    binding = turn.binding
    path = Path(binding.transcript_path)
    if path.name != "updates.jsonl" or path.parent.name != binding.native_session:
        return False
    try:
        lines = _transcript_tail(path)
        if not lines:
            return False
        return _matches_updates(turn, idle_stamp, lines)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return False


def _matches_updates(turn, idle_stamp, lines):
    session = turn.binding.native_session
    previous_id = -1
    starts = users = stops = completions = 0
    latest_prompt = None
    chunks = {}
    finished = False
    for line in lines:
        record = json.loads(line, object_pairs_hook=_unique_json)
        params = record["params"]
        meta = params["_meta"]
        update = params["update"]
        if params["sessionId"] != session:
            return False
        event_id = re.fullmatch(re.escape(session) + r"-(\d{1,15})", meta["eventId"])
        if event_id is None or (number := int(event_id[1])) <= previous_id:
            return False
        previous_id = number
        event = update["sessionUpdate"]
        hook = update.get("event_name") if event == "hook_execution" else None
        if hook == "user_prompt_submit":
            latest_prompt = update["prompt_id"]
            starts += latest_prompt == turn.prompt_id
            if starts > 1 or finished:
                return False
        if latest_prompt != turn.prompt_id:
            continue
        if record["timestamp_us"] < int(turn.started * 1_000_000):
            return False
        if event == "user_message_chunk":
            users += 1
            if users != 1 or update["_meta"]["modelId"] != turn.binding.model:
                return False
        elif event == "agent_message_chunk":
            content = update["content"]
            index = meta["chunkId"]
            if (
                users != 1
                or stops
                or meta["promptId"] != turn.prompt_id
                or content["type"] != "text"
                or not isinstance(content["text"], str)
                or type(index) is not int
                or index in chunks
                or chunks
                and index <= next(reversed(chunks))
            ):
                return False
            chunks[index] = content["text"]
        elif hook == "stop":
            stops += 1
            if stops != 1 or update["prompt_id"] != turn.prompt_id or not chunks:
                return False
        elif event == "turn_completed":
            completions += 1
            if (
                completions != 1
                or stops != 1
                or update["prompt_id"] != turn.prompt_id
                or update["stop_reason"] != "end_turn"
                or turn.stopped is None
                or not turn.stopped <= record["timestamp_us"] / 1_000_000 <= idle_stamp
            ):
                return False
            finished = True
        elif finished:
            if hook != "notification":
                return False
        elif hook in {"stop_failure", "stop_cancelled", "session_end"}:
            return False
        elif stops or meta.get("promptId", update.get("prompt_id")) not in (None, turn.prompt_id):
            return False
    return (
        latest_prompt == turn.prompt_id
        and starts == users == stops == completions == 1
        and bool(chunks)
        and "".join(chunks.values()) == turn.final_text
    )
