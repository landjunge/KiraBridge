from __future__ import annotations

import asyncio
import codecs
import os
import shutil
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

from kirabridge.bridge_core.config import TerminalConfig
from kirabridge.bridge_core.models import BridgeError, TerminalInput, UncertainExecution
from kirabridge.filesystem_manager import PathScope
from kirabridge.platform_adapters import reap_process, spawn_process, stop_process
from kirabridge.workflow_control_adapter import process_dispatch

EvidenceCallback = Callable[[dict], Awaitable[None]]


@dataclass
class Session:
    task_id: str
    principal: str
    process: asyncio.subprocess.Process
    stdout: bytearray = field(default_factory=bytearray)
    stderr: bytearray = field(default_factory=bytearray)
    total: int = 0
    timed_out: bool = False
    terminated: bool = False
    decoders: dict = field(default_factory=dict)


def minimal_environment() -> dict[str, str]:
    return {"PATH": os.defpath, "LANG": "en_US.UTF-8", "LC_CTYPE": "UTF-8", "TERM": "dumb"}


def check_executable(
    value: str, executables: list[str], allow_any: bool = False, search_path: str | None = None
) -> str:
    if "\x00" in value:
        raise BridgeError("invalid_command", "NUL in executable")
    if allow_any and not Path(value).is_absolute() and "/" not in value:
        resolved = shutil.which(value, path=search_path or os.defpath)
        if not resolved:
            raise BridgeError("executable_unavailable", "Command not found in configured PATH")
        value = resolved
    executable = Path(value)
    allowed = {str(Path(p).resolve()) for p in executables}
    if not executable.is_absolute() or (not allow_any and str(executable.resolve()) not in allowed):
        raise BridgeError("executable_denied", "Executable is not explicitly allowed")
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise BridgeError(
            "executable_unavailable", "Allowed executable is missing or not executable"
        )
    return str(executable)


