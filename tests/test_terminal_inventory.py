"""One Core, two concurrent views, scoped input checks, no live terminal access."""

import asyncio
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from kirabridge import terminal_inventory, worker_cards
from kirabridge.bridge_core.models import BridgeError

PANE = "terminal:32:ttys004"
ROW = {
    "pane_id": PANE,
    "transport": "terminal_app",
    "window_id": 32,
    "tty": "/dev/ttys004",
    "expected_pid": 101,
    "process_owner_verified": True,
    "busy": True,
    "processes": [{"pid": 101, "name": "zsh"}, {"pid": 202, "name": "codex"}],
}


@pytest.fixture
def native(bridge, monkeypatch):
    manager = bridge.sessions
    bridge.config.principals["local"].capabilities.append("session.inspect")
    bridge.config.principals["local"].approval_mode = "automatic"
    mac = manager.terminal_app
    monkeypatch.setattr(type(mac), "available", property(lambda self: True))
    monkeypatch.setattr(
        "kirabridge.platform_adapters.terminal_app.sys", SimpleNamespace(platform="darwin")
    )
    manager.readiness = None
    manager.linux.catalog = AsyncMock(return_value=[])
    mac.native = AsyncMock(side_effect=AssertionError("unexpected native call"))
    mac.read = AsyncMock(return_value="›\nGPT-5")
    mac.focus = AsyncMock()
    mac.front_tab = AsyncMock(return_value={"window_id": 32, "tty": ROW["tty"]})
    manager.tmux.catalog = AsyncMock(return_value=[])
    births = {101: "101.100000", 202: "202.200000"}

    def kernel(pid, boot=None):
        return {"pid": pid, "boot": "boot-test", "birth": births[pid]}

    monkeypatch.setattr(terminal_inventory, "boot_identity", lambda: "boot-test")
    monkeypatch.setattr(terminal_inventory, "process_generation", kernel)
    monkeypatch.setattr(
        worker_cards, "fresh_generations", lambda pids: {p: kernel(p) for p in pids}
    )
    return mac, births


async def test_worker_and_terminal_share_scan_handoff_checks_birth_after_timeout(bridge, native):
    mac, births = native
    manager = bridge.sessions
    started, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def scan(tty=None):
        calls.append(tty)
        if tty is None:
            started.set()
            await release.wait()
        return [dict(ROW)]

    mac._native_catalog = scan
    async with asyncio.timeout(4):
        overview = asyncio.create_task(
            bridge.terminal_queries.execute(
                "local",
                "session.catalog",
                {"transport": "terminal_app"},
                projection=partial(worker_cards.snapshot, bridge),
            )
        )
        await started.wait()
        terminal = asyncio.create_task(
            bridge.terminal_queries.execute("local", "session.catalog", {})
        )
        await asyncio.sleep(0)
        release.set()
        result, view = await asyncio.gather(overview, terminal)
    assert calls == [None]
    (worker,) = result["workers"]
    assert view["sessions"][0]["pane_id"] == worker["pane_id"] == PANE
    target = {k: worker[k] for k in ("pane_id", "expected_pid", "agent_pid", "cli", "generation")}
    assert manager.native_inventory.known_shell(PANE, 101)["birth"] == births[101]
    mac._native_catalog = AsyncMock(side_effect=TimeoutError())
    failed = await manager.catalog("local", transport="terminal_app")
    assert failed["catalog_status"] == "stale"
    assert manager.native_inventory.known_shell(PANE, 101)["birth"] == births[101]
    mac._native_catalog = scan
    await manager.read_observed("local", PANE, 101)
    births[202] = "202.300000"
    with pytest.raises(BridgeError, match="Worker generation"):
        await manager.focus("local", PANE, 101, worker=target)
    mac.focus.assert_not_awaited()
    births[101] = "101.300000"
    with pytest.raises(BridgeError, match="Shell generation"):
        await manager.handoff_selected("local", PANE, 101)
    assert calls == [None, "ttys004", "ttys004", "ttys004"]


async def test_one_cancelled_reader_cannot_cancel_others_or_publish_a_raced_scan(bridge, native):
    mac, _ = native
    manager = bridge.sessions
    started, release = asyncio.Event(), asyncio.Event()

    async def scan():
        started.set()
        await release.wait()
        return [dict(ROW)]

    mac._native_catalog = AsyncMock(side_effect=scan)

    async def read():
        return await manager.catalog("local", transport="terminal_app")

    async with asyncio.timeout(4):
        first = asyncio.create_task(read())
        await started.wait()
        other = asyncio.create_task(read())
        await asyncio.sleep(0)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        release.set()
        assert (await other)["catalog_status"] == "complete"
        mac._native_catalog.assert_awaited_once()
        release.clear()
        started.clear()
        pending = asyncio.create_task(read())
        await started.wait()
        async with manager.lock:
            pass
        release.set()
        with pytest.raises(BridgeError) as error:
            await pending
        assert error.value.code == "session_catalog_stale"
        assert manager._latest_catalog["terminal_app"] == (1, "complete")


@pytest.mark.parametrize("change", ["missing", "timeout", "revoked"])
async def test_focus_rejects_late_conflict(bridge, native, change):
    mac, _ = native
    manager = bridge.sessions
    mac._native_catalog = AsyncMock(return_value=[dict(ROW)])

    async def intervening_update():
        if change == "revoked":
            bridge.config.principals["local"].capabilities.remove("session.inspect")
            return
        if change == "missing":
            mac._native_catalog.return_value = []
        else:
            mac._native_catalog.side_effect = TimeoutError()
        await manager.catalog("local", transport="terminal_app")

    with pytest.raises(BridgeError):
        await manager.focus("local", PANE, 101, before_transport=intervening_update)
    mac.focus.assert_not_awaited()
    mac.front_tab.assert_awaited_once()
