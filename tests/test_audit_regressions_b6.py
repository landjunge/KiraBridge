"""Isolated regressions for terminal, delivery and worker lifecycle failures."""

import asyncio
import sqlite3
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from conftest import request
from test_file_transfer import files as files_fixture
from test_file_transfer import prepare, send
from test_mcp_connection_races import attach_connection
from test_queue_management import command as queue_command
from test_queue_management import message
from test_queue_management import queues as queues_fixture
from test_visible_terminal_observation import command as command_fixture

from kirabridge.agent_manager.cli_versions import _probe
from kirabridge.bridge_core.models import BridgeError
from kirabridge.mcp_gateway.client import MCPClientPool
from kirabridge.platform_adapters.linux.owned_terminal import LinuxOwnedTerminal

files = files_fixture
queues = queues_fixture
command = command_fixture


@pytest.mark.asyncio
async def test_last_chunk(files):
    b, _, receiver = files
    async with b:
        prepared, _ = await prepare(files, "last.bin", b"123")
        tid = prepared["result"]["id"]
        chunk = receiver.chunk

        async def pausing(*a):
            result = await chunk(*a)
            b.file_repository.pause("local", tid)
            return result

        receiver.chunk = pausing
        result = await send(b, tid)
        assert result["result"]["state"] == "paused"


async def test_restored(queues, bridge):
    message(bridge)
    await queues.control("local", queue_command(queues, "messages/other", "one"))
    message(bridge, "two")
    page = bridge.messages.receive("other")
    assert not page["messages"]
    history = bridge.messages.conversation("other", "conversation")
    assert [m["id"] for m in history["messages"]] == ["one", "two"]
    with pytest.raises(BridgeError) as exc:
        await queues.control("local", queue_command(queues, "messages/other", "one", "restore"))
    # Explicit cancellation fences the first ticket even before dispatch.
    assert exc.value.code == "state_conflict"
    assert queues.get("local", "messages/other", "one")["hold"]["actor"] == "local"
    # The untouched second ticket has no owner hold to restore.
    with pytest.raises(BridgeError) as exc:
        await queues.control("local", queue_command(queues, "messages/other", "two", "restore"))
    assert exc.value.code == "forbidden"
    assert not queues.get("local", "messages/other", "two")["hold"]
    assert bridge.messages.conversation("other", "conversation") == history
    restored = bridge.messages.receive("other", after=page["next_cursor"])
    assert not restored["messages"]
    assert restored["next_cursor"] == page["next_cursor"]
    assert not bridge.messages.receive("other", after=page["next_cursor"])["messages"]


@pytest.mark.asyncio
async def test_screen(command, monkeypatch):
    b, state, args = command
    transport = b.sessions.terminal_app
    read = transport.read

    async def screen(pane):
        if state["posts"]:
            raise BridgeError("session_transport_unavailable", "screen unavailable")
        return await read(pane)

    monkeypatch.setattr(transport, "read", screen)
    async with b:
        b.prepare("local", request("terminal.visible", args, task_id="screen"))
        task = await b.tasks.wait("local", "screen", 5)
        assert len(state["posts"]) == 1
        assert task["state"] == "completed", (task["state"], task["error"], task["result"])
        assert task["result"]["exit_code"] == 0
        assert task["result"]["output_error"] == "session_transport_unavailable"


@pytest.mark.asyncio
async def test_partial():
    t = LinuxOwnedTerminal()
    t._sessions["p"] = SimpleNamespace(process=SimpleNamespace(returncode=None), master=99)
    data = bytearray()

    def short(fd, buf):
        data.extend(buf[:2])
        return min(2, len(buf))

    with patch("os.write", short):
        await t.send("p", "abcdef", submit=True, require_idle=False)
    assert data == b"abcdef\n"


async def test_no_return_after_partial_failure():
    t = LinuxOwnedTerminal()
    t._sessions["p"] = SimpleNamespace(process=SimpleNamespace(returncode=None), master=99)
    with patch("os.write", side_effect=[2, BlockingIOError]) as write:
        with pytest.raises(BridgeError):
            await t.send("p", "abcdef", submit=True, require_idle=False)
        assert [bytes(c.args[1]) for c in write.call_args_list] == [b"abcdef", b"cdef"]


async def test_eof():
    t = LinuxOwnedTerminal()
    state = SimpleNamespace(master=99, process=SimpleNamespace(returncode=0))
    t._sessions["p"] = state
    with (
        patch("os.read", return_value=b""),
        patch("os.close") as close,
        patch.object(asyncio.get_running_loop(), "remove_reader") as remove,
    ):
        t._on_master(state)
        remove.assert_called_once_with(99)
        assert close.called and "p" not in t._sessions


@pytest.mark.asyncio
async def test_catalog():
    pool = MCPClientPool(call_timeout=0.05)

    async def stall(cursor=None):
        await asyncio.Event().wait()

    _, _, release = attach_connection(pool, session=SimpleNamespace(list_tools=stall))
    release.set()
    pool.catalog_dirty.add("peer")
    orig = pool.list_tools

    async def delayed(peer, **kwargs):
        await asyncio.sleep(0.01)
        return await orig(peer, **kwargs)

    pool.list_tools = delayed
    try:
        with pytest.raises(BridgeError) as exc:
            await pool.call("peer", "bridge_health", {})
        assert exc.value.code == "peer_timeout"
        assert "peer" not in pool.sessions or pool.catalog_recovery_pending("peer")
    finally:
        await pool.close()


@pytest.mark.asyncio
async def test_worker(bridge, monkeypatch):
    d = bridge.team_dispatcher
    bridge.config.team.enabled = True
    bridge.config.team.concurrency = 1
    monkeypatch.setattr(
        d.teams, "inflight", Mock(side_effect=[sqlite3.OperationalError("busy"), []])
    )
    await d.start()
    try:
        await asyncio.sleep(0)
        await d.start()
        assert not d.workers[0].done(), d.workers[0].exception()
    finally:
        await d.stop()


@pytest.mark.asyncio
async def test_cli_cancel():
    entered = asyncio.Event()

    async def read(n):
        entered.set()
        await asyncio.Event().wait()

    child = SimpleNamespace(
        stdout=SimpleNamespace(read=read), returncode=None, kill=Mock(), wait=AsyncMock()
    )
    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=child)):
        task = asyncio.create_task(_probe("/bin/sh"))
        await entered.wait()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert child.kill.called and child.wait.await_count


@pytest.mark.asyncio
async def test_cwd(tmp_path):
    from test_windows_parity_20261106 import Spawner, WindowsConsoleHandoffInput, _manager

    spawner = Spawner()
    manager = _manager(tmp_path, spawner)
    task = {"principal": "local", "operation": "windows.console.handoff"}
    args = WindowsConsoleHandoffInput(
        handoff_id="handoff01", argv=[r"C:\Python314\python.exe", "-c", "print(1)"], cwd=r"C:\Temp"
    )
    await manager.execute(task, args, AsyncMock())
    with pytest.raises(BridgeError):
        await manager.execute(task, args.model_copy(update={"cwd": r"C:\Other"}), AsyncMock())
    assert spawner.calls == 1


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform != "darwin", reason="macOS ZLE")
async def test_zle(bridge):
    channel = bridge.sessions.zle_readiness
    try:
        async with bridge:
            info = await channel.create()
            server = channel.sessions[info["generation"]].server
        assert not server.is_serving()
    finally:
        await channel.close()
