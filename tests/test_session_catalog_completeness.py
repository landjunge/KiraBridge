"""Completeness is scoped to one actual catalog observation and its transport."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from kirabridge.bridge_core.models import BridgeError
from kirabridge.session_manager import SessionInput

NATIVE = {"pane_id": "terminal:123:ttys004", "expected_pid": 345, "tty": "/dev/ttys004"}
OWNED = {"pane_id": "linux:456", "expected_pid": 456, "tty": "/dev/pts/0"}


@pytest.fixture
def catalog_manager(bridge, config):
    config.principals["local"].capabilities.append("session.inspect")
    manager = bridge.sessions
    manager.terminal_app = SimpleNamespace(
        available=True,
        catalog=AsyncMock(return_value=[]),
        last_catalog_incomplete=False,
        send=AsyncMock(),
        insert=AsyncMock(),
        press_return=AsyncMock(),
        front_tab=AsyncMock(return_value={"window_id": 123, "tty": NATIVE["tty"]}),
        focus=AsyncMock(),
        close_tab=AsyncMock(),
    )
    manager.tmux = SimpleNamespace(catalog=AsyncMock(return_value=[]))
    manager.linux = SimpleNamespace(catalog=AsyncMock(return_value=[dict(OWNED)]))
    return manager


async def test_empty_catalog_is_complete_and_error_preserves_only_the_timestamp(catalog_manager):
    manager = catalog_manager
    absent = BridgeError("session_transport_unavailable", "fixture unavailable")
    manager.terminal_app.catalog.side_effect = [absent, [], absent, []]
    unknown, complete, stale, recovered = [
        await manager.catalog("local", transport="terminal_app") for _ in range(4)
    ]
    assert unknown["catalog_status"] == "unavailable" and unknown["last_complete_at"] is None
    assert complete["catalog_status"] == "complete" and complete["sessions"] == []
    assert complete["last_complete_at"] == complete["observed_at"]
    observed_at = datetime.fromisoformat(complete["observed_at"])
    assert observed_at.tzinfo == UTC
    assert stale["catalog_status"] == "stale" and stale["sessions"] == []
    assert stale["status"] == absent.code
    assert stale["last_complete_at"] == complete["observed_at"] < stale["observed_at"]
    assert recovered["catalog_status"] == "complete"
    assert recovered["last_complete_at"] == recovered["observed_at"] > stale["observed_at"]


@pytest.mark.parametrize("code", ["session_observation_invalid", "output_limit"])
async def test_rejected_observation_is_incomplete(catalog_manager, code):
    manager = catalog_manager
    manager.terminal_app.catalog.side_effect = BridgeError(code, "fixture invalid output")
    result = await manager.catalog("local", transport="terminal_app")
    assert result["catalog_status"] == "incomplete" and result["sessions"] == []
    assert result["last_complete_at"] is None and result["status"] == code


@pytest.mark.parametrize(
    "operation", ["send", "insert", "press_return", "return_key", "focus", "close_tab"]
)
async def test_partial_matching_row_never_reaches_transport(catalog_manager, operation):
    manager = catalog_manager
    native = manager.terminal_app
    native.catalog.return_value = [dict(NATIVE)]
    native.last_catalog_incomplete = True
    before_transport = AsyncMock()
    exact = SessionInput(
        pane_id=NATIVE["pane_id"], expected_pid=NATIVE["expected_pid"], text="fixture"
    )

    with pytest.raises(BridgeError) as rejected:
        if operation == "send":
            await manager.send("local", exact, before_transport=before_transport)
        elif operation == "insert":
            await manager.insert(
                "local",
                exact.model_copy(update={"submit": False}),
                before_transport=before_transport,
            )
        elif operation == "press_return":
            await manager.press_return("local", exact.pane_id, exact.expected_pid)
        elif operation == "return_key":
            key = exact.model_copy(update={"key": "enter", "text": "", "expected_cursor": "1" * 64})
            await manager.return_key(
                "local", key, expected_screen="fixture", before_transport=before_transport
            )
        else:
            await getattr(manager, operation)(
                "local", exact.pane_id, exact.expected_pid, before_transport=before_transport
            )
    assert rejected.value.code == "session_catalog_incomplete"
    shown = await manager.catalog("local", transport="terminal_app")
    assert shown["catalog_status"] == "incomplete" and shown["truncated"]
    assert shown["last_complete_at"] is None
    assert shown["sessions"][0]["pane_id"] == exact.pane_id
    before_transport.assert_not_awaited()
    for action in (native.send, native.insert, native.press_return, native.focus, native.close_tab):
        action.assert_not_awaited()
    native.front_tab.assert_not_awaited()
    manager.tmux.catalog.assert_not_awaited()
    manager.linux.catalog.assert_not_awaited()


async def test_late_old_selection_cannot_replace_newer_failed_observation(catalog_manager):
    manager = catalog_manager
    initial = await manager.catalog("local", transport="terminal_app")
    started, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def observation():
        nonlocal calls
        calls += 1
        if calls == 1:
            started.set()
            await release.wait()
            return [dict(NATIVE)]
        raise BridgeError("session_observation_timeout", "fixture timeout")

    manager.terminal_app.catalog.side_effect = observation
    async with asyncio.timeout(3):
        pending = asyncio.create_task(manager.selected("local", NATIVE["pane_id"], 345))
        try:
            await started.wait()
            newer = await manager.catalog("local", transport="terminal_app")
        finally:
            release.set()
        with pytest.raises(BridgeError) as rejected:
            await pending
    assert newer["catalog_status"] == "stale"
    assert newer["last_complete_at"] == initial["observed_at"]
    assert rejected.value.code == "session_catalog_stale"
    last = await manager.catalog("local", transport="terminal_app")
    assert last["last_complete_at"] == initial["observed_at"]


async def test_combined_scan_does_not_borrow_a_newer_transport_flag(catalog_manager, monkeypatch):
    manager = catalog_manager
    monkeypatch.setattr("kirabridge.session_manager.sys", SimpleNamespace(platform="darwin"))
    manager.terminal_app.catalog.return_value = [dict(NATIVE)]
    first = await manager.catalog("local")
    assert first["catalog_status"] == "complete"
    tmux_waiting, release = asyncio.Event(), asyncio.Event()

    async def observe_tmux():
        tmux_waiting.set()
        await release.wait()
        return []

    manager.tmux.catalog.side_effect = observe_tmux
    async with asyncio.timeout(3):
        pending = asyncio.create_task(manager.catalog("local"))
        try:
            await tmux_waiting.wait()
            manager.terminal_app.last_catalog_incomplete = True
            newer = await manager.catalog("local", transport="terminal_app")
            assert newer["catalog_status"] == "incomplete"
        finally:
            release.set()
        result = await pending
    assert result["catalog_status"] == "incomplete" and result["sessions"] == []
    assert result["last_complete_at"] == first["observed_at"]
    assert result["transport_observations"]["terminal_app"]["catalog_status"] == "stale"


async def test_tmux_partial_error_does_not_block_an_owned_linux_selection(
    catalog_manager, monkeypatch
):
    manager = catalog_manager
    monkeypatch.setattr("kirabridge.session_manager.sys", SimpleNamespace(platform="linux"))
    manager.tmux.catalog.side_effect = BridgeError("session_catalog_incomplete", "fixture partial")
    manager.terminal_app.last_catalog_incomplete = True
    manager.terminal_app.catalog.return_value = [dict(NATIVE)]
    combined = await manager.catalog("local")
    assert combined["status"] == "available" and combined["catalog_status"] == "incomplete"
    assert combined["last_complete_at"] is None
    per_transport = combined["transport_observations"]
    assert per_transport["terminal_app"]["catalog_status"] == "incomplete"
    assert per_transport["tmux"]["catalog_status"] == "incomplete"
    assert per_transport["linux"]["catalog_status"] == "complete"
    tmux = await manager.catalog("local", transport="tmux")
    assert tmux["catalog_status"] == "incomplete" and tmux["sessions"] == []
    assert manager.linux.catalog.await_count == 1
    assert (await manager.selected("local", OWNED["pane_id"], 456))["pane_id"] == OWNED["pane_id"]
