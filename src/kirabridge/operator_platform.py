"""OS process observation/execution and the authenticated local MCP transport."""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path

from kirabridge.bridge_core.models import BridgeError
from kirabridge.local_runtime import peer
from kirabridge.mcp_gateway.client import MCPClientPool


class LocalDaemonClient:
    def __init__(self, config):
        self.config = config

    async def call(self, tool, arguments=None, principal="local", timeout=8):
        # Discovery awaits the same terminal query as the session tools.
        if tool in {"session_catalog", "session_read", "agent_inventory"}:
            from kirabridge.terminal_queries import TERMINAL_QUERY_SECONDS

            timeout = max(timeout, TERMINAL_QUERY_SECONDS + 2)
        async with self.session(principal, timeout) as invoke:
            return await invoke(tool, arguments)

    @asynccontextmanager
    async def session(self, principal="local", timeout=8):
        """One owned transport for a serial operation. Never reconnect or replay."""
        endpoint = peer(self.config(), principal)
        owner = asyncio.current_task()

        async def invoke(tool, arguments=None):
            if asyncio.current_task() is not owner or peer(self.config(), principal) != endpoint:
                raise BridgeError("session_changed", "Daemon identity changed during operation")
            result = await pool.call("daemon", tool, arguments or {})
            value = result.structuredContent
            if (
                result.isError
                or not isinstance(value, dict)
                or (value.get("error") and "id" not in value)
            ):
                error = value.get("error", {}) if isinstance(value, dict) else {}
                failure = BridgeError(
                    error.get("code", "daemon_response"),
                    error.get("message", "Die Bridge hat nicht geantwortet"),
                )
                if isinstance(value, dict) and isinstance(value.get("diagnostic"), dict):
                    failure.diagnostic = value["diagnostic"]
                raise failure
            return value

        async with MCPClientPool(call_timeout=timeout) as pool:
            await pool.connect(endpoint)
            yield invoke


class LocalProcessPlatform:
    async def command(self, *argv, timeout=8):
        child = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            async with asyncio.timeout(timeout):
                out, err = await child.communicate()
            return child.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
        finally:
            if child.returncode is None:
                child.kill()
                await child.wait()

    async def processes(self):
        code, text, _ = await self.command("/bin/ps", "-axo", "uid=,pid=,ppid=,ucomm=,args=")
        if code:
            raise BridgeError("process_observation", "Prozesszustände konnten nicht gelesen werden")
        rows = []
        for line in text.splitlines():
            parts = line.strip().split(None, 4)
            if len(parts) == 5 and parts[0] == str(os.getuid()):
                rows.append(
                    {
                        "pid": int(parts[1]),
                        "ppid": int(parts[2]),
                        "comm": Path(parts[3]).name,
                        "args": parts[4],
                    }
                )
        return rows
