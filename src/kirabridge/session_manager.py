"""Authorize exact existing sessions and invoke their selected transport once."""

from __future__ import annotations

import asyncio
import re
import secrets
import shlex
import sys
import time
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import count
from pathlib import Path
from typing import Literal

from pydantic import Field, model_serializer, model_validator

from kirabridge.agent_manager.cli_versions import profiles_for_executable
from kirabridge.bridge_core.config import VisibleTerminalBinding
from kirabridge.bridge_core.models import BridgeError, Input, UncertainExecution, digest
from kirabridge.cli_adapters import PROCESS_ALIASES
from kirabridge.filesystem_manager import PathScope
from kirabridge.platform_adapters.linux.owned_terminal import LinuxOwnedTerminal
from kirabridge.platform_adapters.terminal_app import (
    DRAFT_KEYS,
    TerminalAppTransport,
    terminal_close_refusal,
)
from kirabridge.platform_adapters.tmux import TmuxTransport
from kirabridge.process_lifecycle import fresh_generations, same_generation
from kirabridge.session_ports import SessionPorts, SessionTransport, TerminalAppPort
from kirabridge.terminal_inventory import TerminalInventory
from kirabridge.terminal_manager import check_executable
from kirabridge.timing import timed_async
from kirabridge.visible_binding import native_pane_matches

# The only receiver-management owner: the local operator identity (see VisibleHandoffs).
RECEIVER_OWNER = "local"


@dataclass
class _CatalogObservation:
    generation: int
    observed_at: str
    rows: list[dict]
    error: dict | None


def _catalog_timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def launch_command(principal, launched_agent, argv, *, selected_profile=False):
    """Build the Terminal.app command without changing the existing login shell."""
    line = shlex.join(argv)
    # Check the target terminal, not the bridge's environment. Keep the executable
    # and arguments out of the shell script and exec in place for PID attribution.
    if PROCESS_ALIASES.get(launched_agent, launched_agent) in {"codex", "claude"}:
        child = (
            '[ -t 0 ] && [ -t 1 ] && [ "${TERM-}" = xterm-256color ] && '
            '[ "${NO_COLOR-}" = 1 ] && [ "${COLORTERM-x}" = "" ] && unset NO_COLOR; '
            'exec "$@"'
        )
        line = shlex.join(["/bin/sh", "-c", child, "kirabridge", *argv])
    if principal != RECEIVER_OWNER or not launched_agent or selected_profile:
        return line
    from kirabridge.cli_adapters import adapter_for

    try:
        environment = getattr(adapter_for(launched_agent), "launch_environment", None)
    except (KeyError, LookupError, BridgeError):
        environment = None
    if not isinstance(environment, dict) or not environment:
        return line
    assignments = []
    for key, value in sorted(environment.items()):
        if not (
            isinstance(key, str)
            and re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", key)
            and isinstance(value, str)
            and re.fullmatch(r"[A-Za-z0-9_.-]{0,64}", value)
        ):
            raise BridgeError("invalid_arguments", "Adapter launch environment is not literal")
        assignments.append(f"{key}={shlex.quote(value)}")
    return " ".join([*assignments, line])


SessionCatalogTransport = Literal["terminal_app", "tmux", "linux", "kiros"]
# Observation only. Neither deadline permits a second launch or input.
_CLI_PROCESS_TIMEOUT = 60.0
_CLI_PROMPT_TIMEOUT = 60.0
_CONTROLLED_PANE = (
    r"^(%[0-9]+|terminal:[0-9]+:ttys[0-9]+|linux:[1-9][0-9]*"
    r"|kiros:[a-z][a-z0-9_-]{0,40}#[1-9][0-9]{0,6})$"
)


class SessionCatalog(Input):
    transport: SessionCatalogTransport | None = None


class SessionReference(Input):
    pane_id: str = Field(pattern=r"^(%[0-9]+|terminal:[0-9]+:ttys[0-9]+|linux:[1-9][0-9]*)$")
    expected_pid: int = Field(gt=0)


class SessionRead(SessionReference):
    pane_id: str = Field(pattern=_CONTROLLED_PANE)
    max_bytes: int = Field(default=65536, ge=1, le=65536)
    since: str = Field(default="", max_length=64, pattern=r"^$|[0-9a-f]{64}")


def follow_screen(previous: str | None, screen: str, *, since: str) -> dict:
    """Describe new terminal bytes without dropping the current screen.

    An unknown cursor resets. It never borrows text stored for another pane.
    Terminal.app rewrites the last prompt, so a short changed tail still counts
    as appended output. A rewrite earlier in the screen resets instead.
    """
    if not since:
        return {"follow": "full"}
    if previous is None:
        return {"follow": "reset"}
    if previous == screen:
        return {"follow": "unchanged", "appended": ""}
    if screen.startswith(previous):
        return {"follow": "append", "appended": screen[len(previous) :]}
    common = 0
    limit = min(len(previous), len(screen))
    while common < limit and previous[common] == screen[common]:
        common += 1
    rewritten = len(previous) - common
    if common >= 32 and rewritten <= 256:
        return {"follow": "append", "appended": screen[common:]}
    return {"follow": "reset"}


class SessionSelect(SessionReference):
    """Address one current tab without sending text."""


class SessionFocus(SessionSelect):
    """Worker cards additionally pin the CLI process inside the selected shell."""

    agent_pid: int | None = Field(default=None, gt=0)
    cli: str | None = Field(default=None, min_length=1, max_length=128)
    generation: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def worker_identity(self):
        if self.generation and self.agent_pid is None:
            raise ValueError("A generation requires a worker")
        if (self.agent_pid is None) != (self.cli is None):
            raise ValueError("A worker requires both agent_pid and cli")
        return self


class SessionClose(SessionSelect):
    """Opt in to one idle shared tab or the sole idle Terminal.app window."""

    confirm_tab_close: bool = Field(default=False, strict=True)
    confirm_last_window: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def single_close_mode(self):
        if self.confirm_tab_close and self.confirm_last_window:
            raise ValueError("Choose only one close mode")
        return self


class SessionInput(SessionReference):
    """Literal text, a bound key, or intent='interim' to the exact working CLI PID.

    On terminal: panes, literal text accepts an optional expected_agent_pid and
    expected_cursor from session.read. Interim messages require the agent PID.
    KirOS model selection requires expected_agent_pid equal to expected_pid.
    """

    pane_id: str = Field(pattern=_CONTROLLED_PANE)
    text: str = Field(default="", max_length=16384)
    submit: bool = True
    require_idle: bool = False
    intent: Literal["literal", "interim", "codex_model", "opencode_model", "claude_dialog"] = (
        "literal"
    )
    key: (
        Literal["enter", "escape", "up", "down", "right", "left", "backspace", "delete", "session"]
        | None
    ) = None
    expected_cursor: str = Field(default="", pattern=r"^$|^[0-9a-f]{64}$")
    expected_agent_pid: int | None = Field(default=None, gt=0)

    expected_dialog_title: str | None = Field(default=None, min_length=1, max_length=160)
    expected_dialog_option: str | None = Field(default=None, min_length=1, max_length=160)

    expected_model: str | None = Field(
        default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}$"
    )

    expected_effort: Literal["low", "medium", "high", "xhigh"] | None = None

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema, handler):
        # The catalog cannot infer cross-field rules from an after validator.
        schema = handler(core_schema)
        if handler.mode != "validation":
            return schema
        native = {"pattern": "^terminal:"}
        no_dialog = {
            "expected_dialog_title": {"type": "null"},
            "expected_dialog_option": {"type": "null"},
        }
        no_model = {
            "expected_model": {"type": "null"},
            "expected_effort": {"type": "null"},
            **no_dialog,
        }
        literal = {"intent": {"const": "literal"}, **no_model}
        agent = {"type": "integer"}
        cursor = {"minLength": 64}
        empty = {"const": ""}
        schema["oneOf"] = [
            {
                "required": ["text"],
                "properties": {**literal, "key": {"type": "null"}, "text": {"minLength": 1}},
                "anyOf": [
                    {"properties": {"pane_id": native}},
                    {
                        "properties": {
                            "expected_cursor": empty,
                            "expected_agent_pid": {"type": "null"},
                        }
                    },
                ],
            },
            {
                "required": ["intent", "text", "expected_agent_pid"],
                "properties": {
                    **no_model,
                    "intent": {"const": "interim"},
                    "pane_id": native,
                    "key": {"type": "null"},
                    "text": {"minLength": 1},
                    "submit": {"const": True},
                    "require_idle": {"const": False},
                    "expected_agent_pid": agent,
                },
            },
            {
                "required": ["key", "expected_cursor"],
                "properties": {
                    **literal,
                    "key": {"enum": ["enter", "escape"]},
                    "text": empty,
                    "submit": {"const": True},
                    "expected_cursor": cursor,
                },
                "if": {"properties": {"key": {"const": "escape"}}},
                "then": {
                    "required": ["expected_agent_pid"],
                    "properties": {"expected_agent_pid": agent},
                },
            },
            {
                "required": ["key", "expected_cursor", "expected_agent_pid", "submit"],
                "properties": {
                    **literal,
                    "pane_id": native,
                    "key": {"enum": ["right", *DRAFT_KEYS]},
                    "text": empty,
                    "submit": {"const": False},
                    "expected_cursor": cursor,
                    "expected_agent_pid": agent,
                },
            },
            {
                "required": [
                    "intent",
                    "key",
                    "expected_cursor",
                    "expected_agent_pid",
                    "expected_dialog_title",
                    "expected_dialog_option",
                    "submit",
                ],
                "properties": {
                    "intent": {"const": "claude_dialog"},
                    "pane_id": native,
                    "key": {"enum": ["up", "down", "enter"]},
                    "text": empty,
                    "expected_cursor": cursor,
                    "expected_agent_pid": agent,
                    "expected_dialog_title": {"type": "string"},
                    "expected_dialog_option": {"type": "string"},
                    "expected_model": {"type": "null"},
                    "expected_effort": {"type": "null"},
                    "require_idle": {"const": False},
                },
                "if": {"properties": {"key": {"const": "enter"}}},
                "then": {"properties": {"submit": {"const": True}}},
                "else": {"properties": {"submit": {"const": False}}},
            },
            {
                "required": [
                    "intent",
                    "key",
                    "expected_cursor",
                    "expected_agent_pid",
                    "expected_model",
                ],
                "properties": {
                    **no_dialog,
                    "intent": {"enum": ["codex_model", "opencode_model"]},
                    "pane_id": {"pattern": "^kiros:"},
                    "key": {"enum": ["enter", "up", "down", "session"]},
                    "text": empty,
                    "expected_cursor": cursor,
                    "expected_agent_pid": agent,
                    "expected_model": {"type": "string"},
                },
                "allOf": [
                    {
                        "if": {"properties": {"key": {"const": "enter"}}},
                        "then": {"properties": {"submit": {"const": True}}},
                        "else": {
                            "required": ["submit"],
                            "properties": {"submit": {"const": False}},
                        },
                    },
                    {
                        "if": {"properties": {"key": {"const": "session"}}},
                        "then": {
                            "required": ["expected_effort"],
                            "properties": {
                                "intent": {"const": "codex_model"},
                                "expected_effort": {"type": "string"},
                            },
                        },
                        "else": {"properties": {"expected_effort": {"type": "null"}}},
                    },
                ],
            },
        ]
        return schema

    @model_serializer(mode="wrap")
    def omit_unused_model(self, handler):
        value = handler(self)
        for field in ("expected_dialog_title", "expected_dialog_option"):
            if getattr(self, field) is None:
                value.pop(field, None)
        if self.expected_model is None:
            value.pop("expected_model", None)
        if self.expected_effort is None:
            value.pop("expected_effort", None)
        return value

    @model_validator(mode="after")
    def explicit_input_mode(self):
        if self.intent == "claude_dialog":
            if (
                not self.pane_id.startswith("terminal:")
                or self.key not in {"up", "down", "enter"}
                or self.text
                or self.require_idle
                or self.submit != (self.key == "enter")
                or not self.expected_cursor
                or not self.expected_agent_pid
                or not self.expected_dialog_title
                or not self.expected_dialog_option
                or self.expected_model is not None
                or self.expected_effort is not None
            ):
                raise ValueError(
                    "Dialog navigation requires the exact Claude view and selected option"
                )
            return self
        if self.expected_dialog_title is not None or self.expected_dialog_option is not None:
            raise ValueError("Dialog fields require claude_dialog intent")
        if self.intent in {"codex_model", "opencode_model"}:
            keys = {"enter", "up", "down"}
            if self.intent == "codex_model":
                keys.add("session")
            if (
                not self.pane_id.startswith("kiros:")
                or self.key not in keys
                or self.text
                or self.submit != (self.key == "enter")
                or not self.expected_cursor
                or self.expected_agent_pid != self.expected_pid
                or self.expected_model is None
                or (self.expected_effort is not None) != (self.key == "session")
            ):
                raise ValueError("Model confirmation requires the exact KirOS picker and model")
            return self
        if (
            self.expected_model is not None
            or self.expected_effort is not None
            or self.key in {"up", "down", "session"}
        ):
            raise ValueError("An expected model requires model confirmation")
        if self.intent == "interim":
            if (
                self.key is not None
                or not self.submit
                or not self.text
                or self.expected_agent_pid is None
            ):
                raise ValueError("Interim input requires text, submit=true and an exact agent PID")
            if not self.pane_id.startswith("terminal:") or self.require_idle:
                raise ValueError("Interim input requires a native terminal and require_idle=false")
            return self
        if self.key in {"right", *DRAFT_KEYS}:
            if (
                self.text
                or self.submit
                or not self.expected_cursor
                or self.expected_agent_pid is None
                or not self.pane_id.startswith("terminal:")
            ):
                raise ValueError("Draft navigation requires a bound native view and submit=false")
            return self
        if self.key is not None:
            if self.text or not self.submit or not self.expected_cursor:
                raise ValueError(
                    "A bound key requires empty text, submit=true and an observed cursor"
                )
            if self.key == "escape" and self.expected_agent_pid is None:
                raise ValueError("Navigation requires the observed agent PID")
        elif not self.text:
            raise ValueError("Literal text must be nonempty")
        elif not self.pane_id.startswith("terminal:") and (
            self.expected_cursor or self.expected_agent_pid is not None
        ):
            raise ValueError("Guarded text requires a native terminal")
        return self


