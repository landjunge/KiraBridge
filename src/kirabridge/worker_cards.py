"""Ephemeral projection of the native session catalog for the local console."""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import time
from collections import Counter, deque

from starlette.responses import JSONResponse

from kirabridge.agent_manager.cli_versions import cli_for_command
from kirabridge.bridge_core.config import VisibleTerminalBinding
from kirabridge.bridge_core.models import BridgeError, canonical
from kirabridge.cli_adapters import adapter_for
from kirabridge.process_lifecycle import fresh_generations, same_generation
from kirabridge.terminal_inventory import TerminalInventory


def _complete(catalog):
    return (
        catalog.get("catalog_status") == "complete"
        and not catalog.get("truncated")
        and "terminal_app" not in catalog.get("transport_errors", {})
    )


def targets(catalog):
    """One unambiguous shell/CLI pair per terminal, independent of team or launcher."""
    if not _complete(catalog):
        return []
    return worker_candidates(catalog["sessions"])


def worker_candidates(rows):
    """Call only after confirming complete inventory or exact TTY coverage."""
    # selection_ambiguous concerns which tab is frontmost, not the unique window/TTY.
    counts = Counter(row.get("pane_id") for row in rows)
    ttys = Counter(row.get("tty") for row in rows)
    candidates = []
    for row in rows:
        pane = row.get("pane_id", "")
        shell = row.get("expected_pid")
        if (
            row.get("transport") != "terminal_app"
            or not re.fullmatch(r"terminal:[0-9]+:ttys[0-9]+", pane)
            or counts[pane] != 1
            or ttys[row.get("tty")] != 1
            or row.get("tty") != "/dev/" + pane.split(":")[-1]
            or type(shell) is not int
            or shell <= 0
            or row.get("process_owner_verified") is not True
            or any(
                row.get(flag)
                for flag in ("identity_ambiguous", "duplicate_view", "agent_candidates_ambiguous")
            )
        ):
            continue
        processes = {(p["pid"], p["cli"]) for p in row.get("cli_processes", [])}
        if name := row.get("agent_candidate"):
            processes.add((row.get("agent_pid"), cli_for_command(name) or name))
        if len(processes) != 1:
            continue
        pid, cli = processes.pop()
        if type(pid) is int and pid > 0 and cli_for_command(cli) == cli:
            candidates.append(dict(pane_id=pane, expected_pid=shell, agent_pid=pid, cli=cli))
    owners = Counter(item["agent_pid"] for item in candidates)
    return [item for item in candidates if owners[item["agent_pid"]] == 1]


class WorkerInventory:
    """Share exit evidence across console polls, including missed responses."""

    def __init__(self):
        self.known = set()
        self.ended = deque(maxlen=256)
        self._polls = TerminalInventory()

    async def response(self, service):
        # Overlapping console clients must not race separate screen sweeps
        # and publish their exit evidence in reverse order. No completed poll
        # is reused, and a disconnected client cannot cancel another reader.
        data = await self._polls.observe(id(service), lambda: self._collect(service))
        return JSONResponse(data, headers={"Cache-Control": "no-store"})

    async def _collect(self, service):
        result = await service.rpc(
            "session_catalog", {"transport": "terminal_app", "workers": True}
        )
        workers = result.get("workers", [])
        complete = result.get("complete") is True
        if complete:
            current = {item["agent_pid"] for item in workers}
            # Filtering an ambiguous tab is not exit evidence. Signal zero sends
            # nothing and checks only previously observed, now missing CLI PIDs.
            for pid in self.known - current:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    self.known.remove(pid)
                    self.ended.append(pid)
                except OSError:
                    pass  # Permission or transient error: keep the previous observation.
            self.known.update(current)
        return {
            "workers": workers,
            "complete": complete,
            "ended": sorted(set(self.ended) - self.known),
        }


def _assignment(bridge, binding, target):
    """Only trust a handoff attached to this exact live process generation."""
    try:
        bridge.security.principal("local", "task.read")
    except BridgeError:
        return None

    # Metadata only. A handoff is never a positive observation of work.
    return bridge.store.db.execute(
        "SELECT h.id,h.state,h.updated,w.title FROM visible_handoffs h "
        "LEFT JOIN team_work w ON w.core_task_id=h.id "
        "WHERE h.target=? AND h.binding=? ORDER BY h.created DESC LIMIT 1",
        (target, canonical(binding.model_dump())),
    ).fetchone()


