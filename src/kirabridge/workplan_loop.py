"""One direct continuation per confirmed final response in an opted-in session."""

from __future__ import annotations

import asyncio
import sys
import time
from datetime import datetime
from pathlib import Path

from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.permissions import decision

_PENDING = "Auftrag nicht abgearbeitet"
_DONE = "Auftrag erledigt"
CONTINUATION_TEXT = "Weitermachen"


def install_schema(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS workplan_decisions ("
        "id TEXT PRIMARY KEY, created REAL NOT NULL, state TEXT NOT NULL, next_turn_id TEXT)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS workplan_arms (id TEXT PRIMARY KEY, created REAL NOT NULL)"
    )


def native_scope(config, binding):
    scope = config.workplan_loop.cli.get("codex")
    if (
        scope is None
        or not scope.enabled
        or binding is None
        or (scope.thread_id, scope.session_id) != (binding.thread_id, binding.session_id)
        or not config.threaddesk.enabled
        or config.threaddesk.workspace != scope.threaddesk_workspace
        or (config.threaddesk.storage == "json" and scope.threaddesk_workspace_id is not None)
        or (
            config.threaddesk.storage == "sqlite"
            and (
                scope.threaddesk_workspace_id is None
                or not (
                    config.threaddesk.dynamic_read_proxy or config.threaddesk.dynamic_tool_proxy
                )
            )
        )
    ):
        return None
    return scope


def availability(config):
    scope = config.workplan_loop.cli.get("codex")
    if sys.platform != "darwin":
        codex = "unsupported"
    elif scope is None or not scope.enabled:
        codex = "disabled"
    elif native_scope(config, config.visible_handoffs.native_codex) is None:
        codex = "binding_unavailable"
    else:
        codex = "configured"
    return {"codex": codex, "other_cli_adapters": "unsupported"}


def _board_status(board, scope, turn_id, started, observed):
    if board.get("thread_id") != scope.whiteboard_id:
        return None
    matches = []
    for row in board["metadata_entries"]:
        value = row["value"]
        if not isinstance(value, dict):
            return None
        pair = value.get("thread_id"), value.get("session_id")
        if all(isinstance(part, str) and part for part in pair) and pair != (
            scope.thread_id,
            scope.session_id,
        ):
            continue
        observed_turn = value.get("turn_id")
        if isinstance(observed_turn, str) and observed_turn and observed_turn != turn_id:
            continue
        created = datetime.fromisoformat(row["created_at"])
        if created.tzinfo is None or created.timestamp() > observed:
            return None
        if created.timestamp() < started:
            continue
        if (
            row["thread_id"] != scope.whiteboard_id
            or not isinstance(row["id"], str)
            or not row["id"]
            or pair != (scope.thread_id, scope.session_id)
            or observed_turn != turn_id
            or set(value) != {"version", "thread_id", "session_id", "turn_id", "state"}
            or type(value["version"]) is not int
            or value["version"] != 1
            or value["state"] not in ("open", "blocked", "completed")
        ):
            return None
        matches.append((value["state"], row["id"]))
    return matches[0] if len(matches) == 1 else None


class WorkplanLoop:
    def __init__(self, bridge):
        from kirabridge.workplan_claude import ClaudeWorkplanHooks
        from kirabridge.workplan_grok import GrokWorkplanHooks
        from kirabridge.workplan_opencode_service import OpenCodeWorkplan
        from kirabridge.workplan_qwen import QwenWorkplanHooks

        self.bridge = bridge
        self.qwen_hooks = QwenWorkplanHooks()
        self.claude_hooks = ClaudeWorkplanHooks()
        self.grok_hooks = GrokWorkplanHooks()
        self.opencode = OpenCodeWorkplan(bridge, self)
        self._arm_task: asyncio.Task | None = None
        self._accepting_arms = True

    async def arm(self, principal):
        config = self.bridge.config
        binding = config.visible_handoffs.native_codex
        scope = native_scope(config, binding)
        if scope is None or scope.arm_principal != principal:
            raise BridgeError(
                "workplan_arm_denied", "Principal has no configured Workplan arm grant"
            )
        if not self._accepting_arms:
            raise BridgeError("workplan_arm_unavailable", "Workplan arming has stopped")
        binding = binding.model_copy(deep=True)
        self._authorize(principal, scope, binding, scope.workspace)
        if self._arm_task is not None and not self._arm_task.done():
            raise BridgeError("workplan_arm_busy", "A Workplan observer is already active")
        ready = asyncio.get_running_loop().create_future()
        task = self._arm_task = asyncio.create_task(
            self._observe_arm(principal, scope, binding, ready)
        )
        try:
            return await ready
        except asyncio.CancelledError:
            task.cancel()
            raise

    async def stop(self):
        self._accepting_arms = False
        await self.opencode.stop()
        self.qwen_hooks.set_enabled(False)
        self.claude_hooks.set_enabled(False)
        self.grok_hooks.set_enabled(False)
        if self._arm_task is not None:
            self._arm_task.cancel()
            await asyncio.gather(self._arm_task, return_exceptions=True)

    async def _observe_arm(self, principal, scope, binding, ready):
        host = self.bridge.message_receiver.direct.codex_host
        receiver = self.bridge.config.messaging.receivers.get("codex")
        timeout = receiver.timeout if receiver is not None else 300

        def check_authority():
            self._authorize(principal, scope, binding, scope.workspace)

        try:
            async with host.connection(binding) as (rpc, generation):
                async with asyncio.timeout(10):
                    observed = await host.observe(rpc, generation, binding, cwd=scope.workspace)
                    turn_id = observed["expected_turn_id"]
                    if observed["operation"] != "turn/steer" or not turn_id:
                        raise BridgeError("workplan_turn_not_active", "No active turn to arm")
                    check_authority()
                    accepted_at = self._claim_arm(principal, scope, binding, turn_id)
                    ready.set_result(
                        {
                            "turn_id": turn_id,
                            "thread_id": binding.thread_id,
                            "session_id": binding.session_id,
                            "whiteboard_id": scope.whiteboard_id,
                        }
                    )
                async with asyncio.timeout(timeout):
                    text = await host.wait_armed_reply(rpc, binding, turn_id, check_authority)
            # The armed turn is the verified predecessor of a new input.
            receipt = {
                **observed,
                "turn_id": turn_id,
                "accepted_at": accepted_at,
                "operation": "turn/start",
                "expected_turn_id": None,
            }
            await self.completed(principal, scope, binding, host, receipt, text, timeout)
        except asyncio.CancelledError:
            ready.cancel()
            raise
        except Exception as error:
            if not ready.done():
                ready.set_exception(error)

    def _claim_arm(self, principal, scope, binding, turn_id):
        key = digest(["workplan-loop/v1", binding.session_id, binding.thread_id, turn_id])
        store = self.bridge.store
        with store.transaction():
            if store.db.execute("SELECT 1 FROM workplan_decisions WHERE id=?", (key,)).fetchone():
                raise BridgeError("workplan_already_decided", "Workplan turn already decided")
            accepted_at = time.time()
            inserted = store.db.execute(
                "INSERT INTO workplan_arms(id, created) VALUES (?, ?) ON CONFLICT(id) DO NOTHING",
                (key, accepted_at),
            ).rowcount
            if not inserted:
                raise BridgeError("workplan_already_armed", "Workplan turn already armed")
            store.audit(
                "workplan_loop.armed",
                principal,
                None,
                {"turn_id": turn_id, "whiteboard_id": scope.whiteboard_id},
            )
        return accepted_at

    def _authorize(self, principal, scope, binding, cwd):
        config = self.bridge.config
        if (
            config.visible_handoffs.native_codex != binding
            or native_scope(config, binding) != scope
            or Path(cwd).resolve(strict=True) != Path(scope.workspace)
        ):
            raise BridgeError("workplan_scope_changed", "Workplan session scope changed")
        security = self.bridge.security
        if "codex" not in security.principal(principal, "agent.execute").agents:
            raise BridgeError("agent_denied", "Codex is no longer granted")
        for capability in ("threaddesk.read", "session.inspect", "session.input"):
            security.principal(principal, capability)
        if not all(
            decision(config, principal, operation, text=CONTINUATION_TEXT)["automatic"]
            for operation in ("agent.execute", "session.input")
        ):
            raise BridgeError("approval_required", "Workplan continuation has no automatic grant")
        self.bridge.store.assert_accepting()

    def _record(self, key, state, principal, scope, turn_id, entry_id=None):
        store = self.bridge.store
        with store.transaction():
            inserted = store.db.execute(
                "INSERT INTO workplan_decisions(id, created, state) VALUES(?,?,?) "
                "ON CONFLICT(id) DO NOTHING",
                (key, time.time(), state),
            ).rowcount
            if inserted:
                store.audit(
                    "workplan_loop." + state,
                    principal,
                    None,
                    {
                        "decision_id": key,
                        "turn_id": turn_id,
                        "whiteboard_id": scope.whiteboard_id,
                        "status_entry_id": entry_id,
                    },
                )
        return bool(inserted)

    def _settle(self, key, state, principal, turn_id=None):
        store = self.bridge.store
        with store.transaction():
            updated = store.db.execute(
                "UPDATE workplan_decisions SET state=?, next_turn_id=coalesce(?,next_turn_id) "
                "WHERE id=? AND state IN ('attempt_unknown', 'sent')",
                (state, turn_id, key),
            ).rowcount
            if updated:
                store.audit(
                    "workplan_loop." + state,
                    principal,
                    None,
                    {"decision_id": key, "next_turn_id": turn_id},
                )

    async def completed(self, principal, scope, binding, host, receipt, text, timeout):
        # Only the live, verified completion observer may enter. There is no
        # scan of prior completions or resume from durable decisions.
        while True:
            # A terminating newline is part of the line ending. An additional
            # blank line or any whitespace/markup in the final line fails the match.
            footer = text.removesuffix("\r\n" if text.endswith("\r\n") else "\n").split("\n")[-1]
            if footer not in (_PENDING, _DONE):
                return
            turn_id = receipt["turn_id"]
            cwd = receipt["thread_cwd"]
            generation = receipt["host_generation"]
            key = digest(["workplan-loop/v1", binding.session_id, binding.thread_id, turn_id])
            try:
                self._authorize(principal, scope, binding, cwd)
                async with asyncio.timeout(timeout):
                    status = await self._read_status(principal, scope, receipt)
            except (BridgeError, OSError, TypeError, ValueError, KeyError, TimeoutError):
                status = None
            if status is None:
                self._record(key, "status_unknown", principal, scope, turn_id)
                return
            state, entry_id, *_ = status
            if state == "blocked":
                self._record(key, "paused", principal, scope, turn_id, entry_id)
                return
            if state == "completed" and footer == _DONE:
                self._record(key, "completed", principal, scope, turn_id, entry_id)
                return
            if state != "open" or footer != _PENDING:
                self._record(key, "status_conflict", principal, scope, turn_id, entry_id)
                return

            receipt = await self._continue(
                principal, scope, binding, host, receipt, key, status, timeout
            )
            if receipt is None:
                return
            self._settle(key, "sent", principal, receipt["turn_id"])
            try:
                text = await host.wait_reply(
                    binding,
                    receipt["turn_id"],
                    CONTINUATION_TEXT,
                    timeout,
                    cwd=cwd,
                    host_generation=generation,
                )
            except (BridgeError, TimeoutError):
                self._settle(key, "reply_unknown", principal, receipt["turn_id"])
                return

    async def _read_status(self, principal, scope, receipt):
        from kirabridge.bridge_core.config import WorkplanScope

        turn_id = receipt["turn_id"]
        codex_scope = isinstance(scope, WorkplanScope)
        if codex_scope and scope.threaddesk_workspace_id is None:
            board = await self.bridge.threaddesk.read_workplan_status_entries(scope)
        else:
            from kirabridge.threaddesk_dynamic import read_workplan_status

            board = await read_workplan_status(
                self.bridge,
                principal,
                scope,
                turn_id,
                backend="sqlite" if codex_scope else scope._owner_backend,
            )
        status = _board_status(board, scope, turn_id, receipt["accepted_at"], time.time())
        if status is None:
            return None
        return (*status, board.get("revision"), board.get("owner_generation"), board.get("backend"))

    async def _continue(self, principal, scope, binding, host, receipt, key, status, timeout):
        turn_id = receipt["turn_id"]
        _, entry_id, *_ = status
        attempted = False

        async def before_observe():
            if await self._read_status(principal, scope, receipt) != status:
                raise BridgeError("workplan_status_changed", "Workplan Whiteboard status changed")

        async def before_send(current):
            nonlocal attempted
            self._authorize(principal, scope, binding, current["thread_cwd"])
            if not self._record(key, "attempt_unknown", principal, scope, turn_id, entry_id):
                raise BridgeError("workplan_already_decided", "Workplan turn already decided")
            attempted = True

        try:
            async with asyncio.timeout(timeout):
                return await host.deliver(
                    binding,
                    receipt,
                    "workplan-" + key,
                    CONTINUATION_TEXT,
                    before_send,
                    after_turn_id=turn_id,
                    before_observe=before_observe,
                )
        except (BridgeError, OSError, TypeError, ValueError, KeyError, TimeoutError) as error:
            if not attempted and getattr(error, "code", None) != "workplan_already_decided":
                self._record(key, "input_unavailable", principal, scope, turn_id, entry_id)
            return None
