"""The shared, bounded read path for direct and legacy queued terminal tools."""

import asyncio
import sys

from pydantic import ValidationError

from kirabridge.bridge_core.models import BridgeError
from kirabridge.session_manager import SessionCatalog, SessionRead
from kirabridge.terminal_inventory import TerminalInventory

# A Mac read first selects from a fresh catalog, then reads the tab history.
# Both native calls include a desktop check. Bound their combined duration.
TERMINAL_QUERY_SECONDS = 29.0 if sys.platform == "darwin" else 8.0


class TerminalQueries:
    def __init__(self, security, sessions, store, slots):
        self.security, self.sessions, self.store = security, sessions, store
        self.slots = slots
        self.active = 0
        self._released = asyncio.Event()
        self._worker_reads = TerminalInventory()
        self._native_reads = {}
        self._worker_task = None

    async def local_workers(self, bridge):
        """Share only overlapping local-owner projections, before reserving a slot."""
        from functools import partial

        from kirabridge.worker_cards import snapshot

        if self.security.authorize("local", "session.catalog")["approval_required"]:
            raise BridgeError("approval_required", "Terminalabfrage benötigt Erlaubnis")
        self.sessions.authorization.principal("local", "session.inspect")
        epoch = self.sessions.lock.generation
        return await self._worker_reads.observe(
            epoch,
            lambda: self._run_workers(partial(snapshot, bridge)),
        )

    async def execute(self, principal, operation, arguments, *, task_id=None, projection=None):
        if operation not in {"session.catalog", "session.read"}:
            raise BridgeError("unknown_operation", "Not a terminal read operation")
        try:
            args = (
                SessionCatalog if operation == "session.catalog" else SessionRead
            ).model_validate(arguments)
        except ValidationError:
            raise BridgeError(
                "invalid_arguments", "Arguments do not match the operation schema"
            ) from None
        self._authorize_read(principal, operation, arguments, task_id)
        if (
            operation == "session.catalog"
            and args.transport == "terminal_app"
            and task_id is None
            and projection is None
            and not getattr(self.sessions.terminal_app, "handoff_target", None)
        ):
            # Identical direct requests may overlap on one slot. Check inspection
            # rights for every caller and isolate each configured principal.
            self.sessions.authorization.principal(principal, "session.inspect")
            if principal not in self._native_reads:
                self._native_reads[principal] = TerminalInventory()
            return await self._native_reads[principal].observe(
                self.sessions.lock.generation,
                lambda: self._run(principal, operation, args, None),
            )
        return await self._run(principal, operation, args, projection, arguments, task_id)

    async def _run_workers(self, projection):
        # Worker cards are best-effort display metadata, not input authority.
        # Never start another native sweep during explicit work. A foreground
        # query can preempt an existing sweep and wait only for its cleanup.
        incomplete = {"complete": False, "workers": []}
        if self.active or self.sessions.lock.locked() or self._worker_task is not None:
            return incomplete
        task = self._worker_task = asyncio.create_task(
            self._query(
                "local", "session.catalog", SessionCatalog(transport="terminal_app"), projection
            )
        )
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                if not task.done() and not task.cancelling():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                raise
            # Explicit query preempted the sweep. Never present a partially
            # observed inventory as proof of a tab's absence or readiness.
            return incomplete
        except TimeoutError:
            return incomplete
        finally:
            if self._worker_task is task:
                self._worker_task = None

    async def _run(self, principal, operation, args, projection, arguments=None, task_id=None):
        # Bound explicit reads as before. Worker sweeps do not consume these
        # slots, but never run alongside explicit reads: cancel and reap any
        # outstanding observational work before starting another native call.
        deadline = asyncio.get_running_loop().time() + TERMINAL_QUERY_SECONDS
        if self.active >= self.slots:
            try:
                async with asyncio.timeout_at(min(deadline, asyncio.get_running_loop().time() + 1)):
                    while self.active >= self.slots:
                        self._released.clear()
                        await self._released.wait()
            except TimeoutError:
                raise BridgeError(
                    "terminal_read_busy", "Terminal-Leseplätze belegt; später erneut lesen"
                ) from None
            self._authorize_read(principal, operation, arguments, task_id)
        self.active += 1
        try:
            async with asyncio.timeout_at(deadline) as budget:
                if (task := self._worker_task) is not None and not task.done():
                    if not task.cancelling():
                        task.cancel()
                    await asyncio.shield(asyncio.gather(task, return_exceptions=True))
                return await self._observe(principal, operation, args, projection, budget.when())
        except TimeoutError:
            raise BridgeError(
                "terminal_read_timeout", "Terminalabfrage hat das Zeitbudget überschritten"
            ) from None
        finally:
            self.active -= 1
            self._released.set()

    async def _query(self, principal, operation, args, projection):
        async with asyncio.timeout(TERMINAL_QUERY_SECONDS) as budget:
            return await self._observe(principal, operation, args, projection, budget.when())

    async def _observe(self, principal, operation, args, projection, deadline):
        if operation == "session.catalog":
            catalog = await self.sessions.catalog(principal, transport=args.transport)
            if projection is not None:
                return await projection(catalog, deadline)
            return catalog
        return await self.sessions.read_observed(
            principal,
            args.pane_id,
            args.expected_pid,
            max_bytes=args.max_bytes,
            since=args.since,
        )

    def _authorize_read(self, principal, operation, arguments, task_id):
        decision = self.security.authorize(principal, operation)
        if task_id is None:
            if decision["approval_required"]:
                raise BridgeError(
                    "approval_required",
                    "Terminalabfrage benötigt Erlaubnis; über task_request einreichen",
                )
        else:
            task = self.store.get(task_id, principal)
            if (
                task["operation"] != operation
                or task["args"] != arguments
                or task["state"] not in {"accepted", "running"}
            ):
                raise BridgeError("query_context_conflict", "No matching dispatched terminal read")
