"""Fresh Linux Codex processes, isolated event journal, no external calls."""

import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from conftest import request
from test_agents import fake_cli
from test_event_push import SimulatedHost, push, subscribe  # noqa: F401

from kirabridge.agent_manager.codex_events import CodexEventTurn, require_subscription
from kirabridge.bridge_core.config import AgentConfig
from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.event_push import EventJournal, EventPush

THREAD = "134a8e7f-7e53-4d60-9753-12adabb3d4c7"


async def started():
    turn = CodexEventTurn("probe")
    await turn.observe({"type": "thread.started", "thread_id": THREAD}, AsyncMock())
    await turn.observe({"type": "turn.started"}, AsyncMock())
    return turn


def message(text, **overrides):
    item = {"type": "agent_message", "text": text, "id": "item", **overrides}
    return {"type": "item.completed", "item": item}


@pytest.mark.parametrize(
    "row",
    [
        {"type": "thread.started", "thread_id": THREAD},
        {"type": "turn.started"},
        {"type": "turn.completed", "thread_id": "foreign"},
        message("KB_EVENT blocked 1"),
    ],
)
async def test_reject_ambiguous_exec_turn(row):
    turn = await started()
    await turn.observe(message("KB_EVENT plan_changed 1"), AsyncMock())
    with pytest.raises(UncertainExecution):
        await turn.observe(row, AsyncMock())


async def test_nested_foreign_turn_and_thread_do_not_report():
    turn = await started()
    progress = AsyncMock()
    await turn.observe(dict(message("note"), turn_id="first"), progress)
    for mismatch in [{"turn_id": "other"}, {"thread_id": "other"}]:
        with pytest.raises(UncertainExecution):
            await turn.observe(message("KB_EVENT blocked 1", **mismatch), progress)
    progress.assert_not_awaited()


async def test_commands_and_unstructured_output_are_not_progress():
    progress = AsyncMock()
    turn = await started()
    await turn.observe(message("KB_EVENT blocked 1", type="command_execution"), progress)
    await turn.observe(message("KB_EVENT blocked 1 extra"), progress)
    await turn.observe(message("KB_EVENT blocked 1", phase="final_answer"), progress)
    progress.assert_not_awaited()
    await turn.observe({"type": "turn.completed"}, progress)
    with pytest.raises(UncertainExecution):
        turn.final("KB_EVENT blocked 1")


@pytest.mark.parametrize("ending", ["turn.failed", "error", "turn.completed", None])
async def test_completion_needs_a_matching_final_file_and_clean_turn(ending):
    turn = await started()
    await turn.observe(message("reply"), AsyncMock())
    if ending:
        await turn.observe({"type": ending}, AsyncMock())
    with pytest.raises(UncertainExecution):
        turn.final("wrong" if ending == "turn.completed" else "reply")


async def test_subscription_scope_and_expiry(push, tmp_path):  # noqa: F811
    sub = await subscribe(push)
    target = "push:" + sub["id"]
    task = {"id": "task-1", "principal": "local"}
    state = push.db.execute("PRAGMA database_list").fetchone()[2]

    directory = Path(state).parent
    require_subscription(directory, task, target)
    for wrong in [dict(task, principal="other"), dict(task, id="other")]:
        with pytest.raises(BridgeError):
            require_subscription(directory, wrong, target)
    with pytest.raises(BridgeError):
        require_subscription(tmp_path / "absent", task, target)
    link = tmp_path / "linked-state"
    link.symlink_to(directory, target_is_directory=True)
    with pytest.raises(BridgeError):
        require_subscription(link, task, target)
    push.db.execute("UPDATE subscriptions SET expires=0")
    with pytest.raises(BridgeError):
        require_subscription(directory, task, target)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux-only dispatch")
@pytest.mark.parametrize("mode", ["success", "wrong_file", "nonzero", "no_subscription", "default"])
async def test_managed_process_delivery(bridge, config, tmp_path, mode):
    cli = fake_cli(
        tmp_path,
        f"""import json, sys, pathlib
assert sys.stdin.read() == 'test prompt'
pathlib.Path('marker').touch(exist_ok=False)
def emit(kind, **fields):
    print(json.dumps(dict(type=kind, **fields)), flush=True)
emit('thread.started', thread_id={THREAD!r})
emit('turn.started')
print('KB_EVENT blocked 2', file=sys.stderr)
for i, text in enumerate(['KB_EVENT blocked 1', 'KB_EVENT blocked 1', 'private answer']):
    emit('item.completed', item=dict(type='agent_message', id=str(i), text=text))
pathlib.Path(sys.argv[sys.argv.index('--output-last-message')+1]).write_text(
    {"wrong" if mode == "wrong_file" else "private answer"!r})
emit('turn.completed')
sys.exit({int(mode == "nonzero")})
""",
    )
    config.visible_handoffs.enabled = True
    policy = config.principals["local"]
    policy.approval_mode = "automatic"
    config.agents["codex"] = AgentConfig(kind="codex", executable=cli)
    state = tmp_path / "events"
    if mode != "default":
        policy.linux_codex_event_state = str(state)
    journal = EventJournal(state)
    try:
        manager = EventPush(
            journal,
            config.state_path / "bridge.sqlite3",
            "local",
            SimulatedHost(),
            AsyncMock(return_value=True),
        )
        sub = await subscribe(manager)
        target = manager.binding("task-1", sub["id"])
        if mode == "no_subscription":
            manager.db.execute("UPDATE subscriptions SET state='stopped'")
        value = request(
            "agent.execute",
            {"agent": "codex", "prompt": "test prompt", "cwd": policy.roots[0], "timeout": 5},
        )
        bridge.prepare("local", value, completion_target=target)
        task = bridge.store.claim(bridge.tasks.owner, 30)
        await bridge.tasks._execute(task)
        manager.collect()
        bodies = [r[0] for r in manager.db.execute("SELECT body FROM deliveries ORDER BY rowid")]
        assert not any("private answer" in body or "KB_EVENT" in body for body in bodies)

        events = [json.loads(body)["data"] for body in bodies]
        if mode in {"default", "no_subscription"}:
            assert not (tmp_path / "workspace" / "marker").exists()
            if mode == "no_subscription":
                assert not events
                assert bridge.store.get("task-1")["error"]["code"] == "event_subscription"
            else:
                assert [e["phase"] for e in events] == ["unconfirmed"]
        else:
            assert [e["phase"] for e in events] == [
                "progress",
                "final" if mode == "success" else "unconfirmed",
            ]
            if mode == "success":
                assert events[0]["turn_ref"] == events[1]["turn_ref"]
                assert bridge.store.get("task-1")["result"]["text"] == "private answer"
    finally:
        journal.db.close()
