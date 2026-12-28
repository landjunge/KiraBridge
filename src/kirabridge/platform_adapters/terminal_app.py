"""Existing Terminal.app transport, independent of principal policy, queue and grants."""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import sys
import time
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.platform_adapters import reap_process
from kirabridge.platform_adapters.clipboard_lease import clipboard_lease
from kirabridge.platform_adapters.desktop import MacDesktop
from kirabridge.timing import timed, timed_async

DRAFT_KEYS = {"left": 123, "backspace": 51, "delete": 117}
MAX_PROCESS_CATALOG_BYTES = 1024 * 1024


def terminal_close_refusal(code, message, *, provider_error=None):
    """Record a confirmed refusal before Terminal.app received a close command."""
    evidence = {
        "side_effect_possible": False,
        "terminal_input_attempted": False,
        "automatic_retry": False,
    }
    if provider_error is not None:
        evidence["provider_error"] = provider_error
    return {
        "closed": False,
        "success": False,
        "value": {"error": {"code": code, "message": message}},
        "evidence": evidence,
    }


_PASTE_DIAG_INTS = (
    "before_field",
    "after_field",
    "expected",
    "common_prefix",
    "after_rows",
    "tail_delta",
)
_PASTE_DIAG_BOOLS = ("tail_changed", "marker")


def paste_observation(detail):
    """Content-free echo-check facts from a failed native paste, or None.

    Only the known integer/boolean keys survive; any text, extra key or malformed
    value drops the whole diagnostic. Never evidence of input, only of observation.
    """
    match = re.search(r"; diag=(\{[^{}\n]{1,512}\})", detail or "")
    if not match:
        return None
    try:
        value = json.loads(match.group(1))
    except ValueError:
        return None
    if not isinstance(value, dict) or set(value) != set(_PASTE_DIAG_INTS + _PASTE_DIAG_BOOLS):
        return None
    if any(type(value[key]) is not int or abs(value[key]) > 10**7 for key in _PASTE_DIAG_INTS):
        return None
    if any(type(value[key]) is not bool for key in _PASTE_DIAG_BOOLS):
        return None
    return {key: value[key] for key in (*_PASTE_DIAG_INTS, *_PASTE_DIAG_BOOLS)}


def _process_observation_timeout(phase):
    error = BridgeError(
        "session_observation_timeout", "Read-only terminal process observation timed out"
    )
    error.provider_error = {"phase": phase, "reason": "timeout"}
    return error


_INTERPRETERS = {"node", "python", "python3"}
# Anchored on the CLIs' own install roots; a project dir named grok does not qualify.
_WRAPPED_CLI = re.compile(
    r"/(?:\.local/(?:lib|share)|usr/local/lib)/(qwen|grok|opencode|gemini|copilot)(?:-code|-cli)?/"
)


def _process_name(comm):
    """Executable name; an interpreter launched from a CLI's own install dir is that CLI."""
    name = Path(comm).name
    name = {"qwen-code": "qwen", "gemini-cli": "gemini", "gh-copilot": "copilot"}.get(name, name)
    if name in _INTERPRETERS and (match := _WRAPPED_CLI.search(comm)):
        return match.group(1)
    return name


_PYTHON = re.compile(r"[Pp]ython[0-9.]*")
# KirOS is a Python console script: ps shows the interpreter, its argv names the script.
_KIROS_ARGS = re.compile(r"\S*/[Pp]ython[0-9.]*[ \t]+\S*/bin/kiros(?:[ \t].*)?")


_GEMINI_ARGS = re.compile(
    r"(?:\S*/)?node(?: --no-warnings=DEP0040)? +"
    r"(?:(?:/usr/local|/opt/homebrew)/(?:Cellar/gemini-cli/[\d.]+/(?:libexec/)?)?bin/gemini"
    r"|/\S*/node_modules/@google/gemini-cli/bundle/gemini\.js)(?: .*)?"
)


async def _kiros_pids(pids):
    return await _interpreter_pids(pids, _KIROS_ARGS)


def _gemini_launchers(rows):
    """Gemini 0.37 pauses stdin and relaunches the same entry point via Node.

    Only collapse the exact foreground wrapper pair. Independent CLI roots,
    multiple children and differing arguments must remain ambiguous.
    """
    by_tty = {}
    for pid, (_, _, _, tty, _) in rows.items():
        by_tty.setdefault(tty, []).append(pid)
    launchers = set()
    for tty, ids in by_tty.items():
        if len(ids) != 2 or not re.fullmatch(r"ttys[0-9]+", tty):
            continue
        for child in ids:
            parent, group, front, _, args = rows[child]
            if parent not in ids or parent == child or group != parent or front != parent:
                continue
            _, pgid, active, _, command = rows[parent]
            if pgid != parent or active != parent or not command.startswith("node "):
                continue
            binary, _, argv = args.partition(" ")
            if (
                binary.startswith("/")
                and binary.endswith("/node")
                and argv == command[5:]
                and _GEMINI_ARGS.fullmatch(command)
            ):
                launchers.add(parent)
    return launchers


