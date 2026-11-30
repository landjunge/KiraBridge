"""Completeness is scoped to one actual catalog observation and its transport."""

import asyncio
import time
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from conftest import request, submit

from kirabridge.bridge_core.config import VisibleTerminalBinding
from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.session_manager import SessionInput, SessionOpen

NATIVE = {
    "pane_id": "terminal:123:ttys004",
    "expected_pid": 345,
    "tty": "/dev/ttys004",
    "transport": "terminal_app",
}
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


async def test_binding_inventory_replaces_proof_after_an_incomplete_observation(catalog_manager):
    manager = catalog_manager
    binding = VisibleTerminalBinding(
        pane_id=NATIVE["pane_id"],
        expected_pid=NATIVE["expected_pid"],
        agent_pid=789,
        ready_pattern="fixture",
    )
    manager.agent_registry = lambda: ({}, {"qwen": binding})
    manager.terminal_app.catalog.return_value = [
        {**NATIVE, "processes": [{"pid": 789, "name": "qwen"}, {"pid": 790, "name": "qwen-code"}]}
    ]

    assert manager.observed_binding("qwen", binding) == "not_observed"
    complete = await manager.catalog("local", transport="terminal_app")
    assert manager.observed_binding("qwen", binding) == "matched"
    assert [item["cli"] for item in complete["sessions"][0]["cli_processes"]] == ["qwen", "qwen"]

    manager.terminal_app.last_catalog_incomplete = True
    await manager.catalog("local", transport="terminal_app")
    assert manager.observed_binding("qwen", binding) == "incomplete"


async def test_binding_inventory_skips_legacy_ports_and_detects_changed_protocol(catalog_manager):
    manager = catalog_manager
    binding = VisibleTerminalBinding(
        pane_id=NATIVE["pane_id"],
        expected_pid=NATIVE["expected_pid"],
        agent_pid=789,
        ready_pattern="fixture",
        codex_thread_id="9c129320-5ff8-4c51-a405-e6c910197c10",
        codex_rollout_path="/fixture/first.jsonl",
    )
    legacy = SimpleNamespace(**binding.model_dump())
    manager.agent_registry = lambda: ({}, {"codex": legacy})
    manager.terminal_app.catalog.return_value = [
        {**NATIVE, "processes": [{"pid": 789, "name": "codex"}]}
    ]

    result = await manager.catalog("local", transport="terminal_app")
    assert result["catalog_status"] == "complete"
    assert manager.observed_binding("codex", legacy) == "not_observed"
    assert manager.observed_binding("codex", binding) == "not_matched"

    manager.agent_registry = lambda: ({}, {"codex": binding})
    await manager.catalog("local", transport="terminal_app")
    assert manager.observed_binding("codex", binding) == "matched"
    replacement = binding.model_copy(update={"codex_rollout_path": "/fixture/second.jsonl"})
    assert manager.observed_binding("codex", replacement) == "not_matched"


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


@pytest.mark.parametrize(
    ("operation", "update", "error"),
    [
        ("send", "incomplete", "session_catalog_incomplete"),
        ("return_key", "error", "session_catalog_stale"),
        ("focus", "incomplete", "session_catalog_incomplete"),
        ("send", "complete", None),
        ("focus", "other_transport", None),
    ],
)
async def test_catalog_change_is_checked_at_transport_boundary(
    catalog_manager, operation, update, error
):
    manager = catalog_manager
    native = manager.terminal_app
    native.catalog.return_value = [dict(NATIVE)]
    manager.input_release = SimpleNamespace(dispatch=lambda _, args, __: args, sent=Mock())
    exact = {"pane_id": NATIVE["pane_id"], "expected_pid": NATIVE["expected_pid"]}
    before_transport = AsyncMock()
    checking, release = asyncio.Event(), asyncio.Event()

    async def pause_then(result):
        checking.set()
        await release.wait()
        return result

    async def process_identity(*args, **kwargs):
        return await pause_then("501 ttys004 Sun Nov 1 12:00:00 2026 344 /bin/zsh")

    async def prepare_shell_paste(selected):
        return await pause_then({"screen": "fixture", "identities": {}, "snapshot": None})

    async def front_tab():
        return await pause_then({"window_id": 123, "tty": NATIVE["tty"]})

    native.process_identity = process_identity
    native.prepare_shell_paste = prepare_shell_paste
    native.front_tab = front_tab
    if operation == "send":
        dispatch = manager.send(
            "local", SessionInput(**exact, text="fixture"), before_transport=before_transport
        )
    elif operation == "return_key":
        dispatch = manager.return_key(
            "local",
            SessionInput(**exact, key="enter", expected_cursor="0" * 64),
            expected_screen="fixture",
            before_transport=before_transport,
        )
    else:
        dispatch = manager.focus("local", **exact, before_transport=before_transport)

    async with asyncio.timeout(3):
        pending = asyncio.create_task(dispatch)
        try:
            await checking.wait()
            if update == "other_transport":
                manager.tmux.catalog.side_effect = BridgeError("fixture_timeout", "tmux fixture")
                await manager.catalog("local", transport="tmux")
            else:
                native.last_catalog_incomplete = update == "incomplete"
                if update == "error":
                    native.catalog.side_effect = BridgeError("fixture_timeout", "native fixture")
                await manager.catalog("local", transport="terminal_app")
        finally:
            release.set()
        if error is not None:
            with pytest.raises(BridgeError) as rejected:
                await pending
            assert rejected.value.code == error
            before_transport.assert_not_awaited()
            for action in (native.send, native.press_return, native.focus):
                action.assert_not_awaited()
        else:
            await pending
            before_transport.assert_awaited_once()
            getattr(native, operation).assert_awaited_once()