class CardLaunchProfile(Input):
    id: str = Field(min_length=1, max_length=128)
    executable: str = Field(min_length=1, max_length=4096)
    profile_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class SessionOpen(Input):
    tab_of: SessionReference | None = None

    @model_validator(mode="after")
    def tab_request(self):
        if self.tab_of and (
            not self.tab_of.pane_id.startswith("terminal:")
            or any(any(ord(c) < 32 or ord(c) == 127 for c in arg) for arg in self.argv)
            or self.controlled_shell
            or self.launch_profile
        ):
            raise ValueError(
                "A tab requires a native source and single-line argv without a launch profile"
            )
        return self

    controlled_shell: bool = False
    cwd: str = Field(min_length=1, max_length=4096)
    argv: list[str] = Field(default_factory=list, max_length=256)
    window_authorization: str = Field(default="", max_length=128)
    launch_profile: CardLaunchProfile | None = None


# The local coordinator principal drives the Claude TUI, whose process is called "claude".
# One alias table, shared with adapter_for (kirabridge.cli_adapters.PROCESS_ALIASES).


def process_is(process, target):
    """True when this catalog process is the CLI bound to the visible target."""
    return process["name"] in {target, PROCESS_ALIASES.get(target)}


class _InputLock(asyncio.Lock):
    """Detect intervening terminal mutations during an unlocked process read."""

    generation = 0

    async def acquire_current(self, generation):
        await self.acquire()
        if generation == self.generation:
            return True
        # A discarded observation has no effects and invalidates no other reader.
        super().release()
        return False

    def release(self):
        super().release()
        self.generation += 1


