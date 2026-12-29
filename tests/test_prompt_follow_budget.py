"""Private, read-only follow of a verified paste using a simulated Terminal.app."""

import asyncio

import pytest
from test_session_return import key_visible, literal_visible, visible  # noqa: F401

from kirabridge import terminal_queries
from kirabridge.bridge_core.models import BridgeError
from kirabridge.prompt_receipt import follow_prompt, selection_digest


@pytest.fixture
async def prompt(key_visible, monkeypatch):  # noqa: F811
    bridge, transport, row, _ = key_visible
    sessions = bridge.sessions
    args = {"pane_id": row["pane_id"], "expected_pid": 900}
    identities = {
        pid: await sessions.terminal_app.process_identity(pid, detailed=True) for pid in (900, 901)
    }
    task = {
        "args": dict(args, expected_agent_pid=901, text="hello"),
        "prompt_delivery": {"insertion_verified": True, "return_observed": True},
        "result": {
            "prompt_binding": {
                "adapter": "codex",
                "selection_digest": selection_digest(identities),
                "prior_echo_absent": True,
            }
        },
    }
    monkeypatch.setattr(bridge, "task", lambda *_: task)
    return bridge, transport, args


@pytest.mark.parametrize("overtaken", [False, True])
async def test_follow_reuses_only_current_selection(prompt, monkeypatch, overtaken):
    bridge, transport, args = prompt
    sessions = bridge.sessions
    select = sessions.handoff_selected
    execute = bridge.terminal_queries.execute
    calls = []

    async def selected(*params):
        calls.append(params)
        return await select(*params)

    async def query(*params):
        if overtaken:
            async with sessions.lock:
                pass
        return await execute(*params)

    monkeypatch.setattr(sessions, "handoff_selected", selected)
    monkeypatch.setattr(bridge.terminal_queries, "execute", query)
    result = await follow_prompt(bridge, "chatgpt", "test", args)
    assert result["prompt_observation"]["automatic_retry"] is False
    assert len(calls) == 2 + int(overtaken)
    assert sessions.current_selection() is None
    assert sessions._observation.get() is None
    assert not transport["literal_calls"]


@pytest.mark.parametrize("phase", ["selection", "postcheck"])
async def test_follow_timeout_includes_selection_and_postcheck(prompt, monkeypatch, phase):
    bridge, transport, args = prompt
    sessions = bridge.sessions
    identity = sessions.terminal_app.process_identity
    calls = []

    async def stall(*params, **kwargs):
        calls.append(params)
        if phase == "selection" or len(calls) > 2:
            await asyncio.Event().wait()
        return await identity(*params, **kwargs)

    monkeypatch.setattr(terminal_queries, "TERMINAL_QUERY_SECONDS", 0.1)
    if phase == "selection":
        monkeypatch.setattr(sessions, "handoff_selected", stall)
    else:
        monkeypatch.setattr(sessions.terminal_app, "process_identity", stall)
    async with asyncio.timeout(2):
        with pytest.raises(BridgeError) as error:
            await follow_prompt(bridge, "chatgpt", "test", args)
    assert error.value.code == "terminal_read_timeout"
    assert len(calls) == (1 if phase == "selection" else 3)
    assert sessions.current_selection() is None
    assert sessions._observation.get() is None
    assert not transport["literal_calls"]


async def test_generation_changed_after_read(prompt, monkeypatch):
    bridge, transport, args = prompt
    identity = bridge.sessions.terminal_app.process_identity
    calls = []

    async def changed(pid, **kwargs):
        calls.append(pid)
        result = await identity(pid, **kwargs)
        return result if len(calls) <= 2 else result.replace("2026", "2027")

    monkeypatch.setattr(bridge.sessions.terminal_app, "process_identity", changed)
    with pytest.raises(BridgeError) as error:
        await follow_prompt(bridge, "chatgpt", "test", args)
    assert error.value.code == "visible_target_changed"
    assert len(calls) == 3
    assert not transport["literal_calls"]


@pytest.mark.parametrize(
    "raw,limit,tail,truncated",
    [("äb", 3, "äb", False), ("äb", 2, "b", True), ("a" * 65536, 65536, "a" * 65536, True)],
    ids=["complete", "split-codepoint", "native-boundary"],
)
async def test_history_tail(prompt, raw, limit, tail, truncated):
    bridge, transport, args = prompt
    transport["text"] = raw
    view = await bridge.sessions.read("chatgpt", **args, max_bytes=limit)
    assert view["text"] == tail and view["truncated"] is truncated
