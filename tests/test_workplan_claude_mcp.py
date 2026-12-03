# Imported fixtures are supplied by pytest.
# ruff: noqa: F811

import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import pytest
from test_mcp import http_bridge  # noqa: F401
from test_workplan_claude import FINAL, PROMPT, SESSION, turn_fixture  # noqa: F401

from kirabridge.bridge_core.config import VisibleTerminalBinding
from kirabridge.bridge_core.models import digest
from kirabridge.mcp_gateway.client import MCPClientPool, Peer
from kirabridge.session_identity import issue
from kirabridge.workplan_claude import ClaudeWorkplanScope, claude_hook_settings


@pytest.mark.parametrize("backend", ["json", "sqlite"])
async def test_visible_claude_mcp_uses_private_session_and_one_verified_return(
    http_bridge, turn_fixture, monkeypatch, backend
):
    bridge, endpoint = http_bridge
    _, event, records, write = turn_fixture
    path = write()
    monkeypatch.setattr("kirabridge.mcp_gateway.server.sys.platform", "darwin")
    assigned, key = issue(bridge.store, "local", "claude")
    sibling, sibling_key = issue(bridge.store, "local", "claude")
    generations = {
        42: {"pid": 42, "boot": "boot", "birth": 42},
        43: {"pid": 43, "boot": "boot", "birth": 43},
    }
    terminal = VisibleTerminalBinding(
        pane_id="terminal:1:ttys001", expected_pid=42, agent_pid=43, ready_pattern="❯"
    )
    cfg = bridge.config
    cfg.visible_handoffs.bindings["local"] = terminal
    cfg.threaddesk.enabled = True
    cfg.threaddesk.storage = backend
    cfg.threaddesk.workspace = event["cwd"]
    cfg.principals["local"].capabilities += ["session.inspect", "threaddesk.read", "session.input"]
    cfg.principals["local"].agents.append("claude")
    cfg.principals["local"].approval_mode = "automatic"
    cfg.workplan_loop.claude = ClaudeWorkplanScope(
        principal="local",
        host_session=assigned,
        native_session=SESSION,
        workspace=event["cwd"],
        transcript_path=str(path),
        pane_id=terminal.pane_id,
        expected_pid=42,
        agent_pid=43,
        generation=digest(generations),
        model="claude-sonnet-5-5",
        whiteboard_id="board-1",
        threaddesk_workspace=event["cwd"],
        threaddesk_workspace_id="ws-" + "0" * 32,
    )
    assert cfg.model_dump()["workplan_loop"]["claude"]["host_session"] == assigned
    handoff = bridge.visible_handoffs
    monkeypatch.setattr(handoff, "recorded_generations", lambda *_: generations)
    monkeypatch.setattr(handoff, "fresh_pair", lambda _: generations)
    monkeypatch.setattr(handoff, "observed_ready_at", lambda *_: time.time())
    inputs = []
    field = "❯"

    @asynccontextmanager
    async def selection(principal, target, binding):
        assert (principal, target, binding) == ("local", "local", terminal)
        yield

    async def read_status(principal, scope, receipt):
        assert principal == "local" and scope == cfg.workplan_loop.claude.with_owner_backend(
            backend
        )
        assert receipt["turn_id"] == PROMPT
        return "open", "entry", 1, 1

    async def read_terminal(principal, target, binding, *, ready=False):
        assert (principal, target, binding) == ("local", "local", terminal)
        return {"text": "──────\n" + field + "\n──────\n"}

    async def insert(principal, args, *, before_transport):
        nonlocal field
        assert (principal, args.pane_id, args.expected_pid, args.submit) == (
            "local",
            terminal.pane_id,
            42,
            False,
        )
        await before_transport()
        inputs.append(args.text)
        field = f"❯ {args.text}"

    async def enter(principal, pane, pid, *, expected_screen, before_transport):
        await before_transport()
        assert (principal, pane, pid) == ("local", terminal.pane_id, 42)
        assert "❯ Weitermachen" in expected_screen
        inputs.append("Return")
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

        async def hook(peer, event_name, **fields):
            return await call(
                peer,
                "workplan_claude_hook",
                {"event": {**event, "hook_event_name": event_name, **fields}},
            )

        assert (await hook("assigned", "UserPromptSubmit"))["error"][
            "code"
        ] == "workplan_scope_unavailable"
        assert (await call("sibling", "workplan_claude_switch", {"enabled": True}))["error"][
            "code"
        ] == "workplan_hook_binding"
        assert (await call("owner", "workplan_claude_binding", {}))["generation"] == digest(
            generations
        )
        assert await call("owner", "workplan_claude_switch", {"enabled": True}) == {"enabled": True}
        assert not bridge.workplan_loop.qwen_hooks.enabled
        assert (await hook("sibling", "UserPromptSubmit"))["error"][
            "code"
        ] == "workplan_hook_binding"
        assert await hook("assigned", "UserPromptSubmit") == {
            "observed": True,
            "return_sent": False,
        }
        context = await call("assigned", "workplan_loop_context", {})
        assert context["turn_id"] == PROMPT and context["whiteboard_id"] == "board-1"
        for record in records:
            record["timestamp"] = datetime.now(timezone.utc).isoformat()
        write()
        assert await hook(
            "assigned",
            "Stop",
            stop_hook_active=False,
            last_assistant_message=FINAL,
            effort={"level": "low"},
        ) == {"observed": True, "return_sent": False}
        assert inputs == []
        assert await hook("assigned", "Notification", notification_type="idle_prompt") == {
            "observed": True,
            "return_sent": True,
        }
        assert await hook("assigned", "Notification", notification_type="idle_prompt") == {
            "observed": True,
            "return_sent": False,
        }
        assert inputs == ["Weitermachen", "Return"]
        assert bridge.store.db.execute("SELECT COUNT(*) FROM message_jobs").fetchone()[0] == 0
        assert (
            bridge.store.db.execute("SELECT state FROM workplan_decisions").fetchone()[0] == "sent"
        )
        assert await call("owner", "workplan_claude_switch", {"enabled": False}) == {
            "enabled": False
        }


def test_claude_scoped_settings_fragment_uses_exec_args():
    settings = claude_hook_settings("/Private Install/kirabridge", "/Private Settings/config.toml")
    notifications = settings["hooks"]["Notification"]
    assert notifications[0]["matcher"] == "^idle_prompt$"
    assert notifications[0]["hooks"][0] == {
        "type": "command",
        "command": "/Private Install/kirabridge",
        "args": ["--config", "/Private Settings/config.toml", "workplan-loop", "claude-hook"],
        "timeout": 12,
    }