class SessionManager:
    def __init__(
        self,
        ports: SessionPorts,
        *,
        socket_name=None,
        terminal_app: TerminalAppPort | None = None,
        tmux: SessionTransport | None = None,
        linux: LinuxOwnedTerminal | None = None,
    ):
        self.ports, self.socket_name = ports, socket_name
        self.authorization, self.input_release, self.audit = (
            ports.authorization,
            ports.input_release,
            ports.audit,
        )
        self.environment, self.agent_registry = ports.environment, ports.agent_registry
        self.readiness = ports.readiness
        self.lock = _InputLock()
        self.native_inventory = TerminalInventory()
        self._input_snapshot = ContextVar("kirabridge_input_snapshot", default=None)
        self._selection = ContextVar("kirabridge_visible_selection", default=None)
        self._observation = ContextVar("kirabridge_terminal_observation", default=None)
        self._kiros_read_cursors: dict[str, tuple[str, str, int, str, float]] = {}
        self._catalog_generations = count(1)
        self._latest_catalog: dict[str, tuple[int, str]] = {}
        self._last_complete_at: dict[str, str] = {}
        self._catalog_bindings: dict[str, tuple[float, dict[str, str]]] = {}
        self.terminal_app = (
            terminal_app if terminal_app is not None else TerminalAppTransport(ports.clipboard_lock)
        )
        self.tmux = (
            tmux if tmux is not None else TmuxTransport(ports.environment, socket_name=socket_name)
        )
        self.linux = linux if linux is not None else LinuxOwnedTerminal()
        self.desktop = self.terminal_app.desktop
        self.zle_readiness = None

    def direct(self, principal):
        return (
            self.ports.visible_required(principal)
            if self.ports.visible_required
            else principal == "chatgpt"
        )

    def transport(self, pane_id):
        if pane_id.startswith("linux:"):
            return self.linux
        return self.terminal_app if pane_id.startswith("terminal:") else self.tmux

    @staticmethod
    def _catalog_transport(pane_id):
        if pane_id.startswith("linux:"):
            return "linux"
        return "terminal_app" if pane_id.startswith("terminal:") else "tmux"

    def require_current_catalog(self, pane_id):
        """Reject a recorded downgrade at dispatch after an independently checked selection."""
        transport = self._catalog_transport(pane_id)
        snapshot = self._input_snapshot.get()
        if snapshot is not None and snapshot[:2] == (asyncio.current_task(), pane_id):
            _, _, version, selected, birth = snapshot
            if version != self._latest_catalog.get(transport):
                self._require_current_transport(transport)
                self.native_inventory.require_consistent(selected)
            self.native_inventory.verify(selected, birth)
            return
        self._require_current_transport(transport)

    def require_input_access(self, principal, pane_id):
        self.authorization.principal(principal, "session.inspect")
        self.authorization.principal(principal, "session.input")
        self.authorization.principal(principal, "terminal.execute")
        self.require_current_catalog(pane_id)

    def observed_binding(self, target, binding):
        """Inventory evidence for a bound process from the latest complete catalog."""
        if not isinstance(binding, VisibleTerminalBinding):
            return "not_observed"
        transport = self._catalog_transport(binding.pane_id)
        latest = self._latest_catalog.get(transport)
        if latest is None:
            return "not_observed"
        if latest[1] != "complete":
            return latest[1]
        observed_at, matches = self._catalog_bindings[transport]
        if time.monotonic() - observed_at > 30:
            return "stale"
        return "matched" if matches.get(target) == digest(binding.model_dump()) else "not_matched"

    def observed_binding_generation(self, target, binding):
        """Identity of the current complete observation, for read-only evidence."""
        if self.observed_binding(target, binding) != "matched":
            return None
        return self._latest_catalog[self._catalog_transport(binding.pane_id)][0]

    def _require_current_transport(self, transport):
        latest = self._latest_catalog.get(transport)
        if latest is None or latest[1] == "complete":
            return
        status = latest[1]
        code = {
            "incomplete": "session_catalog_incomplete",
            "stale": "session_catalog_stale",
            "unavailable": "session_transport_unavailable",
        }[status]
        error = BridgeError(code, "Latest observation cannot confirm the selected terminal")
        error.provider_error = {
            "reason": "catalog_downgraded",
            "catalog_status": status,
            "last_complete_at": self._last_complete_at.get(transport),
        }
        raise error

    @timed_async("session_catalog")
    async def catalog(self, principal, *, transport: SessionCatalogTransport | None = None):
        """Observe an exact transport or discover all supported transports."""
        self.authorization.principal(principal, "session.inspect")
        if transport == "kiros":
            from kirabridge import kiros_terminal

            rows = await asyncio.to_thread(kiros_terminal.catalog)
            at = _catalog_timestamp()
            return {
                "sessions": rows,
                "catalog_status": "complete",
                "transport_observations": {
                    "kiros": {
                        "catalog_status": "complete",
                        "observed_at": at,
                        "last_complete_at": at,
                    }
                },
            }
        if transport not in {None, "terminal_app", "tmux", "linux"}:
            raise BridgeError("invalid_arguments", "Unknown session catalog transport")
        if (
            transport == "terminal_app"
            and isinstance(self.terminal_app, TerminalAppTransport)
            and self.terminal_app.handoff_target
        ):
            from kirabridge.platform_adapters.terminal_app import annotate_views

            try:
                rows = await self.terminal_app.catalog()
            except TimeoutError:
                raise BridgeError(
                    "session_observation_timeout", "Terminal observation timed out"
                ) from None
            except OSError:
                raise BridgeError(
                    "session_transport_unavailable", "Terminal observation could not start"
                ) from None
            return {"sessions": annotate_views(self.describe(rows)), "verified_tty": True}
        if transport is not None:
            observed = await self._observe_catalog(transport)
            return self._catalog_result({transport: observed}, transport=transport)

        observations = {}
        if self.terminal_app.available and self.socket_name is None:
            observations["terminal_app"] = await self._observe_catalog("terminal_app")
        observations["tmux"] = await self._observe_catalog("tmux")
        if sys.platform.startswith("linux"):
            observations["linux"] = await self._observe_catalog("linux")
        return self._catalog_result(observations, transport=None)

    async def _observe_catalog(self, transport, *, opened_native=False):
        if (
            transport == "terminal_app"
            and not opened_native
            and isinstance(self.terminal_app, TerminalAppTransport)
            and self.terminal_app.available
            and self.socket_name is None
        ):
            epoch = self.lock.generation
            return await self.native_inventory.observe(
                epoch, lambda: self._native_observation(epoch)
            )
        return await self._scan_catalog(transport, opened_native=opened_native)

    async def _native_observation(self, epoch):
        # A slow Apple event can time out under load. Retry only a read-only
        # inventory, once per shared flight, within the caller's existing deadline.
        first = await self._scan_catalog("terminal_app", epoch=epoch)
        error = first.error or {}
        detail = error.get("provider_error") or {}
        if (
            error.get("code") == "session_transport_unavailable"
            and detail.get("phase") == "native_terminal_read"
            and detail.get("reason") == "timeout"
            and self.lock.generation == epoch
        ):
            return await self._scan_catalog("terminal_app", epoch=epoch)
        return first

    async def _scan_catalog(self, transport, *, opened_native=False, epoch=None):
        generation = next(self._catalog_generations)
        rows, error, incomplete = [], None, False
        try:
            if transport == "terminal_app":
                if not opened_native and (
                    not self.terminal_app.available or self.socket_name is not None
                ):
                    raise BridgeError(
                        "session_transport_unavailable",
                        "Native Terminal.app catalog is unavailable",
                    )
                backend = self.terminal_app
            elif transport == "tmux":
                backend = self.tmux
            else:
                if not sys.platform.startswith("linux"):
                    raise BridgeError(
                        "session_transport_unavailable",
                        "Owned Linux terminal catalog is unavailable",
                    )
                backend = self.linux
            rows = await backend.catalog()
            # Capture the adapter flags for this response before yielding to another read.
            incomplete = (
                getattr(backend, "last_catalog_truncated", False) is True
                or getattr(backend, "last_catalog_incomplete", False) is True
            )
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                rows = []
                raise BridgeError(
                    "session_observation_invalid", "Invalid terminal catalog response"
                )
        except BridgeError as exc:
            error = {"code": exc.code, "message": str(exc)}
            if getattr(exc, "provider_error", None) is not None:
                error["provider_error"] = exc.provider_error
            incomplete = exc.code in {
                "session_catalog_incomplete",
                "session_observation_invalid",
                "output_limit",
            }
        except TimeoutError:
            error = {
                "code": "session_observation_timeout",
                "message": "Terminal observation timed out",
            }
        except OSError:
            error = {
                "code": "session_transport_unavailable",
                "message": "Terminal observation could not start",
            }
        if epoch is not None and epoch != self.lock.generation:
            # A mutation overtook the scan. Do not publish even a partial result.
            raise BridgeError("session_catalog_stale", "Terminal changed during observation")
        observed_at = _catalog_timestamp()
        latest = self._latest_catalog.get(transport)
        if latest is None or generation > latest[0]:
            if incomplete:
                status = "incomplete"
            elif error is None:
                status = "complete"
                if transport == "terminal_app" and isinstance(
                    self.terminal_app, TerminalAppTransport
                ):
                    self.native_inventory.confirmed(rows)
                self._last_complete_at[transport] = observed_at
                _, bindings = self.agent_registry()
                self._catalog_bindings[transport] = (
                    time.monotonic(),
                    {
                        target: digest(binding.model_dump())
                        for target, binding in bindings.items()
                        if isinstance(binding, VisibleTerminalBinding)
                        and self._catalog_transport(binding.pane_id) == transport
                        and sum(self.binding_matches(row, binding, target) for row in rows) == 1
                    },
                )
            else:
                status = "stale" if transport in self._last_complete_at else "unavailable"
            self._latest_catalog[transport] = (generation, status)
        return _CatalogObservation(generation, observed_at, rows, error)

    async def _opened_native_catalog(self):
        """Inspect a window created by this operation under its existing admission."""
        observed = await self._observe_catalog("terminal_app", opened_native=True)
        if observed.generation != self._latest_catalog["terminal_app"][0]:
            raise BridgeError("session_catalog_stale", "Newer terminal observation superseded open")
        if observed.error is not None:
            error = BridgeError(observed.error["code"], observed.error["message"])
            if "provider_error" in observed.error:
                error.provider_error = observed.error["provider_error"]
            raise error
        self._require_current_transport("terminal_app")
        return observed.rows

    def _catalog_result(self, observations, *, transport):
        from kirabridge.platform_adapters.terminal_app import annotate_views

        errors, evidence, rows, truncated = {}, {}, [], False
        native_rows = []
        for name, observed in observations.items():
            generation, status = self._latest_catalog[name]
            superseded = observed.generation != generation
            last_complete = self._last_complete_at.get(name)
            evidence[name] = {
                "catalog_status": "stale" if superseded else status,
                "observed_at": observed.observed_at,
                "last_complete_at": last_complete,
            }
            if not superseded:
                rows.extend(observed.rows)
                truncated |= status == "incomplete"
                if name == "terminal_app":
                    native_rows = observed.rows
                if observed.error is not None:
                    errors[name] = observed.error

        if transport is not None:
            observation = evidence[transport]
            status = errors.get(transport, {}).get("code", "available")
        else:
            statuses = {item["catalog_status"] for item in evidence.values()}
            if statuses == {"complete"}:
                catalog_status = "complete"
            elif statuses & {"complete", "incomplete"}:
                catalog_status = "incomplete"
            else:
                catalog_status = "stale" if "stale" in statuses else "unavailable"
            observed_at = _catalog_timestamp()
            if catalog_status == "complete":
                self._last_complete_at["combined"] = observed_at
            observation = {
                "catalog_status": catalog_status,
                "observed_at": observed_at,
                "last_complete_at": self._last_complete_at.get("combined"),
            }
            # Keep the legacy route and status fields independent of catalog completeness.
            if "tmux" not in errors:
                transport = "terminal_app_and_tmux" if native_rows else "tmux"
                status = "available"
            elif "linux" in observations and not native_rows:
                transport = "linux"
                status = errors.get("linux", {}).get("code", "available")
                errors["tmux"] = {"code": errors["tmux"]["code"]}
            else:
                transport = "terminal_app" if native_rows else "tmux"
                status = (
                    "available"
                    if native_rows
                    else errors.get("terminal_app", errors["tmux"])["code"]
                )

        sessions = annotate_views(self.describe(rows))
        visual = {
            row.get("visual_window_id")
            for row in sessions
            if row.get("visual_window_id") is not None
        }
        return {
            "transport": transport,
            "status": status,
            "ui_window_count": len(visual),
            "sessions": sessions,
            "transport_errors": errors,
            "truncated": truncated,
            "scope": "Bridge-owned Linux PTY sessions; no user terminal attached"
            if transport == "linux"
            else "Exact Terminal.app tabs and tmux panes; existing sessions preserved",
            **observation,
            "transport_observations": evidence,
        }

    def describe(self, rows):
        from kirabridge.agent_manager.cli_versions import cli_for_command
        from kirabridge.cli_adapters import default_registry

        agents, bindings = self.agent_registry()
        registry = default_registry()
        for row in rows:
            row["cli_processes"] = [
                {"cli": cli, "pid": process["pid"], "terminal_adapter": registry.describe(cli)}
                for process in row.get("processes", [])
                if (cli := cli_for_command(process["name"])) is not None
            ]
            observed = [p for p in row.get("processes", []) if p["name"] in agents]
            row["agent_identity_verified"] = False
            row["agent_identity_scope"] = (
                "current-user OS process observation, not cryptographic identity"
            )
            if len(observed) == 1:
                process = observed[0]
                _, binding = self._exact_agent_binding(row, process["name"], bindings)
                row["agent_candidate"] = process["name"]
                row["agent_pid"] = process["pid"]
                row["cli_adapter"] = registry.describe(process["name"])
                row["configured_binding_current"] = binding is not None
                row["agent_activity"] = "not_probed"
                row["busy_scope"] = "transport process presence; not an agent-turn activity result"
            elif observed:
                row["agent_candidates_ambiguous"] = True
        return rows

    @staticmethod
    def binding_matches(selected, binding, target):
        return (
            binding.pane_id == selected.get("pane_id")
            and binding.expected_pid
            in {selected.get("expected_pid"), selected.get("legacy_expected_pid")}
            and any(
                p["pid"] == binding.agent_pid and process_is(p, target)
                for p in selected.get("processes", [])
            )
        )

    def explicit_agent_binding(self, selected):
        """A caller selected THIS current handle; never rewrite configured/default targets."""
        agents, bindings = self.agent_registry()
        matches = [p for p in selected.get("processes", []) if p["name"] in agents]
        if not matches:
            return None, None
        if len(matches) != 1:
            raise BridgeError(
                "visible_target_ambiguous", "Multiple CLI agents in selected terminal"
            )
        process = matches[0]
        target, original = self._exact_agent_binding(selected, process["name"], bindings)
        if original is None:
            target = process["name"]
            original = bindings.get(target)
        if original is None and selected.get("transport") == "terminal_app":
            from kirabridge.cli_adapters import adapter_for

            # Only the explicitly selected native row can supply this transient
            # binding. Never copy a different process's alias or protocol IDs.
            pane = selected["pane_id"]
            if (
                adapter_for(target).capabilities.text
                and selected.get("process_owner_verified") is True
                and not selected.get("identity_ambiguous")
                # A background tab group may have no reported frontmost tab.
                # This handle is explicit. Native IO still verifies focus,
                # a single window/TTY, both process identities and the field.
                and selected.get("window_id") is not None
                and native_pane_matches(selected, pane)
                and process["pid"] != selected["expected_pid"]
            ):
                original = VisibleTerminalBinding(
                    pane_id=pane,
                    expected_pid=selected["expected_pid"],
                    agent_pid=process["pid"],
                    ready_pattern={
                        "codex": r"›(?: Ask Codex to do anything)?",
                        "claude": "❯",
                        "grok": r"│\s*❯\s*│",
                    }.get(target, "(?!)"),
                )
        if original is None or not selected["pane_id"].startswith("terminal:"):
            raise BridgeError(
                "visible_target_missing",
                "Agent needs an operator-configured visible input contract",
            )
        changed = not self.binding_matches(selected, original, target)
        updates = {
            "pane_id": selected["pane_id"],
            "expected_pid": selected["expected_pid"],
            "agent_pid": process["pid"],
        }
        if changed:
            # A restarted/different process is not the previous Codex thread.
            updates.update(codex_thread_id=None, codex_rollout_path=None)
        return target, original.model_copy(update=updates)

    def _exact_agent_binding(self, selected, name, bindings):
        # An alias is scoped to its configured pane and process pair. Only the
        # actual program's own binding can serve as a template for another pane.
        candidates = (name, *(target for target, alias in PROCESS_ALIASES.items() if alias == name))
        for target in candidates:
            binding = bindings.get(target)
            if binding is not None and self.binding_matches(selected, binding, target):
                return target, binding
        return None, None

    @asynccontextmanager
    async def agent_selection(self, principal, target, binding):
        generation = self.lock.generation
        selected = await self.handoff_selected(principal, binding.pane_id, binding.expected_pid)
        if not self.binding_matches(selected, binding, target) or not any(
            p["pid"] == binding.agent_pid and process_is(p, target)
            for p in selected.get("processes", [])
        ):
            raise BridgeError("visible_target_changed", "Selected agent changed before dispatch")
        identities = None
        if selected.get("transport") == "terminal_app":
            identities = {}
            for pid in {selected["expected_pid"], binding.agent_pid}:
                identity = await self.terminal_app.process_identity(pid, detailed=True)
                fields = identity.split(None, 8)
                process = next((p for p in selected["processes"] if p["pid"] == pid), None)
                if (
                    len(fields) != 9
                    or not fields[0].isdigit()
                    or not fields[7].isdigit()
                    or fields[1] != Path(selected["tty"]).name
                    or process is None
                    or int(fields[7]) != process.get("ppid")
                    or fields[8] != process.get("image")
                ):
                    raise BridgeError(
                        "visible_target_changed", "Selected process image/parent/TTY changed"
                    )
                identities[pid] = identity
        token = self._selection.set((target, binding, identities, asyncio.current_task()))
        try:
            yield self.observation_scope(principal, selected, follow_generation=generation)
        finally:
            self._selection.reset(token)

    def current_selection(self):
        selection = self._selection.get()
        if selection and selection[3] is not asyncio.current_task():
            raise BridgeError("visible_selection_required", "Selection belongs to another task")
        return selection

    def selected_identities(self, selected):
        selection = self.current_selection()
        if selection and not self.binding_matches(selected, selection[1], selection[0]):
            raise BridgeError(
                "visible_target_changed", "Input differs from this task's selected target"
            )
        return selection[2] if selection else None

    @contextmanager
    def observation_scope(self, principal, selected, *, follow_generation=None):
        """Reuse a privately observed row only during this task's single read chain.

        This is not selection authority for input, and is never accepted from MCP.
        Expiration also invalidates inherited contexts after the operation returns.
        """
        observation = {
            "principal": principal,
            "row": deepcopy(selected),
            "follow_generation": follow_generation,
            "task": asyncio.current_task(),
            "active": True,
        }
        token = self._observation.set(observation)
        try:
            yield
        finally:
            observation["active"] = False
            self._observation.reset(token)

    async def observed_selected(self, principal, pane_id, expected_pid):
        observation = self._observation.get()
        if observation is None:
            return await self.handoff_selected(principal, pane_id, expected_pid)
        row = observation["row"]
        if (
            not observation["active"]
            or observation["task"] is not asyncio.current_task()
            or observation["principal"] != principal
            or row.get("pane_id") != pane_id
            or expected_pid not in {row.get("expected_pid"), row.get("legacy_expected_pid")}
        ):
            raise BridgeError(
                "session_observation_changed", "Read observation scope changed or expired"
            )
        return deepcopy(row)

    async def prove_original_target_gone(self, principal, original):
        """Fresh read-only evidence for a persisted binding, never a current-target guess."""
        from kirabridge.bridge_core.config import VisibleTerminalBinding

        self.authorization.principal(principal, "session.inspect")
        if not self.terminal_app.available:
            raise BridgeError("visible_absence_unproven", "Native observation is unavailable")
        try:
            if (
                not isinstance(original, dict)
                or type(original.get("expected_pid")) is not int
                or type(original.get("agent_pid")) is not int
            ):
                raise ValueError("Original PID types must be exact")
            binding = VisibleTerminalBinding.model_validate(original)
            window = int(binding.pane_id.split(":")[1])
            if window <= 0 or binding.expected_pid == binding.agent_pid:
                raise ValueError("Ambiguous original binding")
        except (ValueError, TypeError):
            raise BridgeError("visible_absence_unproven", "Original binding is not exact") from None
        expected = {binding.expected_pid, binding.agent_pid}
        observations = []

        async def absent_pids():
            pids = await self.terminal_app.process_ids()
            if (
                not isinstance(pids, (set, frozenset))
                or not pids
                or any(type(pid) is not int or pid < 0 for pid in pids)
                or expected.intersection(pids)
            ):
                raise BridgeError(
                    "visible_absence_unproven", "Original PID exists or inventory is invalid"
                )
            observations.append(
                {
                    "observed_at": time.time(),
                    "pid_count": len(pids),
                    "inventory_sha256": digest(sorted(pids)),
                }
            )

        await absent_pids()
        catalog = await self.terminal_app.window_inventory()
        catalog_at = time.time()
        if (
            not isinstance(catalog, dict)
            or set(catalog) != {"running", "windows"}
            or type(catalog.get("running")) is not bool
            or not isinstance(catalog.get("windows"), list)
            or not catalog["running"]
            and catalog["windows"]
        ):
            raise BridgeError("visible_absence_unproven", "Native window inventory is invalid")
        seen = set()
        for row in catalog["windows"]:
            if (
                not isinstance(row, dict)
                or type(row.get("window_id")) is not int
                or row["window_id"] <= 0
                or row["window_id"] in seen
                or not isinstance(row.get("ttys"), list)
                or any(
                    not isinstance(tty, str) or not re.fullmatch(r"/dev/ttys[0-9]+", tty)
                    for tty in row["ttys"]
                )
            ):
                raise BridgeError(
                    "visible_absence_unproven", "Native window inventory is incomplete"
                )
            seen.add(row["window_id"])
        if window in seen:
            raise BridgeError("visible_absence_unproven", "Original window still exists")
        await absent_pids()
        return {
            "original_binding_sha256": digest(binding.model_dump()),
            "original_window": window,
            "original_pids": sorted(expected),
            "original_pids_gone": True,
            "native_window_absent": True,
            "native_window_count": len(seen),
            "catalog_observed_at": catalog_at,
            "process_observations": observations,
            "observed_at": time.time(),
        }

    async def read(self, principal, pane_id, expected_pid, *, max_bytes=65536):
        await self.observed_selected(principal, pane_id, expected_pid)
        text = await self.transport(pane_id).read(pane_id)
        raw = text.encode("utf-8")
        # Terminal.app already caps its history at 65,536 Unicode points.
        # At that boundary the presence of earlier lines cannot be ruled out.
        truncated = len(raw) > max_bytes or (pane_id.startswith("terminal:") and len(text) >= 65536)
        return {
            "pane_id": pane_id,
            "expected_pid": expected_pid,
            "text": raw[-max_bytes:].decode("utf-8", "ignore"),
            "truncated": truncated,
            "scope": "selected terminal output; not proof of project completion",
        }

    def _native_handoff(self, pane_id):
        return (
            pane_id.startswith("terminal:")
            and self.socket_name is None
            and isinstance(self.terminal_app, TerminalAppTransport)
            and self.terminal_app.available
        )

    async def handoff_selected(
        self, principal, pane_id, expected_pid, *, resolve_legacy=False, **selection
    ):
        if not self._native_handoff(pane_id):
            return await self.selected(principal, pane_id, expected_pid, **selection)
        previous = self.native_inventory.known_shell(pane_id, expected_pid)
        with self.terminal_app.handoff_scope(pane_id, expected_pid):
            try:
                selected = await self.selected(principal, pane_id, expected_pid, **selection)
                # Only the initial visible-shell lookup may resolve a historical PID.
                # Dispatch reselects the canonical shell and checks its generation.
                exact = selected.get("expected_pid") == expected_pid
                alias = resolve_legacy and selected.get("legacy_expected_pid") == expected_pid
                if selected.get("pane_id") != pane_id or not (exact or alias):
                    raise BridgeError(
                        "visible_target_changed", "Exact terminal identity not confirmed"
                    )
                self.native_inventory.verify(selected, previous)
                return selected
            except BridgeError as error:
                if error.code == "session_observation_timeout":
                    error.provider_error = {
                        **(getattr(error, "provider_error", None) or {}),
                        "target_state": "unconfirmed",
                        "pane_id": pane_id,
                        "expected_pid": expected_pid,
                    }
                raise

    @asynccontextmanager
    async def input_selection(
        self, principal, pane_id, expected_pid, *, resolve_legacy=False, **selection
    ):
        if not self._native_handoff(pane_id):
            async with self.lock:
                self.authorization.principal(principal, "session.input")
                yield await self.selected(principal, pane_id, expected_pid, **selection)
            return
        # Discard only a successful read overtaken by a mutation. Never retry
        # errors or input. Bound contention even when the desktop stays busy.
        for _ in range(2):
            generation = self.lock.generation
            snapshot = self._latest_catalog.get("terminal_app")
            selected = await self.handoff_selected(
                principal, pane_id, expected_pid, resolve_legacy=resolve_legacy, **selection
            )
            if await self.lock.acquire_current(generation):
                birth = self.native_inventory.known_shell(pane_id, selected["expected_pid"])
                token = self._input_snapshot.set(
                    (asyncio.current_task(), pane_id, snapshot, selected, birth)
                )
                try:
                    if snapshot != self._latest_catalog.get("terminal_app"):
                        self.require_current_catalog(pane_id)
                    self.authorization.principal(principal, "session.input")
                    self.authorization.principal(principal, "session.inspect")
                    yield selected
                    return
                finally:
                    self._input_snapshot.reset(token)
                    self.lock.release()
        raise BridgeError("session_catalog_stale", "Terminal changed during selection")

    async def insert(self, principal, args, *, before_transport=None, expected_edit=None):
        self.authorization.principal(principal, "session.input")
        self.authorization.principal(principal, "terminal.execute")
        if args.submit or "\x00" in args.text:
            raise BridgeError("invalid_arguments", "Insertion must not submit a line")
        native_result = None
        async with self.input_selection(principal, args.pane_id, args.expected_pid) as selected:
            target = self.assigned_agent(selected)
            identities = self.selected_identities(selected)
            # Native agent process presence is not turn activity. A task-owned
            # identity requires the fresh widget/readiness check below instead.
            if args.require_idle and selected.get("busy", True) and identities is None:
                raise BridgeError("session_busy", "Selected terminal is not an idle shell")
            if selected.get("transport") == "terminal_app" and identities is None:
                raise BridgeError(
                    "visible_selection_required",
                    "Native agent input requires a task-owned selection",
                )
            if identities is not None:
                # The selection above is this insert's fresh read. The widget
                # check reuses that row; it must not start a second catalogue
                # before the paste, and it must not authorize the paste itself.
                with self.observation_scope(principal, selected):
                    text = await self.terminal_app.read(args.pane_id)
                    if self.readiness is None:
                        raise BridgeError(
                            "visible_target_unknown", "No readiness assessor for agent input"
                        )
                    observation = await self.readiness(
                        principal,
                        {"pane_id": args.pane_id, "expected_pid": args.expected_pid, "text": text},
                    )
                    if expected_edit is not None:
                        from kirabridge.cli_adapters.editing import edit_state

                        name, binding = self.current_selection()[:2]
                        fresh = observation and edit_state(name, text, binding, observation)
                        if (
                            not fresh
                            or fresh.rows != expected_edit.rows
                            or fresh.field != expected_edit.field
                            or args.intent == "interim"
                            and not fresh.working
                            or args.require_idle
                            and (fresh.working or not observation.get("ready"))
                            or fresh.working
                            and "insert" not in observation.get("allowed_actions", ())
                        ):
                            raise BridgeError(
                                "visible_input_changed", "CLI input changed before paste"
                            )
                    elif not observation or not observation.get("ready"):
                        raise BridgeError(
                            "visible_target_not_ready", "Current agent widget is not ready"
                        )
                self.require_input_access(principal, args.pane_id)
                if before_transport is not None:
                    await before_transport()
                    self.require_input_access(principal, args.pane_id)
                native_result = await self.terminal_app.insert(
                    args.pane_id,
                    args.text,
                    identity_guard=identities,
                    expected_screen=text,
                    agent_target=target,
                    **({"composer_only": target} if expected_edit is not None else {}),
                )
            else:
                self.require_input_access(principal, args.pane_id)
                if before_transport is not None:
                    await before_transport()
                    self.require_input_access(principal, args.pane_id)
                await self.transport(args.pane_id).insert(args.pane_id, args.text)
        return {
            "paste_event_sent": True,
            "return_sent": False,
            "agent_confirmed": False,
            **(
                {"clipped_candidate": True}
                if isinstance(native_result, dict)
                and native_result.get("clipped_candidate") is True
                else {}
            ),
        }

    async def press_verified_clipped_return(self, principal, args, *, expected_screen):
        self.authorization.principal(principal, "session.input")
        self.authorization.principal(principal, "terminal.execute")
        if not args.submit or not args.text or args.intent != "literal":
            raise BridgeError(
                "invalid_arguments", "Clipped submission requires authorized literal input"
            )
        async with self.input_selection(principal, args.pane_id, args.expected_pid) as selected:
            target = self.assigned_agent(selected)
            identities = self.selected_identities(selected)
            selection = self.current_selection()
            if (
                target != "claude"
                or not selection
                or identities is None
                or (
                    args.expected_agent_pid is not None
                    and args.expected_agent_pid != selection[1].agent_pid
                )
            ):
                raise BridgeError("visible_target_changed", "Expected bound Claude session")
            self.require_input_access(principal, args.pane_id)
            result = await self.terminal_app.press_verified_clipped_return(
                args.pane_id,
                args.text,
                identity_guard=identities,
                expected_screen=expected_screen,
            )
            if (
                not isinstance(result, dict)
                or result.get("full_clipped_payload_verified") is not True
                or result.get("return_sent") is not True
            ):
                raise UncertainExecution(
                    "visible_insert_unknown", "Clipped submission unconfirmed; do not retry"
                )
            return result

    async def press_return(
        self,
        principal,
        pane_id,
        expected_pid,
        *,
        expected_screen=None,
        before_transport=None,
        composer_only=False,
    ):
        self.authorization.principal(principal, "session.input")
        self.authorization.principal(principal, "terminal.execute")
        async with self.input_selection(principal, pane_id, expected_pid) as selected:
            self.assigned_agent(selected)
            identities = self.selected_identities(selected)
            if selected.get("transport") == "terminal_app" and identities is None:
                raise BridgeError(
                    "visible_selection_required",
                    "Native agent input requires a task-owned selection",
                )
            if identities is not None and expected_screen is None:
                raise BridgeError(
                    "visible_input_unknown", "Return requires the verified inserted widget"
                )
            self.require_input_access(principal, pane_id)
            if before_transport is not None:
                await before_transport()
                self.require_input_access(principal, pane_id)
            if identities is not None:
                await self.terminal_app.press_return(
                    pane_id,
                    identity_guard=identities,
                    expected_screen=expected_screen,
                    **({"composer_only": composer_only} if composer_only else {}),
                )
            else:
                await self.transport(pane_id).press_return(pane_id)
        return {"return_sent": True, "agent_confirmed": False}

    async def return_key(
        self, principal, args, *, expected_screen, before_transport, composer_only=False
    ):
        """One key for the separately authorized, observed view; never paste text."""
        self.authorization.principal(principal, "session.input")
        self.authorization.principal(principal, "terminal.execute")
        dialog = args.intent == "claude_dialog"
        if (
            args.key
            not in (
                {"enter", "up", "down"} if dialog else {"enter", "escape", "right", *DRAFT_KEYS}
            )
            or args.text
            or args.submit != (args.key in {"enter", "escape"})
            or (args.key in {"right", *DRAFT_KEYS} and not composer_only)
            or (dialog and (composer_only or not expected_screen))
        ):
            raise BridgeError("invalid_arguments", "A standalone key requires explicit bound mode")
        async with self.input_selection(principal, args.pane_id, args.expected_pid) as selected:
            if selected.get("transport") != "terminal_app":
                raise BridgeError(
                    "visible_terminal_required", "Return requires a visible native tab"
                )
            target = self.assigned_agent(selected)
            if args.key in DRAFT_KEYS and (
                not target or target != composer_only or not expected_screen
            ):
                raise BridgeError("visible_target_changed", "Edit requires the observed agent")
            if dialog and target != "claude":
                raise BridgeError(
                    "visible_target_changed", "Claude dialog requires the selected Claude agent"
                )
            snapshot = None
            if target:
                identities = self.selected_identities(selected)
                selection = self.current_selection()
                if (
                    identities is None
                    or not selection
                    or args.expected_agent_pid != selection[1].agent_pid
                ):
                    raise BridgeError("visible_target_changed", "Observed agent identity changed")
            else:
                if args.expected_agent_pid is not None:
                    raise BridgeError(
                        "visible_target_changed", "Observed agent is no longer present"
                    )
                context = await self.terminal_app.prepare_shell_paste(selected)
                if context["screen"] != expected_screen:
                    raise BridgeError("visible_input_changed", "Observed terminal view changed")
                identities, snapshot = context["identities"], context["snapshot"]
            self.require_input_access(principal, args.pane_id)
            await before_transport()
            self.require_input_access(principal, args.pane_id)
            guards = {
                "identity_guard": identities,
                "expected_screen": expected_screen,
                **({"composer_only": composer_only} if composer_only else {}),
                **({"shell_snapshot": snapshot} if snapshot is not None else {}),
            }
            if args.key == "enter":
                await self.terminal_app.press_return(args.pane_id, **guards)
            else:
                await self.terminal_app.press_key(
                    args.pane_id, args.key, **guards, **({"dialog_only": True} if dialog else {})
                )
        return {
            "paste_event_sent": False,
            "return_sent": args.key == "enter",
            "navigation_key_sent": args.key in {"escape", "right", "up", "down", *DRAFT_KEYS},
            "agent_confirmed": False,
        }

    async def send(self, principal, args, *, task_id=None, before_transport=None):
        self.authorization.principal(principal, "session.input")
        self.authorization.principal(principal, "terminal.execute")
        if "\x00" in args.text:
            raise BridgeError("invalid_arguments", "NUL in input")
        async with self.input_selection(principal, args.pane_id, args.expected_pid) as selected:
            visible_direct = self.direct(principal) and not args.pane_id.startswith("linux:")
            # Recognition, exact assignment and central handoff are mandatory for
            # every CLI tab, including an unbound idle-looking tab. A raw shortcut
            # cannot establish readiness or the task's durable input intent.
            if self.assigned_agent(selected):
                raise BridgeError(
                    "visible_handoff_required", "CLI handoffs require the central route"
                )
            if (args.require_idle or visible_direct) and selected.get("busy", True):
                raise BridgeError("session_busy", "Selected terminal is not an idle shell")
            if visible_direct and not args.pane_id.startswith("terminal:"):
                raise BridgeError(
                    "visible_terminal_required",
                    "ChatGPT direct input requires a visible Terminal.app window",
                )
            captured = None
            if args.expected_cursor:
                self.authorization.principal(principal, "session.inspect")
                captured = self.audit.captured_input_view(
                    principal, args.pane_id, args.expected_pid, args.expected_cursor
                )
            screen_guard = {"expected_screen": captured} if captured is not None else {}
            plain_paste = args.pane_id.startswith("terminal:") and not args.submit
            args = self.input_release.dispatch(principal, args, task_id)

            async def guarded_attempt():
                self.require_input_access(principal, args.pane_id)
                if before_transport is not None:
                    await before_transport()
                    self.require_input_access(principal, args.pane_id)

            physical_visibility = (
                {"require_physical_visibility": True, "principal": principal}
                if visible_direct
                else {}
            )
            if plain_paste:
                self.terminal_app.validate_shell_paste_text(args.text)
                context = await self.terminal_app.prepare_shell_paste(selected)
                if captured is not None and context["screen"] != captured:
                    raise BridgeError("visible_input_changed", "Shell changed since session.read")
                if visible_direct:
                    self.require_input_access(principal, args.pane_id)
                else:
                    await guarded_attempt()
                await self.terminal_app.insert(
                    args.pane_id,
                    args.text,
                    identity_guard=context["identities"],
                    expected_screen=context["screen"],
                    shell_snapshot=context["snapshot"],
                    **({"before_transport": guarded_attempt} if visible_direct else {}),
                    **physical_visibility,
                )
            elif visible_direct:
                identity = await self.terminal_app.process_identity(selected["expected_pid"])
                self.require_input_access(principal, args.pane_id)
                await self.terminal_app.send_confirmed(
                    selected,
                    args.text,
                    identity,
                    before_transport=guarded_attempt,
                    **screen_guard,
                    **physical_visibility,
                )
            else:
                identities = None
                if args.pane_id.startswith("terminal:"):
                    identity = await self.terminal_app.process_identity(
                        selected["expected_pid"], detailed=True
                    )
                    fields = identity.split(None, 8)
                    if len(fields) != 9 or fields[1] != args.pane_id.rsplit(":", 1)[1]:
                        raise BridgeError(
                            "visible_target_changed", "Selected process TTY identity changed"
                        )
                    identities = {selected["expected_pid"]: identity}
                await guarded_attempt()
                await self.transport(args.pane_id).send(
                    args.pane_id,
                    args.text,
                    submit=args.submit,
                    require_idle=args.require_idle,
                    **({"identity_guard": identities} if identities is not None else {}),
                    **({"row": selected} if args.pane_id.startswith("terminal:") else {}),
                    **screen_guard,
                )
            self.input_release.sent(principal, task_id)
        return {
            "pane_id": args.pane_id,
            "expected_pid": args.expected_pid,
            "input_handed_to_transport": True,
            "agent_processed": False,
            "submitted": args.submit,
            **(
                {
                    "paste_event_sent": True,
                    "return_sent": False,
                    "agent_confirmed": False,
                    "execution_confirmed": False,
                }
                if plain_paste
                else {}
            ),
        }

    @timed_async("session_selected")
    async def selected(self, principal, pane_id, expected_pid, *, worker=None):
        transport = self._catalog_transport(pane_id)
        catalog = await self.catalog(principal, transport=transport)
        error = catalog.get("transport_errors", {}).get(transport, {})
        if error:
            failure = BridgeError(
                error["code"], error.get("message", "Selected session observation failed")
            )
            if error.get("provider_error") is not None:
                failure.provider_error = error["provider_error"]
            raise failure
        status = catalog.get("catalog_status")
        if status == "stale":
            raise BridgeError(
                "session_catalog_stale", "Newer terminal observation superseded this selection"
            )
        if status == "unavailable":
            raise BridgeError(
                "session_transport_unavailable", "Selected session observation failed"
            )
        if status == "incomplete" or catalog.get("truncated"):
            # A matching pane may still share its identity with an omitted row.
            failure = BridgeError(
                "session_catalog_incomplete",
                "The terminal catalog is incomplete; the selected pane cannot be judged",
            )
            failure.provider_error = {
                "reason": "catalog_truncated",
                "sessions": len(catalog["sessions"]),
            }
            raise failure
        matches = [
            row
            for row in catalog["sessions"]
            if row["pane_id"] == pane_id
            and expected_pid in {row["expected_pid"], row.get("legacy_expected_pid")}
        ]
        if len(matches) == 1:
            selected = matches[0]
            if selected.get("identity_ambiguous"):
                raise BridgeError(
                    "visible_target_ambiguous",
                    "Several live tabs report this tty; no input until the view is unique",
                )
            if worker is not None:
                from kirabridge.worker_cards import targets, worker_candidates

                candidates = (
                    worker_candidates(catalog["sessions"])
                    if catalog.get("verified_tty")
                    else targets(catalog)
                )
                if {k: v for k, v in worker.items() if k != "generation"} not in candidates:
                    raise BridgeError("session_selection_changed", "Worker identity changed")
            return selected
        same_pane = [row for row in catalog["sessions"] if row["pane_id"] == pane_id]
        same_tty = [
            row
            for row in catalog["sessions"]
            if pane_id.rsplit(":", 1)[-1] == str(row.get("tty", "")).rsplit("/", 1)[-1]
        ]
        if same_pane:
            reason = "expected_pid_changed"
        elif same_tty:
            shell_found = any(
                expected_pid in {row["expected_pid"], row.get("legacy_expected_pid")}
                for row in same_tty
            )
            reason = "window_changed" if shell_found else "tty_reused"
        else:
            reason = "pane_missing"
        failure = BridgeError(
            "session_selection_changed",
            "Select an exact current pane_id and expected_pid from session_catalog",
        )
        failure.provider_error = {"reason": reason, "sessions": len(catalog["sessions"])}
        raise failure

    async def focus(self, principal, pane_id, expected_pid, *, before_transport=None, worker=None):
        from kirabridge.worker_cards import verify_worker_generation

        self.authorization.principal(principal, "session.input")
        options = {"worker": worker} if worker else {}
        async with self.input_selection(principal, pane_id, expected_pid, **options) as selected:
            self.authorization.principal(principal, "session.input")
            if not pane_id.startswith("terminal:"):
                raise BridgeError("visible_terminal_required", "Focus requires a Terminal.app tab")
            before = await self.terminal_app.front_tab()
            verify_worker_generation(worker)
            self.require_current_catalog(pane_id)
            if before_transport is not None:
                await before_transport()
                self.authorization.principal(principal, "session.input")
                self.authorization.principal(principal, "session.inspect")
                self.require_current_catalog(pane_id)
                verify_worker_generation(worker)
            await self.terminal_app.focus(pane_id)
            after = await self.terminal_app.front_tab()
        return {
            "pane_id": pane_id,
            "expected_pid": expected_pid,
            "visual_window_id": selected.get("visual_window_id"),
            "tab_index": selected.get("tab_index"),
            "before": before,
            "after": after,
            "focused": after.get("tty") == selected.get("tty")
            and after.get("window_id") == selected.get("window_id"),
        }

    async def close_tab(
        self,
        principal,
        pane_id,
        expected_pid,
        *,
        before_transport=None,
        confirm_tab_close=False,
        confirm_last_window=False,
    ):
        async with self.lock:
            self.authorization.principal(principal, "session.input")
            selected = await self.selected(principal, pane_id, expected_pid)
            if type(confirm_last_window) is not bool:
                raise BridgeError("invalid_arguments", "Explicit last-window confirmation required")
            if (confirm_tab_close or confirm_last_window) and not pane_id.startswith("terminal:"):
                raise BridgeError("invalid_arguments", "Tab close requires Terminal.app")
            if pane_id.startswith("linux:"):
                if before_transport is not None:
                    await before_transport()
                await self.linux.close(pane_id)
                return {"pane_id": pane_id, "expected_pid": expected_pid, "closed": True}
            if pane_id.startswith("terminal:") and (
                type(selected.get("visual_window_id")) is not int
                or selected["visual_window_id"] <= 0
                or type(selected.get("tab_count")) is not int
                or selected["tab_count"] < 1
                or (selected["tab_count"] > 1) != confirm_tab_close
                or (
                    confirm_last_window
                    and (
                        selected["tab_count"] != 1
                        or type(selected.get("ui_window_count")) is not int
                        or selected["ui_window_count"] != 1
                    )
                )
                or selected.get("identity_ambiguous") is not False
                or selected.get("duplicate_view") is True
                # The foreground tab can be unknown even when the requested
                # TTY and scripting window are unique. Explicit single-tab
                # closure acquires and re-proves that exact focus below.
                or (
                    selected.get("selection_ambiguous") is not False
                    and not (
                        (confirm_tab_close or confirm_last_window)
                        and selected.get("selection_ambiguous") is True
                    )
                )
            ):
                raise BridgeError(
                    "terminal_window_unsupported",
                    "Close requires an unambiguous surface matching the requested close mode",
                )
            if (
                not confirm_last_window
                and selected.get("tab_count", 1) < 2
                and selected.get("ui_window_count", 1) < 2
            ):
                raise BridgeError(
                    "terminal_window_required", "Refusing to close the only visible terminal"
                )
            if not pane_id.startswith("terminal:"):
                raise BridgeError("visible_terminal_required", "Close requires a Terminal.app tab")
            if confirm_tab_close or confirm_last_window:
                if (
                    selected.get("busy") is not False
                    or selected.get("miniaturized") is not False
                    or selected.get("process_owner_verified") is not True
                    or selected["expected_pid"] != expected_pid
                    or len(selected.get("processes") or []) != 1
                ):
                    raise BridgeError("session_busy", "Idle owned tab could not be established")
                proof = await self.terminal_app.prepare_idle_close(selected, principal=principal)
                self.authorization.principal(principal, "session.input")
                self.authorization.principal(principal, "session.inspect")
                self.require_current_catalog(pane_id)
            if before_transport is not None:
                await before_transport()
            try:
                self.require_current_catalog(pane_id)
            except BridgeError as error:
                provider_error = getattr(error, "provider_error", None)
                if not isinstance(provider_error, dict) or (
                    provider_error.get("reason") != "catalog_downgraded"
                ):
                    raise
                result = terminal_close_refusal(
                    error.code, str(error), provider_error=provider_error
                )
            else:
                if confirm_tab_close or confirm_last_window:
                    result = await self.terminal_app.close_idle_tab(
                        selected, {**proof, "confirm_last_window": confirm_last_window}
                    )
                else:
                    result = await self.terminal_app.close_tab(pane_id)
        if result.get("success") is False:
            return {"pane_id": pane_id, "expected_pid": expected_pid, **result}
        return {
            "pane_id": pane_id,
            "expected_pid": expected_pid,
            "closed": bool(result.get("closed")),
            "remaining": result.get("remaining"),
        }

    def assigned_agent(self, selected):
        """Require the current task selection or the exact configured binding."""
        selected = selected or {}
        agents, bindings = self.agent_registry()
        matches = [p for p in selected.get("processes", []) if p["name"] in agents]
        if not matches:
            return None
        if len(matches) != 1:
            raise BridgeError("visible_target_ambiguous", "Multiple CLI agents in this terminal")
        process = matches[0]
        selection = self.current_selection()
        if selection and process_is(process, selection[0]):
            binding = selection[1]
        else:
            _, binding = self._exact_agent_binding(selected, process["name"], bindings)
        if (
            not binding
            or binding.pane_id != selected.get("pane_id")
            or binding.agent_pid != process["pid"]
            or binding.expected_pid
            not in {selected.get("expected_pid"), selected.get("legacy_expected_pid")}
        ):
            raise BridgeError(
                "visible_target_changed", "CLI input requires its assigned original window"
            )
        return process["name"]

    def _kiros_read_cursor(self, principal, pane_id, expected_pid, cursor):
        record = self._kiros_read_cursors.get(cursor)
        if (
            record
            and record[:3] == (principal, pane_id, expected_pid)
            and record[4] > time.monotonic()
        ):
            return record[3]
        return None

    def consume_kiros_read_cursor(self, principal, pane_id, expected_pid, cursor):
        native = self._kiros_read_cursor(principal, pane_id, expected_pid, cursor)
        if native is None:
            raise BridgeError("visible_capture_unavailable", "Read the exact KirOS terminal again")
        self._kiros_read_cursors.pop(cursor)
        return native

    async def read_observed(self, principal, pane_id, expected_pid, *, max_bytes=65536, since=""):
        if pane_id.startswith("kiros:"):
            from kirabridge import kiros_terminal

            self.authorization.principal(principal, "session.inspect")
            self.authorization.principal(principal, "session.read")
            result = await kiros_terminal.read(pane_id, expected_pid, max_bytes)
            native_cursor = result["next_cursor"]
            if since:
                previous = self._kiros_read_cursor(principal, pane_id, expected_pid, since)
                result["follow"] = "unchanged" if previous == native_cursor else "reset"
                if result["follow"] == "unchanged":
                    result["appended"] = ""
            else:
                result["follow"] = "full"
            now = time.monotonic()
            self._kiros_read_cursors = {
                key: value for key, value in self._kiros_read_cursors.items() if value[4] > now
            }
            if len(self._kiros_read_cursors) >= 128:
                self._kiros_read_cursors.pop(next(iter(self._kiros_read_cursors)))
            cursor = secrets.token_hex(32)
            self._kiros_read_cursors[cursor] = (
                principal,
                pane_id,
                expected_pid,
                native_cursor,
                now + 30,
            )
            result["next_cursor"] = cursor
            return self.audit.observe_terminal(principal, result)
        follow_generation = (self._observation.get() or {}).get("follow_generation")
        if (
            follow_generation == self.lock.generation
            and not self.lock.locked()
            and self.current_selection() is not None
        ):
            # Prompt follow already validated the live agent and process pair.
            # Its private observation can only supply this read, never input.
            self.authorization.principal(principal, "session.inspect")
            selected = await self.observed_selected(principal, pane_id, expected_pid)
            self.selected_identities(selected)
            if selected["expected_pid"] != expected_pid:
                raise BridgeError("visible_target_changed", "Expected shell PID changed")
        else:
            selected = await self.handoff_selected(principal, pane_id, expected_pid)
        with self.observation_scope(principal, selected):

            async def read():
                return await self.read(principal, pane_id, expected_pid, max_bytes=max_bytes)

            if self.ports.readiness_read and self.readiness:
                result = await self.ports.readiness_read(principal, selected, read, self.readiness)
            else:
                result = await read()
                if self.readiness:
                    observation = await self.readiness(principal, result)
                    if observation is not None:
                        result = {**result, "input_readiness": observation}
            previous = None
            if since and hasattr(self.audit, "captured_text"):
                previous = self.audit.captured_text(
                    principal,
                    "session_capture",
                    f"{pane_id}:{expected_pid}",
                    since,
                )
            result.update(follow_screen(previous, result["text"], since=since))
            result = self.audit.observe_terminal(principal, result)
            reference = result.get("output_ref") or {}
            if isinstance(reference, dict) and isinstance(reference.get("sha256"), str):
                result["next_cursor"] = reference["sha256"]
            return result

    async def _open_owned_linux(self, principal, task_id, cwd, argv):
        try:
            opened = await self.linux.open_shell(cwd)
        except BaseException:
            self.authorization.window_outcome(principal, task_id, "unknown")
            raise
        self.authorization.window_outcome(principal, task_id, "opened")
        if not argv:
            return opened
        try:
            await self.linux.send(
                opened["pane_id"], shlex.join(argv), submit=True, require_idle=True
            )
        except Exception as cause:
            error = UncertainExecution(
                getattr(cause, "code", "session_open_unknown"),
                "Owned shell opened; command outcome unconfirmed; never reopen or resend",
            )
            error.provider_error = {
                "creation_receipt": {"pane_id": opened["pane_id"], "tty": opened["tty"]},
                "automatic_retry": False,
                "cause_code": getattr(cause, "code", type(cause).__name__),
            }
            raise error from cause
        return {**opened, "command_submitted": True}

    def _started_agent(self, argv):
        """Resolve a configured CLI only from the actual launch executable (argv[0])."""
        if not argv:
            return None
        agents, _ = self.agent_registry()
        matches = profiles_for_executable(argv[0], agents)
        if len(matches) > 1:
            raise BridgeError(
                "visible_target_ambiguous", "Executable maps to multiple CLI profiles"
            )
        return matches[0] if matches else None

    def _selected_launch_profile(self, principal, args, argv):
        selected = args.launch_profile
        if (
            sys.platform != "darwin"
            or principal != RECEIVER_OWNER
            or not args.window_authorization
            or args.controlled_shell
            or not argv
        ):
            raise BridgeError(
                "window_request_required", "Selected profile requires a local native launch grant"
            )
        agents, _ = self.agent_registry()
        profile = agents.get(selected.id)
        if (
            profile is None
            or not profile.executable
            or not Path(argv[0]).is_absolute()
            or str(Path(argv[0]).resolve()) != selected.executable
            or args.argv[0] != profile.executable
            or digest(profile.model_dump(mode="json")) != selected.profile_sha256
            or len(profiles_for_executable(argv[0], agents)) < 2
        ):
            raise BridgeError(
                "visible_target_changed", "Selected launch profile or executable changed"
            )
        return selected.id

    @staticmethod
    def _observed_launch_image(process, executable):
        image = process.get("image")
        return (
            isinstance(image, str)
            and Path(image).is_absolute()
            and str(Path(image).resolve()) == executable
        )

    async def _confirm_started_agent(
        self, tty, target, pane_id, expected_pid, previous_pids, deadline, *, executable=None
    ):
        """Wait for the launched CLI process in the returned TTY; never resend argv."""
        while time.monotonic() < deadline:
            try:
                sessions = await asyncio.wait_for(
                    self._opened_native_catalog(),
                    timeout=max(0.001, deadline - time.monotonic()),
                )
            except TimeoutError:
                return None, None
            self.require_current_catalog(pane_id)
            rows = [row for row in sessions if row.get("tty") == tty]
            if len(rows) > 1 or any(row.get("identity_ambiguous") for row in rows):
                raise BridgeError("visible_target_ambiguous", "Started CLI TTY is ambiguous")
            if rows:
                row = rows[0]
                if row.get("pane_id") != pane_id or row.get("expected_pid") != expected_pid:
                    raise BridgeError(
                        "visible_target_changed",
                        "New CLI appeared under a different window or shell PID",
                    )
                processes = [
                    item
                    for item in row.get("processes", [])
                    if (
                        self._observed_launch_image(item, executable)
                        if executable is not None
                        else item.get("name") == target
                    )
                ]
                if len(processes) > 1:
                    raise BridgeError(
                        "visible_target_ambiguous", "Several CLI processes share the TTY"
                    )
                if processes:
                    process = processes[0]
                    by_pid = {
                        item.get("pid"): item
                        for item in row.get("processes", [])
                        if type(item.get("pid")) is int
                    }
                    parent = process.get("ppid")
                    seen = {process.get("pid")}
                    while parent != expected_pid and parent in by_pid and parent not in seen:
                        seen.add(parent)
                        parent = by_pid[parent].get("ppid")
                    if (
                        row.get("pane_id", "").startswith("terminal:")
                        and type(row.get("expected_pid")) is int
                        and type(process.get("pid")) is int
                        and process["pid"] > 0
                        and process["pid"] not in previous_pids
                        and parent == expected_pid
                    ):
                        if executable is not None:
                            identity = await self.terminal_app.process_identity(
                                process["pid"], detailed=True
                            )
                            parts = identity.split(None, 8)
                            self.require_current_catalog(pane_id)
                            if (
                                len(parts) != 9
                                or parts[1] != Path(tty).name
                                or parts[7] != str(process.get("ppid"))
                                or parts[8] != process["image"]
                            ):
                                raise BridgeError(
                                    "visible_target_changed", "Started profile process changed"
                                )
                        return {**row, "agent_pid": process["pid"]}, process
            await asyncio.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
        return None, None

    async def _started_generation(self, started, process):
        """Keep a launch generation only across another complete, exact native match."""
        shell_pid, agent_pid = started["expected_pid"], process["pid"]
        pids = (shell_pid, agent_pid)
        try:
            before = fresh_generations(pids)
            if before is None:
                return None
            catalog = await self._opened_native_catalog()
            self.require_current_catalog(started["pane_id"])
            rows = [row for row in catalog if row.get("tty") == started["tty"]]
            if len(rows) != 1:
                return None
            row = rows[0]
            if (
                row.get("pane_id") != started["pane_id"]
                or row.get("expected_pid") != shell_pid
                or row.get("identity_ambiguous")
                or not native_pane_matches(row, started["pane_id"])
                or sum(item == process for item in row.get("processes", [])) != 1
            ):
                return None
            after = fresh_generations(pids)
            if after is not None and all(same_generation(before[p], after[p]) for p in pids):
                return after[agent_pid]
        except (BridgeError, OSError, TimeoutError):
            return None
        return None

    async def open(self, principal, args, *, task_id=None, on_created=None, on_agent_observed=None):
        policy = self.authorization.principal(principal, "session.open")
        self.authorization.principal(principal, "terminal.execute")
        self.authorization.validate_window(principal, task_id, args)
        PathScope(policy.terminal_roots or policy.roots).split(args.cwd)
        cwd = str(Path(args.cwd).resolve(strict=True))
        PathScope(policy.terminal_roots or policy.roots).split(cwd)
        argv = list(args.argv)
        if argv:
            argv[0] = check_executable(
                argv[0],
                policy.executables,
                policy.allow_any_executable,
                self.environment["PATH"],
            )
        if any("\x00" in arg for arg in argv):
            raise BridgeError("invalid_arguments", "NUL in command")
        selected_profile = args.launch_profile
        launched_agent = (
            self._selected_launch_profile(principal, args, argv)
            if selected_profile
            else self._started_agent(argv)
        )
        command_submitted = False
        command = "cd -- " + shlex.quote(cwd)
        zle_shell = None
        if args.controlled_shell:
            if argv:
                raise BridgeError(
                    "invalid_arguments", "Controlled shell setup takes no initial command"
                )
            if sys.platform != "darwin" or self.zle_readiness is None:
                command += (
                    " && exec /usr/bin/env PS1="
                    + shlex.quote("KiraBridge visible %% ")
                    + " /bin/zsh -f"
                )
        async with self.lock:
            if args.tab_of:
                if sys.platform != "darwin":
                    raise BridgeError("unsupported_platform", "Tabs require Terminal.app")
                self.authorization.principal(principal, "session.inspect")
                self.authorization.principal(principal, "session.input")
                parent = await self.selected(
                    principal, args.tab_of.pane_id, args.tab_of.expected_pid
                )
                self.require_current_catalog(parent["pane_id"])
            self.authorization.check_window(principal, task_id, args)
            if sys.platform.startswith("linux"):
                return await self._open_owned_linux(principal, task_id, cwd, argv)
            if args.controlled_shell and sys.platform == "darwin":
                zle_shell = await self.zle_readiness.create()
                env = {
                    "ZDOTDIR": zle_shell["zdotdir"],
                    "PS1": "KiraBridge visible %% ",
                }
                command += (
                    " && exec /usr/bin/env "
                    + " ".join(shlex.quote(f"{name}={value}") for name, value in env.items())
                    + " /bin/zsh -d -i"
                )
            try:
                if args.tab_of:
                    from kirabridge.platform_adapters.macos.terminal_tab import open_tab

                    result = await open_tab(self.terminal_app, parent, principal, on_created)
                else:
                    result = await self.terminal_app.open(
                        command,
                        on_created=on_created,
                        principal=principal,
                        custom_title=(zle_shell["tag"] if zle_shell else None),
                    )
            except BaseException:
                if zle_shell is not None:
                    await self.zle_readiness.close_session(zle_shell["generation"])
                self.authorization.window_outcome(principal, task_id, "unknown")
                raise
            self.authorization.window_outcome(principal, task_id, "opened")
            physical_window = result.get("physical_window") or {}
            can_reobserve = (
                zle_shell is not None
                and result.get("creation_bound") is True
                and result.get("separate_window") is True
                and result.get("tagged") is True
                and type(result.get("window_id")) is int
                and type(physical_window.get("cg_window_id")) is int
            )
            reobserved = False
            try:
                for _ in range(20):
                    try:
                        sessions = await self._opened_native_catalog()
                    except BridgeError as error:
                        observation = getattr(error, "provider_error", None) or {}
                        if (
                            not can_reobserve
                            or reobserved
                            or (error.code, observation.get("phase"))
                            not in {
                                ("session_observation_timeout", "native_process_catalog"),
                                ("session_transport_unavailable", "native_terminal_read"),
                            }
                            or observation.get("reason") != "timeout"
                        ):
                            raise
                        # The confirmed window already exists. Retry only its
                        # read-only observation, never its creation or input.
                        reobserved = True
                        try:
                            async with asyncio.timeout(12):
                                sessions = await self._opened_native_catalog()
                        except TimeoutError as deadline:
                            raise error from deadline
                    matches = [s for s in sessions if s["tty"] == result["tty"]]
                    if len(matches) > 1 or any(s.get("identity_ambiguous") for s in matches):
                        raise BridgeError(
                            "visible_target_ambiguous",
                            "New terminal TTY has several live views; select an unambiguous view",
                        )
                    selected = matches[0] if matches else None
                    if selected:
                        # The device name can be recycled or moved before the first
                        # catalog read. Never adopt another pane on the same TTY.
                        created = result.get("window_id")
                        expected = f"terminal:{created}:{Path(result['tty']).name}"
                        if (
                            type(created) is not int
                            or created <= 0
                            or selected.get("pane_id") != expected
                            or not native_pane_matches(selected, expected)
                        ):
                            raise BridgeError(
                                "visible_target_changed",
                                "Catalog pane does not match the created Terminal window",
                            )
                        if reobserved and (
                            selected.get("window_id") != result["window_id"]
                            or selected.get("visual_window_id") != physical_window["cg_window_id"]
                            or selected.get("process_owner_verified") is not True
                        ):
                            raise BridgeError(
                                "visible_target_changed",
                                "The observed Terminal window no longer matches the created shell",
                            )
                        if args.tab_of and not argv:
                            pid = selected["expected_pid"]
                            identity = await self.terminal_app.process_identity(pid, detailed=True)
                            actual = await self.terminal_app.process_working_directory(
                                pid, expected_identity=identity
                            )
                            if actual != cwd:
                                raise BridgeError(
                                    "tab_cwd_changed", "New tab did not inherit requested directory"
                                )
                        if zle_shell is not None:
                            await self.zle_readiness.bind(zle_shell, selected)
                            self.require_current_catalog(selected["pane_id"])
                        if argv:
                            from kirabridge.platform_adapters.shell_prompt import empty_shell_prompt

                            if selected.get("busy", True):
                                await asyncio.sleep(0.1)
                                continue
                            view = await self.read(
                                principal, selected["pane_id"], selected["expected_pid"]
                            )
                            if not empty_shell_prompt(view["text"]):
                                await asyncio.sleep(0.1)
                                continue
                            identity = await self.terminal_app.process_identity(
                                selected["expected_pid"], detailed=True
                            )
                            actual_cwd = await self.terminal_app.process_working_directory(
                                selected["expected_pid"], expected_identity=identity
                            )
                            if actual_cwd != cwd:
                                await asyncio.sleep(0.1)
                                continue
                            pane_id = selected["pane_id"]

                            async def verify_created(pane_id=pane_id):
                                if not args.tab_of:
                                    await self.terminal_app.verify_opened(
                                        result, principal=principal
                                    )
                                self.require_current_catalog(pane_id)
                                if selected_profile:
                                    self._selected_launch_profile(principal, args, argv)

                            self.require_current_catalog(pane_id)
                            await self.terminal_app.send_confirmed(
                                selected,
                                launch_command(
                                    principal,
                                    launched_agent,
                                    argv,
                                    selected_profile=bool(selected_profile),
                                ),
                                identity,
                                expected_cwd=cwd,
                                before_transport=verify_created,
                                **(
                                    {
                                        "tab_receipt": result,
                                        "require_physical_visibility": True,
                                        "principal": principal,
                                    }
                                    if args.tab_of
                                    else {}
                                ),
                            )
                            command_submitted = bool(argv)
                            launch_deadline = time.monotonic() + _CLI_PROCESS_TIMEOUT
                        opened_session = {
                            **selected,
                            "opened": True,
                            "agent_processed": False,
                            "creation_receipt": result,
                            "separate_window": result.get("separate_window", False),
                            "lifecycle": {
                                "window": "confirmed",
                                "command": "submitted" if argv else "not_requested",
                                "agent_process": "not_applicable",
                                "input_readiness": "not_applicable",
                                "binding": "not_applicable",
                            },
                        }
                        if launched_agent:
                            started, process = await self._confirm_started_agent(
                                result["tty"],
                                launched_agent,
                                selected["pane_id"],
                                selected["expected_pid"],
                                {
                                    item.get("pid")
                                    for item in selected.get("processes", [])
                                    if type(item.get("pid")) is int
                                },
                                launch_deadline,
                                **(
                                    {"executable": selected_profile.executable}
                                    if selected_profile
                                    else {}
                                ),
                            )
                            if started is None:
                                error = UncertainExecution(
                                    "session_open_pending",
                                    "CLI command was submitted, but its process is not yet "
                                    "confirmed; never resend",
                                )
                                error.provider_error = {
                                    "creation_receipt": result,
                                    "command_submitted": True,
                                    "agent_process": "unknown",
                                    "automatic_retry": False,
                                }
                                raise error
                            if on_agent_observed is not None:
                                generation = await self._started_generation(started, process)
                                if generation is not None:
                                    on_agent_observed(launched_agent, generation)
                            binding_state = "unbound"
                            if self.ports.agent_started and (
                                not selected_profile or process.get("name") == launched_agent
                            ):
                                bound = await self.ports.agent_started(
                                    principal, launched_agent, started
                                )
                                binding_state = bound.get("state", "unknown")
                            readiness_state = "unknown"
                            if self.readiness and binding_state in {"bound", "unchanged"}:
                                ready_deadline = time.monotonic() + _CLI_PROMPT_TIMEOUT
                                while time.monotonic() < ready_deadline:
                                    try:
                                        observed = await asyncio.wait_for(
                                            self.read_observed(
                                                principal,
                                                started["pane_id"],
                                                started["expected_pid"],
                                            ),
                                            timeout=max(0.001, ready_deadline - time.monotonic()),
                                        )
                                    except TimeoutError:
                                        break
                                    readiness = observed.get("input_readiness") or {}
                                    readiness_state = (
                                        "ready"
                                        if readiness.get("ready")
                                        else readiness.get("state", "unknown")
                                    )
                                    if readiness.get("ready") or readiness_state in {
                                        "target_changed",
                                        "binding_missing",
                                    }:
                                        break
                                    await asyncio.sleep(
                                        min(0.25, max(0, ready_deadline - time.monotonic()))
                                    )
                            opened_session = {
                                **started,
                                "opened": True,
                                "agent_processed": False,
                                "creation_receipt": result,
                                "separate_window": result.get("separate_window", False),
                                "lifecycle": {
                                    "window": "confirmed",
                                    "command": "submitted",
                                    "agent_process": "started",
                                    "agent_pid": process["pid"],
                                    **(
                                        {"launch_profile": selected_profile.id}
                                        if selected_profile
                                        else {}
                                    ),
                                    "binding": binding_state,
                                    "input_readiness": readiness_state,
                                },
                            }
                        return opened_session
                    await asyncio.sleep(0.05)
                if argv:
                    raise UncertainExecution(
                        "session_open_pending", "Window opened; argv was not dispatched"
                    )
                if zle_shell is not None:
                    await self.zle_readiness.close_session(zle_shell["generation"])
                return {**result, "session_handle_pending": True, "agent_processed": False}
            except Exception as cause:
                error = UncertainExecution(
                    getattr(cause, "code", "session_open_unknown"),
                    "Window opened; later outcome unconfirmed; never reopen or resend",
                )
                error.provider_error = {
                    "creation_receipt": result,
                    "automatic_retry": False,
                    "cause_code": getattr(cause, "code", type(cause).__name__),
                    "cause_message": str(cause)[:512],
                    "start_evidence": getattr(cause, "provider_error", {}),
                    "command_submission": (
                        "confirmed" if command_submitted else "unknown" if argv else "not_requested"
                    ),
                    "agent_start_target": launched_agent,
                }
                raise error from cause
