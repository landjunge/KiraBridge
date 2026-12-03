"""Operator-armed runtime for one owned native OpenCode 1.4.4 session."""

from __future__ import annotations

import asyncio
import json
import secrets
import stat
import sys
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import ConfigDict, Field, model_validator

from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.workplan_visible import VisibleOwnerScope


class OpenCodeWorkplanScope(VisibleOwnerScope):
    model_config = ConfigDict(extra="forbid", frozen=True)

    principal: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,40}$")
    host_session: str = Field(pattern=r"^opencode#[1-9][0-9]{0,6}$")
    native_session: str = Field(pattern=r"^ses_[A-Za-z0-9]{1,124}$")
    workspace: str = Field(min_length=1, max_length=4096)
    profile: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    backend_pid: int = Field(gt=0)
    backend_generation: str = Field(pattern=r"^[a-f0-9]{64}$")
    tui_generation: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    tui_scope: str = Field(min_length=1, max_length=4096)
    whiteboard_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    threaddesk_workspace: str = Field(min_length=1, max_length=4096)
    threaddesk_workspace_id: str = Field(pattern=r"^ws-[0-9a-f]{32}$")

    @model_validator(mode="after")
    def absolute_paths(self):
        if not all(
            Path(value).is_absolute()
            for value in (self.workspace, self.tui_scope, self.threaddesk_workspace)
        ):
            raise ValueError("OpenCode Workplan paths must be absolute")
        return self

    @property
    def thread_id(self):
        return self.native_session

    @property
    def session_id(self):
        return "opencode-session-" + digest(self.host_session)

    def turn_id(self, message):
        return "opencode-" + digest([self.native_session, message])


def backend_generation(pid):
    from kirabridge.process_lifecycle import process_generation

    observed = process_generation(pid)
    if observed is None:
        return None
    return digest([observed["boot"], observed["pid"], observed["birth"]])


