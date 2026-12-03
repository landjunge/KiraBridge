# Imported fixture is supplied by pytest.
# ruff: noqa: F811

import asyncio
import json
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_mcp import http_bridge  # noqa: F401 -- existing private HTTP bridge fixture

from kirabridge.bridge_core.config import VisibleTerminalBinding
from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.mcp_gateway.client import MCPClientPool, Peer
from kirabridge.session_identity import issue
from kirabridge.workplan_loop import CONTINUATION_TEXT
from kirabridge.workplan_qwen import (
    QwenWorkplanBinding,
    QwenWorkplanHooks,
    QwenWorkplanScope,
    hook_payload,
    qwen_hook_settings,
    transcript_tip_matches,
)

NOW = 1_800_000_000
TEXT = "Ergebnis geprüft.\nAuftrag nicht abgearbeitet"
PROMPT = "qwen-native########1"


@pytest.fixture
def binding(tmp_path):
    root = tmp_path.resolve()
    return QwenWorkplanBinding(
        "qwen",
        "qwen#2",
        "qwen-native",
        str(root),
        str(root / "qwen-native.jsonl"),
        "pane-1",
        42,
        43,
        "generation-1",
        "whiteboard-1",
        "qwen-test",
    )


def event(binding, name, stamp, **fields):
    return {
        "hook_event_name": name,
        "session_id": binding.native_session,
        "cwd": binding.cwd,
        "transcript_path": binding.transcript_path,
        "timestamp": datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
        **fields,
    }


def submit(hooks, binding, stamp=NOW, prompt=PROMPT):
    return hooks.accept(
        binding,
        event(binding, "UserPromptSubmit", stamp, prompt_id=prompt),
        received_at=stamp + 0.1,
    )


def stop(hooks, binding, stamp=NOW + 1, prompt=PROMPT):
    return hooks.accept(
        binding,
        event(
            binding,
            "Stop",
            stamp,
            prompt_id=prompt,
            last_assistant_message=TEXT,
            stop_hook_active=False,
        ),
        received_at=stamp + 0.1,
    )


def idle(hooks, binding, stamp=NOW + 2):
    notice = event(binding, "Notification", stamp, notification_type="idle_prompt")
    return hooks.accept(binding, notice, received_at=stamp + 0.1), notice


def test_native_submit_to_stop_to_idle_consumes_turn_once(binding):
    hooks = QwenWorkplanHooks()
    assert submit(hooks, binding) is None
    context = hooks.context(binding, PROMPT)
    assert context["session_id"] == binding.session_id
    assert context["thread_id"] == binding.native_session
    assert context["whiteboard_id"] == binding.whiteboard_id
    assert stop(hooks, binding) is None
    with pytest.raises(BridgeError):
        hooks.context(binding, PROMPT)
    turn, notice = idle(hooks, binding)
    assert turn.turn_id == context["turn_id"]
    assert turn.final_text == TEXT
    assert hooks.unchanged(turn, notice)
    assert idle(hooks, binding)[0] is None
    assert hooks.unchanged(turn, notice)
    submit(hooks, binding, NOW + 3, "newer")
    assert not hooks.unchanged(turn, notice)


def test_scoped_hook_fragment_and_input_drop_unrelated_content(binding):
    settings = qwen_hook_settings("/Example Install/kirabridge", "/Private Workspace/config.toml")
    assert set(settings["hooks"]) == {"UserPromptSubmit", "Stop", "StopFailure", "Notification"}
    notification = settings["hooks"]["Notification"][0]
    assert notification["matcher"] == "^idle_prompt$"
    assert notification["hooks"][0]["command"] == (
        "'/Example Install/kirabridge' --config '/Private Workspace/config.toml' "
        "workplan-loop qwen-hook"
    )
    submit = event(binding, "UserPromptSubmit", NOW, prompt_id=PROMPT, prompt="private prompt")
    assert "prompt" not in hook_payload(json.dumps(submit).encode())


def test_old_stop_cannot_continue_newer_or_replaced_session(binding):
    hooks = QwenWorkplanHooks()
    submit(hooks, binding)
    submit(hooks, binding, NOW + 2, "newer")
    stop(hooks, binding, NOW + 1)
    assert idle(hooks, binding, NOW + 3)[0] is None
    stop(hooks, binding, NOW + 4, "newer")
    assert idle(hooks, replace(binding, generation="generation-2"), NOW + 5)[0] is None


def test_repeated_stop_or_failure_invalidates_earlier_stop(binding):
    hooks = QwenWorkplanHooks()
    submit(hooks, binding)
    stop(hooks, binding)
    stop(hooks, binding, NOW + 2)
    assert idle(hooks, binding, NOW + 3)[0] is None
    submit(hooks, binding, NOW + 4, "next")
    stop(hooks, binding, NOW + 5, "next")
    failure = event(binding, "StopFailure", NOW + 6, prompt_id="next")
    assert hooks.accept(binding, failure, received_at=NOW + 6) is None
    assert idle(hooks, binding, NOW + 7)[0] is None