async def test_close_catalog_downgrade_after_running_fails_without_effect(
    catalog_manager, bridge, config, monkeypatch
):
    manager = catalog_manager
    native = manager.terminal_app
    native.catalog.return_value = [
        {
            **NATIVE,
            "visual_window_id": 123,
            "tab_count": 1,
            "ui_window_count": 2,
            "identity_ambiguous": False,
            "selection_ambiguous": False,
        }
    ]

    args = {key: NATIVE[key] for key in ("pane_id", "expected_pid")}
    pending = request("session.close", args, task_id="close-downgrade")
    bridge.tasks.preflight = None
    submit(bridge, pending)
    task = bridge.store.claim_exact(bridge.tasks.owner, config.lease_seconds, pending.task_id)
    assert task
    close_tab = manager.close_tab

    async def close_with_changing_catalog(principal, pane_id, expected_pid, *, before_transport):
        async def downgrade_after_running():
            await before_transport()
            assert bridge.store.get(pending.task_id, principal)["state"] == "running"
            native.last_catalog_incomplete = True
            await manager.catalog(principal, transport="terminal_app")

        return await close_tab(
            principal, pane_id, expected_pid, before_transport=downgrade_after_running
        )

    monkeypatch.setattr(manager, "close_tab", close_with_changing_catalog)
    await bridge.tasks._execute(task)

    result = bridge.store.get(pending.task_id, "local")
    assert result["state"] == "failed"
    assert result["error"]["code"] == "session_catalog_incomplete"
    assert result["error"]["retry_safe"] is False
    assert result["evidence"] == {
        "side_effect_possible": False,
        "terminal_input_attempted": False,
        "automatic_retry": False,
        "provider_error": {
            "reason": "catalog_downgraded",
            "catalog_status": "incomplete",
            "last_complete_at": manager._last_complete_at["terminal_app"],
        },
    }
    native.close_tab.assert_not_awaited()


async def test_owned_window_keeps_its_receipt_if_first_catalog_is_partial(
    catalog_manager, config, monkeypatch
):
    manager = catalog_manager
    monkeypatch.setattr("kirabridge.session_manager.sys", SimpleNamespace(platform="darwin"))
    policy = config.principals["local"]
    manager.authorization = SimpleNamespace(
        principal=Mock(return_value=policy),
        validate_window=Mock(),
        check_window=Mock(),
        window_outcome=Mock(),
    )
    receipt = {"opened": True, "tty": NATIVE["tty"], "window_id": 123}
    native = manager.terminal_app
    native.open = AsyncMock(return_value=receipt)
    native.catalog.return_value = [dict(NATIVE)]
    native.last_catalog_incomplete = True
    with pytest.raises(UncertainExecution) as error:
        await manager.open("local", SessionOpen(cwd=policy.roots[0]), task_id="open-owned")
    assert error.value.code == "session_catalog_incomplete"
    assert error.value.provider_error["creation_receipt"] == receipt
    assert error.value.provider_error["automatic_retry"] is False
    manager.authorization.window_outcome.assert_called_once_with("local", "open-owned", "opened")
    native.open.assert_awaited_once()
    native.catalog.assert_awaited_once()


async def test_agent_start_is_not_confirmed_by_a_partial_catalog(catalog_manager):
    manager = catalog_manager
    native = manager.terminal_app
    native.catalog.return_value = [
        {**NATIVE, "processes": [{"pid": 900, "ppid": 345, "name": "codex"}]}
    ]
    native.last_catalog_incomplete = True
    with pytest.raises(BridgeError) as error:
        await manager._confirm_started_agent(
            NATIVE["tty"], "codex", NATIVE["pane_id"], 345, set(), time.monotonic() + 3
        )
    assert error.value.code == "session_catalog_incomplete"
    native.catalog.assert_awaited_once()
