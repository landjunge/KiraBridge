"""Terminal control waits for a real Core input task with a synthetic transport."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from conftest import request, submit

from kirabridge.bridge_core.models import BridgeError


@pytest.mark.parametrize(
    ("operation", "backend"),
    [("session.focus", "terminal"), ("session.close", "terminal"), ("session.close", "linux")],
)
@pytest.mark.parametrize("change", ["stable", "revoked", "replaced", "uncertain"])
async def test_control_waits_for_input_and_rechecks_selection(
    bridge, config, operation, backend, change
):
    config.principals["local"].capabilities.append("session.inspect")
    config.principals["other"].capabilities.append("session.inspect")
    rows = []
    for window, tty, pid in [(101, "ttys001", 345), (202, "ttys002", 346)]:
        rows.append(
            {
                "pane_id": f"terminal:{window}:{tty}",
                "expected_pid": pid,
                "window_id": window,
                "visual_window_id": window,
                "tty": "/dev/" + tty,
                "tab_count": 1,
                "ui_window_count": 2,
                "transport": "terminal_app",
                "busy": False,
                "processes": [{"pid": pid, "name": "zsh"}],
            }
        )

    input_entered, input_release, control_entered = (asyncio.Event() for _ in range(3))

    async def send(*args, **kwargs):
        assert bridge.sessions.lock.locked()
        input_entered.set()
        await input_release.wait()

    async def control_effect(pane):
        assert bridge.sessions.lock.locked()
        assert bridge.store.get("competing-control")["state"] == "running"
        if change == "uncertain":
            raise BridgeError("fixture_confirmation_lost", "Confirmation lost after the effect")
        return {"closed": True, "remaining": 1}

    native = SimpleNamespace(
        available=True,
        catalog=AsyncMock(side_effect=lambda: [row.copy() for row in rows]),
        process_identity=AsyncMock(return_value="501 ttys001 Sun Nov 1 12:00:00 2026 344 /bin/zsh"),
        send=AsyncMock(side_effect=send),
        front_tab=AsyncMock(return_value={"window_id": 202, "tty": "/dev/ttys002"}),
        focus=AsyncMock(side_effect=control_effect),
        close_tab=AsyncMock(side_effect=control_effect),
    )
    target_row = rows[1]
    if backend == "linux":
        removed = rows.pop()
        target_row = {**removed, "pane_id": "linux:346", "transport": "linux"}
    linux = SimpleNamespace(
        catalog=AsyncMock(side_effect=lambda: [target_row.copy()]),
        close=AsyncMock(side_effect=control_effect),
    )
    bridge.sessions.linux = linux
    bridge.sessions.terminal_app = native
    bridge.tasks.preflight = None

    def claimed(principal, action, row, identifier, **options):
        target = {key: row[key] for key in ("pane_id", "expected_pid")}
        submit(bridge, request(action, {**target, **options}, task_id=identifier), principal)
        task = bridge.store.claim_exact(bridge.tasks.owner, config.lease_seconds, identifier)
        assert task is not None
        return task

    original = claimed("local", "session.input", rows[0], "original-input", text="fixture text")
    control = claimed("other", operation, target_row, "competing-control")

    async def execute(task, running, progress):
        if task["id"] == control["id"]:
            control_entered.set()
        return await bridge._execute_operation(task, running, progress)

    bridge.tasks.executor = execute
    async with asyncio.timeout(2), asyncio.TaskGroup() as tasks:
        tasks.create_task(bridge.tasks._execute(original))
        await input_entered.wait()
        native.catalog.reset_mock()
        pending = tasks.create_task(bridge.tasks._execute(control))
        await control_entered.wait()
        assert not pending.done()
        waiting_state = bridge.store.get(control["id"])["state"]
        native.catalog.assert_not_awaited()
        linux.catalog.assert_not_awaited()
        native.front_tab.assert_not_awaited()
        native.focus.assert_not_awaited()
        native.close_tab.assert_not_awaited()
        linux.close.assert_not_awaited()
        if change == "replaced":
            target_row["expected_pid"] += 100
        elif change == "revoked":
            config.principals["other"].capabilities.remove("session.input")
        input_release.set()

    assert bridge.store.get(original["id"])["state"] == "completed"
    native.send.assert_awaited_once()
    final = bridge.store.get(control["id"])
    observed_states = [event["state"] for event in bridge.events("other", control["id"])["events"]]
    assert final["receipt"] == control["receipt"]
    actions = {
        ("session.focus", "terminal"): native.focus,
        ("session.close", "terminal"): native.close_tab,
        ("session.close", "linux"): linux.close,
    }
    action = actions[(operation, backend)]
    if change == "stable":
        assert final["state"] == "completed"
        action.assert_awaited_once_with(control["args"]["pane_id"])
        assert final["result"]["focused" if operation == "session.focus" else "closed"] is True
        assert observed_states.count("running") == 1
    elif change == "uncertain":
        assert final["state"] == "unknown"
        assert final["error"]["code"] == "fixture_confirmation_lost"
        assert final["evidence"]["automatic_retry"] is False
        assert final["evidence"]["safe_to_retry"] is False
        assert final["evidence"]["last_observation"]["pane_id"] == control["args"]["pane_id"]
        assert final["evidence"]["last_observation"]["evidence_type"] == (
            "terminal_focus" if operation == "session.focus" else "terminal_close"
        )
        assert observed_states.count("running") == 1
        action.assert_awaited_once_with(control["args"]["pane_id"])
    else:
        assert final["state"] == "failed"
        assert final["error"]["code"] == (
            "forbidden" if change == "revoked" else "session_selection_changed"
        )
        native.focus.assert_not_awaited()
        native.close_tab.assert_not_awaited()
        linux.close.assert_not_awaited()
        native.front_tab.assert_not_awaited()
        assert "running" not in observed_states
        assert final["evidence"]["terminal_input_attempted"] is False
        if change == "revoked":
            native.catalog.assert_not_awaited()
            linux.catalog.assert_not_awaited()
    assert waiting_state == "accepted"
    assert not bridge.sessions.lock.locked()
