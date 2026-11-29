"""Find orphaned agent processes and stale terminal bindings, by TTY and process identity.

A Terminal.app tab is identified by the TTY of that single tab and by the process
tree on it, never by the window title (the profile may show the active process and
its arguments, so titles change while an agent runs).

An agent is orphaned when it still runs on a TTY that no open tab owns and has been
re-parented to launchd (ppid 1): its shell or login is gone. Agents without a TTY are
background agents by design and are never touched, and neither is any process that
belongs to a tmux/ssh/other terminal tree (their parent is alive). Everything here is
read-only except `terminate_orphans` (SIGTERM only, identity re-verified first) and
`strip_stale_bindings` (backup first, validated by the caller).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from kirabridge.bridge_core.models import BridgeError
from kirabridge.platform_adapters.terminal_app import TerminalAppTransport

AGENT_NAMES = frozenset({"claude", "codex", "grok", "gemini", "opencode", "qwen", "copilot"})
BINDING_KEYS = (
    "pane_id",
    "expected_pid",
    "agent_pid",
    "ready_pattern",
    "busy_pattern",
    "codex_thread_id",
    "codex_rollout_path",
)
_ROW = re.compile(r"^\s*(\d+)\s+(\d+)\s+(\S+)\s+(\w+ \w+ +\d+ [\d:]+ \d+)\s+(.*)$")


@dataclass(frozen=True)
class Proc:
    pid: int
    ppid: int
    tty: str  # "ttys002" or "??"
    start: str  # ps lstart, with the pid it pins the process identity
    command: str


def parse_ps(output: str) -> list[Proc]:
    rows = []
    for line in output.splitlines():
        match = _ROW.match(line)
        if match:
            pid, ppid, tty, start, command = match.groups()
            rows.append(Proc(int(pid), int(ppid), tty, start, command))
    return rows


def read_processes() -> list[Proc]:
    out = subprocess.run(
        ["/bin/ps", "-axo", "pid=,ppid=,tty=,lstart=,command="],
        capture_output=True,
        text=True,
        timeout=5,
        check=True,
        env={**os.environ, "LC_ALL": "C"},  # lstart is locale dependent ("Do 26 Nov" in de)
    ).stdout
    rows = parse_ps(out)
    lines = [line for line in out.splitlines() if line.strip()]
    if not rows or len(rows) != len(lines) or len({p.pid for p in rows}) != len(rows):
        raise RuntimeError("process list not fully readable")
    return rows


def agent_name(command: str) -> str | None:
    first = command.split(None, 1)[0] if command.strip() else ""
    base = Path(first).name.lstrip("-")
    if base in AGENT_NAMES:
        return base
    for name in AGENT_NAMES:  # e.g. ~/.local/share/claude/versions/2.1.332
        if f"/{name}/versions/" in first:
            return name
    return None


def protected_pids(procs: list[Proc], me: int | None = None) -> set[int]:
    """This process and all its ancestors: the caller's own session is never a target."""
    by_pid = {p.pid: p for p in procs}
    keep, pid = set(), me or os.getpid()
    while pid in by_pid and pid not in keep:
        keep.add(pid)
        pid = by_pid[pid].ppid
    return keep | {pid}


def find_orphans(procs: list[Proc], live_ttys: set[str], protected: set[int]) -> list[Proc]:
    return [
        p
        for p in procs
        if agent_name(p.command)
        and p.tty.startswith("ttys")
        and p.tty not in live_ttys
        and p.ppid == 1
        and p.pid not in protected
    ]


def background_agents(procs: list[Proc]) -> list[Proc]:
    """Agents without a TTY run in the background on purpose and stay untouched."""
    return [p for p in procs if agent_name(p.command) and not p.tty.startswith("ttys")]


