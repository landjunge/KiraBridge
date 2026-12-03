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


def native_scope(config, binding):
    scope = config.workplan_loop.cli.get("codex")
    if (
        scope is None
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
    if sys.platform != "darwin":
        codex = "unsupported"
    elif "codex" not in config.workplan_loop.cli:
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
        self.bridge = bridge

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
        turn_id = receipt["turn_id"]
        if scope.threaddesk_workspace_id is None:
            board = await self.bridge.threaddesk.read_workplan_status_entries(scope)
        else:
            from kirabridge.threaddesk_dynamic import read_workplan_status

            board = await read_workplan_status(self.bridge, principal, scope, turn_id)
        status = _board_status(board, scope, turn_id, receipt["accepted_at"], time.time())
        if status is None:
            return None
        return (*status, board.get("revision"), board.get("owner_generation"))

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
