# Imported fixtures are supplied by pytest.
# ruff: noqa: F811

import asyncio
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import pytest
from test_mcp import http_bridge  # noqa: F401
from test_workplan_grok import PROMPT, native_turn  # noqa: F401

from kirabridge.bridge_core.config import VisibleTerminalBinding
from kirabridge.bridge_core.models import digest
from kirabridge.mcp_gateway.client import MCPClientPool, Peer
from kirabridge.session_identity import issue
from kirabridge.workplan_grok import grok_hook_settings


@pytest.mark.parametrize("board_state", ["open", "blocked"])
@pytest.mark.parametrize("backend", ["json", "sqlite"])
async def test_visible_grok_http_continues_one_authenticated_turn(
    http_bridge, native_turn, monkeypatch, board_state, backend
):
    bridge, endpoint = http_bridge
    _, profile, rows, write, start, stop, idle = native_turn
    monkeypatch.setattr("kirabridge.mcp_gateway.server.sys.platform", "darwin")
    assigned, key = issue(bridge.store, "local", "grok")
    sibling, sibling_key = issue(bridge.store, "local", "grok")
    generations = {2: {"pid": 2, "boot": "boot"}, 3: {"pid": 3, "boot": "boot"}}
    terminal = VisibleTerminalBinding(
        pane_id=profile.pane_id,
        expected_pid=2,
        agent_pid=3,
        ready_pattern="❯",
    )
    cfg = bridge.config
    cfg.visible_handoffs.bindings["grok"] = terminal
    cfg.threaddesk.enabled = True
    cfg.threaddesk.storage = backend
    cfg.threaddesk.workspace = profile.cwd
    cfg.principals["local"].capabilities += ["session.inspect", "threaddesk.read", "session.input"]
    cfg.principals["local"].agents.append("grok")
    cfg.principals["local"].approval_mode = "automatic"
    cfg.workplan_loop.grok = profile.model_copy(
        update={
            "principal": "local",
            "host_session": assigned,
            "generation": digest(generations),
        }
    )
    assert cfg.model_dump()["workplan_loop"]["grok"]["host_session"] == assigned
    handoff = bridge.visible_handoffs
    monkeypatch.setattr(handoff, "recorded_generations", lambda *_: generations)
    monkeypatch.setattr(handoff, "fresh_pair", lambda _: generations)
    monkeypatch.setattr(handoff, "observed_ready_at", lambda *_: time.time())
    reviewed = False
    monkeypatch.setattr("kirabridge.workplan_grok._reviewed_process", lambda _: reviewed)
    actions = []
    field = "❯"

    @asynccontextmanager
    async def selection(principal, target, binding):
        assert (principal, target, binding) == ("local", "grok", terminal)
        yield

    async def read_status(principal, scope, receipt):
        assert principal == "local" and scope == cfg.workplan_loop.grok.with_owner_backend(backend)
        assert receipt["turn_id"] == PROMPT
        return board_state, "entry", 1, 1

    async def read_terminal(principal, target, binding, *, ready=False):
        assert (principal, target, binding) == ("local", "grok", terminal)
        return {"text": "╭" + "─" * 60 + "╮\n│ " + field.ljust(59) + "│\n╰" + "─" * 60 + "╯"}

    async def insert(principal, args, *, before_transport):
        nonlocal field
        assert (principal, args.pane_id, args.expected_pid, args.submit) == (
            "local",
            terminal.pane_id,
            2,
            False,
        )
        await before_transport()
        actions.append(args.text)
        field = f"❯ {args.text}"

    async def enter(principal, pane, pid, *, expected_screen, before_transport):
        await before_transport()
        assert (principal, pane, pid) == ("local", terminal.pane_id, 2)
        assert "❯ Weitermachen" in expected_screen
        actions.append("Return")
        return {"return_sent": True}

    monkeypatch.setattr(bridge.sessions, "agent_selection", selection)
    monkeypatch.setattr(bridge.sessions, "insert", insert)
    monkeypatch.setattr(bridge.sessions, "press_return", enter)
    monkeypatch.setattr(handoff, "check_target", read_terminal)
    monkeypatch.setattr(bridge.workplan_loop, "_read_status", read_status)
    token = "local-test-" + "a" * 40
    async with MCPClientPool() as clients:
        await clients.connect(Peer("owner", url=endpoint, token=token))
        await clients.connect(
            Peer("assigned", url=endpoint, token=token, session=f"{assigned}:{key}")
        )
        await clients.connect(
            Peer("sibling", url=endpoint, token=token, session=f"{sibling}:{sibling_key}")
        )

        async def call(peer, tool, args):
            return (await clients.call(peer, tool, args)).structuredContent

        async def hook(peer, event, timestamp):
            payload = {
                **event,
                "timestamp": datetime.fromtimestamp(timestamp, timezone.utc).isoformat(),
            }
            return await call(peer, "workplan_grok_hook", {"event": payload})

        switch = "workplan_grok_switch"
        assert (await hook("assigned", start, time.time()))["error"][
            "code"
        ] == "workplan_scope_unavailable"
        assert (await call("sibling", switch, {"enabled": True}))["error"][
            "code"
        ] == "workplan_hook_binding"
        assert (await call("owner", switch, {"enabled": True}))["error"][
            "code"
        ] == "workplan_hook_binding"
        reviewed = True
        assert (await call("owner", "workplan_grok_binding", {}))["generation"] == digest(
            generations
        )
        assert await call("owner", switch, {"enabled": True}) == {"enabled": True}
        now = time.time()
        assert (await hook("sibling", start, now))["error"]["code"] == "workplan_hook_binding"
        assert (await hook("assigned", {**start, "sessionId": "other"}, now))["error"][
            "code"
        ] == "workplan_hook_binding"
        assert await hook("assigned", start, now) == {"observed": True, "return_sent": False}
        context = await call("assigned", "workplan_loop_context", {})
        assert context["turn_id"] == PROMPT and context["whiteboard_id"] == profile.whiteboard_id
        for row in rows:
            row["timestamp_us"] = int(
                (now + (row["timestamp_us"] / 1_000_000 - 100) / 1000) * 1_000_000
            )
        write()
        stopped = max(time.time() - 0.05, now + 0.0007)
        # Native completion follows the Stop hook.
        rows[-1]["timestamp_us"] = int((stopped + 0.0001) * 1_000_000)
        write()
        await asyncio.sleep(0.01)
        assert await hook("assigned", stop, stopped) == {"observed": True, "return_sent": False}
        assert actions == []
        assert await hook("assigned", idle, time.time()) == {
            "observed": True,
            "return_sent": board_state == "open",
        }
        assert await hook("assigned", idle, time.time()) == {"observed": True, "return_sent": False}
        assert actions == (["Weitermachen", "Return"] if board_state == "open" else [])
        assert bridge.store.db.execute("SELECT COUNT(*) FROM message_jobs").fetchone()[0] == 0
        assert await call("owner", switch, {"enabled": False}) == {"enabled": False}
        assert (await hook("assigned", idle, time.time()))["error"][
            "code"
        ] == "workplan_scope_unavailable"


def test_grok_hook_fragment_uses_exec_args():
    fragment = grok_hook_settings("/Private Install/kirabridge", "/Private Settings/config.toml")
    assert fragment["hooks"]["Notification"] == [
        {
            "matcher": "idle_prompt",
            "hooks": [
                {
                    "type": "command",
                    "command": "/Private Install/kirabridge",
                    "args": [
                        "--config",
                        "/Private Settings/config.toml",
                        "workplan-loop",
                        "grok-hook",
                    ],
                    "timeout": 12,
                }
            ],
        }
    ]