def test_foreign_payload_is_refused_and_stale_stop_is_ignored(binding):
    hooks = QwenWorkplanHooks()
    submit(hooks, binding)
    foreign = event(binding, "Stop", NOW + 1, prompt_id=PROMPT, agent_id="subagent")
    with pytest.raises(BridgeError):
        hooks.accept(binding, foreign, received_at=NOW + 1)
    stale = event(
        binding,
        "Stop",
        NOW + 1,
        prompt_id=PROMPT,
        last_assistant_message=TEXT,
        stop_hook_active=False,
    )
    assert hooks.accept(binding, stale, received_at=NOW + 100) is None
    assert idle(hooks, binding, NOW + 101)[0] is None


def test_transcript_latest_foreground_reply_and_prompt_must_match(binding):
    hooks = QwenWorkplanHooks()
    submit(hooks, binding)
    stop(hooks, binding)
    turn, _ = idle(hooks, binding)
    path = turn.binding.transcript_path
    common = {"sessionId": binding.native_session, "cwd": binding.cwd, "version": "0.28.6"}
    user = {**common, "type": "user", "promptId": PROMPT}
    response = {
        **common,
        "type": "assistant",
        "model": binding.model,
        "message": {"parts": [{"text": TEXT}]},
    }
    with open(path, "w", encoding="utf-8") as transcript:
        transcript.write("\n".join(map(json.dumps, [user, response])) + "\n")
    assert transcript_tip_matches(turn)
    assert not transcript_tip_matches(replace(turn, binding=replace(binding, model="other")))
    with open(path, "a", encoding="utf-8") as transcript:
        transcript.write(json.dumps({**user, "promptId": "newer"}) + "\n")
    assert not transcript_tip_matches(turn)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "condition", ["ready", "rerendered", "busy", "newer", "changed_board", "blocked_after_paste"]
)
async def test_exact_immediate_literal_flow(binding, monkeypatch, condition):
    generations = {
        42: {"pid": 42, "boot": "boot", "birth": 42},
        43: {"pid": 43, "boot": "boot", "birth": 43},
    }
    binding = replace(binding, pane_id="terminal:1:ttys001", generation=digest(generations))
    hooks = QwenWorkplanHooks()
    submit(hooks, binding)
    stop(hooks, binding)
    turn, notice = idle(hooks, binding)
    monkeypatch.setattr("kirabridge.workplan_qwen.time.time", lambda: NOW + 2.2)
    monkeypatch.setattr(
        "kirabridge.permissions.decision", lambda *_args, **_kw: {"automatic": True}
    )
    common = {"sessionId": binding.native_session, "cwd": binding.cwd, "version": "0.28.6"}
    Path(binding.transcript_path).write_text(
        json.dumps({**common, "type": "user", "promptId": PROMPT})
        + "\n"
        + json.dumps(
            {
                **common,
                "type": "assistant",
                "model": binding.model,
                "message": {"parts": [{"text": TEXT}]},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    terminal = SimpleNamespace(
        pane_id=binding.pane_id, expected_pid=42, agent_pid=43, busy_pattern=""
    )
    proof = ("open", "entry", 1, 1)
    events = []
    lock = asyncio.Lock()
    screen = ">   Type your request, or /usage"
    checked = 0

    @asynccontextmanager
    async def selection(principal, name, actual):
        assert (principal, name, actual) == (binding.principal, "qwen", terminal)
        yield

    async def read_status(*_args):
        nonlocal checked
        checked += 1
        if checked == 2 and condition == "changed_board":
            return (*proof[:2], 2, 1)
        if checked == 3 and condition == "blocked_after_paste":
            return "blocked", "blocking-entry", 2, 1
        return proof

    async def check_target(_principal, _name, actual, *, ready=False):
        assert actual == terminal
        return {
            "text": "─" * 24
            + "\n"
            + screen
            + "\n"
            + "─" * 24
            + "\n➜ Repo · qwen-test\n⏸ Ask permissions (Tab to cycle)"
        }

    async def insert(_principal, args, *, before_transport):
        nonlocal screen
        assert (args.pane_id, args.expected_pid, args.text, args.submit) == (
            binding.pane_id,
            42,
            CONTINUATION_TEXT,
            False,
        )
        await before_transport()
        events.append("paste")
        screen = "> Wrong" if condition == "rerendered" else "> Weitermachen"
        if condition == "newer":
            submit(hooks, binding, NOW + 3, "newer")

    async def enter(_principal, pane_id, expected_pid, *, expected_screen, before_transport):
        await before_transport()
        assert (pane_id, expected_pid) == (binding.pane_id, 42)
        assert "> Weitermachen" in expected_screen
        events.append("return")
        return {"return_sent": True}

    def record(*args):
        events.append(args[1])
        return True

    def settle(*args):
        events.append(args[1])

    bridge = SimpleNamespace(
        config=SimpleNamespace(visible_handoffs=SimpleNamespace(bindings={"qwen": terminal})),
        visible_handoffs=SimpleNamespace(
            fresh_pair=lambda _: generations,
            check_target=check_target,
            observed_ready_at=lambda *_: NOW + 2.2,
        ),
        security=SimpleNamespace(principal=lambda *_: SimpleNamespace(agents=["qwen"])),
        store=SimpleNamespace(assert_accepting=lambda: None),
        workplan_loop=SimpleNamespace(_read_status=read_status, _record=record, _settle=settle),
        sessions=SimpleNamespace(
            lock=lock, agent_selection=selection, insert=insert, press_return=enter
        ),
    )
    if condition == "ready":
        assert await hooks.finish_idle(bridge, turn, notice, lambda: binding) == {
            "return_sent": True
        }
        assert events == ["attempt_unknown", "paste", "return", "sent"]
    else:
        if condition == "busy":
            await lock.acquire()
        codes = {
            "busy": "session_busy",
            "rerendered": "visible_insert_unknown",
            "newer": "workplan_scope_changed",
            "changed_board": "workplan_status_changed",
            "blocked_after_paste": "workplan_status_changed",
        }
        with pytest.raises(BridgeError) as error:
            await hooks.finish_idle(bridge, turn, notice, lambda: binding)
        assert error.value.code == codes[condition]
        assert "return" not in events
        if condition in ("busy", "changed_board"):
            assert events == []
        if condition == "blocked_after_paste":
            assert events == ["attempt_unknown", "paste"]


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["json", "sqlite"])
async def test_real_http_hook_authentication_and_runtime_switch(
    http_bridge, binding, monkeypatch, backend
):
    bridge, endpoint = http_bridge
    monkeypatch.setattr("kirabridge.mcp_gateway.server.sys.platform", "darwin")
    assigned, key = issue(bridge.store, "local", "qwen")
    sibling, sibling_key = issue(bridge.store, "local", "qwen")
    generations = {
        42: {"pid": 42, "boot": "boot", "birth": 42},
        43: {"pid": 43, "boot": "boot", "birth": 43},
    }
    binding = replace(
        binding,
        host_session=assigned,
        principal="local",
        generation=digest(generations),
        pane_id="terminal:1:ttys001",
    )
    terminal = VisibleTerminalBinding(
        pane_id=binding.pane_id, expected_pid=42, agent_pid=43, ready_pattern="Type your request"
    )
    bridge.config.visible_handoffs.bindings["qwen"] = terminal
    bridge.config.threaddesk.enabled = True
    bridge.config.threaddesk.storage = backend
    bridge.config.threaddesk.workspace = binding.cwd
    bridge.config.principals["local"].capabilities += ["session.inspect", "threaddesk.read"]
    bridge.config.workplan_loop.qwen = QwenWorkplanScope(
        principal="local",
        host_session=assigned,
        native_session=binding.native_session,
        workspace=binding.cwd,
        transcript_path=binding.transcript_path,
        pane_id=binding.pane_id,
        expected_pid=42,
        agent_pid=43,
        generation=binding.generation,
        model=binding.model,
        whiteboard_id=binding.whiteboard_id,
        threaddesk_workspace=binding.cwd,
        threaddesk_workspace_id="ws-" + "0" * 32,
    )
    Path(binding.transcript_path).write_text("", encoding="utf-8")
    monkeypatch.setattr(bridge.visible_handoffs, "recorded_generations", lambda *_: generations)
    monkeypatch.setattr(bridge.visible_handoffs, "fresh_pair", lambda _: generations)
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

        def hook(prompt):
            return {"event": event(binding, "UserPromptSubmit", time.time(), prompt_id=prompt)}

        assert (await call("assigned", "workplan_qwen_hook", hook(PROMPT)))["error"]["code"] == (
            "workplan_scope_unavailable"
        )
        assert (await call("sibling", "workplan_qwen_switch", {"enabled": True}))["error"][
            "code"
        ] == ("workplan_hook_binding")
        assert (await call("owner", "workplan_qwen_binding", {}))[
            "generation"
        ] == binding.generation
        assert await call("owner", "workplan_qwen_switch", {"enabled": True}) == {"enabled": True}
        assert (await call("sibling", "workplan_qwen_hook", hook(PROMPT)))["error"]["code"] == (
            "workplan_hook_binding"
        )
        assert (await call("assigned", "workplan_qwen_hook", hook(PROMPT))) == {
            "observed": True,
            "return_sent": False,
        }
        result = await call("assigned", "workplan_loop_context", {})
        assert result["thread_id"] == binding.native_session
        assert result["session_id"] == binding.session_id
        assert result["whiteboard_id"] == binding.whiteboard_id
        assert await call("owner", "workplan_qwen_switch", {"enabled": False}) == {"enabled": False}
        assert (await call("assigned", "workplan_loop_context", {}))["error"]["code"] == (
            "workplan_scope_unavailable"
        )
