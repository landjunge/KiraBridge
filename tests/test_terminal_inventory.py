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


async def test_overlapping_local_worker_clients_share_one_read_slot(bridge, native):
    mac, _ = native
    queries = bridge.terminal_queries
    queries.slots = 1
    started, release = asyncio.Event(), asyncio.Event()

    async def scan():
        started.set()
        await release.wait()
        return [dict(ROW)]

    mac._native_catalog = AsyncMock(side_effect=scan)
    async with asyncio.timeout(5):
        first = asyncio.create_task(queries.local_workers(bridge))
        await started.wait()
        second = asyncio.create_task(queries.local_workers(bridge))
        await asyncio.sleep(0)
        assert queries.active == 0  # one optional display sweep, no explicit reader
        release.set()
        a, b = await asyncio.gather(first, second)
        assert a == b and a is not b and a["workers"]
        assert queries.active == 0
        mac._native_catalog.assert_awaited_once()
        mac.read.assert_awaited_once()
        await queries.local_workers(bridge)
        assert mac._native_catalog.await_count == 2


@pytest.mark.parametrize("slots", [1, 2])
async def test_explicit_read_preempts_worker_sweep_and_preserves_every_display_client(
    bridge, native, slots
):
    mac, _ = native
    queries = bridge.terminal_queries
    queries.slots = slots
    started, cleaned = asyncio.Event(), asyncio.Event()
    calls = []

    async def scan(tty=None):
        calls.append(tty)
        if tty is None:
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()
        assert cleaned.is_set(), "explicit native work must wait for sweep cleanup"
        return [dict(ROW)]

    mac._native_catalog = scan
    async with asyncio.timeout(3):
        first = asyncio.create_task(queries.local_workers(bridge))
        await started.wait()
        other = asyncio.create_task(queries.local_workers(bridge))
        await asyncio.sleep(0)
        result = await queries.execute(
            "local", "session.read", {"pane_id": PANE, "expected_pid": 101}
        )
        assert result["text"] == "›\nGPT-5"
        assert await first == await other == {"complete": False, "workers": []}
    assert calls == [None, "ttys004"]
    assert queries.active == 0 and queries._worker_task is None


async def test_worker_display_defers_to_explicit_reader_and_terminal_mutation(bridge, native):
    mac, _ = native
    queries = bridge.terminal_queries
    started, release = asyncio.Event(), asyncio.Event()

    async def held_scan(tty=None):
        started.set()
        await release.wait()
        return [dict(ROW)]

    mac._native_catalog = AsyncMock(side_effect=held_scan)
    empty = {"complete": False, "workers": []}
    async with bridge.sessions.lock:
        assert await queries.local_workers(bridge) == empty
    mac._native_catalog.assert_not_awaited()
    async with asyncio.timeout(3):
        explicit = asyncio.create_task(queries.execute("local", "session.catalog", {}))
        await started.wait()
        assert await queries.local_workers(bridge) == empty
        release.set()
        assert (await explicit)["sessions"]
    mac._native_catalog.assert_awaited_once()
    assert queries.active == 0


@pytest.mark.parametrize("reason,attempts", [("timeout", 2), ("invalid_json", 1)])
async def test_catalog_only_reobserves_a_transient_native_timeout(bridge, native, reason, attempts):
    mac, _ = native
    failure = BridgeError("session_transport_unavailable", "No response")
    failure.provider_error = {"phase": "native_terminal_read", "reason": reason}
    mac._native_catalog = AsyncMock(side_effect=[failure, [dict(ROW)]])
    result = await bridge.sessions.catalog("local", transport="terminal_app")
    assert mac._native_catalog.await_count == attempts
    assert bool(result["sessions"]) == (attempts == 2)
    mac.focus.assert_not_awaited()
    mac.read.assert_not_awaited()


async def test_identical_direct_native_catalogs_share_capacity_only_while_active(bridge, native):
    mac, _ = native
    queries = bridge.terminal_queries
    queries.slots = 1
    started, release = asyncio.Event(), asyncio.Event()

    async def scan():
        started.set()
        await release.wait()
        return [dict(ROW)]

    def request():
        return queries.execute("local", "session.catalog", {"transport": "terminal_app"})

    mac._native_catalog = AsyncMock(side_effect=scan)
    async with asyncio.timeout(5):
        callers = [asyncio.create_task(request()) for _ in range(6)]
        await started.wait()
        assert queries.active == 1
        callers[0].cancel()
        with pytest.raises(asyncio.CancelledError):
            await callers[0]
        with pytest.raises(BridgeError) as full:
            await queries.execute("local", "session.catalog", {"transport": "tmux"})
        assert full.value.code == "terminal_read_busy"
        release.set()
        answers = await asyncio.gather(*callers[1:])
        assert all(r == answers[0] and r["sessions"] for r in answers)
        assert len({id(r["sessions"]) for r in answers}) == 5
        assert queries.active == 0
        mac._native_catalog.assert_awaited_once()
        await request()
        assert mac._native_catalog.await_count == 2


async def test_legacy_pid_can_resolve_a_shell_but_cannot_authorize_focus(bridge, native):
    mac, _ = native
    mac._native_catalog = AsyncMock(return_value=[dict(ROW, legacy_expected_pid=99)])
    manager = bridge.sessions
    selected = await manager.handoff_selected("local", PANE, 99, resolve_legacy=True)
    assert selected["expected_pid"] == 101
    with pytest.raises(BridgeError, match="Exact terminal identity"):
        await manager.focus("local", PANE, 99)
    mac.front_tab.assert_not_awaited()
    mac.focus.assert_not_awaited()


async def test_input_revoked_during_native_scan_prevents_focus(bridge, native):
    mac, _ = native

    async def revoke(tty):
        bridge.config.principals["local"].capabilities.remove("session.input")
        return [dict(ROW)]

    mac._native_catalog = revoke
    with pytest.raises(BridgeError, match="Capability not granted"):
        await bridge.sessions.focus("local", PANE, 101)
    mac.front_tab.assert_not_awaited()
    mac.focus.assert_not_awaited()