def _state(cli, text, binding, protocol, assignment):
    from kirabridge.cli_adapters.codex_menus import unsupported_confirmation_frame

    if cli == "codex" and unsupported_confirmation_frame(text):
        return "blocked"
    observation = adapter_for(cli).observe(text, binding, protocol)
    state = observation["state"]
    if state == "navigation_required" and observation.get("ui_state") == "model_menu":
        return "blocked"
    if state == "working" and observation.get("work_state") == "working":
        return "working"
    if observation["ready"] and state == "ready":
        if protocol and protocol.get("reason") == "turn_completed":
            return "done"
        if assignment and assignment["state"] == "completed":
            return "done"
        return "ready"
    return "unknown"


def worker_generation(agent):
    identity = canonical([agent["boot"], agent["pid"], agent["birth"]])
    return hashlib.sha256(identity.encode()).hexdigest()


def verify_worker_generation(worker):
    if worker and worker.get("generation"):
        pid = worker["agent_pid"]
        current = fresh_generations((pid,))
        if not current or worker_generation(current[pid]) != worker["generation"]:
            raise BridgeError("session_selection_changed", "Worker generation changed")


async def _observe(bridge, item, row):
    """Interpret the current frame locally. Never archive or return transcript bytes."""
    sessions = bridge.sessions
    cli = item["cli"]
    pids = (item["expected_pid"], item["agent_pid"])
    before = fresh_generations(pids)
    if not before:
        return
    # Reuse the kernel identity already read for this probe, including when
    # the subsequent screen read fails. Do not expose boot or birth values.
    item["generation"] = worker_generation(before[pids[1]])
    try:
        target, binding = sessions.explicit_agent_binding(row)
    except BridgeError:
        target, binding = None, None
    if not binding:
        target = cli
        binding = VisibleTerminalBinding(
            pane_id=item["pane_id"],
            expected_pid=pids[0],
            agent_pid=pids[1],
            ready_pattern={"codex": "›", "claude": "❯", "grok": r"│\s*❯\s*│"}.get(cli, "(?!)"),
        )
    with sessions.observation_scope("local", row):
        output = await sessions.read("local", item["pane_id"], pids[0], max_bytes=16384)
    recorded = bridge.visible_handoffs.recorded_generations(binding, target)
    verified = recorded and all(
        same_generation(recorded.get(pid), live) for pid, live in before.items()
    )
    task = _assignment(bridge, binding, target) if verified else None
    # A prior handoff is not a permanent state of an interactive shell.
    if task and task["state"] == "completed" and not 0 <= time.time() - task["updated"] <= 12:
        task = None
    protocol = None
    if binding.codex_thread_id and verified:
        protocol = await adapter_for(cli).protocol_state(
            binding, bridge.visible_handoffs.codex_state
        )
    state = _state(cli, output["text"], binding, protocol, task)
    after = fresh_generations(pids)
    if not after or not all(same_generation(before[p], after.get(p)) for p in pids):
        return
    item["state"] = state
    if task and (
        task["state"] in {"sent", "confirmed"} or (state == "done" and task["state"] == "completed")
    ):
        item["assignment"] = (task["title"] or task["id"])[:160]


async def snapshot(bridge, catalog, deadline):
    """Use one catalog for all workers within the bounded terminal read lane."""
    workers = [dict(target, state="unknown", assignment=None) for target in targets(catalog)]
    result = {"complete": _complete(catalog), "workers": workers}
    if not workers:
        return result
    try:
        if bridge.security.authorize("local", "session.read")["approval_required"]:
            return result
    except BridgeError:
        return result
    rows = {row["pane_id"]: row for row in catalog["sessions"]}
    # Native screen probes are costly even on a healthy desktop. At most two
    # of them may run in this optional sweep; explicit reads can preempt it.
    concurrency = 2
    slots = asyncio.Semaphore(concurrency)
    # Share the remaining query time across batches. A fixed two-second
    # cutoff used to discard valid native reads even with most of the query
    # budget left. Leave a second for native subprocess cleanup.
    stop = deadline - 1
    batches = (len(workers) + concurrency - 1) // concurrency
    per_worker = max(0, stop - asyncio.get_running_loop().time()) / batches

    async def probe(item):
        try:
            async with slots, asyncio.timeout(per_worker):
                await _observe(bridge, item, rows[item["pane_id"]])
        except (BridgeError, TimeoutError, OSError):
            pass

    try:
        async with asyncio.timeout_at(stop), asyncio.TaskGroup() as group:
            for item in workers:
                group.create_task(probe(item))
    except TimeoutError:
        pass  # Pending workers retain unknown. Completed observations remain useful.
    return result