def stale_bindings(bindings: dict[str, dict], procs: list[Proc], live_ttys: set[str]):
    """Names whose tab is gone or whose recorded shell/agent PID no longer exists."""
    alive = {p.pid for p in procs}
    stale = {}
    for name, binding in bindings.items():
        tty = str(binding.get("pane_id", "")).rsplit(":", 1)[-1]
        reasons = []
        if tty not in live_ttys:
            reasons.append("tab_closed")
        for key in ("expected_pid", "agent_pid"):
            if binding.get(key) not in alive:
                reasons.append(f"{key}_gone")
        if reasons:
            stale[name] = reasons
    return stale


def terminate_orphans(orphans, *, read=read_processes, kill=os.kill, wait=5.0, sleep=time.sleep):
    """SIGTERM each orphan after re-checking pid, start time, TTY and parent. No SIGKILL."""
    results = {}
    for orphan in orphans:
        current = {p.pid: p for p in read()}.get(orphan.pid)
        if current != orphan:
            results[orphan.pid] = "identity_changed_not_touched"
            continue
        kill(orphan.pid, signal.SIGTERM)
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            sleep(0.25)
            if orphan.pid not in {p.pid for p in read()}:
                results[orphan.pid] = "terminated"
                break
        else:
            results[orphan.pid] = "still_running_after_sigterm"
    return results


def strip_stale_bindings(text: str, names) -> str:
    """Remove `[visible_handoffs.bindings.NAME]` blocks (header + its known keys) from TOML."""
    names, out, skipping = set(names), [], False
    for line in text.splitlines(keepends=True):
        header = re.match(r"^\[visible_handoffs\.bindings\.([A-Za-z0-9_-]+)\]\s*$", line)
        if header:
            skipping = header.group(1) in names
            if skipping:
                continue
        elif skipping:
            key = re.match(r"^([A-Za-z_]+)\s*=", line)
            if key and key.group(1) in BINDING_KEYS:
                continue
            skipping = False
        out.append(line)
    return "".join(out)


def backup(path: Path, label: str) -> Path:
    target = path.with_name(f"{path.name}.bak.{time.strftime('%Y%m%d-%H%M%S')}-{label}")
    shutil.copy2(path, target)
    return target


def _overlay_snapshot(path: Path) -> bytes | None:
    if path.is_symlink():
        raise ValueError("Unverified binding overlay")
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


async def _protected_tab_ttys(terminal) -> set[str] | None:
    """Before cleanup, include raw tab objects as additional protection."""
    try:
        inventory = await terminal.window_inventory()
    except (BridgeError, OSError, TimeoutError):
        return None
    if (
        not isinstance(inventory, dict)
        or type(inventory.get("running")) is not bool
        or not isinstance(inventory.get("windows"), list)
        or (not inventory["running"] and inventory["windows"])
    ):
        return None
    protected, windows = set(), set()
    for row in inventory["windows"]:
        if (
            not isinstance(row, dict)
            or type(row.get("window_id")) is not int
            or row["window_id"] <= 0
            or row["window_id"] in windows
            or not isinstance(row.get("ttys"), list)
            or any(
                not isinstance(tty, str) or re.fullmatch(r"/dev/ttys[0-9]+", tty) is None
                for tty in row["ttys"]
            )
        ):
            return None
        windows.add(row["window_id"])
        protected.update(Path(tty).name for tty in row["ttys"])
    return protected


