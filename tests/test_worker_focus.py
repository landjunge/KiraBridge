"""Authenticated worker clicks reach only the current, unique Terminal.app tab."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from test_mcp import http_bridge  # noqa: F401

from kirabridge import worker_cards
from kirabridge.approval_console import ORIGIN, ApprovalConsole, signed_token
from kirabridge.mcp_gateway.client import MCPClientPool, Peer
from kirabridge.operator_application import operator_application

AGENT = {"pid": 500, "boot": "boot-test", "birth": "123"}
TARGET = {
    "generation": worker_cards.worker_generation(AGENT),
    "pane_id": "terminal:202:ttys002",
    "expected_pid": 346,
    "agent_pid": 500,
    "cli": "codex",
}
ROUTE = "/api/control/workers/focus"


@pytest.mark.parametrize("outcome", ["focused", "wrong_tab", "replaced_agent", "ambiguous"])
async def test_worker_focus_rechecks_agent_at_dispatch_and_verifies_front_tab(
    http_bridge,  # noqa: F811
    config,
    monkeypatch,
    outcome,
):
    bridge, endpoint = http_bridge
    monkeypatch.setattr(worker_cards, "fresh_generations", lambda pids: {500: AGENT})
    config.principals["local"].approval_mode = "automatic"
    config.principals["local"].capabilities.append("session.inspect")
    bridge.tasks.preflight = None
    row = {
        "pane_id": TARGET["pane_id"],
        "expected_pid": 346,
        "window_id": 202,
        "visual_window_id": 202,
        "tty": "/dev/ttys002",
        "tab_count": 2,
        "tab_index": 2,
        "identity_ambiguous": False,
        "selection_ambiguous": False,
        "transport": "terminal_app",
        "process_owner_verified": True,
        "busy": True,
        "processes": [{"pid": 346, "name": "zsh"}, {"pid": 500, "name": "codex"}],
    }
    other = {"window_id": 202, "tty": "/dev/ttys001"}
    current = {"window_id": 202, "tty": row["tty"]}
    native = SimpleNamespace(
        available=True,
        catalog=AsyncMock(return_value=[row]),
        front_tab=AsyncMock(side_effect=[other, other if outcome == "wrong_tab" else current]),
        focus=AsyncMock(),
    )
    bridge.sessions.terminal_app = native
    calls = []

    async def rpc(name, payload):
        calls.append(name)
        if name == "action_request":
            args = payload["request"]
            assert args["operation"] == "session.focus"
            assert args["arguments"] == TARGET
            if outcome == "replaced_agent":
                row["processes"][1]["pid"] += 1
            if outcome == "ambiguous":
                row["processes"].append({"pid": 501, "name": "claude"})
        else:
            assert name == "read_query"
            assert payload["query"]["operation"] == "task.observe"
        async with MCPClientPool() as clients:
            await clients.connect(Peer("local", url=endpoint, token="local-test-" + "a" * 40))
            return (await clients.call("local", name, payload)).structuredContent

    key = "worker-focus-" + "x" * 48
    app = ApprovalConsole(operator_application(bridge), key)
    monkeypatch.setattr(app.control_center.service, "rpc", rpc)
    headers = {"Authorization": "Bearer " + signed_token(key, "session"), "Origin": ORIGIN}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        assert (await client.post(ROUTE, json=TARGET)).status_code == 401
        assert (await client.get("/api/control/workers")).status_code == 401
        assert (await client.get(ROUTE, headers=headers)).status_code == 405
        foreign = dict(headers, Origin="https://example.invalid")
        assert (await client.post(ROUTE, json=TARGET, headers=foreign)).status_code == 403
        for invalid in [
            dict(TARGET, generation=None),
            dict(TARGET, agent_pid=None),
            dict(TARGET, text="ignored"),
            {},
        ]:
            assert (await client.post(ROUTE, json=invalid, headers=headers)).is_error
        assert calls == []
        response = await client.post(ROUTE, json=TARGET, headers=headers)
    assert response.status_code == 200
    assert response.json() == {"focused": outcome == "focused"}
    assert calls in (["action_request"], ["action_request", "read_query"])
    if outcome in {"replaced_agent", "ambiguous"}:
        native.focus.assert_not_awaited()
        native.front_tab.assert_not_awaited()
    else:
        native.focus.assert_awaited_once_with(TARGET["pane_id"])
        assert native.front_tab.await_count == 2
