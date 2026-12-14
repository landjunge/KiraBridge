"""Dead agent bindings are re-checked against one fresh catalogue (read-only)."""

from unittest.mock import AsyncMock

import pytest

from kirabridge.bridge_core.config import VisibleTerminalBinding
from kirabridge.visible_binding import catalog_can_replace


def _binding(pane, expected, agent):
    return VisibleTerminalBinding(
        pane_id=pane, expected_pid=expected, agent_pid=agent, ready_pattern="❯"
    )


def _catalog(rows, state="complete"):
    return {
        "status": "available",
        "transport": "terminal_app",
        "catalog_status": state,
        "sessions": rows,
        "transport_observations": {"terminal_app": {"catalog_status": state}},
    }


async def test_only_missing_bindings_go_through_the_replacement(bridge, monkeypatch):
    bound = {
        "claude": _binding("terminal:11:ttys001", 100, 101),  # still in the catalogue
        "codex": _binding("terminal:22:ttys002", 200, 201),  # gone
        "grok": _binding("terminal:33:ttys003", 300, 301),  # gone
    }
    bridge.config.visible_handoffs.bindings = dict(bound)
    live = [{"pane_id": "terminal:11:ttys001", "expected_pid": 100, "processes": []}]
    catalog = AsyncMock(return_value=_catalog(live))
    monkeypatch.setattr(bridge.sessions, "catalog", catalog)
    replacement = _binding("terminal:44:ttys004", 400, 401)

    async def refreshed(principal, target, binding):
        return (replacement, []) if target == "codex" else (binding, None)

    mock = AsyncMock(side_effect=refreshed)
    monkeypatch.setattr(bridge.visible_handoffs, "refreshed_binding", mock)
    replaced = await bridge.refresh_agent_bindings_once()
    assert replaced == ["codex"]
    catalog.assert_awaited_once_with("local", transport="terminal_app")
    assert [call.args[1] for call in mock.await_args_list] == ["codex", "grok"]


async def test_an_unavailable_terminal_or_a_failing_replacement_never_raises(bridge, monkeypatch):
    bridge.config.visible_handoffs.bindings = {"codex": _binding("terminal:22:ttys002", 200, 201)}
    monkeypatch.setattr(bridge.sessions, "catalog", AsyncMock(side_effect=RuntimeError("down")))
    assert await bridge.refresh_agent_bindings_once() == []
    monkeypatch.setattr(bridge.sessions, "catalog", AsyncMock(return_value=_catalog([])))
    monkeypatch.setattr(
        bridge.visible_handoffs, "refreshed_binding", AsyncMock(side_effect=RuntimeError("x"))
    )
    assert await bridge.refresh_agent_bindings_once() == []


async def test_no_bindings_means_no_catalogue_read(bridge, monkeypatch):
    bridge.config.visible_handoffs.bindings = {}
    catalog = AsyncMock(return_value={"sessions": []})
    monkeypatch.setattr(bridge.sessions, "catalog", catalog)
    assert await bridge.refresh_agent_bindings_once() == []
    catalog.assert_not_awaited()


@pytest.mark.parametrize("state", ["incomplete", "stale", "unavailable"])
async def test_unproven_native_sweep_publishes_unknown_without_using_rows(
    bridge, monkeypatch, state
):
    same = _binding("terminal:11:ttys001", 100, 101)
    missing = _binding("terminal:22:ttys002", 200, 201)
    bindings = {"claude": same, "codex": missing}
    bridge.config.visible_handoffs.bindings = dict(bindings)
    row = {
        "pane_id": same.pane_id,
        "expected_pid": same.expected_pid,
        "processes": [{"name": "claude", "pid": same.agent_pid}],
    }
    bridge.visible_handoffs.record_presence("local", "claude", "available", same, {})
    before = bridge.visible_handoffs.presence("claude")
    monkeypatch.setattr(bridge.sessions, "catalog", AsyncMock(return_value=_catalog([row], state)))
    refresh, rehome = AsyncMock(), AsyncMock()
    monkeypatch.setattr(bridge.visible_handoffs, "refreshed_binding", refresh)
    monkeypatch.setattr(bridge.visible_handoffs, "rehome_binding", rehome)

    assert await bridge.refresh_agent_bindings_once() == []
    known = bridge.visible_handoffs.presence("claude")
    assert known["state"] == "available"
    assert known["observed_at"] == before["observed_at"]
    assert known["binding"] == before["binding"]
    assert known["evidence"]["last_unproven"]["reason"] == "catalog_" + state
    missing_presence = bridge.visible_handoffs.presence("codex")
    assert missing_presence["state"] == "unknown"
    assert missing_presence["evidence"]["reason"] == "catalog_" + state
    assert bridge.config.visible_handoffs.bindings == bindings
    refresh.assert_not_awaited()
    rehome.assert_not_awaited()


@pytest.mark.parametrize("state", ["stale", "complete"])
async def test_sweep_does_not_publish_for_a_binding_changed_during_read(bridge, monkeypatch, state):
    binding = _binding("terminal:11:ttys001", 100, 101)
    bridge.config.visible_handoffs.bindings = {"claude": binding}

    async def catalog(principal, *, transport):
        binding.agent_pid = 500
        bridge.visible_handoffs.record_presence(
            "local", "claude", "available", binding, {"reason": "operator_binding"}
        )
        return _catalog([], state)

    monkeypatch.setattr(bridge.sessions, "catalog", catalog)
    refresh = AsyncMock()
    monkeypatch.setattr(bridge.visible_handoffs, "refreshed_binding", refresh)
    assert await bridge.refresh_agent_bindings_once() == []
    presence = bridge.visible_handoffs.presence("claude")
    assert presence["state"] == "available" and presence["evidence"]["reason"] == "operator_binding"
    refresh.assert_not_awaited()


def test_only_current_complete_native_observation_can_replace():
    assert catalog_can_replace(_catalog([]))
    assert not catalog_can_replace({"status": "available", "catalog_status": "stale"})
    assert not catalog_can_replace({**_catalog([]), "catalog_status": "stale"})
    assert not catalog_can_replace({**_catalog([]), "catalog_status": "incomplete"})
    combined = _catalog([])
    combined.update(
        transport="terminal_app",  # Legacy route when native rows exist and tmux failed.
        catalog_status="incomplete",
        transport_errors={"tmux": {"code": "session_transport_unavailable"}},
    )
    combined["transport_observations"]["tmux"] = {"catalog_status": "unavailable"}
    assert catalog_can_replace(combined)
    combined["transport_observations"]["terminal_app"]["catalog_status"] = "stale"
    assert not catalog_can_replace(combined)
