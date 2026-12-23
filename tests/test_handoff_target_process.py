"""Isolated macOS handoff. No Terminal.app, real ps or clipboard access."""

import asyncio
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from kirabridge.bridge_core.models import BridgeError
from kirabridge.platform_adapters import terminal_app
from kirabridge.session_manager import SessionInput


async def test_delayed_target_allows_neighbor_and_never_replays_input(bridge, monkeypatch):
    manager = bridge.sessions
    mac = manager.terminal_app
    bridge.config.principals["local"].capabilities.append("session.inspect")
    monkeypatch.setattr(
        terminal_app, "sys", SimpleNamespace(platform="darwin", exc_info=sys.exc_info)
    )
    monkeypatch.setattr(terminal_app, "reap_process", AsyncMock())
    manager.direct = lambda principal: True
    manager.input_release = SimpleNamespace(
        dispatch=lambda principal, args, task: args, sent=Mock()
    )
    mac.process_identity = AsyncMock(return_value="isolated")
    waiting, release = asyncio.Event(), asyncio.Event()
    calls, posts = [], []
    processes = {"ttys004": 345, "ttys005": 456}
    manager._latest_catalog["terminal_app"] = (7, "stale")
    mac.last_catalog_incomplete = True

    async def spawn(path, selector, tty, flag, fields, **options):
        assert (path, selector, flag) == ("/bin/ps", "-t", "-o")
        calls.append(tty)
        data = f"{os.getuid()} {processes[tty]} 1 {tty} /bin/zsh\n".encode()

        async def read(size):
            nonlocal data
            if not data and tty == "ttys004" and not release.is_set():
                waiting.set()
                await release.wait()
            result, data = data, b""
            return result

        return SimpleNamespace(stdout=SimpleNamespace(read=read), wait=AsyncMock(), returncode=0)

    async def windows(source):
        return [
            {"window_id": 123, "tty": "/dev/" + tty, "busy": False, "script_tab_count": 2}
            for tty in processes
        ]

    async def send(selected, text, identity, *, before_transport, **kwargs):
        await before_transport()
        posts.append((selected["pane_id"], selected["expected_pid"], text))

    monkeypatch.setattr(terminal_app.asyncio, "create_subprocess_exec", spawn)
    mac.native = windows
    mac.send_confirmed = send

    async def deliver(tty):
        args = SessionInput(pane_id="terminal:123:" + tty, expected_pid=processes[tty], text=tty)
        return await manager.send("local", args, task_id=tty)

    async with asyncio.timeout(5):
        async with mac._catalog_lock:
            slow = asyncio.create_task(deliver("ttys004"))
            try:
                await waiting.wait()
                await deliver("ttys005")
                assert posts == [("terminal:123:ttys005", 456, "ttys005")]
            finally:
                release.set()
                await slow
    assert posts == [
        ("terminal:123:ttys005", 456, "ttys005"),
        ("terminal:123:ttys004", 345, "ttys004"),
    ]
    assert calls == ["ttys004", "ttys005", "ttys004"]  # invalidated read only
    assert manager._latest_catalog["terminal_app"] == (7, "stale")
    assert mac.last_catalog_incomplete and mac.handoff_target is None
    processes["ttys004"] = 789
    with pytest.raises(BridgeError) as changed:
        await manager.send(
            "local", SessionInput(pane_id="terminal:123:ttys004", expected_pid=345, text="stale")
        )
    assert changed.value.code == "session_selection_changed"
    assert len(posts) == 2


@pytest.mark.parametrize(
    "status,missing,code",
    [
        (1, True, "session_selection_changed"),
        (1, False, "session_observation_invalid"),
        (2, True, "session_observation_invalid"),
    ],
)
async def test_failed_target_ps_never_retargets(monkeypatch, status, missing, code):
    mac = terminal_app.TerminalAppTransport(asyncio.Lock(), desktop=object())
    mac._ps_catalog = AsyncMock(return_value=(b"", status))
    mac.native = AsyncMock()
    stat = Mock(side_effect=FileNotFoundError if missing else None)
    monkeypatch.setattr(terminal_app, "os", SimpleNamespace(stat=stat))
    with pytest.raises(BridgeError) as error:
        await mac._native_catalog("ttys006")
    assert error.value.code == code
    mac._ps_catalog.assert_awaited_once_with("ttys006")
    mac.native.assert_not_awaited()
    if status == 1:
        stat.assert_called_once_with("/dev/ttys006")