async def require_listener(profile, scope):
    endpoint = urlsplit(profile.server_url or "")
    if endpoint.scheme != "http" or endpoint.hostname != "127.0.0.1" or not endpoint.port:
        raise BridgeError(
            "workplan_opencode_scope", "OpenCode requires its assigned IPv4 loopback listener"
        )
    proc = await asyncio.create_subprocess_exec(
        "/usr/sbin/lsof",
        "-nP",
        "-a",
        "-p",
        str(scope.backend_pid),
        f"-iTCP@127.0.0.1:{endpoint.port}",
        "-sTCP:LISTEN",
        "-Fpn",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        result, _ = await asyncio.wait_for(proc.communicate(), 3)
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
    fields = result.splitlines()
    if (
        proc.returncode != 0
        or [field for field in fields if field.startswith(b"p")]
        != [f"p{scope.backend_pid}".encode()]
        or {field for field in fields if field.startswith(b"n")}
        != {f"n127.0.0.1:{endpoint.port}".encode()}
    ):
        raise BridgeError(
            "workplan_opencode_scope", "Assigned OpenCode process does not own the listener"
        )


def prepare(config, tui_config):
    """Create only explicitly named private files for the one assigned TUI."""
    from kirabridge.agent_manager.opencode_http import _model
    from kirabridge.private_files import write_private
    from kirabridge.workplan_opencode import _private

    scope = config.workplan_loop.opencode
    profile = config.agents.get(scope.profile) if scope is not None else None
    if scope is None or profile is None or profile.kind != "opencode_http":
        raise BridgeError("workplan_opencode_scope", "No configured OpenCode Workplan profile")
    key_path = Path(scope.tui_scope)
    if (
        not tui_config.is_absolute()
        or key_path.parent != tui_config.parent
        or key_path.parent.resolve(strict=True) != key_path.parent
        or not _private(key_path.parent, stat.S_ISDIR)
        or key_path == tui_config
        or key_path.exists()
        or tui_config.exists()
    ):
        raise BridgeError(
            "workplan_opencode_scope", "Choose two new files in the assigned private directory"
        )
    socket_path = key_path.with_suffix(".sock")
    if (
        socket_path in (key_path, tui_config)
        or socket_path.exists()
        or len(str(socket_path).encode()) >= 104
    ):
        raise BridgeError("workplan_opencode_scope", "Choose an unused short native socket path")
    plugin = Path(__file__).with_name("workplan_opencode_tui.mjs")
    if not plugin.is_file():
        raise BridgeError("workplan_opencode_scope", "Installed OpenCode TUI plugin is missing")
    model = _model(profile)
    write_private(
        key_path,
        json.dumps(
            {
                "session": scope.native_session,
                "directory": scope.workspace,
                "socket": str(socket_path),
                "key": secrets.token_hex(32),
                "provider": model["providerID"],
                "model": model["modelID"],
            }
        ),
    )
    write_private(tui_config, json.dumps({"plugin": [plugin.as_uri()]}))
    return {
        "OPENCODE_TUI_CONFIG": str(tui_config),
        "KIRABRIDGE_OPENCODE_WORKPLAN_SCOPE": str(key_path),
    }


class OpenCodeWorkplan:
    def __init__(self, bridge, workplan):
        self.bridge = bridge
        self.workplan = workplan
        self.task = None
        self.active_user = None
        self._switch = asyncio.Lock()

    @property
    def enabled(self):
        return self.task is not None and not self.task.done()

    async def stop(self):
        async with self._switch:
            await self._stop()

    async def _stop(self):
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        self.active_user = None

    def resolve(self):
        from kirabridge.session_identity import sessions

        bridge = self.bridge
        scope = bridge.config.workplan_loop.opencode
        terminal = bridge.config.visible_handoffs.bindings.get("opencode")
        owner = bridge.config.threaddesk
        if (
            sys.platform != "darwin"
            or scope is None
            or terminal is None
            or not owner.enabled
            or owner.storage not in ("json", "sqlite")
            or owner.workspace != scope.threaddesk_workspace
            or not any(
                row["id"] == scope.host_session
                and row["agent"] == "opencode"
                and row["state"] == "active"
                for row in sessions(bridge.store, scope.principal)
            )
        ):
            raise BridgeError("workplan_opencode_scope", "No current OpenCode Workplan assignment")
        profile = bridge.config.agents.get(scope.profile)
        if profile is None or profile.kind != "opencode_http":
            raise BridgeError(
                "workplan_opencode_scope", "OpenCode Workplan requires an assigned HTTP V1 profile"
            )
        pair = bridge.visible_handoffs.fresh_pair(terminal)
        if (
            not pair
            or pair != bridge.visible_handoffs.recorded_generations(terminal, "opencode")
            or digest(pair) != scope.tui_generation
            or backend_generation(scope.backend_pid) != scope.backend_generation
        ):
            raise BridgeError("workplan_opencode_scope", "OpenCode process generation changed")
        for capability in ("session.inspect", "threaddesk.read"):
            bridge.security.principal(scope.principal, capability)
        return scope.with_owner_backend(owner.storage), profile, terminal

    def context(self, principal, host_session):
        if not self.enabled or self.active_user is None:
            raise BridgeError("workplan_turn_not_active", "No active OpenCode Workplan turn")
        scope, _, _ = self.resolve()
        if (scope.principal, scope.host_session) != (principal, host_session):
            raise BridgeError(
                "workplan_opencode_scope", "OpenCode Workplan belongs to another session"
            )
        return {
            "thread_id": scope.thread_id,
            "session_id": scope.session_id,
            "whiteboard_id": scope.whiteboard_id,
            "turn_id": scope.turn_id(self.active_user),
        }

    async def start(self):
        async with self._switch:
            await self._start()

    async def _start(self):
        from kirabridge.workplan_opencode import observe_turn, require_native_peer

        if self.enabled:
            return
        scope, profile, terminal = self.resolve()
        profile = profile.model_copy(deep=True)
        terminal = terminal.model_copy(deep=True)
        await require_listener(profile, scope)
        await require_native_peer(scope.tui_scope, scope.native_session, terminal.agent_pid)
        connected = asyncio.get_running_loop().create_future()

        def current():
            try:
                return self.resolve() == (scope, profile, terminal)
            except BridgeError:
                return False

        def on_connected():
            if not connected.done():
                connected.set_result(True)

        def on_active(message):
            self.active_user = message

        async def watch():
            try:
                await observe_turn(
                    profile,
                    scope.native_session,
                    scope.workspace,
                    current,
                    timeout=None,
                    on_connected=on_connected,
                    on_active=on_active,
                    on_turn=lambda turn, fresh: self.finish(scope, profile, terminal, turn, fresh),
                )
            except (BridgeError, OSError, ValueError, TimeoutError, ExceptionGroup):
                pass  # An ended channel loses authority. Only the operator can rearm it.
            finally:
                self.active_user = None
                if not connected.done():
                    connected.set_result(False)

        self.task = asyncio.create_task(watch())
        try:
            if not await asyncio.wait_for(connected, 8):
                raise BridgeError(
                    "workplan_opencode_scope", "OpenCode live observation did not connect"
                )
        except BaseException:
            await self._stop()
            raise

    async def finish(self, scope, profile, terminal, turn, fresh):
        from kirabridge.permissions import decision
        from kirabridge.workplan_loop import _DONE, _PENDING, CONTINUATION_TEXT
        from kirabridge.workplan_opencode import submit_native

        bridge = self.bridge

        def authorize():
            if not fresh() or self.resolve() != (scope, profile, terminal):
                raise BridgeError("workplan_opencode_scope", "OpenCode Workplan turn changed")
            for capability in ("session.input", "terminal.execute"):
                bridge.security.principal(scope.principal, capability)
            if (
                scope.profile
                not in bridge.security.principal(scope.principal, "agent.execute").agents
            ):
                raise BridgeError("agent_denied", "OpenCode Workplan profile is no longer granted")
            if not all(
                decision(bridge.config, scope.principal, operation, text=CONTINUATION_TEXT)[
                    "automatic"
                ]
                for operation in ("agent.execute", "session.input")
            ):
                raise BridgeError(
                    "approval_required", "OpenCode continuation has no automatic grant"
                )
            bridge.store.assert_accepting()

        footer = turn.final_text.removesuffix(
            "\r\n" if turn.final_text.endswith("\r\n") else "\n"
        ).split("\n")[-1]
        if footer not in (_PENDING, _DONE):
            return
        turn_id = scope.turn_id(turn.user_id)
        key = digest(["workplan-loop/v1", "opencode", scope.session_id, turn_id])
        receipt = {"turn_id": turn_id, "accepted_at": turn.accepted_at}
        try:
            async with asyncio.timeout(10):
                authorize()
                status = await self.workplan._read_status(scope.principal, scope, receipt)
                authorize()
                if status is None:
                    self.workplan._record(key, "status_unknown", scope.principal, scope, turn_id)
                    return
                state, entry_id, *_ = status
                result = (
                    "paused"
                    if state == "blocked"
                    else "completed"
                    if state == "completed" and footer == _DONE
                    else "status_conflict"
                    if state != "open" or footer != _PENDING
                    else None
                )
                if result is not None:
                    self.workplan._record(key, result, scope.principal, scope, turn_id, entry_id)
                    if result in ("completed", "paused") and self.task is not None:
                        self.task.cancel()
                    return
                await require_listener(profile, scope)
                if await self.workplan._read_status(scope.principal, scope, receipt) != status:
                    return

                def reserve():
                    authorize()
                    return self.workplan._record(
                        key, "attempt_unknown", scope.principal, scope, turn_id, entry_id
                    )

                await submit_native(scope.tui_scope, turn, terminal.agent_pid, fresh, reserve)
        except (BridgeError, OSError, ValueError, TimeoutError):
            return
        # PromptRef.submit exposes no admitted native message ID. The durable
        # outcome stays unknown; the still-open live channel observes the next turn.
