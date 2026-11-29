"""Existing tmux pane transport. Never creates a server, pane or agent as fallback."""

from __future__ import annotations

import asyncio
import re
import shutil
import sys

from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.platform_adapters import reap_process


class TmuxTransport:
    def __init__(self, environment, *, socket_name=None):
        self.environment, self.socket_name = environment, socket_name
        self.last_catalog_truncated = False
        self.last_catalog_incomplete = False

    async def command(self, *args, mutation=False):
        executable = shutil.which("tmux", path=self.environment["PATH"])
        if not executable:
            raise BridgeError(
                "session_transport_unavailable", "tmux is not installed in configured PATH"
            )
        argv = [executable] + (["-L", self.socket_name] if self.socket_name else []) + list(args)
        try:
            child = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env=self.environment.copy(),
            )
        except OSError:
            raise BridgeError("session_transport_unavailable", "Tmux could not start") from None
        try:
            async with asyncio.timeout(3):
                data = bytearray()
                while len(data) <= 65536:
                    chunk = await child.stdout.read(min(8192, 65537 - len(data)))
                    if not chunk:
                        break
                    data.extend(chunk)
                raw = bytes(data)
                if len(raw) > 65536:
                    raise BridgeError("output_limit", "tmux response exceeds 65536 bytes")
                await child.wait()
                if child.returncode:
                    raise BridgeError(
                        "session_transport_unavailable", "No accessible tmux server or pane"
                    )
                return raw.decode("utf-8", "replace")
        except (TimeoutError, BridgeError) as exc:
            if mutation:
                raise UncertainExecution(
                    "session_input_unknown", "Input outcome unknown; do not resend automatically"
                ) from None
            if isinstance(exc, TimeoutError):
                error = BridgeError(
                    "session_observation_timeout", "Read-only tmux observation timed out"
                )
                error.provider_error = {"phase": "tmux_read", "reason": "timeout"}
                raise error from None
            raise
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
                    "session_transport_unavailable", "Tmux worker cleanup unconfirmed"
                ) from None

    async def catalog(self):
        self.last_catalog_truncated = False
        self.last_catalog_incomplete = True
        raw = await self.command(
            "list-panes",
            "-a",
            "-F",
            "#{pane_id}\t#{pane_pid}\t#{pane_tty}\t#{pane_current_command}",
        )
        lines = raw.splitlines()
        rows, ambiguous = {}, set()
        incomplete = False
        for line in lines[:100]:
            parts = line.split("\t")
            if (
                len(parts) != 4
                or not re.fullmatch(r"%[0-9]+", parts[0])
                or not re.fullmatch(r"[0-9]{1,10}", parts[1])
                or int(parts[1]) == 0
            ):
                incomplete = True
                continue
            pane, pid, tty, command = parts
            if pane in rows or pane in ambiguous:
                rows.pop(pane, None)
                ambiguous.add(pane)
                incomplete = True
                continue
            rows[pane] = dict(
                pane_id=pane,
                expected_pid=int(pid),
                tty=tty,
                command=command,
                agent_identity_verified=False,
            )
        self.last_catalog_truncated = len(lines) > 100
        self.last_catalog_incomplete = incomplete
        return list(rows.values())

    async def read(self, pane_id):
        return await self.command("capture-pane", "-p", "-t", pane_id, "-S", "-200")

    async def insert(self, pane_id, text):
        await self.command("send-keys", "-t", pane_id, "-l", "--", text, mutation=True)

    async def press_return(self, pane_id):
        await self.command("send-keys", "-t", pane_id, "Enter", mutation=True)

    async def send(self, pane_id, text, *, submit, require_idle):
        argv = ["send-keys", "-t", pane_id, "-l", "--", text]
        if submit:
            argv += [";", "send-keys", "-t", pane_id, "Enter"]
        await self.command(*argv, mutation=True)
