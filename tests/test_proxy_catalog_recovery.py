import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_mcp_connection_races import attach_connection

from kirabridge.bridge_core.models import BridgeError
from kirabridge.mcp_gateway.client import MCPClientPool, Peer
from kirabridge.mcp_gateway.proxy import DaemonConnection


@pytest.mark.parametrize("held", [False, True])
async def test_catalogue_deadline_retires_only_dispatched_stall(held):
    pool = MCPClientPool(call_timeout=0.05)

    async def stalled(*, cursor):
        await asyncio.Event().wait()

    session = SimpleNamespace(list_tools=AsyncMock(side_effect=stalled), call_tool=AsyncMock())
    _, stop, release = attach_connection(pool, session=session)
    release.set()
    proxy = DaemonConnection(pool, Peer("peer"))
    if held:
        await proxy.catalog_lock.acquire()
    try:
        with pytest.raises(BridgeError) as error:
            await proxy.call_tool("write_once", {})
        assert error.value.code == "peer_catalog_timeout"
        assert error.value.diagnostic["tool_dispatch"] == "no"
        assert error.value.diagnostic["connection_id"] == "first-connection"
        assert stop.is_set() == (not held)
        assert session.list_tools.await_count == int(not held)
        session.call_tool.assert_not_awaited()
    finally:
        if held:
            proxy.catalog_lock.release()
        await pool.disconnect("peer")


def test_terminal_timeout_diagnostics_are_allowlisted():
    from kirabridge.read_query import read_error

    error = BridgeError("session_observation_timeout", "timeout")
    error.provider_error = dict(
        phase="native_process_identity",
        reason="timeout",
        target_state="unconfirmed",
        private="ignored",
    )
    assert read_error(error)["error"] == dict(
        code=error.code,
        message="timeout",
        phase="native_process_identity",
        reason="timeout",
        target_state="unconfirmed",
    )
    error.provider_error = dict(phase="arbitrary", reason="private")
    assert read_error(error)["error"] == dict(code=error.code, message="timeout")


async def test_stalled_refresh_does_not_cancel_or_replay_inflight_write():
    from mcp.types import CallToolResult

    entered, finish = asyncio.Event(), asyncio.Event()

    async def write(name, arguments):
        entered.set()
        await finish.wait()
        return CallToolResult(content=[], structuredContent={"ok": True})

    async def stalled(*, cursor):
        await asyncio.Event().wait()

    pool = MCPClientPool(call_timeout=3)
    session = SimpleNamespace(
        list_tools=AsyncMock(side_effect=stalled), call_tool=AsyncMock(side_effect=write)
    )
    _, stop, release = attach_connection(pool, session=session)
    release.set()
    proxy = DaemonConnection(pool, Peer("peer"))
    active = asyncio.create_task(pool.call("peer", "write_once", {}))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        pool.call_timeout = 0.05
        with pytest.raises(BridgeError) as error:
            await proxy.list_tools()
        assert error.value.code == "peer_catalog_timeout"
        assert not stop.is_set() and pool.catalog_recovery_pending("peer")
        finish.set()
        assert (await active).structuredContent == {"ok": True}
        assert stop.is_set()
        session.call_tool.assert_awaited_once_with("write_once", {})
    finally:
        finish.set()
        await asyncio.gather(active, return_exceptions=True)
        await pool.disconnect("peer")
