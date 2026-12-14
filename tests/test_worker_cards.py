"""The local worker projection never relies on membership or process busy flags."""

import asyncio
import hashlib
import json
import time
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_mcp import http_bridge  # noqa: F401

from kirabridge import worker_cards
from kirabridge.bridge_core.config import VisibleTerminalBinding
from kirabridge.bridge_core.models import BridgeError, canonical
from kirabridge.mcp_gateway.client import MCPClientPool, Peer


def native(index=1, cli="codex"):
    return {
        "transport": "terminal_app",
        "pane_id": f"terminal:20:ttys00{index}",
        "tty": f"/dev/ttys00{index}",
        "window_id": 20,
        "expected_pid": 100 + index,
        "process_owner_verified": True,
        "busy": True,
        "processes": [{"pid": 100 + index, "name": "zsh"}, {"pid": 200 + index, "name": cli}],
    }


def generation(pids):
    return {p: dict(pid=p, boot="12345678", birth="123") for p in pids}


@pytest.fixture
def direct(bridge, config, monkeypatch):
    config.principals["local"].approval_mode = "automatic"
    config.principals["local"].capabilities.append("session.inspect")
    monkeypatch.setattr(worker_cards, "fresh_generations", generation)
    terminal = SimpleNamespace(
        available=True,
        catalog=AsyncMock(return_value=[native()]),
        read=AsyncMock(return_value="›\nGPT-5"),
    )
    bridge.sessions.terminal_app = terminal
    return terminal


async def observe(bridge):
    return await bridge.terminal_queries.execute(
        "local",
        "session.catalog",
        {"transport": "terminal_app"},
        projection=partial(worker_cards.snapshot, bridge),
    )


async def test_direct_terminal_state_changes_one_card_no_binding_or_transcript(
    http_bridge,  # noqa: F811
    direct,
):
    bridge, endpoint = http_bridge
    async with MCPClientPool() as clients:
        await clients.connect(Peer("local", url=endpoint, token="local-test-" + "a" * 40))
        for frame, state in [
            ("›\nGPT-5", "ready"),
            ("• Working (2s • esc to interrupt)\n›\nGPT-5", "working"),
            ("Approval required\n›\nGPT-5", "blocked"),
            ("› private draft\nGPT-5", "unknown"),
            ("• Working (2s • esc to interrupt)\n\nOld output\n›\nGPT-5", "ready"),
        ]:
            direct.read.return_value = "PRIVATE\n" + frame
            result = await clients.call(
                "local",
                "session_catalog",
                {
                    "transport": "terminal_app",
                    "workers": True,
                },
            )
            assert result.structuredContent == {
                "complete": True,
                "workers": [
                    {
                        "pane_id": "terminal:20:ttys001",
                        "expected_pid": 101,
                        "agent_pid": 201,
                        "generation": hashlib.sha256(b'["12345678",201,"123"]').hexdigest(),
                        "cli": "codex",
                        "assignment": None,
                        "state": state,
                    }
                ],
            }
            assert "PRIVATE" not in str(result.content)
        assert not bridge.config.visible_handoffs.bindings
        direct.catalog.return_value = []
        assert (await observe(bridge))["workers"] == []


async def test_distinct_tabs_and_ambiguous_or_incomplete_views(bridge, direct):
    direct.catalog.return_value = [native(), native(2), native(3, "zsh"), native(4, "qwen-code")]
    cards = (await observe(bridge))["workers"]
    assert [(c["cli"], c["agent_pid"]) for c in cards] == [
        ("codex", 201),
        ("codex", 202),
        ("qwen", 204),
    ]
    direct.read.reset_mock()
    conflict = native(2)
    conflict["processes"].append({"name": "claude", "pid": 601})
    direct.catalog.return_value = [
        native(),
        native(),
        conflict,
        dict(native(4), identity_ambiguous=True),
    ]
    assert (await observe(bridge))["workers"] == []
    direct.catalog.return_value = [native()]
    direct.last_catalog_incomplete = True
    assert await observe(bridge) == {"complete": False, "workers": []}
    direct.read.assert_not_awaited()