async def report(config_path: str | None, apply: bool = False) -> dict:
    """`kirabridge terminals`: read-only by default; `--apply` cleans up with backups."""
    from kirabridge.bridge_core.config import load_config
    from kirabridge.visible_binding import load_refresh, overlay_path

    config = load_config(config_path)
    terminal = TerminalAppTransport(asyncio.Lock())
    if not terminal.available:
        return {"status": "tabs_unavailable", "changed": False}
    procs = read_processes()
    try:
        sessions = await terminal.catalog()
    except (BridgeError, OSError, TimeoutError):
        return {"status": "tabs_unavailable", "changed": False}
    if terminal.last_catalog_incomplete:
        return {"status": "tabs_unavailable", "changed": False}
    tty_by_pid = {p.pid: p.tty for p in procs}
    live = {Path(row["tty"]).name for row in sessions}
    if any(tty_by_pid.get(row["expected_pid"]) != Path(row["tty"]).name for row in sessions):
        # A shell disappeared or moved between the two independent observations.
        return {"status": "tabs_unavailable", "changed": False}

    orphans = find_orphans(procs, live, protected_pids(procs))
    original = dict(config.visible_handoffs.bindings)
    overlay = overlay_path(config)
    try:
        overlay_before = _overlay_snapshot(overlay)
        overlay_entries = json.loads(overlay_before) if overlay_before is not None else {}
        if not isinstance(overlay_entries, dict):
            raise ValueError("Unverified binding overlay")
        unresolved = load_refresh(config)
        if _overlay_snapshot(overlay) != overlay_before:
            raise ValueError("Binding overlay changed during observation")
    except (OSError, ValueError):
        overlay_entries = original
        overlay_before = None
        unresolved = original
    effective = config.visible_handoffs.bindings
    unverified = {
        name: "overlay_unverified"
        for name in original
        if name in unresolved or name in overlay_entries and effective.get(name) == original[name]
    }
    bindings = {
        name: binding.model_dump() for name, binding in effective.items() if name not in unverified
    }
    stale = stale_bindings(bindings, procs, live)
    result = {
        "status": "ok",
        "live_tabs": sorted(live),
        "orphan_agents": [
            {"pid": p.pid, "tty": p.tty, "agent": agent_name(p.command), "started": p.start}
            for p in orphans
        ],
        "background_agents_kept": sorted({agent_name(p.command) for p in background_agents(procs)}),
        "stale_bindings": stale,
        "unknown_bindings": unverified,
        "changed": False,
    }
    if not apply:
        return result
    binding_candidates = stale.keys() - overlay_entries.keys()
    protected = await _protected_tab_ttys(terminal) if orphans or binding_candidates else None
    removable = set()
    if protected is not None:
        raw_absent = {
            name: original[name].pane_id.rsplit(":", 1)[-1] for name in binding_candidates
        }
        raw_absent = {name: tty for name, tty in raw_absent.items() if tty not in protected}
        if raw_absent:
            try:
                fresh = read_processes()
            except (OSError, RuntimeError, subprocess.SubprocessError):
                pass  # Incomplete observations cannot authorize a TOML edit.
            else:
                pids, ttys = {p.pid for p in fresh}, {p.tty for p in fresh}
                removable = {
                    name
                    for name, tty in raw_absent.items()
                    if tty not in ttys
                    and {original[name].expected_pid, original[name].agent_pid}.isdisjoint(pids)
                }
    if removable:
        # Config and overlay comparisons are pre-write checks, not an atomic CAS.
        source = Path(config._source_path)
        previous = source.read_bytes()
        try:
            stable = _overlay_snapshot(overlay) == overlay_before
        except (OSError, ValueError):
            stable = False
        if stable and hashlib.sha256(previous).hexdigest() == config._source_sha256:
            saved = backup(source, "stale-bindings")
            source.write_text(strip_stale_bindings(previous.decode(), removable))
            try:
                load_config(str(source))
            except Exception as error:  # an invalid result is never kept
                shutil.copy2(saved, source)
                raise RuntimeError(
                    f"config invalid after cleanup, restored {saved.name}"
                ) from error
            result["config_backup"] = str(saved)
        else:
            removable.clear()
    result["skipped_binding_cleanup"] = sorted(stale.keys() - removable)
    for name in binding_candidates - removable:
        del stale[name]
        unverified[name] = "cleanup_observation_unverified"

    # Do any potentially long process waits after the configuration decision.
    terminating = []
    if orphans:
        if protected is not None:
            terminating = [process for process in orphans if process.tty not in protected]
        if terminating:
            result["terminated"] = terminate_orphans(terminating)
        untouched = {process.pid for process in orphans} - {process.pid for process in terminating}
        result["skipped_orphan_cleanup"] = sorted(untouched)
    result["changed"] = bool(terminating or removable)
    return result
