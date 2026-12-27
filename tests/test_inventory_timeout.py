"""CLI discovery waits for the bounded terminal read without changing write deadlines."""

from contextlib import asynccontextmanager

import pytest

from kirabridge import terminal_queries
from kirabridge.operator_platform import LocalDaemonClient


@pytest.mark.asyncio
async def test_inventory_allows_terminal_budget_without_replay(monkeypatch):
    client = LocalDaemonClient(lambda: None)
    calls = []

    @asynccontextmanager
    async def session(principal, timeout):
        async def invoke(tool, arguments):
            calls.append((tool, timeout))

        yield invoke

    monkeypatch.setattr(terminal_queries, "TERMINAL_QUERY_SECONDS", 29)
    monkeypatch.setattr(client, "session", session)
    await client.call("agent_inventory")
    await client.call("agent_inventory", timeout=45)
    await client.call("action_request")
    assert calls == [("agent_inventory", 31), ("agent_inventory", 45), ("action_request", 8)]