class TerminalManager:
    def __init__(
        self, settings: TerminalConfig | None = None, *, output_store=None, live_logs=None
    ):
        self.sessions: dict[str, Session] = {}
        self.output_store = output_store
        self.live_logs = live_logs
        self.environment = minimal_environment()
        if settings:
            for value in settings.search_path + ([settings.home] if settings.home else []):
                if not Path(value).is_absolute() or "\x00" in value or ":" in value:
                    raise BridgeError("terminal_config", "Use absolute HOME and search directories")
            if settings.search_path:
                self.environment["PATH"] = os.pathsep.join(settings.search_path)
            if settings.home:
                self.environment["HOME"] = settings.home

    def _record_live_output(self, session: Session, stream: str, chunk: bytes, *, final=False):
        """Incremental UTF-8 decoding keeps split multibyte characters intact."""
        decoder = session.decoders.setdefault(
            stream, codecs.getincrementaldecoder("utf-8")("replace")
        )
        text = decoder.decode(chunk, final)
        if text:
            self.live_logs.append(session.task_id, session.principal, stream, text)

    async def execute(
        self,
        task_id: str,
        principal: str,
        args: TerminalInput,
        roots: list[str],
        executables: list[str],
        running: EvidenceCallback,
        *,
        env: dict | None = None,
        stdin: bytes | None = None,
        line_callback: Callable[[str], Awaitable[None]] | None = None,
        strict_event_utf8: bool = False,
        allow_any_executable: bool = False,
        before_spawn: Callable[[], None] | None = None,
    ) -> dict:
        executable = check_executable(
            args.argv[0], executables, allow_any_executable, self.environment["PATH"]
        )
        if any("\x00" in part for part in args.argv):
            raise BridgeError("invalid_command", "NUL in command argument")
        scope = PathScope(roots)
        # Pin cwd, then fchdir in a separate exec trampoline (macOS has no directory /dev/fd).
        process = None
        spool_started = False
        try:
            async with process_dispatch(task_id, principal):
                if task_id in self.sessions:
                    raise BridgeError(
                        "process_state_conflict", "Task already has an active process"
                    )
                with scope.directory(args.cwd) as cwd_fd:
                    if self.output_store is not None:
                        self.output_store.start(principal, task_id)
                        spool_started = True
                    if before_spawn is not None:
                        before_spawn()
                    process = await spawn_process(
                        [executable, *args.argv[1:]],
                        cwd_fd,
                        env=env if env is not None else self.environment.copy(),
                        stdin=asyncio.subprocess.PIPE
                        if stdin is not None
                        else asyncio.subprocess.DEVNULL,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                        limit=1048576,
                    )
                session = Session(task_id, principal, process)
                self.sessions[task_id] = session
                if self.live_logs is not None:
                    self.live_logs.open(task_id, principal, pid=process.pid)
        except BaseException:
            if process is not None:
                cleanup = asyncio.create_task(reap_process(process))
                while not cleanup.done():
                    try:
                        await asyncio.shield(cleanup)
                    except asyncio.CancelledError:
                        pass
                self.sessions.pop(task_id, None)
                cleanup.result()
            if spool_started:
                self.output_store.finish(
                    principal, task_id, complete=False, error="process_start_failed"
                )
            raise

        def decode_event(raw):
            try:
                return raw.decode("utf-8", errors="strict" if strict_event_utf8 else "replace")
            except UnicodeDecodeError as exc:
                raise UncertainExecution("agent_protocol", "Invalid event encoding") from exc

        async def drain(reader, buffer, events=False):
            pending = bytearray()
            while chunk := await reader.read(65536):
                session.total += len(chunk)
                if self.live_logs is not None:
                    self._record_live_output(session, "stdout" if events else "stderr", chunk)
                if self.output_store is not None:
                    try:
                        self.output_store.append(
                            principal, task_id, "stdout" if events else "stderr", chunk
                        )
                    except (BridgeError, OSError, sqlite3.Error) as exc:
                        raise UncertainExecution(
                            getattr(exc, "code", "process_output_storage"),
                            "Output capture failed after process start; "
                            "retained bytes remain readable; do not replay",
                        ) from exc
                room = max(0, args.max_output - len(session.stdout) - len(session.stderr))
                buffer.extend(chunk[:room])
                if events and line_callback:
                    pending.extend(chunk)
                    # Pipe chunks are not protocol event boundaries. Split once
                    # before checking each event, rather than counting bytes of
                    # the following event against the previous one's budget.
                    lines = pending.split(b"\n")
                    pending = bytearray(lines.pop())
                    for line in lines:
                        if len(line) > 1048576:
                            raise BridgeError("agent_protocol", "Agent event exceeds byte limit")
                        await line_callback(decode_event(line))
                    if len(pending) > 1048576:
                        raise BridgeError("agent_protocol", "Agent event exceeds byte limit")
            if events and pending and line_callback:
                await line_callback(decode_event(pending))
            if self.live_logs is not None:
                self._record_live_output(session, "stdout" if events else "stderr", b"", final=True)

        async def send_input():
            if process.stdin is not None:
                try:
                    process.stdin.write(stdin or b"")
                    await process.stdin.drain()
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    process.stdin.close()

        readers = [
            asyncio.create_task(drain(process.stdout, session.stdout, True)),
            asyncio.create_task(drain(process.stderr, session.stderr)),
            asyncio.create_task(send_input()),
        ]
        failure = None
        output_ranges = None
        try:
            await running({"pid": process.pid, "evidence_type": "local_process_spawned"})
            try:
                async with asyncio.timeout(args.timeout):
                    await asyncio.gather(process.wait(), *readers)
            except TimeoutError:
                session.timed_out = True
        except BaseException as exc:
            failure = exc
            raise
        finally:
            for reader in readers:
                reader.cancel()

            async def cleanup():
                await asyncio.gather(*readers, return_exceptions=True)
                await reap_process(process)

            reaping = asyncio.create_task(cleanup())
            cleanup_cancelled = False
            failure_before_cleanup = failure
            try:
                while not reaping.done():
                    try:
                        await asyncio.shield(reaping)
                    except asyncio.CancelledError as exc:
                        cleanup_cancelled = True
                        failure = failure or exc
                reaping.result()
            except BaseException as exc:
                if failure is None:
                    failure = exc
                    raise
                failure.add_note("Process cleanup also failed")
            finally:
                # Reaping intentionally preserves cancellation after killing the child.
                # Durable state must still leave recording, even on that path.
                self.sessions.pop(task_id, None)
                if self.output_store is not None:
                    try:
                        output_ranges = self.output_store.finish(
                            principal,
                            task_id,
                            complete=failure is None and not session.timed_out,
                            error=getattr(failure, "code", type(failure).__name__)
                            if failure is not None
                            else "timeout"
                            if session.timed_out
                            else None,
                        )
                    except (BridgeError, OSError, sqlite3.Error) as exc:
                        if failure is not None:
                            failure.add_note("Durable process output finalization also failed")
                        else:
                            raise UncertainExecution(
                                "process_output_storage",
                                "Process ran but output finalization failed; do not replay",
                            ) from exc
            if cleanup_cancelled and failure_before_cleanup is None:
                raise asyncio.CancelledError
        return {
            "exit_code": process.returncode,
            "stdout": session.stdout.decode("utf-8", "replace"),
            "stderr": session.stderr.decode("utf-8", "replace"),
            "truncated": session.total > args.max_output,
            "output_bytes": session.total,
            "timed_out": session.timed_out,
            "terminated": session.terminated,
            "pid": process.pid,
            **({"output_ranges": output_ranges} if output_ranges is not None else {}),
        }

    def inspect(self, principal: str, task_id: str) -> dict:
        session = self.sessions.get(task_id)
        if session is None or session.principal != principal:
            raise BridgeError("not_found", "Active owned process not found")
        return {
            "task_id": task_id,
            "pid": session.process.pid,
            "alive": session.process.returncode is None,
            "stdout": session.stdout.decode("utf-8", "replace"),
            "stderr": session.stderr.decode("utf-8", "replace"),
            "output_bytes": session.total,
            "truncated": session.total > len(session.stdout) + len(session.stderr),
        }

    def read_output(self, principal, task_id, stream="stdout", **selectors):
        if self.output_store is None:
            raise BridgeError("not_found", "Durable owned process output is unavailable")
        return self.output_store.read(principal, task_id, stream, **selectors)

    async def terminate(self, principal: str, task_id: str) -> dict:
        self.inspect(principal, task_id)
        session = self.sessions[task_id]
        session.terminated = True
        await stop_process(session.process)
        return {
            "termination_requested": True,
            "pid": session.process.pid,
            "exit_code": session.process.returncode,
        }