async def _interpreter_pids(pids, pattern):
    """Match only the installed CLI entry point, never a project argument."""
    if not pids:
        return frozenset()
    child = None
    try:
        child = await asyncio.create_subprocess_exec(
            "/bin/ps",
            "-o",
            "pid=,ppid=,pgid=,tpgid=,tty=,args=" if pattern is _GEMINI_ARGS else "pid=,args=",
            "-p",
            ",".join(str(pid) for pid in sorted(pids)),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        async with asyncio.timeout(3):
            output, _ = await child.communicate()
    except (OSError, TimeoutError):
        return frozenset()
    finally:
        if child is not None:
            try:
                await reap_process(child, process_group=False)
            except BridgeError:
                pass
    found = set()
    gemini_rows = {}
    # Arguments are matched only; they are never stored or logged.
    for line in output[:1048576].decode("utf-8", errors="replace").splitlines():
        pid, _, args = line.strip().partition(" ")
        if pattern is _GEMINI_ARGS:
            fields = line.split(None, 5)
            if len(fields) != 6 or not all(v.isdigit() for v in fields[:3]):
                continue
            pid, parent, group, front, tty, args = fields
            if int(pid) in pids and pattern.fullmatch(args):
                gemini_rows[int(pid)] = (
                    int(parent),
                    int(group),
                    int(front) if front.isdigit() else -1,
                    tty,
                    args,
                )
        if pid.isdigit() and int(pid) in pids and pattern.fullmatch(args.strip()):
            found.add(int(pid))
    return frozenset(found - _gemini_launchers(gemini_rows))


def _process_catalog_invalid(reason):
    error = BridgeError(
        "session_observation_invalid", "Complete native process catalog unavailable"
    )
    error.provider_error = {"phase": "native_process_catalog", "reason": reason}
    return error


def _parse_process_catalog(output, returncode):
    if returncode != 0:
        raise _process_catalog_invalid("process_failed")
    try:
        lines = output.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        raise _process_catalog_invalid("invalid_encoding") from None
    processes, pids = [], set()
    for line in lines:
        if not line.strip():
            continue
        parts = line.split(None, 4)
        # macOS ps prints signed system UIDs (for example nobody as -2).
        # PID/PPID remain nonnegative; ownership comparisons keep the signed UID.
        if (
            len(parts) != 5
            or not re.fullmatch(r"-?[0-9]+", parts[0])
            or any(not re.fullmatch(r"[0-9]+", part) for part in parts[1:3])
        ):
            raise _process_catalog_invalid("malformed_row")
        pid = int(parts[1])
        if pid in pids:
            raise _process_catalog_invalid("duplicate_pid")
        pids.add(pid)
        processes.append(parts)
    if not processes:
        raise _process_catalog_invalid("empty_inventory")
    return processes


def annotate_views(sessions: list[dict]) -> list[dict]:
    """Mark several on-screen views of one TTY and PID without merging them."""
    counts: dict[str, int] = {}
    for row in sessions:
        key = f"{row.get('tty')}:{row.get('expected_pid')}"
        row["session_key"] = key
        row["view_id"] = row.get("window_id")
        counts[key] = counts.get(key, 0) + 1
    for row in sessions:
        row["view_count"] = counts[row["session_key"]]
        row["duplicate_view"] = row["view_count"] > 1
    return sessions


def attach_visual_windows(rows: list[dict]) -> list[dict]:
    """Group Terminal.app scripting objects that share one on-screen window.

    With system tabbing set to always, each tab is one scripting window and
    windows() is not the number of windows on screen. Tabs of one window share
    bounds. A scripting window that already contains several tabs stays one group.
    """
    groups: dict[tuple, list[dict]] = {}
    for row in rows:
        bounds = row.get("bounds") or {}
        if row.get("ended") is True:
            key = ("minimized", row.get("window_id"))  # kept apart, never counted or merged
        elif row.get("miniaturized") is True:
            # A window minimized to the Dock is not on screen: it must neither count as an
            # open window nor be merged with another window that has the same size.
            key = ("minimized", row.get("window_id"))
        elif row.get("script_tab_count", 1) > 1:
            key = ("script", row.get("window_id"))
        else:
            key = (
                "bounds",
                bounds.get("x"),
                bounds.get("y"),
                bounds.get("width"),
                bounds.get("height"),
            )
            if None in key:
                key = ("script", row.get("window_id"))
        groups.setdefault(key, []).append(row)
    ui_count = len([key for key in groups if key[0] != "minimized"])
    tty_count: dict[str, int] = {}
    for row in rows:
        if row.get("ended"):
            continue
        tty_count[row.get("tty") or ""] = tty_count.get(row.get("tty") or "", 0) + 1
    for members in groups.values():
        members.sort(
            key=lambda item: (
                item.get("index") or 0,
                item.get("tab_index_in_script_window") or 0,
                item.get("window_id") or 0,
            )
        )
        visual_id = min(item.get("window_id") or 0 for item in members)
        # Each scripting window reports its own tab as selected. The visible tab
        # is the frontmost scripting window, or the single selected tab when one
        # scripting window holds several tabs.
        if any(item.get("script_tab_count", 1) > 1 for item in members):
            # frontmost belongs to the window and is identical for every tab.
            fronts = [item for item in members if item.get("selected") is True]
        else:
            fronts = [item for item in members if item.get("frontmost") is True]
            if len(members) == 1 and not fronts:
                fronts = members
        for index, item in enumerate(members, start=1):
            item["visual_window_id"] = visual_id
            item["tab_index"] = index
            item["tab_count"] = len(members)
            item["ui_window_count"] = ui_count
            item["tab_selected"] = len(fronts) == 1 and item is fronts[0]
            item["identity_ambiguous"] = tty_count.get(item.get("tty") or "", 0) > 1
            item["selection_ambiguous"] = len(fronts) != 1
    return rows


class TerminalAppTransport:
    # One slow System Events check can take about a second when Terminal and
    # another agent are both busy. Eight attempts stay inside the mutation
    # budget; a two-second wall clock expired before those attempts finished.
    FOCUS_ATTEMPTS = 8
    FOCUS_POLL_DELAY = 0.25
    MUTATION_SCRIPT_TIMEOUT = 30
    READ_SCRIPT_TIMEOUT = 12
    PROCESS_CATALOG_TIMEOUT = 10

    def __init__(self, clipboard_lock, *, desktop=None, clipboard_owner=clipboard_lease):
        self.clipboard_lock = clipboard_lock
        self.desktop = desktop or MacDesktop()
        self.clipboard_owner = clipboard_owner
        self._catalog_lock = asyncio.Lock()
        self.last_catalog_incomplete = False
        self._handoff = ContextVar("terminal_handoff", default=None)

    @property
    def available(self):
        return sys.platform == "darwin"

    @timed_async("terminal_native")
    async def native(self, source, *, mutation=False):
        if sys.platform != "darwin":
            raise BridgeError("session_transport_unavailable", "Terminal.app requires macOS")
        guard = getattr(self, "platform_guard", None)
        if guard is not None:
            guard()
        await self.desktop.require_interactive()
        if not mutation:
            from kirabridge.platform_adapters.terminal_reader import reader_for

            if pair := reader_for(self, source):
                reader, command = pair
                return await reader.observe(command)
        child = await asyncio.create_subprocess_exec(
            "/usr/bin/osascript",
            "-l",
            "JavaScript",
            "-",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            async with asyncio.timeout(
                self.MUTATION_SCRIPT_TIMEOUT if mutation else self.READ_SCRIPT_TIMEOUT
            ):
                stdout, stderr = await child.communicate(source.encode("utf-8"))
            if child.returncode:
                detail = stderr.decode("utf-8", "replace")[:1024]
                code = (
                    "session_automation_denied"
                    if "1743" in detail or "assistive access" in detail
                    else "visible_target_changed"
                    if "Selected target identity changed" in detail
                    else "visible_focus_changed"
                    if "Selected terminal focus changed" in detail
                    else "clipboard_changed"
                    if "Selected terminal clipboard changed" in detail
                    else "visible_input_changed"
                    if "Selected terminal input changed" in detail
                    or "Codex turn no longer observed working" in detail
                    else "visible_input_not_empty"
                    if "Selected terminal has existing input" in detail
                    else "visible_paste_unconfirmed"
                    if "Paste not observed" in detail
                    else "session_busy"
                    if "Selected terminal is busy" in detail
                    else "session_transport_unavailable"
                )
                failure = BridgeError(code, detail or "Terminal.app automation failed")
                if code == "visible_paste_unconfirmed":
                    observation = paste_observation(detail)
                    if observation is not None:
                        failure.provider_error = {"paste_observation": observation}
                raise failure
            if len(stdout) > 1048576:
                raise BridgeError("output_limit", "Terminal.app response too large")
            return json.loads(stdout)
        except (TimeoutError, json.JSONDecodeError) as exc:
            if mutation:
                raise UncertainExecution(
                    "session_input_unknown", "Outcome unknown; do not resend"
                ) from None
            error = BridgeError(
                "session_transport_unavailable", "Terminal.app did not return valid data"
            )
            error.provider_error = {
                "phase": "native_terminal_read",
                "reason": "timeout" if isinstance(exc, TimeoutError) else "invalid_json",
            }
            raise error from None
        finally:
            was_cancelled = isinstance(sys.exc_info()[1], asyncio.CancelledError)
            try:
                await reap_process(child, process_group=False)
            except BridgeError:
                if was_cancelled:
                    raise asyncio.CancelledError from None
                if mutation:
                    raise UncertainExecution(
                        "session_input_unknown", "Worker cleanup unknown; do not resend"
                    ) from None
                raise BridgeError(
                    "session_transport_unavailable", "Terminal worker cleanup unconfirmed"
                ) from None

    async def window_inventory(self):
        """Unfiltered native window IDs, including windows without a usable shell PID."""
        return await self.native(
            'const app=Application("Terminal"), running=app.running(); '
            "JSON.stringify({running:running,windows:running ? app.windows().map(w=>({"
            "window_id:w.id(),ttys:w.tabs().map(t=>t.tty())})) : []});"
        )

    async def process_ids(self):
        """Observe all OS PIDs; an error or partial/empty list is never absence proof."""
        if not self.available:
            raise BridgeError("session_transport_unavailable", "Native PID evidence requires macOS")
        child = None
        try:
            child = await asyncio.create_subprocess_exec(
                "/bin/ps",
                "-axo",
                "pid=",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            async with asyncio.timeout(3):
                output, error = await child.communicate()
            lines = output.split()
            if child.returncode != 0 or error.strip() or not lines or len(output) > 1048576:
                raise BridgeError(
                    "visible_absence_unproven", "Complete OS PID inventory unavailable"
                )
            if any(not pid.isdigit() for pid in lines) or len(set(lines)) != len(lines):
                raise BridgeError("visible_absence_unproven", "Invalid OS PID inventory")
            return frozenset(int(pid) for pid in lines)
        except (OSError, TimeoutError):
            raise BridgeError("visible_absence_unproven", "OS PID observation failed") from None
        finally:
            if child is not None:
                try:
                    await reap_process(child, process_group=False)
                except BridgeError:
                    raise BridgeError(
                        "visible_absence_unproven", "PID observation cleanup unconfirmed"
                    ) from None

    async def _ps_catalog(self, target_tty=None):
        if target_tty is not None and not re.fullmatch(r"ttys[0-9]+", target_tty):
            raise BridgeError("invalid_arguments", "Invalid Terminal.app TTY")
        with timed("ps_catalog"):
            child = await asyncio.create_subprocess_exec(
                "/bin/ps",
                # Include all owners on terminals, without unrelated detached processes.
                *(("-t", target_tty, "-o") if target_tty else ("-ao",)),
                "uid=,pid=,ppid=,tty=,comm=",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            started = time.monotonic()
            output = bytearray()
            eof = False
            timeout_error = None
            try:
                async with asyncio.timeout(self.PROCESS_CATALOG_TIMEOUT):
                    # Allow one byte beyond the limit to distinguish exact size from overflow.
                    while chunk := await child.stdout.read(
                        min(65536, MAX_PROCESS_CATALOG_BYTES + 1 - len(output))
                    ):
                        output.extend(chunk)
                        if len(output) > MAX_PROCESS_CATALOG_BYTES:
                            raise _process_catalog_invalid("output_limit")
                    eof = True
                    await child.wait()
            except TimeoutError:
                timeout_error = _process_observation_timeout("native_process_catalog")
                timeout_error.provider_error.update(
                    stage="exit_wait" if eof else "stdout_read",
                    stdout_bytes=len(output),
                    stdout_eof=eof,
                    exit_status=child.returncode,
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                )
                raise timeout_error from None
            finally:
                cleanup_started = time.monotonic()
                try:
                    await reap_process(child, process_group=False)
                finally:
                    if timeout_error is not None:
                        timeout_error.provider_error["cleanup_ms"] = int(
                            (time.monotonic() - cleanup_started) * 1000
                        )
        return bytes(output), child.returncode

    @contextmanager
    def handoff_scope(self, pane_id, expected_pid):
        token = self._handoff.set((asyncio.current_task(), pane_id, expected_pid))
        try:
            yield
        finally:
            self._handoff.reset(token)

    @property
    def handoff_target(self):
        target = self._handoff.get()
        return target[1:] if target and target[0] is asyncio.current_task() else None

    @timed_async("terminal_catalog")
    async def catalog(self):
        if sys.platform != "darwin":
            return []
        if self.handoff_target:
            # Private selection. Never publish this subset as an inventory.
            return await self._native_catalog(self.handoff_target[0].rsplit(":", 1)[1])
        # Keep native scans in request order. Otherwise a later, faster scan
        # can supersede an in-flight selection before its rows are validated.
        # Each caller still gets a fresh snapshot, including after a mutation.
        async with self._catalog_lock:
            return await self._native_catalog()

    @staticmethod
    def catalog_source(target):
        return (
            "const targetTTY = "
            + json.dumps(target)
            + ";\n"
            + r"""const app = Application("Terminal");
    const windows = app.running() ? app.windows().map(w => {
     const tabs = w.tabs(), ttys = tabs.map(t => t.tty());
     // Only TTY uniqueness spans the desktop. Skip unrelated window metadata,
     // process state, titles and contents for a specific handoff.
     if (targetTTY && !ttys.includes(targetTTY)) return [];
     const id = w.id(), b = w.bounds();
     const index = w.index(), frontmost = w.frontmost(), miniaturized = w.miniaturized();
     return tabs.map((t, i) => ({
      window_id:id, index, frontmost, miniaturized,
      bounds:{x:b.x, y:b.y, width:b.width, height:b.height},
      script_tab_count:tabs.length, tab_index_in_script_window:i+1,
      tty:ttys[i], busy:t.busy(), selected:t.selected(),
      controlled_shell:(!targetTTY || ttys[i]===targetTTY)&&t.titleDisplaysCustomTitle()===true&&
       /^KiraBridge_ZLE_[0-9a-f]{48}$/.test(t.customTitle())
     }));
    }) : [];
    const rows = windows.flat();
    const ttyCounts = Object.create(null);
    for (const row of rows) {
     if (/^\/dev\/ttys[0-9]+$/.test(row.tty)) {
      ttyCounts[row.tty] = (ttyCounts[row.tty] || 0) + 1;
     }
    }
    // Tab references are positional. Check the window's ordered TTYs and
    // busy state around screen reads, and decline duplicate TTYs in one window.
    function sameTabs(windowRows) {
     if (!app.running()) return null;
     const matches = app.windows().filter(w => w.id() === windowRows[0].window_id);
     if (matches.length !== 1) return null;
     const tabs = matches[0].tabs();
     return tabs.length === windowRows.length && tabs.every((tab, i) =>
      tab.tty() === windowRows[i].tty && tab.busy() === windowRows[i].busy) ? tabs : null;
    }
    for (const windowRows of windows) {
     const shared = windowRows.filter(row => ttyCounts[row.tty] > 1 &&
      (!targetTTY || row.tty === targetTTY));
     if (!shared.length) continue;
     try {
      const tabs = sameTabs(windowRows);
      if (!tabs) continue;
      const exits = shared.map(row => {
       if (windowRows.filter(other => other.tty === row.tty).length !== 1) return null;
       const contents = tabs[row.tab_index_in_script_window - 1].contents();
       if (typeof contents !== 'string') return null;
       const tail = contents.replace(/\s+$/, '').split('\n').pop();
       const ended = /^\[(Prozess beendet|Process completed)\]$/.test(tail);
       return ended && row.busy ? null : ended;
      });
      if (sameTabs(windowRows)) shared.forEach((row, i) => {row.ended = exits[i];});
     } catch (_) {
      // Without a stable screen observation the shared TTY remains unverified.
     }
    }
    JSON.stringify(rows);"""
        )

    async def _native_catalog(self, target_tty=None):
        # The process list is independent of the Terminal.app window/tab query below;
        # run both concurrently instead of paying their latency one after the other.
        ps_task = asyncio.create_task(
            self._ps_catalog(target_tty) if target_tty is not None else self._ps_catalog()
        )
        try:
            if target_tty is not None:
                # A delayed process read must not leave us with an old window snapshot.
                output, status = await ps_task
                if status == 1 and not output:
                    try:
                        os.stat("/dev/" + target_tty)
                    except FileNotFoundError:
                        raise BridgeError(
                            "session_selection_changed", "Selected terminal no longer exists"
                        ) from None
                    except OSError:
                        pass  # Preserve process failure when absence is unproven.
                if status != 0:
                    raise _process_catalog_invalid("process_failed")
            target = "/dev/" + target_tty if target_tty is not None else None
            rows = await self.native(self.catalog_source(target))
            if not isinstance(rows, list) or any(
                not isinstance(row, dict)
                or type(row.get("window_id")) is not int
                or row["window_id"] <= 0
                or not isinstance(row.get("tty"), str)
                or type(row.get("busy")) is not bool
                for row in rows
            ):
                failure = BridgeError(
                    "session_observation_invalid", "Invalid native Terminal.app tab catalog"
                )
                failure.provider_error = {
                    "phase": "native_window_catalog",
                    "reason": "invalid_rows",
                }
                raise failure
            tty_counts = Counter(
                row["tty"] for row in rows if re.fullmatch(r"/dev/ttys[0-9]+", row["tty"])
            )
            omitted = target is None and len(rows) > 100
            for row in rows:
                proof = row.pop("ended", None)
                if target is not None and row["tty"] != target:
                    continue
                if tty_counts[row["tty"]] > 1:
                    if type(proof) is not bool:
                        omitted = True
                    elif proof:
                        row["ended"] = True
            rows = attach_visual_windows(rows)
            if target is not None:
                rows = [row for row in rows if row["tty"] == target]
                omitted |= len(rows) > 100
            output, ps_returncode = await ps_task
        except BaseException:
            ps_task.cancel()
            try:
                await ps_task
            except BaseException:
                pass
            raise
        processes = _parse_process_catalog(output, ps_returncode)
        processes_by_tty = {}
        for owner, pid, parent, tty, comm in processes:
            processes_by_tty.setdefault(tty, []).append((int(owner), int(pid), int(parent), comm))
        uid = os.getuid()
        gemini = await _interpreter_pids(
            {
                int(pid)
                for owner, pid, _, tty, comm in processes
                if int(owner) == uid
                and re.fullmatch(r"ttys[0-9]+", tty)
                and _process_name(comm) == "node"
            },
            _GEMINI_ARGS,
        )
        kiros = await _kiros_pids(
            {
                int(pid)
                for owner, pid, _, tty, comm in processes
                if int(owner) == uid
                and re.fullmatch(r"ttys[0-9]+", tty)
                and _PYTHON.fullmatch(Path(comm).name)
            }
        )
        sessions = []
        for row in rows[:100]:
            tty = Path(row["tty"]).name
            if not re.fullmatch(r"ttys[0-9]+", tty) or row.get("ended"):
                continue
            all_members = processes_by_tty.get(tty, [])
            members = [(p, parent) for owner, p, parent, _ in all_members if owner == uid]
            all_pids = {p for _, p, _, _ in all_members}
            legacy_roots = [
                p
                for owner, p, parent, comm in all_members
                if owner == 0 and parent not in all_pids and Path(comm).name == "login"
            ]
            pids = {p for p, _ in members}
            roots = [p for p, parent in members if parent not in pids]
            if not members:
                # No user process on this tty: the shell ended (Terminal.app keeps the window
                # open) or the login is still starting. Nothing can be typed into it yet, and
                # it is not ambiguous, so it must not mark the whole catalog incomplete.
                # Foreign processes on the same tty are different: the window exists but
                # cannot be represented as one of ours, so the catalog stays incomplete.
                omitted = omitted or bool(all_members)
                continue
            if len(roots) > 1:
                # A background job handed over to launchd (ppid 1: nohup, ssh -f, (cmd &)) is
                # not a second shell. The shell root is the login process Terminal.app started,
                # or else the one root whose parent is another process on this tty.
                names = {p: Path(comm).name.lstrip("-") for _, p, _, comm in all_members}
                logins = [p for p in roots if names.get(p) == "login"]
                attached = [p for p, parent in members if p in roots and parent in all_pids]
                for chosen in (logins, attached):
                    if len(chosen) == 1:
                        roots = chosen
                        break
            if len(roots) != 1:
                omitted = True
                continue
            if len(legacy_roots) == 1:
                parents = {p: parent for _, p, parent, _ in all_members}
                ancestor, seen = roots[0], set()
                while ancestor in parents and ancestor not in seen and ancestor != legacy_roots[0]:
                    seen.add(ancestor)
                    ancestor = parents[ancestor]
                if ancestor != legacy_roots[0]:
                    legacy_roots = []
            sessions.append(
                {
                    "pane_id": f"terminal:{int(row['window_id'])}:{tty}",
                    "window_id": int(row["window_id"]),
                    "visual_window_id": row.get("visual_window_id"),
                    "tab_index": row.get("tab_index"),
                    "tab_count": row.get("tab_count"),
                    "tab_selected": row.get("tab_selected"),
                    "miniaturized": bool(row.get("miniaturized")),
                    "ui_window_count": row.get("ui_window_count"),
                    "identity_ambiguous": bool(row.get("identity_ambiguous")),
                    "selection_ambiguous": bool(row.get("selection_ambiguous")),
                    "expected_pid": roots[0],
                    **({"legacy_expected_pid": legacy_roots[0]} if len(legacy_roots) == 1 else {}),
                    "process_owner_verified": True,
                    "tty": row["tty"],
                    "transport": "terminal_app",
                    "busy": row["busy"],
                    "controlled_shell": row.get("controlled_shell") is True,
                    "agent_identity_verified": False,
                    "processes": [
                        {
                            "pid": p,
                            "ppid": parent,
                            "name": "kiros"
                            if p in kiros
                            else "gemini"
                            if p in gemini
                            else _process_name(comm),
                            "image": comm,
                        }
                        for owner, p, parent, comm in all_members
                        if owner == uid
                    ],
                }
            )
        if target is None:
            self.last_catalog_incomplete = omitted
        elif omitted:
            raise BridgeError("session_catalog_incomplete", "Target TTY cannot be verified")
        return sessions

    @staticmethod
    def native_target(pane_id):
        _, window, tty = pane_id.split(":")
        return f"""const app = Application("Terminal");
    if (!app.running()) throw Error("Selected Terminal.app is not running");
    const wins = app.windows().filter(w => w.id() === {int(window)});
    if (wins.length !== 1) throw Error("Selected window no longer exists");
    const targetWindow = app.windows.byId({int(window)});
    const tabs = targetWindow.tabs().filter(t => t.tty() === {json.dumps("/dev/" + tty)});
    if (tabs.length !== 1) throw Error("Selected tab no longer exists");
    const tab = tabs[0];"""

    @staticmethod
    def native_write_inventory(pane_id):
        """Check all views before the final process and buffer observations."""
        _, window, tty = pane_id.split(":")
        return (
            TerminalAppTransport.ended_creation_tabs_source()
            + f"""
    const writeTTY={json.dumps("/dev/" + tty)};
    try {{
     endedCreationTabs(app.windows().filter(w=>w.id()!=={int(window)}),writeTTY);
     if(targetWindow.id()!=={int(window)} ||
        targetWindow.tabs().filter(t=>t.tty()===writeTTY).length!==1 ||
        tab.tty()!==writeTTY) throw Error();
    }} catch (_) {{ throw Error("Selected target identity changed"); }}
"""
        )

    @staticmethod
    def native_keyboard_guard():
        return """
    // System Events resolves AXFocusedUIElement by a positional object path.
    // A repaint can invalidate it between value() and role(). Keep the AX
    // element itself, and require its window to be the current key window.
    {
     ObjC.bindFunction("AXUIElementCreateApplication",["void *",["int"]]);
     ObjC.bindFunction("CFEqual",["bool",["void *","void *"]]);
     ObjC.bindFunction("AXUIElementCopyAttributeValue",["int",["void *","id","void **"]]);
     const running=$.NSClassFromString("NSRunningApplication");
     const apps=running.runningApplicationsWithBundleIdentifier(
        "com.apple.Terminal");
     if(Number(apps.count)!==1) throw Error("Selected terminal focus changed: ambiguous Terminal");
     const owner=$.AXUIElementCreateApplication(apps.objectAtIndex(0).processIdentifier);
     const attribute=(element,name)=>{
      const out=Ref();
      const code=$.AXUIElementCopyAttributeValue(element,$(name),out);
      if(code!==0) throw Error("Selected terminal focus changed: "+name+" AX error "+code);
      return out[0];
     };
     const value=(element,name)=>ObjC.unwrap(ObjC.castRefToObject(attribute(element,name)));
     const field=attribute(owner,"AXFocusedUIElement");
     if(value(field,"AXRole")!=="AXTextArea" || !value(owner,"AXFrontmost") ||
        !$.CFEqual(attribute(owner,"AXFocusedWindow"),attribute(field,"AXWindow")) ||
        !$.CFEqual(field,attribute(owner,"AXFocusedUIElement")))
      throw Error("Selected terminal focus changed: keyboard target is not the terminal");
    }
"""

    @staticmethod
    def native_focus_check(pane_id):
        window, tty = pane_id.split(":")[1:]
        return f"""
    function checkFocus(settle=false) {{
     const current=app.windows(),
      frontmost=Application("System Events").processes.byName("Terminal").frontmost();
     const windowID=current.length ? current[0].id() : null;
     const currentTTY=current.length ? current[0].selectedTab().tty() : null;
     // JXA tab references are positional. Reordering can change the referenced
     // tab while the selected TTY stays the same.
     const exact=windowID==={int(window)} && currentTTY==={json.dumps("/dev/" + tty)}
        && tab.tty()===currentTTY;
     if(settle && exact && frontmost===false) {{ delay(0.25); return checkFocus(); }}
     if(!frontmost || !exact)
      throw Error("Selected terminal focus changed; do not repeat input " + JSON.stringify({{
       frontmost:frontmost, window_id:windowID, tty:currentTTY,
       expected_window:{int(window)}, expected_tty:{json.dumps("/dev/" + tty)}
      }}));
    }}
"""

    def native_focus(self, pane_id, *, include_surface=False, activate_shell=False):
        window, tty = pane_id.split(":")[1:]
        attempts = int(TerminalAppTransport.FOCUS_ATTEMPTS)
        last_attempt = attempts - 1
        # Shell dispatch proves a fresh post-activation prompt. Window creation
        # must never restore a minimized anchor. Only reuse focus for existing targets.
        activation = (
            "tab.selected=true; app.activate(); w.frontmost=true; delay(0.15);"
            if activate_shell
            else f"""
    const front=app.windows()[0];
    const minimized=typeof w.miniaturized==="function" && w.miniaturized();
    if(!front || front.id()!=={int(window)} ||
       front.selectedTab().tty()!=={json.dumps("/dev/" + tty)} ||
       !se.processes.byName("Terminal").frontmost() || minimized) {{
     if(minimized) w.miniaturized=false;
     tab.selected=true; app.activate(); w.frontmost=true; delay(0.15);
    }}
"""
        )
        source = (
            self.native_target(pane_id)
            + f"""
    const w=targetWindow;
    const se=Application("System Events");
    {activation}
    // Activation/index alone can restore another key window on macOS. Resolve the
    // exact Window menu entry; duplicate/changing titles never select a substitute.
    const currentWindows=app.windows();
    if(!currentWindows.length || currentWindows[0].id()!=={int(window)} ||
       currentWindows[0].selectedTab().tty()!=={json.dumps("/dev/" + tty)}) {{
     const title=w.name();
     if(app.windows().filter(v=>v.name()===title).length!==1)
      throw Error("Selected terminal focus changed: ambiguous window title");
     const windowMenus=se.processes.byName("Terminal").menuBars()[0].menuBarItems()
      .filter(m=>["Window","Fenster"].includes(m.name()));
     if(windowMenus.length!==1)
      throw Error("Selected terminal focus changed: Window menu unavailable");
     const menu=windowMenus[0].menus()[0], names=menu.menuItems.name();
     if(names.filter(name=>name===title).length!==1 || w.name()!==title)
      throw Error("Selected terminal focus changed: window menu target is not unique/current");
     const item=menu.menuItems.byName(title);
     if(!item.enabled()) throw Error("Selected terminal focus changed: window entry disabled");
     item.click(); delay(0.15);
    }}
"""
            + TerminalAppTransport.native_focus_check(pane_id)
            + f"""
    // Window activation is asynchronous. Acquire once, with a fixed number of
    // attempts, so a slow accessibility check cannot consume the whole wait
    // before Terminal is front. Later pre-input checks stay immediate.
    for (let focusAttempt=0; focusAttempt<{attempts}; focusAttempt++) {{
     try {{ checkFocus(); break; }}
     catch(error) {{
      if(focusAttempt==={last_attempt}) throw error;
      delay({TerminalAppTransport.FOCUS_POLL_DELAY});
     }}
    }}"""
        )
        if include_surface:
            source += """
    const focusedWindow=app.windows()[0], focusedBounds=focusedWindow.bounds(),
     terminalOwner=se.processes.byName('Terminal');
    checkFocus();
    if(tab.busy()) throw Error('Selected terminal is busy');
    JSON.stringify({screen:Array.from(tab.history().slice(-131072)).slice(-65536).join(''),
     surface:{window_id:focusedWindow.id(),tty:focusedWindow.selectedTab().tty(),
      owner_pid:terminalOwner.unixId(),title:focusedWindow.name(),
      bounds:{x:focusedBounds.x,y:focusedBounds.y,
       width:focusedBounds.width,height:focusedBounds.height}}});
"""
        return source

    @staticmethod
    def native_window_surface_guard(binding):
        bounds = binding["bounds"]
        return (
            "\nconst provenBounds=targetWindow.bounds(), provenValues=[provenBounds.x,"
            "provenBounds.y,provenBounds.width,provenBounds.height];"
            "if(!provenValues.every(v=>typeof v==='number'&&Number.isFinite(v))"
            "||targetWindow.id()!=="
            + str(binding["terminal_window_id"])
            + "||tab.tty()!=="
            + json.dumps(binding["tty"])
            + "||Math.abs(provenBounds.x-"
            + repr(bounds["x"])
            + ")>1||Math.abs(provenBounds.y-"
            + repr(bounds["y"])
            + ")>1||Math.abs(provenBounds.width-"
            + repr(bounds["width"])
            + ")>1||Math.abs(provenBounds.height-"
            + repr(bounds["height"])
            + ")>1)throw Error('Physical Terminal window changed');"
        )

    async def prove_existing_target(self, row, surface, *, principal):
        from kirabridge.platform_adapters.macos.terminal_window import TerminalWindowProof

        return await TerminalWindowProof(
            self, getattr(self, "system_transport", None), principal
        ).prove_existing_target(row, surface)

    async def focus_and_prove_existing_target(
        self,
        row,
        *,
        principal,
        identity_guard=None,
        expected_screen=None,
        shell_snapshot=None,
        verify_shell=True,
    ):
        target = self.native_target(row["pane_id"])
        surface = await self.native(
            target
            + self.native_identity_guard(identity_guard)
            + (self.native_shell_guard(shell_snapshot) if shell_snapshot is not None else "")
            + self.native_screen_guard(expected_screen)
            + self.native_focus(row["pane_id"], include_surface=True)[len(target) :],
            mutation=True,
        )
        if (
            not isinstance(surface, dict)
            or not isinstance(surface.get("screen"), str)
            or not isinstance(surface.get("surface"), dict)
        ):
            raise BridgeError(
                "visible_window_unconfirmed", "Focused Terminal window evidence is incomplete"
            )
        # The focus step can change what is in the input; check the screen read
        # AFTER focus for every shell target, not only when a pre-focus screen
        # was supplied. Agent composers use their own composer checks.
        if verify_shell:
            await self.verify_shell_readiness(row, surface["screen"])
            if expected_screen is not None and surface["screen"] != expected_screen:
                raise BridgeError("visible_input_changed", "Shell changed while focusing")
        return await self.prove_existing_target(row, surface["surface"], principal=principal)

    async def verify_shell_readiness(self, row, screen=None):
        """Use ZLE proof for KiraBridge-owned shells, text parsing for other shells."""
        if row.get("controlled_shell") is True:
            readiness = getattr(self, "zle_readiness", None)
            if readiness is None:
                raise BridgeError(
                    "zle_session_stale", "Controlled shell ZLE channel is unavailable"
                )
            await readiness.probe(row)
            return True
        if screen is not None:
            from kirabridge.platform_adapters.shell_prompt import empty_shell_prompt

            if not empty_shell_prompt(screen):
                raise BridgeError(
                    "visible_input_not_empty",
                    "Cannot verify an empty shell prompt; existing or ambiguous input is preserved",
                )
        return True

    @staticmethod
    def native_identity_guard(identities):
        if not identities:
            return ""
        source = (
            "\nconst identityHost=Application.currentApplication(); "
            "identityHost.includeStandardAdditions=true;"
        )
        source += "\nfunction checkTargetIdentity(){"
        for pid, expected in identities.items():
            command = (
                f"/usr/bin/env LC_ALL=C /bin/ps -p {int(pid)} -o uid=,tty=,lstart=,ppid=,comm="
            )
            source += (
                "\n{let observedIdentity; try {observedIdentity=identityHost.doShellScript("
                + json.dumps(command)
                + ").trim().replace(/\\s+/g,' ');} catch(error) {"
                + "throw Error('Selected target identity changed');}"
                + "if(observedIdentity!=="
                + json.dumps(expected)
                + ") throw Error('Selected target identity changed');}"
            )
        return source + "\n}\ncheckTargetIdentity();"

    @staticmethod
    def native_input_tail(limit):
        """Read the current buffer tail, independently of the scroll viewport.

        Terminal's scripting dictionary defines ``contents`` as the currently
        visible viewport and ``history`` as the entire scrolling buffer. A
        scrolled viewport can contain old output while the current input lies
        at the buffer's end. Use one source for observation and native guards;
        never fall back to a different representation after a failed check.
        Bound both the intermediate UTF-16 slice and final Unicode-point tail.
        """
        return f"Array.from(tab.history().slice(-{2 * limit})).slice(-{limit}).join('')"

    @staticmethod
    def native_screen_guard(expected_screen, *, composer_only=False):
        if expected_screen is None:
            return ""
        if composer_only == "kiros":
            # The REPL owns only the final line. A previous TUI's modal
            # text can still be in scrollback. Pin the entire observed tail
            # rather than parsing those old controls as a live dialog.
            from kirabridge.cli_adapters._legacy_readiness import composer_field

            if composer_field("kiros", expected_screen) is None:
                raise BridgeError("visible_target_unknown", "No current KirOS prompt")
            composer_only = False
        if isinstance(composer_only, str):
            from kirabridge.cli_adapters.rendering import native_composer_guard

            return native_composer_guard(
                composer_only, expected_screen, TerminalAppTransport.native_input_tail(65536)
            )
        if composer_only:
            # The turn output may grow; freeze the exact final composer and footer.
            from kirabridge.cli_adapters._legacy_readiness import (
                codex_model_footer,
                input_view,
                streaming_footer,
            )

            expected = input_view("codex", expected_screen)
            if not expected:
                raise BridgeError("visible_target_unknown", "No current Codex composer")
            rows = expected.rstrip("\n").splitlines()
            # Exact composer equality below pins the live status even when
            # streamed output has replaced the progress line above the input.
            pinned = streaming_footer(rows[1:]) or (
                len(rows) >= 4
                and not rows[-3].strip()
                and codex_model_footer(rows[-2].strip())
                and bool(
                    re.fullmatch(
                        r"  tab to queue message(?: +Goal stalled \(/goal resume\))?", rows[-1]
                    )
                )
            )
            return (
                "\n{ const frame="
                + TerminalAppTransport.native_input_tail(65536)
                + r";const prompts=Array.from(frame.matchAll(/^[ \t]*[›»][^\n]*/gm));"
                + "if(!prompts.length || frame.slice(prompts[prompts.length-1].index)!=="
                + json.dumps(expected)
                + ") throw Error('Selected terminal input changed');"
                + r"const start=prompts[prompts.length-1].index;"
                + r"const pre=frame.slice(0,start).trimEnd().split(/\n[ \t]*\n/).pop();"
                + r"if(/^[ \t]*(?:Approval required|Would you like to run the following command\?|"
                + r"Would you like to make the following edits\?|"
                + r"Do you want to allow this action\?)"
                + r"[ \t]*$/m.test(pre.trim()))"
                + " throw Error('Codex permission dialog is not a message composer');"
                + "if(!"
                + json.dumps(pinned)
                + " && "
                + r"!/^[ \t]*»/.test(frame.slice(start)) && "
                + r"!/^[ \t]*[•◦]\s+[^\n]*\([^\n]*esc to interrupt/m.test(pre))"
                + " throw Error('Codex turn no longer observed working'); }"
            )
        # Freeze the current input and adjacent footer using the same source as
        # read(), rather than comparing that observation against a stale viewport.
        return (
            "\nif("
            + TerminalAppTransport.native_input_tail(8192)
            + "!=="
            + json.dumps(expected_screen[-8192:])
            + ") throw Error('Selected terminal input changed');"
        )

    @staticmethod
    def native_paste_observation(text, *, target=None):
        # A historical suffix or empty trailing line is not a new paste observation.
        last = next((line for line in reversed(text.splitlines()) if line.strip()), "").rstrip()
        # This is only the fresh-echo check. Codex's caller separately verifies
        # the WHOLE current widget and pinned footer before Return. Use complete
        # forward-rendered payloads, never a word from old output or chrome.
        from kirabridge.cli_adapters import adapter_for

        specification = adapter_for(target).paste_source(text)
        if specification is not None:
            return specification

        return (
            "\nfunction observedPaste(before, after) {"
            "const a=Array.from(before), b=Array.from(after); "
            "let first=0, endA=a.length, endB=b.length;"
            "while(first<endA && first<endB && a[first]===b[first]) first++;"
            "while(endA>first && endB>first && a[endA-1]===b[endB-1]) {endA--;endB--;}"
            "const changed=b.slice(first,endB).join('');"
            + "return ("
            + json.dumps(bool(last))
            + " && changed.includes("
            + json.dumps(last)
            + ")) || changed.includes("
            + json.dumps(f"[Pasted Content {len(text)} chars]")
            + ");}\n"
        )

    @staticmethod
    def validate_shell_paste_text(text):
        import unicodedata

        if not text or any(
            unicodedata.category(char) == "Cc" or char in "\u2028\u2029" for char in text
        ):
            raise BridgeError(
                "invalid_arguments", "Plain shell paste requires single-line text without controls"
            )

    async def shell_process_snapshot(self, tty):
        if not re.fullmatch(r"/dev/ttys[0-9]+", tty):
            raise BridgeError("visible_target_changed", "Invalid selected shell TTY")
        command = [
            "/bin/ps",
            "-t",
            tty.removeprefix("/dev/"),
            "-o",
            "uid=,pid=,ppid=,tty=,lstart=,comm=",
        ]
        child = await asyncio.create_subprocess_exec(
            *command,
            env={**os.environ, "LC_ALL": "C"},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            async with asyncio.timeout(3):
                raw, error = await child.communicate()
            if child.returncode or error.strip() or not raw.strip() or len(raw) > 262144:
                raise BridgeError(
                    "visible_target_changed", "Complete selected TTY processes unavailable"
                )
            return {
                "command": command,
                "rows": sorted(
                    " ".join(line.split())
                    for line in raw.decode("utf-8").splitlines()
                    if line.strip()
                ),
            }
        except TimeoutError:
            raise _process_observation_timeout("native_shell_snapshot") from None
        finally:
            await reap_process(child, process_group=False)

    async def prepare_shell_paste(self, row):
        if row.get("busy", True) or not row.get("processes"):
            raise BridgeError("session_busy", "Selected shell must be positively idle")
        snapshot = await self.shell_process_snapshot(row["tty"])
        records = {}
        for line in snapshot["rows"]:
            parts = line.split(None, 9)
            if len(parts) != 10 or not all(value.isdigit() for value in parts[:3]):
                raise BridgeError("visible_target_changed", "Incomplete selected TTY identity")
            uid, pid, parent = map(int, parts[:3])
            if pid in records or parts[3] != Path(row["tty"]).name:
                raise BridgeError("visible_target_changed", "Ambiguous selected TTY identity")
            records[pid] = (
                uid,
                parent,
                parts[9],
                " ".join([parts[0], parts[3], *parts[4:9], parts[2], parts[9]]),
            )
        own = {pid: data for pid, data in records.items() if data[0] == os.getuid()}
        observed = {process["pid"]: process for process in row["processes"]}
        if set(own) != set(observed) or row["expected_pid"] not in own:
            raise BridgeError("visible_target_changed", "Selected process set changed")
        for pid, (_, parent, image, _) in own.items():
            process = observed[pid]
            if (
                Path(image).name.lstrip("-") not in {"zsh", "bash", "sh"}
                or process["ppid"] != parent
                or process["image"] != image
            ):
                raise BridgeError("visible_target_changed", "Selected shell image/parent changed")
        foreign = set(records) - set(own)
        boundary = own[row["expected_pid"]][1]
        if foreign and (
            foreign != {boundary}
            or records[boundary][0] != 0
            or Path(records[boundary][2]).name.lstrip("-") != "login"
        ):
            raise BridgeError("session_busy", "Other processes exist on selected TTY")
        screen = await self.read(row["pane_id"])
        await self.verify_shell_readiness(row, screen)
        return {
            "identities": {pid: data[3] for pid, data in records.items()},
            "screen": screen,
            "snapshot": snapshot,
        }

    @staticmethod
    def native_shell_guard(snapshot):
        import shlex

        command = "/usr/bin/env LC_ALL=C " + shlex.join(snapshot["command"])
        return (
            "\nconst shellRows=identityHost.doShellScript("
            + json.dumps(command)
            + ").replace(/\\r\\n?/g,'\\n').trim().split(/\\n/).filter(s=>s.trim())"
            + ".map(s=>s.trim().replace(/\\s+/g,' ')).sort();"
            + "if(JSON.stringify(shellRows)!=="
            + json.dumps(json.dumps(snapshot["rows"], separators=(",", ":")))
            + ")throw Error('Selected target identity changed');"
            + "if(tab.busy())throw Error('Selected terminal is busy');"
        )

    async def input_columns(self, pane_id, *, identity_guard, expected_screen, composer_only=False):
        value = await self.native(
            self.native_target(pane_id)
            + self.native_identity_guard(identity_guard)
            + self.native_screen_guard(expected_screen, composer_only=composer_only)
            + "\nJSON.stringify({columns:tab.numberOfColumns()});"
        )
        columns = value.get("columns")
        return columns if type(columns) is int and 20 <= columns <= 4096 else None

    async def insert(
        self,
        pane_id,
        text,
        *,
        identity_guard=None,
        expected_screen=None,
        shell_snapshot=None,
        agent_target=None,
        composer_only=False,
        capture_echo=False,
        require_physical_visibility=False,
        principal="local",
        before_transport=None,
    ):
        surface_binding = None
        if require_physical_visibility:
            surface_binding = await self.focus_and_prove_existing_target(
                {"pane_id": pane_id, "tty": "/dev/" + pane_id.rsplit(":", 1)[1]},
                principal=principal,
                identity_guard=identity_guard,
                expected_screen=expected_screen,
                shell_snapshot=shell_snapshot,
                verify_shell=agent_target is None,
            )
            if before_transport is not None:
                await before_transport()
        async with self.clipboard_lock:
            # The independent memory-only owner survives a killed/cancelled GUI
            # worker. native() reaps that worker before the lease requests restore.
            async with self.clipboard_owner(text) as lease:
                from kirabridge.cli_adapters.rendering import native_paste_source

                focus_prefix = (
                    self.native_target(pane_id)
                    + '\nconst se=Application("System Events");'
                    + self.native_focus_check(pane_id)
                    if surface_binding is not None
                    else self.native_focus(pane_id)
                )
                from kirabridge.cli_adapters.claude_clipped import CLIPPED_SOURCE

                allow_clipped = composer_only == "claude"
                return await self.native(
                    focus_prefix
                    + self.native_write_inventory(pane_id)
                    + self.native_identity_guard(identity_guard)
                    + (
                        native_paste_source(composer_only, expected_screen, text)
                        if isinstance(composer_only, str)
                        else self.native_paste_observation(text, target=agent_target)
                    )
                    + (CLIPPED_SOURCE if allow_clipped else "")
                    + f"""
        ObjC.import("AppKit");
        function checkClipboard() {{
         if(Number($.NSPasteboard.generalPasteboard.changeCount)!=={int(lease.generation)})
          throw Error("Selected terminal clipboard changed; do not repeat input");
        }}
        checkClipboard(); checkFocus();
        const editItem=se.processes.byName("Terminal").menuBars()[0].menuBarItems()[3];
        // Validate the menu, then close tracking BEFORE Terminal Apple events.
        // AXPress targets this exact Paste item without leaving a menu open.
        editItem.click();
        const edit=editItem.menus()[0]; let paste;
        try {{
         paste=edit.menuItems()[6];
         if(!["Einsetzen","Paste"].includes(paste.name()))
          throw Error("Literal Paste menu action unavailable");
         if(!paste.enabled()) throw Error("Literal Paste action is disabled; no paste sent");
         if(!paste.actions.name().includes("AXPress"))
          throw Error("Literal Paste action is unavailable; no paste sent");
        }} finally {{ edit.actions.byName("AXCancel").perform(); }}
        if(typeof checkTargetIdentity === 'function') checkTargetIdentity();
"""
                    + (
                        self.native_shell_guard(shell_snapshot)
                        if shell_snapshot is not None
                        else ""
                    )
                    + "\ncheckFocus(); checkClipboard();"
                    + self.native_screen_guard(expected_screen, composer_only=composer_only)
                    + (
                        self.native_window_surface_guard(surface_binding)
                        if surface_binding is not None
                        else ""
                    )
                    + """
        const beforePaste="""
                    + self.native_input_tail(65536)
                    + """;
        checkFocus();
"""
                    + self.native_keyboard_guard()
                    + """
        checkClipboard(); checkFocus();
        paste.actions.byName("AXPress").perform();
        let echoed=false, clipped=false, screen, columns;
        const echoDeadline=Date.now()+12000;
        while(Date.now()<echoDeadline) {
         delay(0.025); checkFocus();
         columns=Number(tab.numberOfColumns());
         screen="""
                    + self.native_input_tail(65536)
                    + """;
         if(observedPaste(beforePaste,screen,columns)) { echoed=true; break; }
        """
                    + (
                        "if(clippedTailCandidate("
                        + self.native_input_tail(65536)
                        + ","
                        + json.dumps(text)
                        + ")){clipped=true;break;}"
                        if allow_clipped
                        else ""
                    )
                    + """
        }
        if(!echoed&&!clipped) throw Error("Paste not observed; no Return sent"
          +(typeof __pasteDiag!=='undefined'&&__pasteDiag
            ?"; diag="+JSON.stringify(__pasteDiag):""));
        const receipt={paste_event_sent:true,return_sent:false,clipped_candidate:clipped};
        """
                    + (
                        "checkFocus(); checkTargetIdentity();"
                        "if(columns===Number(tab.numberOfColumns()) && Number.isInteger(columns)"
                        " && columns>=20 && columns<=4096) receipt.echo={columns,screen};"
                        if capture_echo and identity_guard
                        else ""
                    )
                    + "JSON.stringify(receipt);",
                    mutation=True,
                )

    async def front_tab(self):
        return await self.native(
            """const app=Application("Terminal");
            if(!app.running() || !app.windows().length) JSON.stringify({window_id:null,tty:null});
            else {
             const w=app.windows()[0];
             JSON.stringify({window_id:w.id(), tty:w.selectedTab().tty(), frontmost:w.frontmost()});
            }"""
        )

    async def focus(self, pane_id):
        return await self.native(
            self.native_focus(pane_id) + "\ncheckFocus(); JSON.stringify({focused:true});",
            mutation=True,
        )

    async def prepare_idle_close(self, row, *, principal):
        """Acquire exact focus with no close, then re-prove the idle shell."""
        before = await self.prepare_shell_paste(row)
        # Terminal reports every scripting window as non-frontmost while a
        # different app is active. Prove the exact selected physical surface
        # rather than treating that foreground ambiguity as a duplicate TTY.
        surface = await self.focus_and_prove_existing_target(
            row,
            principal=principal,
            identity_guard=before["identities"],
            shell_snapshot=before["snapshot"],
        )
        # Selection may reflow history. Require a fresh empty prompt after
        # focus, and the same process set and birth identities as before.
        proof = await self.prepare_shell_paste(row)
        if any(proof[key] != before[key] for key in ("identities", "snapshot")):
            raise BridgeError("visible_target_changed", "Selected shell changed while focusing")
        return {**proof, "surface": surface}

    async def close_idle_tab(self, row, proof):
        """Close one individually addressable scripting window in a proven tab group."""
        pane = row["pane_id"]
        surface = proof.get("surface")
        if (
            not isinstance(surface, dict)
            or surface.get("terminal_window_id") != int(pane.split(":")[1])
            or surface.get("tty") != row["tty"]
        ):
            raise BridgeError(
                "visible_window_unconfirmed", "Exact focused close surface is missing"
            )
        if row.get("controlled_shell") is True:
            await self.verify_shell_readiness(row)
        # Terminal exposes each physical tab as a separate scripting window on
        # macOS. Never close a script object owning multiple TTYs, nor use Cmd-W.
        source = (
            self.native_target(pane)
            + self.native_identity_guard(proof["identities"])
            + self.native_focus_check(pane)
            + "\ncheckFocus();"
            + self.native_window_surface_guard(surface)
            + "\nconst expected = "
            + json.dumps(
                {
                    "id": int(pane.split(":")[1]),
                    "tty": row["tty"],
                    "count": row["tab_count"],
                    "group": row["visual_window_id"],
                    "lastWindow": proof.get("confirm_last_window") is True,
                }
            )
            + r""";
            function guard(ok) {
                if (!ok) throw Error("Selected target identity changed");
            }
            function bounds(w) {
                const b = w.bounds(), rect = [b.x, b.y, b.width, b.height];
                guard(rect.every(Number.isFinite) && b.width > 0 && b.height > 0);
                return JSON.stringify(rect);
            }
            function inventory() {
                const rows = app.windows().map(w => ({
                    id:w.id(), ttys:w.tabs().map(t => t.tty()), rect:bounds(w)
                }));
                guard(rows.every(r => Number.isInteger(r.id) && r.id > 0 &&
                    r.ttys.every(t => typeof t === 'string')));
                guard(new Set(rows.map(r => r.id)).size === rows.length);
                return rows;
            }
            function members(rows, rect) {
                const group = rows.filter(r => r.rect === rect);
                guard(expected.lastWindow ? expected.count === 1 && rows.length === 1 :
                    expected.count > 1);
                guard(group.length === expected.count &&
                    Math.min(...group.map(r => r.id)) === expected.group);
                guard(group.every(r => r.ttys.length === 1 &&
                    /^\/dev\/ttys[0-9]+$/.test(r.ttys[0]) &&
                    rows.filter(s => s.ttys.includes(r.ttys[0])).length === 1));
                return group.map(r => [r.id, r.ttys[0]]).sort((a,b) => a[0]-b[0]);
            }
            function verifyPhysicalGroup(rect) {
                const owner = Application("System Events").processes.byName("Terminal");
                guard(owner.frontmost() === true);
                const w = owner.windows()[0];
                guard(w.subrole() === "AXStandardWindow" &&
                    JSON.stringify(w.position().concat(w.size())) === rect);
                const groups = w.uiElements().filter(e => e.role() === "AXTabGroup");
                if (expected.lastWindow) guard(owner.windows().length === 1);
                if (!expected.lastWindow || groups.length) {
                    guard(groups.length === 1);
                    const radios = groups[0].uiElements().filter(e => e.role() === "AXRadioButton");
                    guard(radios.length === expected.count &&
                        radios.filter(r => r.value() === true).length === 1);
                }
                guard(bounds(app.windows()[0]) === rect && app.windows()[0].frontmost());
            }
            function verifyTarget() {
                const tabs = targetWindow.tabs();
                guard(targetWindow.id() === expected.id && targetWindow.miniaturized() === false &&
                    tabs.length === 1 && tabs[0].tty() === expected.tty &&
                    tab.tty() === expected.tty);
                if (tab.busy() !== false) throw Error("Selected terminal is busy");
            }
            const rect = bounds(targetWindow), initial = members(inventory(), rect);
            verifyTarget();
            guard(initial.some(([id,tty]) => id === expected.id && tty === expected.tty));
            verifyPhysicalGroup(rect);
            """
            + self.native_shell_guard(proof["snapshot"])
            + """
            const before = inventory();
            guard(JSON.stringify(members(before, rect)) === JSON.stringify(initial));
            """
            + self.native_screen_guard(proof["screen"])
            + """
            guard(bounds(targetWindow) === rect);
            verifyTarget();
            checkTargetIdentity();
            checkFocus();
            function closeOnce() {
                try {
                    targetWindow.close();
                    delay(0.3);
                    const left = inventory();
                    if (expected.lastWindow && left.length !== 0) return {closed:false};
                    if (left.some(r => r.id === expected.id || r.ttys.includes(expected.tty)))
                        return {closed:false};
                    const peers = before.filter(r => r.id !== expected.id);
                    for (const peer of peers) {
                        const now = left.find(r => r.id === peer.id);
                        if (!now || JSON.stringify(now.ttys) !== JSON.stringify(peer.ttys))
                            return {closed:false};
                    }
                    return {closed:true, remaining:left.length, closed_window_id:expected.id};
                } catch (_) {
                    return {closed:false};
                }
            }
            JSON.stringify(closeOnce());"""
        )
        result = await self.native(source, mutation=True)
        if (
            not isinstance(result, dict)
            or result.get("closed") is not True
            or result.get("closed_window_id") != int(pane.split(":")[1])
        ):
            raise UncertainExecution(
                "session_close_unconfirmed", "Tab or neighbor state unknown; do not retry"
            )
        return result

    async def close_tab(self, pane_id):
        """Confirm target absence; a pending close dialog is not a closed tab."""
        _, window, tty = pane_id.split(":")
        result = await self.native(
            'const app = Application("Terminal"); const id = '
            + str(int(window))
            + "; const expectedTTY = "
            + json.dumps("/dev/" + tty)
            + ";"
            + """
            class CloseRefused extends Error {
                constructor(code, message) { super(message); this.code = code; }
            }
            function boundsOf(window) {
                const value = window.bounds(), keys = ['x', 'y', 'width', 'height'];
                if (!value || !keys.every(key => Number.isFinite(value[key]))
                    || value.width <= 0 || value.height <= 0)
                    throw new CloseRefused("terminal_window_unsupported",
                                           "Close surface bounds are unavailable");
                return keys.map(key => value[key]);
            }
            function inventory() {
                if (!app.running())
                    throw new CloseRefused("visible_target_changed",
                                           "Close target window no longer exists");
                const rows = app.windows().map(window => ({
                    window, id:window.id(), ttys:window.tabs().map(item => item.tty())
                }));
                const ids = rows.map(row => row.id);
                if (new Set(ids).size !== ids.length
                    || ids.some(id => !Number.isInteger(id) || id <= 0)
                    || rows.some(row => row.ttys.some(tty => typeof tty !== 'string')))
                    throw new CloseRefused("terminal_window_unsupported",
                                           "Close window identity is ambiguous");
                return rows;
            }
            function checkCloseSurface(initialBounds) {
                const sameBounds = bounds => bounds.every((value, i) => value === initialBounds[i]);
                const rows = inventory();
                const target = rows.find(row => row.id === id);
                if (!target || !sameBounds(boundsOf(target.window)))
                    throw new CloseRefused("visible_target_changed", "Close target bounds changed");
                const others = rows.filter(row => row.id !== id);
                if (!others.length)
                    throw new CloseRefused("terminal_window_required",
                                           "Refusing to close the only Terminal tab");
                // Terminal may report each tab on a single surface as its own
                // scripting window. Equal bounds cannot establish separation.
                if (others.some(row => sameBounds(boundsOf(row.window))))
                    throw new CloseRefused(
                        "terminal_window_unsupported",
                        "Refusing to close a shared or ambiguous Terminal surface");
                if (target.ttys.length !== 1 || target.ttys[0] !== expectedTTY
                    || others.some(row => row.ttys.includes(expectedTTY)))
                    throw new CloseRefused("visible_target_changed",
                                           "Close target TTY binding changed");
                return {target, others};
            }
            function verifyIdle(window) {
                const tabs = window.id() === id ? window.tabs() : [];
                if (tabs.length !== 1 || tabs[0].tty() !== expectedTTY)
                    throw new CloseRefused("visible_target_changed",
                                           "Close target TTY binding changed");
                if (tabs[0].busy() !== false)
                    throw new CloseRefused("session_busy",
                                           "Selected terminal is busy; no close dialog");
            }
            function closeWithProof() {
                let proof, targetWindow;
                try {
                    const original = inventory().find(row => row.id === id);
                    if (!original)
                        throw new CloseRefused("visible_target_changed",
                                               "Close target window no longer exists");
                    if (original.ttys.length !== 1)
                        throw new CloseRefused("terminal_window_unsupported",
                                               "Refusing to close a multi-tab Terminal window");
                    if (original.ttys[0] !== expectedTTY)
                        throw new CloseRefused("visible_target_changed",
                                               "Close target TTY binding changed");
                    const initialBounds = boundsOf(original.window);
                    verifyIdle(checkCloseSurface(initialBounds).target.window);
                    proof = checkCloseSurface(initialBounds);
                    targetWindow = app.windows.byId(id);
                    verifyIdle(targetWindow);
                } catch (error) {
                    if (!(error instanceof CloseRefused)) throw error;
                    return {closed:false, close_attempted:false, code:error.code,
                            message:error.message};
                }
                targetWindow.close();
                try {
                    delay(0.3);
                    const left = inventory();
                    if (left.some(row => row.id === id || row.ttys.includes(expectedTTY)))
                        return {closed:false};
                    for (const other of proof.others) {
                        const current = left.find(row => row.id === other.id);
                        if (!current) return {closed:false};
                        for (const tty of other.ttys) {
                            const index = current.ttys.indexOf(tty);
                            if (index < 0) return {closed:false};
                            current.ttys.splice(index, 1);
                        }
                    }
                    return {closed:true, closed_window_id:id, remaining:left.length};
                } catch (_) {
                    return {closed:false};
                }
            }
            JSON.stringify(closeWithProof());
            """,
            mutation=True,
        )
        if (
            isinstance(result, dict)
            and result.get("closed") is False
            and result.get("close_attempted") is False
            and result.get("code")
            in (
                "session_busy",
                "terminal_window_required",
                "terminal_window_unsupported",
                "visible_target_changed",
            )
            and isinstance(result.get("message"), str)
        ):
            return terminal_close_refusal(result["code"], result["message"])
        if not isinstance(result, dict) or result.get("closed") is not True:
            raise UncertainExecution(
                "session_close_unconfirmed",
                "Terminal closure could not be verified; inspect before any further action",
            )
        return result

    async def read(self, pane_id):
        return await self.native(self.read_source(pane_id))

    def read_source(self, pane_id):
        tty = json.dumps("/dev/" + pane_id.rsplit(":", 1)[-1])
        return (
            self.native_target(pane_id)
            + f"""
    function checkReadTarget() {{
     if (tab.tty() !== {tty}) throw Error("Selected target identity changed");
    }}
    checkReadTarget();
    const tail = {self.native_input_tail(65536)};
    checkReadTarget();
    JSON.stringify(tail);"""
        )

    def native_existing_app_activation_source(self, app_pid, identity):
        parts = identity.split(None, 8) if isinstance(identity, str) else []
        if (
            type(app_pid) is not int
            or app_pid <= 0
            or len(parts) != 9
            or parts[0] != str(os.getuid())
            or not parts[7].isdigit()
        ):
            raise BridgeError(
                "visible_target_changed", "Full owned Terminal application identity required"
            )
        return (
            'const app=Application("Terminal");'
            + self.native_identity_guard({app_pid: identity})
            + "\nconst se=Application('System Events');"
            + "const owners=se.processes().filter(p=>p.unixId()==="
            + str(app_pid)
            + ");"
            + "if(owners.length!==1||owners[0].bundleIdentifier()!=='com.apple.Terminal'"
            "||!app.running())"
            + "throw Error('Existing Terminal owner changed');"
            + "checkTargetIdentity();app.activate();JSON.stringify({activation_sent:true,pid:"
            + str(app_pid)
            + ",frontmost:app.frontmost()});"
        )

    @staticmethod
    def ended_creation_tabs_source():
        return r"""
// Terminal can retain a finished tab's TTY after that device name is recycled.
function endedCreationTabs(windows, tty) {
 const ended = [];
 for (const w of windows) {
  const id = w.id(), tabs = w.tabs(), ttys = tabs.map(t => t.tty());
  const index = ttys.indexOf(tty);
  if (index === -1) continue;
  if (ttys.lastIndexOf(tty) !== index || tabs[index].busy())
   throw Error('Prior TTY tab is ambiguous or busy');
  const contents = tabs[index].contents();
  const tail = typeof contents === 'string' && contents.replace(/\s+$/, '').split('\n').pop();
  if (!/^\[(Prozess beendet|Process completed)\]$/.test(tail))
   throw Error('Prior TTY tab has no exit marker');
  const after = w.tabs();
  if (w.id() !== id || after.length !== ttys.length ||
      after.some((t,i) => t.tty() !== ttys[i]) || after[index].busy())
   throw Error('Prior TTY tab changed');
  ended.push(id);
 }
 return ended.sort((a,b)=>a-b);
}
"""

    def native_open_source(self, command, nonce, proof):
        prior = json.dumps(proof.logical_before)
        guard = (
            self.native_identity_guard({proof.app["pid"]: proof.app_identity}) if proof.app else ""
        )
        return (
            'const app=Application("Terminal");'
            + guard
            + self.ended_creation_tabs_source()
            + "const host=Application.currentApplication();host.includeStandardAdditions=true;"
            + "const occupied=host.doShellScript('/bin/ps -axo tty=').trim().split(/\\s+/);"
            + "if(!occupied[0])throw Error('Prior TTY process inventory is empty');"
            + "const prior=app.running()?app.windows().map(w=>[w.id(),w.tabs()."
            "map(t=>t.tty()).sort()]).sort((a,b)=>a[0]-b[0]):[];"
            + "if(JSON.stringify(prior)!==JSON.stringify("
            + prior
            + "))throw Error('Open inventory changed before creation');"
            + "const tab=app.doScript("
            + json.dumps(command)
            + ");"
            + "const receipt={opened:true,tty:tab.tty(),nonce:"
            + json.dumps(nonce)
            + ",creation_bound:false};"
            + r"try{if(!/^\/dev\/ttys[0-9]+$/.test(receipt.tty))"
            "throw Error('Returned TTY is invalid');"
            + "const priorIDs=prior.map(row=>row[0]);const windows=app.windows();"
            + "const matches=windows.filter(w=>!priorIDs.includes(w.id())&&"
            + "w.tabs().some(t=>t.tty()===receipt.tty));"
            + "if(matches.length!==1||matches[0].tabs().length!==1)"
            + "throw Error('Returned TTY does not identify a new scripting window');"
            + "const previous=prior.filter(row=>row[1].includes(receipt.tty)).map(row=>row[0]);"
            + "if(previous.length&&occupied.includes(receipt.tty.slice(5)))"
            + "throw Error('Returned TTY had a process before creation');"
            + "const aliases=endedCreationTabs("
            "windows.filter(w=>w.id()!==matches[0].id()),receipt.tty);"
            + "if(JSON.stringify(aliases)!==JSON.stringify(previous))"
            + "throw Error('Prior TTY tab inventory changed');"
            + "const w=matches[0];receipt.window_id=w.id();"
            "receipt.script_tab_count=w.tabs().length;"
            + "receipt.ended_tty_windows=aliases;"
            + "const se=Application('System Events'),owners=se.processes().filt"
            "er(p=>{try{return p.bundleIdentifier()==='com.apple.Terminal';}c"
            "atch(e){return false;}});"
            + "if(owners.length!==1)throw Error('Created Terminal owner is ambi"
            "guous');receipt.app_pid=owners[0].unixId();"
            + "receipt.app_identity=host.doShellScript('/usr/bin/env LC_ALL=C /"
            "bin/ps -p '+receipt.app_pid+' -o uid=,tty=,lstart=,ppid=,comm=')"
            ".trim().replace(/\\s+/g,' ');"
            + "receipt.creation_bound=true;receipt.tagged=false;"
            + "}catch(error){receipt.preparation_error=String(error);}JSON.stringify(receipt);"
        )

    def created_tab_guard(self, receipt, *, require_tag=False):
        pane = f"terminal:{receipt['window_id']}:{Path(receipt['tty']).name}"
        source = (
            self.native_target(pane)
            + self.native_identity_guard({receipt["app_pid"]: receipt["app_identity"]})
            + self.ended_creation_tabs_source()
            + "\nfunction checkCreatedTab(){checkTargetIdentity();"
            + "if(targetWindow.tabs().length!==1||JSON.stringify(endedCreationTabs("
            + "app.windows().filter(w=>w.id()!==targetWindow.id()),"
            + json.dumps(receipt["tty"])
            + "))!==JSON.stringify("
            + json.dumps(receipt.get("ended_tty_windows", []))
            + "))throw Error('Created terminal identity changed');}checkCreatedTab();"
        )
        if require_tag:
            source += (
                "function receiptTagMatches(){const matches=app.windows().flatMap(w=>w.tabs())"
                ".filter(t=>t.customTitle()==="
                + json.dumps(receipt["nonce"])
                + "&&t.titleDisplaysCustomTitle()===true);return matches.length===1&&"
                "matches[0].tty()===" + json.dumps(receipt["tty"]) + "&&"
                "tab.customTitle()==="
                + json.dumps(receipt["nonce"])
                + "&&tab.titleDisplaysCustomTitle()===true;}"
                "if(!receiptTagMatches())throw Error('Created terminal tag changed');"
            )
        return source

    def tag_created_tab(self, receipt):
        return (
            self.created_tab_guard(receipt)
            + "\nconst nonce="
            + json.dumps(receipt["nonce"])
            + ";"
            + "if(app.windows().flatMap(w=>w.tabs()).some(t=>t.tty()!=="
            + json.dumps(receipt["tty"])
            + "&&t.customTitle()===nonce&&t.titleDisplaysCustomTitle()===true))"
            + "throw Error('Created terminal tag is ambiguous');"
            + "tab.selected=true;tab.customTitle=nonce;tab.titleDisplaysCustomTitle=true;"
            + "const getterTitle=tab.customTitle(),getterDisplay=tab.titleDisplaysCustomTitle();"
            + "const titleMatches=app.windows().flatMap(w=>w.tabs()).filter(t=>"
            "t.customTitle()===nonce&&t.titleDisplaysCustomTitle()===true);"
            + "if(getterTitle!==nonce||getterDisplay!==true||titleMatches.length!==1||"
            "titleMatches[0].tty()!=="
            + json.dumps(receipt["tty"])
            + ")"
            + "throw Error('Created terminal tag readback failed');"
            + "JSON.stringify({tagged:true,tty:tab.tty(),window_id:targetWindow.id(),"
            "custom_title_readback:getterTitle,title_display_readback:getterDisplay});"
        )

    async def move_created_tab(self, receipt):
        from kirabridge.platform_adapters.macos.terminal_window import (
            detach_focus_observation,
            require,
        )

        source = (
            self.created_tab_guard(receipt, require_tag=True)
            + """
const se=Application('System Events'), owners=se.processes().filter(p=>p.unixId()===__PID__);
if(owners.length!==1||owners[0].bundleIdentifier()!=='com.apple.Terminal')
 throw Error('Created Terminal owner changed');
const owner=owners[0];
function named(item){try{return item.name();}catch(error){return '';}}
function focusFailure(phase){
 const ws=app.windows(), foreground=owner.frontmost();
 let reason;
 if(foreground!==true){
  reason=foreground===false?'terminal_not_frontmost':'terminal_frontmost_unavailable';
 }else if(!ws.length){
  reason='scripting_window_missing';
 }else{
  const front=ws[0];
  if(front.id()!==__WINDOW__)reason='scripting_window_changed';
  else if(front.selectedTab().tty()!==__TTY__)reason='scripting_tty_changed';
 }
 return reason?{detached:false,window_observation:{phase:phase,reason:reason}}:null;
}
function detach(){
 const initialFocus=focusFailure('before_menu');
 if(initialFocus)return initialFocus;
 const visible=owner.windows().filter(w=>named(w).includes(__NONCE__));
 if(visible.length!==1)throw Error('Created UI window is ambiguous');
 const menus=owner.menuBars()[0].menuBarItems().filter(m=>['Window','Fenster'].includes(named(m)));
 if(menus.length!==1)throw Error('Detach menu is unavailable');
 const entries=menus[0].menus()[0].menuItems().filter(m=>
  ['Move Tab to New Window','Tab in ein neues Fenster bewegen'].includes(named(m)));
 if(entries.length!==1||!entries[0].enabled())throw Error('Detach menu is unavailable');
 checkCreatedTab();
 const finalFocus=focusFailure('before_click');
 if(finalFocus)return finalFocus;
 if(owner.windows().filter(w=>named(w).includes(__NONCE__)).length!==1)
  throw Error('Detach target title changed');
 if(!['Move Tab to New Window','Tab in ein neues Fenster bewegen'].includes(named(entries[0])))
  throw Error('Detach target menu label changed');
 if(!entries[0].enabled())throw Error('Detach target menu disabled');
 entries[0].click();
 return {detached:true};
}
JSON.stringify(detach());
"""
        )
        source = (
            source.replace("__PID__", str(receipt["app_pid"]))
            .replace("__WINDOW__", str(receipt["window_id"]))
            .replace("__TTY__", json.dumps(receipt["tty"]))
            .replace("__NONCE__", json.dumps(receipt["nonce"]))
        )
        result = await self.native(source, mutation=True)
        if result.get("detached") is False:
            observation = detach_focus_observation(result.get("window_observation"))
            if observation:
                require(
                    False, "Created Terminal detach focus is unconfirmed", observation=observation
                )
        if result.get("detached") is not True:
            raise UncertainExecution("session_open_unknown", "Detach result unknown; never replay")

    async def open(self, command, *, on_created=None, principal="session_open", custom_title=None):
        from kirabridge.platform_adapters.macos.terminal_window import TerminalWindowProof, require

        proof = TerminalWindowProof(self, getattr(self, "system_transport", None), principal)
        await proof.prepare()
        receipt = None
        try:
            source = self.native_open_source(
                command,
                custom_title or "KiraBridge_" + secrets.token_hex(16),
                proof,
            )
            receipt = await self.native(source, mutation=True)
            if on_created is not None:
                await on_created(dict(receipt))
            require(
                receipt.get("opened") is True
                and receipt.get("creation_bound") is True
                and receipt.get("tagged") is False
                and not receipt.get("preparation_error")
                and receipt.get("script_tab_count") == 1,
                "Created Terminal receipt is incomplete",
            )
            pane = f"terminal:{receipt['window_id']}:{Path(receipt['tty']).name}"
            target = self.native_target(pane)
            focus = self.native_focus(pane, activate_shell=True)[len(target) :]
            await self.native(
                self.created_tab_guard(receipt)
                + focus
                + "\ncheckCreatedTab();checkFocus();JSON.stringify({focused:true});",
                mutation=True,
            )
            stamped = await self.native(self.tag_created_tab(receipt), mutation=True)
            require(
                stamped.get("tagged") is True
                and stamped.get("tty") == receipt["tty"]
                and stamped.get("window_id") == receipt["window_id"]
                and stamped.get("custom_title_readback") == receipt["nonce"]
                and stamped.get("title_display_readback") is True,
                "Created Terminal tag receipt is incomplete",
            )
            receipt["tagged"] = True
            binding = await proof.isolate(receipt)
            return {**receipt, "physical_window": binding, "separate_window": True}
        except Exception as cause:
            error = UncertainExecution(
                "session_open_unknown",
                "Window creation/isolation is unconfirmed; never reopen or resend",
            )
            error.provider_error = {
                "creation_receipt": receipt,
                "automatic_retry": False,
                "cause_code": getattr(cause, "code", type(cause).__name__),
                "cause_message": str(cause)[:512],
            }
            if getattr(cause, "window_observation", None) is not None:
                error.provider_error["window_observation"] = cause.window_observation
            raise error from cause

    async def verify_opened(self, opened, *, principal="session_open"):
        from kirabridge.platform_adapters.macos.terminal_window import TerminalWindowProof

        await TerminalWindowProof(self, self.system_transport, principal).verify(
            opened, opened["physical_window"]
        )

    async def process_identity(self, pid, *, detailed=False):
        child = await asyncio.create_subprocess_exec(
            "/bin/ps",
            "-p",
            str(int(pid)),
            "-o",
            "uid=,tty=,lstart=,ppid=,comm=" if detailed else "uid=,tty=,lstart=",
            env={**os.environ, "LC_ALL": "C"} if detailed else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            async with asyncio.timeout(3):
                raw, _ = await child.communicate()
        except TimeoutError:
            raise _process_observation_timeout("native_process_identity") from None
        finally:
            await reap_process(child, process_group=False)
        identity = " ".join(raw.decode().split())
        if child.returncode or not identity.startswith(str(os.getuid()) + " "):
            raise BridgeError("visible_target_changed", "Selected target process identity changed")
        return identity

    async def process_working_directory(self, pid, *, expected_identity):
        """Read one task-bound process CWD; never discover or follow another PID."""
        if (
            type(pid) is not int
            or pid <= 0
            or not isinstance(expected_identity, str)
            or not expected_identity.startswith(str(os.getuid()) + " ")
        ):
            raise BridgeError("visible_target_changed", "Task-owned process identity required")
        child = None
        readers = []

        async def bounded_pipe(stream, limit):
            data = bytearray()
            while len(data) <= limit:
                chunk = await stream.read(min(4096, limit + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
            return bytes(data)

        try:
            if await self.process_identity(pid, detailed=True) != expected_identity:
                raise BridgeError("visible_target_changed", "Selected target identity changed")
            child = await asyncio.create_subprocess_exec(
                "/usr/sbin/lsof",
                "-a",
                "-p",
                str(pid),
                "-d",
                "cwd",
                "-F0pfn",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            async with asyncio.timeout(3):
                readers = [
                    asyncio.create_task(bounded_pipe(child.stdout, 65536)),
                    asyncio.create_task(bounded_pipe(child.stderr, 4096)),
                ]
                raw, error = await asyncio.gather(*readers)
                if len(raw) > 65536 or len(error) > 4096:
                    raise BridgeError("process_cwd_unavailable", "CWD observation exceeds limit")
                await child.wait()
            if await self.process_identity(pid, detailed=True) != expected_identity:
                raise BridgeError("visible_target_changed", "Selected target identity changed")
            fields = []
            for field in raw.split(b"\x00"):
                if field in {b"", b"\n"}:
                    continue
                fields.append(field.removeprefix(b"\n"))
            if (
                child.returncode
                or error
                or len(fields) != 3
                or fields[:2] != [f"p{pid}".encode(), b"fcwd"]
                or not fields[2].startswith(b"n/")
            ):
                raise BridgeError("process_cwd_unavailable", "Exact process CWD unavailable")
            cwd = fields[2][1:].decode("utf-8")
            if len(cwd.encode()) > 4096 or any(ord(char) < 32 or ord(char) == 127 for char in cwd):
                raise BridgeError("process_cwd_unavailable", "Unsupported CWD representation")
            return cwd
        except (OSError, TimeoutError, UnicodeError) as exc:
            raise BridgeError("process_cwd_unavailable", "Exact process CWD unavailable") from exc
        finally:
            for reader in readers:
                if not reader.done():
                    reader.cancel()
            if readers:
                await asyncio.gather(*readers, return_exceptions=True)
            if child is not None:
                await reap_process(child, process_group=False)

    async def send_confirmed(
        self,
        row,
        text,
        identity,
        *,
        before_transport=None,
        expected_cwd=None,
        require_physical_visibility=False,
        principal="local",
        tab_receipt=None,
        expected_screen=None,
    ):
        """Check process start time/UID/TTY and empty input in the same native dispatch."""
        if identity.split()[1] != Path(row["tty"]).name:
            raise BridgeError("visible_target_changed", "Selected process TTY changed")
        screen = await self.read(row["pane_id"])
        if expected_screen is not None and screen != expected_screen:
            raise BridgeError("visible_input_changed", "Shell changed since session.read")
        await self.verify_shell_readiness(row, screen)
        detailed = len(identity.split(None, 8)) == 9
        if expected_cwd is not None:
            if not detailed or any(ord(c) < 32 or ord(c) == 127 for c in str(expected_cwd)):
                raise BridgeError(
                    "visible_target_changed", "Full process identity and literal CWD required"
                )
            identity_guard = self.native_identity_guard({row["expected_pid"]: identity})
            cwd_command = f"/usr/sbin/lsof -a -p {int(row['expected_pid'])} -d cwd -Fpfn"
            identity_guard += (
                "\nif(identityHost.doShellScript("
                + json.dumps(cwd_command)
                + ").replace(/\\r\\n?/g,'\\n').replace(/\\n$/,'')!=="
                + json.dumps(f"p{row['expected_pid']}\nfcwd\nn{expected_cwd}")
                + ")throw Error('Selected target identity changed: CWD');checkTargetIdentity();"
            )
        else:
            identity_guard = ""
        command = (
            ("/usr/bin/env LC_ALL=C " if detailed else "")
            + f"/bin/ps -p {int(row['expected_pid'])} -o "
            + ("uid=,tty=,lstart=,ppid=,comm=" if detailed else "uid=,tty=,lstart=")
        )
        own_boundary = (
            "\nif(targetWindow.tabs().length!==1||app.windows().flatMap(w=>w.tabs()).filter(t=>t.tty()==="
            + json.dumps(row["tty"])
            + ").length!==1)throw Error('Selected target identity changed');"
            if expected_cwd is not None
            else ""
        )
        if tab_receipt is not None:
            from .macos.terminal_tab import launch_guard

            if not require_physical_visibility or not expected_cwd:
                raise BridgeError(
                    "visible_target_changed", "Tab needs physical and directory proof"
                )
            own_boundary = launch_guard(row, tab_receipt)
        if before_transport is not None and not require_physical_visibility:
            await before_transport()
        target = self.native_target(row["pane_id"])
        focused = self.native_focus(
            row["pane_id"], include_surface=require_physical_visibility, activate_shell=True
        )[len(target) :]
        if not require_physical_visibility:
            focused += "\ncheckFocus(); JSON.stringify(" + self.native_input_tail(65536) + ");"
        identity_check = (
            "\nconst host=Application.currentApplication(); host.includeStandardAdditions=true;"
            + "\nconst observed=host.doShellScript("
            + json.dumps(command)
            + ").trim().replace(/\\s+/g,' ');"
            + "\nif(observed!=="
            + json.dumps(identity)
            + ") throw Error('Selected target identity changed');"
        )
        focused_result = await self.native(
            target
            + identity_guard
            + own_boundary
            + identity_check
            + "\nif(tab.busy()) throw Error('Selected terminal is busy');"
            + self.native_screen_guard(screen)
            + focused,
            mutation=True,
        )
        surface_binding = None
        if require_physical_visibility:
            if (
                not isinstance(focused_result, dict)
                or not isinstance(focused_result.get("screen"), str)
                or not isinstance(focused_result.get("surface"), dict)
            ):
                raise BridgeError(
                    "visible_window_unconfirmed", "Focused Terminal window evidence is incomplete"
                )
            screen = focused_result["screen"]
            surface_binding = await self.prove_existing_target(
                row, focused_result["surface"], principal=principal
            )
        else:
            screen = focused_result
        if tab_receipt is not None and any(
            surface_binding[k] != tab_receipt["physical_window"][k]
            for k in ("cg_window_id", "owner_pid", "application_start", "tty", "terminal_window_id")
        ):
            raise BridgeError("visible_target_changed", "Created tab moved")
        if expected_screen is not None and screen != expected_screen:
            raise BridgeError("visible_input_changed", "Shell changed while focusing")
        # Tab selection may reflow history or change blank row padding. Accept
        # only the fresh history tail read AFTER that transition in the same
        # focus call. Compare it byte-for-byte later, without another selection
        # or activation in the dispatch.
        await self.verify_shell_readiness(row, screen)
        if before_transport is not None and require_physical_visibility:
            await before_transport()
        # Fresh challenge after focus and screen checks, immediately before
        # the native Paste script is launched.
        await self.verify_shell_readiness(row, screen)
        return await self.native(
            target
            # Allow one transient app-focus loss before the final observations.
            # Never reactivate, select another tab or retry a dispatch.
            + TerminalAppTransport.native_focus_check(row["pane_id"])
            + "\ncheckFocus(true);"
            + self.native_write_inventory(row["pane_id"])
            + identity_guard
            + own_boundary
            + identity_check
            + "\ncheckFocus();"
            + (
                self.native_window_surface_guard(surface_binding)
                if surface_binding is not None
                else ""
            )
            + "\nif(tab.busy()) throw Error('Selected terminal is busy');"
            # Use the accepted screen, not a second prompt parser that can drift.
            + self.native_screen_guard(screen)
            + ("\ncheckTargetIdentity();" if expected_cwd is not None else "")
            + own_boundary
            + "\nif(tab.busy()) throw Error('Selected terminal is busy');"
            + self.native_screen_guard(screen)
            + "\ncheckFocus();"
            + "\napp.doScript("
            + json.dumps(text)
            + ", {in:tab}); JSON.stringify({sent:true});",
            mutation=True,
        )

    async def press_return(
        self,
        pane_id,
        *,
        identity_guard=None,
        expected_screen=None,
        shell_snapshot=None,
        composer_only=False,
    ):
        return await self.press_key(
            pane_id,
            "enter",
            identity_guard=identity_guard,
            expected_screen=expected_screen,
            shell_snapshot=shell_snapshot,
            composer_only=composer_only,
        )

    async def press_verified_clipped_return(
        self, pane_id, text, *, identity_guard, expected_screen
    ):
        """Read both ends of a clipped Claude draft before one authorized Return."""
        from kirabridge.cli_adapters.claude_clipped import CLIPPED_SOURCE

        if not identity_guard or not expected_screen or not text:
            raise BridgeError("invalid_arguments", "Clipped input requires a bound payload")
        tail = self.native_input_tail(65536)
        return await self.native(
            self.native_focus(pane_id)
            + self.native_write_inventory(pane_id)
            + self.native_identity_guard(identity_guard)
            + CLIPPED_SOURCE
            + "\nconst payload="
            + json.dumps(text)
            + ";"
            + "\nconst captured=clippedView("
            + json.dumps(expected_screen)
            + ",'tail');"
            + "\nfunction current(){return "
            + tail
            + ";}"
            + r"""
        function sameTail(frame){
         const observed=clippedView(frame,'tail');
         return captured&&observed&&JSON.stringify(captured)===JSON.stringify(observed);
        }
        checkFocus(); checkTargetIdentity();
        if(!sameTail(current())||!clippedTailCandidate(current(),payload))
         throw Error("Selected terminal input changed before clipped proof");
        """
            + "\n{"
            + self.native_keyboard_guard()
            + "}\n"
            + r"""
        checkFocus(); checkTargetIdentity();
        // Ctrl-A / Ctrl-E are local editing navigation, not submit or interruption.
        se.keystroke("a",{using:["control down"]});
        let head=null; const until=Date.now()+1200;
        while(Date.now()<until){
         delay(0.08); checkFocus(); checkTargetIdentity();
         const frame=current(); if(clippedView(frame,'head')){head=frame;break;}
        }
        checkFocus(); checkTargetIdentity();
        se.keystroke("e",{using:["control down"]});
        let restored=null; const tailUntil=Date.now()+1200;
        while(Date.now()<tailUntil){
         delay(0.08);checkFocus();checkTargetIdentity();
         const frame=current();if(sameTail(frame)){restored=frame;break;}
        }
        if(!head||!restored||!clippedProves(head,restored,payload))
          throw Error("Selected terminal input changed; full clipped draft unverified");
        """
            + "\n{"
            + self.native_keyboard_guard()
            + "}\n"
            + r"""
        checkFocus(); checkTargetIdentity();
        if(!sameTail(current()))throw Error("Selected terminal input changed");
        se.keyCode(36);
        JSON.stringify({return_sent:true,full_clipped_payload_verified:true});""",
            mutation=True,
        )

    async def press_key(
        self,
        pane_id,
        key,
        *,
        identity_guard=None,
        expected_screen=None,
        shell_snapshot=None,
        composer_only=False,
        dialog_only=False,
    ):
        draft_key = (
            key in DRAFT_KEYS
            and isinstance(composer_only, str)
            and composer_only
            and not dialog_only
            and shell_snapshot is None
            and identity_guard
            and expected_screen
        )
        queue_key = key in {"tab", "right"} and composer_only and identity_guard and expected_screen
        dialog_key = (
            key in {"up", "down"}
            and dialog_only
            and not composer_only
            and identity_guard
            and expected_screen
        )
        if key not in {"enter", "escape"} and not queue_key and not dialog_key and not draft_key:
            raise BridgeError("invalid_arguments", "Unsupported bound terminal key")
        code = {
            **DRAFT_KEYS,
            "enter": 36,
            "escape": 53,
            "tab": 48,
            "right": 124,
            "up": 126,
            "down": 125,
        }[key]
        # Rebuild stale JXA references only while acquiring the keyboard target.
        # The single key dispatch is outside the observation loop.
        guards = (
            self.native_focus(pane_id)
            + self.native_write_inventory(pane_id)
            + self.native_identity_guard(identity_guard)
            + (self.native_shell_guard(shell_snapshot) if shell_snapshot is not None else "")
            + "\ncheckFocus();"
            + self.native_screen_guard(expected_screen, composer_only=composer_only)
            + "\ncheckFocus();"
            + self.native_keyboard_guard()
            + (
                "\ncheckTargetIdentity();" + self.native_screen_guard(expected_screen)
                if draft_key
                else ""
            )
            + "\ncheckFocus();"
        )
        if composer_only == "claude" and key == "enter":
            guards = (
                "function acquireKeyboard() {\n"
                + guards
                + """
                return se;
                }
                let se;
                try { se=acquireKeyboard(); }
                catch(e) {
                    if(e.errorNumber!==-1728) throw e;
                    delay(0.04);
                    se=acquireKeyboard();
                }
                """
            )
        await self.native(
            guards + "\nse.keyCode(" + str(code) + "); JSON.stringify({key_sent:true});",
            mutation=True,
        )

    async def send(
        self,
        pane_id,
        text,
        *,
        submit,
        require_idle,
        identity_guard=None,
        row=None,
        expected_screen=None,
    ):
        if not submit:
            raise BridgeError("session_submit_required", "Terminal.app input submits a line")
        if not identity_guard:
            raise BridgeError(
                "visible_selection_required", "Native submit requires a bound process identity"
            )
        # doScript appends to whatever is already typed and then executes it. Read the
        # input first, refuse unless it is an empty shell prompt, and freeze that exact
        # screen in the same native call so a change between check and send is refused.
        screen = await self.read(pane_id)
        if expected_screen is not None and screen != expected_screen:
            raise BridgeError("visible_input_changed", "Shell changed since session.read")
        await self.verify_shell_readiness(row if row is not None else {"pane_id": pane_id}, screen)
        await self.native(
            self.native_target(pane_id)
            + self.native_write_inventory(pane_id)
            + ('\nif(tab.busy()) throw Error("Selected terminal is busy");' if require_idle else "")
            + self.native_identity_guard(identity_guard)
            + self.native_screen_guard(screen)
            + '\nif(tab.tty()!==writeTTY) throw Error("Selected target identity changed");'
            + "\napp.doScript("
            + json.dumps(text)
            + ", {in:tab}); JSON.stringify({sent:true});",
            mutation=True,
        )
