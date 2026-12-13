"""Ephemeral projection of the native session catalog for the local console."""

from __future__ import annotations

import asyncio
import re
import time
from collections import Counter

from starlette.responses import JSONResponse

from kirabridge.agent_manager.cli_versions import cli_for_command
from kirabridge.bridge_core.config import VisibleTerminalBinding
from kirabridge.bridge_core.models import BridgeError, canonical
from kirabridge.cli_adapters import adapter_for
from kirabridge.process_lifecycle import fresh_generations, same_generation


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
    rows = catalog["sessions"]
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


async def worker_response(service):
    result = await service.rpc("session_catalog", {"transport": "terminal_app", "workers": True})
    return JSONResponse(
        {"workers": result.get("workers", []), "complete": result.get("complete") is True},
        headers={"Cache-Control": "no-store"},
    )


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


async def _observe(bridge, item, row):
    """Interpret the current frame locally. Never archive or return transcript bytes."""
    sessions = bridge.sessions
    cli = item["cli"]
    pids = (item["expected_pid"], item["agent_pid"])
    before = fresh_generations(pids)
    if not before:
        return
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
    slots = asyncio.Semaphore(3)

    async def probe(item):
        try:
            async with slots, asyncio.timeout(2):
                await _observe(bridge, item, rows[item["pane_id"]])
        except (BridgeError, TimeoutError, OSError):
            pass

    # Leave room for native subprocess cleanup before the outer read deadline.
    try:
        async with asyncio.timeout_at(deadline - 1), asyncio.TaskGroup() as group:
            for item in workers:
                group.create_task(probe(item))
    except TimeoutError:
        pass  # Pending workers retain unknown. Completed observations remain useful.
    return result
