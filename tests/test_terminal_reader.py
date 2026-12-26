"""One private native read context, with no GUI access or text dispatch."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from kirabridge.bridge_core.models import BridgeError
from kirabridge.platform_adapters import terminal_reader as reader
from kirabridge.platform_adapters.terminal_app import TerminalAppTransport

PANE = "terminal:123:ttys004"


@pytest.fixture
async def scoped(monkeypatch):
    transport = TerminalAppTransport(asyncio.Lock())
    worker = SimpleNamespace(
        stdin=SimpleNamespace(write=Mock(), drain=AsyncMock()), stdout=asyncio.StreamReader()
    )
    spawn = AsyncMock(return_value=worker)
    reap = AsyncMock()
    monkeypatch.setattr(reader.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(reader, "reap_process", reap)
    return transport, worker, spawn, reap


async def test_bound_reader_reuses_only_process_and_never_acts(scoped):
    transport, worker, spawn, reap = scoped
    screen = transport.read_source(PANE)
    catalog = transport.catalog_source("/dev/ttys004")
    async with reader.read_scope(transport, PANE):
        current, command = reader.reader_for(transport, screen)
        assert command == b"R"
        assert reader.reader_for(transport, catalog) == (current, b"C")
        assert reader.reader_for(transport, transport.read_source("terminal:124:ttys004")) is None
        assert reader.reader_for(transport, transport.catalog_source("/dev/ttys005")) is None
        assert reader.reader_for(transport, transport.native_focus(PANE)) is None
        assert reader.reader_for(transport, screen + "\napp.activate()") is None
        assert reader.reader_for(TerminalAppTransport(asyncio.Lock()), screen) is None

        async def nested():
            assert reader.reader_for(transport, screen) is None

        await asyncio.create_task(nested())
        worker.stdout.feed_data(b'[]\n"first"\n"second"\n')
        assert await current.observe(b"C") == []
        assert await current.observe(command) == "first"
        assert await current.observe(command) == "second"
        spawn.assert_awaited_once()
        assert [c.args for c in worker.stdin.write.call_args_list] == [(b"C",), (b"R",), (b"R",)]
        program = spawn.await_args.args[-1]
        assert "app.activate" not in program and "eval(" not in program
    assert reader.reader_for(transport, screen) is None
    reap.assert_awaited_once_with(worker, process_group=False)


async def test_read_timeout_does_not_consume_late_frame(scoped):
    transport, worker, spawn, reap = scoped
    transport.READ_SCRIPT_TIMEOUT = 0.01
    async with reader.read_scope(transport, PANE):
        current, command = reader.reader_for(transport, transport.read_source(PANE))
        with pytest.raises(BridgeError) as failure:
            await current.observe(command)
        assert failure.value.provider_error["reason"] == "timeout"
        worker.stdout.feed_data(b'"stale"\n')
        with pytest.raises(BridgeError, match="Incomplete"):
            await current.observe(command)
        worker.stdin.write.assert_called_once_with(b"R")
    reap.assert_awaited_once()


async def test_cancel_reaps_only_owned_reader(scoped):
    transport, worker, _, reap = scoped
    entered = asyncio.Event()
    worker.stdin.write.side_effect = lambda _: entered.set()

    async def run():
        async with reader.read_scope(transport, PANE):
            current, command = reader.reader_for(transport, transport.read_source(PANE))
            await current.observe(command)

    task = asyncio.create_task(run())
    await asyncio.wait_for(entered.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    reap.assert_awaited_once_with(worker, process_group=False)


@pytest.mark.parametrize("data", [b"[]\n", b'{"error":"private text"}\n', b"invalid\n", None])
async def test_invalid_reply_never_authorizes_a_second_read(scoped, data):
    transport, worker, _, reap = scoped
    async with reader.read_scope(transport, PANE):
        current, command = reader.reader_for(transport, transport.read_source(PANE))
        if data is None:
            worker.stdin.drain.side_effect = BrokenPipeError()
        else:
            worker.stdout.feed_data(data)
        with pytest.raises(BridgeError) as failure:
            await current.observe(command)
        assert "private text" not in str(failure.value)
        with pytest.raises(BridgeError, match="Incomplete"):
            await current.observe(command)
        worker.stdin.write.assert_called_once_with(command)
    with pytest.raises(BridgeError, match="scope changed"):
        await current.observe(command)
    reap.assert_awaited_once()


async def test_transport_checks_every_read_and_keeps_mutations_separate(scoped, monkeypatch):
    from kirabridge.platform_adapters import terminal_app

    transport, worker, spawn, reap = scoped
    monkeypatch.setattr(
        terminal_app, "sys", SimpleNamespace(platform="darwin", exc_info=lambda: (None, None, None))
    )
    transport.desktop.require_interactive = AsyncMock()
    transport.platform_guard = Mock()
    mutation = SimpleNamespace(
        communicate=AsyncMock(return_value=(b'"separate"', b"")), returncode=0
    )
    spawn.side_effect = [worker, mutation]
    cleanup = AsyncMock()
    monkeypatch.setattr(terminal_app, "reap_process", cleanup)
    worker.stdout.feed_data(b'"first"\n"second"\n')
    async with reader.read_scope(transport, PANE):
        assert await transport.read(PANE) == "first"
        assert await transport.native(transport.read_source(PANE), mutation=True) == "separate"
        assert await transport.read(PANE) == "second"
    assert spawn.await_count == 2
    assert transport.platform_guard.call_count == 3
    assert transport.desktop.require_interactive.await_count == 3
    assert worker.stdin.write.call_count == 2
    cleanup.assert_awaited_once_with(mutation, process_group=False)
    reap.assert_awaited_once_with(worker, process_group=False)