async def test_failed_or_changed_observation_never_pulses(bridge, direct, monkeypatch):
    direct.read.side_effect = BridgeError("unavailable", "test")
    assert (await observe(bridge))["workers"][0]["state"] == "unknown"
    direct.read.side_effect = None
    direct.read.return_value = "• Working (2s • esc to interrupt)\n›\nGPT-5"
    calls = iter([generation((101, 201)), None])
    monkeypatch.setattr(worker_cards, "fresh_generations", lambda pids: next(calls))
    assert (await observe(bridge))["workers"][0]["state"] == "unknown"


async def test_task_is_scoped_to_generation_and_delivery_is_not_work(bridge, direct):
    binding = VisibleTerminalBinding(
        pane_id="terminal:20:ttys001", expected_pid=101, agent_pid=201, ready_pattern="›"
    )
    bridge.config.visible_handoffs.bindings["codex"] = binding
    db = bridge.store.db
    db.execute(
        "INSERT INTO visible_handoffs VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            "work-1",
            "local",
            "codex",
            "test",
            canonical(binding.model_dump()),
            "msg-1",
            "confirmed",
            1,
            1,
            "{}",
        ),
    )
    assert (await observe(bridge))["workers"][0]["assignment"] is None
    db.execute(
        "INSERT INTO binding_generations VALUES (?,?,?,?,?,?,?)",
        (
            binding.pane_id,
            101,
            201,
            "codex",
            json.dumps(generation((101, 201))),
            1,
            "exact_match_bootstrap",
        ),
    )
    card = (await observe(bridge))["workers"][0]
    assert (card["assignment"], card["state"]) == ("work-1", "ready")
    db.execute("UPDATE visible_handoffs SET state='completed' WHERE id='work-1'")
    card = (await observe(bridge))["workers"][0]
    assert (card["assignment"], card["state"]) == (None, "ready")
    db.execute("UPDATE visible_handoffs SET updated=? WHERE id='work-1'", (time.time(),))
    card = (await observe(bridge))["workers"][0]
    assert (card["assignment"], card["state"]) == ("work-1", "done")


async def test_slow_tab_does_not_remove_other_cards(bridge, direct):
    direct.catalog.return_value = [native(), native(2)]

    async def read(pane):
        if pane.endswith("002"):
            await asyncio.Event().wait()
        return "›\nGPT-5"

    direct.read.side_effect = read
    catalog = await bridge.sessions.catalog("local", transport="terminal_app")
    result = await worker_cards.snapshot(bridge, catalog, asyncio.get_running_loop().time() + 1.15)
    assert [w["state"] for w in result["workers"]] == ["ready", "unknown"]


async def test_read_permission_is_separate_from_catalog(bridge, direct, config):
    config.principals["local"].approval_mode = "manual"
    config.principals["local"].automatic_operations = ["session.catalog"]
    card = (await observe(bridge))["workers"][0]
    assert card["state"] == "unknown"
    direct.read.assert_not_awaited()


async def test_worker_projection_is_local_only(http_bridge, direct):  # noqa: F811
    _, endpoint = http_bridge
    async with MCPClientPool() as clients:
        await clients.connect(Peer("other", url=endpoint, token="other-test-" + "b" * 40))
        result = await clients.call(
            "other", "session_catalog", {"transport": "terminal_app", "workers": True}
        )
        assert result.structuredContent["error"]["code"] == "forbidden"
    direct.catalog.assert_not_awaited()
    direct.read.assert_not_awaited()


async def test_worker_exit_requires_kernel_confirmation():
    # A real, private process stands in for the CLI. No user terminal is touched.
    import sys

    child = await asyncio.create_subprocess_exec(
        sys.executable, "-c", "import sys; sys.stdin.read()", stdin=asyncio.subprocess.PIPE
    )
    inventory = worker_cards.WorkerInventory()
    service = SimpleNamespace(rpc=AsyncMock())

    async def poll(workers, complete=True):
        service.rpc.return_value = {"complete": complete, "workers": workers}
        return json.loads((await inventory.response(service)).body)["ended"]

    try:
        assert await poll([{"agent_pid": child.pid}]) == []
        assert await poll([], complete=False) == []
        assert await poll([]) == []  # Filtered, still running.
    finally:
        child.stdin.close()
        await child.wait()
    assert await poll([], complete=False) == []
    assert await poll([]) == [child.pid]
    assert await poll([]) == [child.pid]  # A second reader missed the transition.
