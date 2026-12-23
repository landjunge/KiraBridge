"""One native inventory per Core. Observations never grant input authority."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import dataclass

from kirabridge.bridge_core.models import BridgeError
from kirabridge.process_lifecycle import boot_identity, process_generation, same_generation


@dataclass
class _Flight:
    epoch: int
    task: asyncio.Task
    readers: int = 0


class TerminalInventory:
    """Share overlapping reads, never a completed read as a fresh selection.

    The native source contains OS metadata only. Authorization and presentation
    are per caller. Remember only kernel identities, never a screen or prompt.
    """

    def __init__(self):
        self._flight = None
        self._shells = {}
        self._members = {}

    async def observe(self, epoch, scan):
        flight = self._flight
        if flight is None or flight.epoch != epoch or flight.task.done():
            flight = self._flight = _Flight(epoch, asyncio.create_task(scan()))
        flight.readers += 1
        try:
            # describe() annotates its rows. Never expose a sibling's projection.
            return deepcopy(await asyncio.shield(flight.task))
        finally:
            flight.readers -= 1
            if not flight.readers:
                if self._flight is flight:
                    self._flight = None
                if not flight.task.done():
                    flight.task.cancel()
                    await asyncio.gather(flight.task, return_exceptions=True)

    def confirmed(self, rows):
        """Only a successful inventory replaces the previous shell identities."""
        boot = boot_identity()
        shells = {}
        for row in rows:
            pid = row.get("expected_pid")
            if not pid or not row.get("process_owner_verified"):
                continue
            key = (row["pane_id"], pid)
            generation = process_generation(pid, boot)
            if generation is not None:
                shells[key] = generation
            elif key in self._shells:
                shells[key] = self._shells[key]
        self._shells = shells
        self._members = {
            (row["pane_id"], row["expected_pid"]): self.signature(row)
            for row in rows
            if row.get("pane_id") and row.get("expected_pid") and not row.get("identity_ambiguous")
        }

    @staticmethod
    def signature(row):
        return (
            row.get("tty"),
            row.get("busy"),
            frozenset((p.get("pid"), p.get("name")) for p in row.get("processes", [])),
        )

    def require_consistent(self, row):
        key = (row["pane_id"], row["expected_pid"])
        if self._members.get(key) != self.signature(row):
            raise BridgeError("session_selection_changed", "New inventory conflicts with target")

    def known_shell(self, pane_id, pid):
        return self._shells.get((pane_id, pid))

    def verify(self, row, previous):
        pid = row["expected_pid"]
        known = self.known_shell(row["pane_id"], pid)
        if previous is None and known is None:
            return
        current = process_generation(pid)
        if any(g is not None and not same_generation(g, current) for g in (previous, known)):
            raise BridgeError("session_selection_changed", "Shell generation no longer confirmed")
