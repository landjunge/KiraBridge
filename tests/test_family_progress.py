"""Isolated operator workspace and audit. No app, credential, peer or network needed."""

import json
import sys

import pytest
from conftest import request, submit

from kirabridge.bridge_core.models import State
from kirabridge.family_progress import publish

THREAD = "abc123def456"
ORDER = dict(
    host="mac",
    member_id="member-1",
    cli="codex",
    model="model",
    task_id="owned",
    state="completed",
    result="private result",
)


@pytest.fixture
def bound(bridge, tmp_path):
    config = bridge.config
    config.principals["local"].permission_level = "full"
    root = tmp_path / "desk"
    board = root / "whiteboard" / THREAD
    board.mkdir(parents=True)
    root.chmod(0o700)
    (root / "threads").mkdir()
    (root / "threads" / f"{THREAD}.json").write_text(json.dumps({"id": THREAD, "status": "active"}))
    (root / "state.json").write_text('{"current_id":"another"}')
    config.threaddesk.enabled = True
    config.threaddesk.command = sys.executable
    config.threaddesk.workspace = str(root)
    target = config.state_path / "family-link" / "progress-thread"
    target.parent.mkdir(mode=0o700)
    target.write_text(THREAD + "\n")
    target.chmod(0o600)
    submit(bridge, request(task_id="owned", arguments={"path": "private prompt"}))
    return config, board, target


async def test_order_receipts_are_host_bound_and_idempotent(bridge, bound):
    config, board, _ = bound
    bridge.store.claim("test-runner", 30)
    bridge.store.transition("owned", State.RUNNING, {"test": True})
    bridge.store.transition(
        "owned", State.COMPLETED, {"test": True}, result={"text": "private result"}
    )
    mac = await publish(config, **ORDER)
    assert mac["threaddesk"]["appended"]
    assert mac["agent_authority"]["events"][-1]["event_type"] == "task.completed"
    assert "private" not in json.dumps(mac)
    assert (await publish(config, **ORDER))["threaddesk"]["duplicate"]
    remote = await publish(config, **{**ORDER, "host": "server"})
    assert (
        remote["agent_authority"]
        == remote["threaddesk"]
        == {"host": "server", "status": "user_binding_required"}
    )
    entries = [json.loads(path.read_text()) for path in board.glob("*.json")]
    assert len(entries) == 1
    assert all("private result" in entry["content"] for entry in entries)
    assert "private prompt" not in json.dumps(entries)
    assert (board.parents[1] / "state.json").read_text() == '{"current_id":"another"}'


@pytest.mark.parametrize(
    "case", ["missing", "unsafe", "symlink", "invalid", "ask", "closed", "sqlite", "shared"]
)
async def test_no_implicit_or_unsafe_target(bound, case):
    config, board, target = bound
    if case == "missing":
        target.unlink()
    elif case == "unsafe":
        target.chmod(0o644)
    elif case == "symlink":
        target.rename(target.with_suffix(".other"))
        target.symlink_to(target.with_suffix(".other"))
    elif case == "invalid":
        target.write_text("../another")
    elif case == "ask":
        config.principals["local"].permission_level = "ask"
    elif case == "shared":
        board.parents[1].chmod(0o755)
    elif case == "closed":
        (board.parents[1] / "threads" / f"{THREAD}.json").write_text(
            json.dumps(
                {
                    "id": THREAD,
                    "status": "active",
                    "context": {"extra": {"whiteboard": {"version": 1, "state": "closed"}}},
                }
            )
        )
    else:
        config.threaddesk.storage = "sqlite"
    reply = await publish(config, **ORDER)
    assert reply["threaddesk"]["status"] != "stored"
    assert "private" not in json.dumps(reply)
    assert not list(board.iterdir())


async def test_running_status_excludes_result(bridge, bound):
    config, board, _ = bound
    bridge.store.claim("test-runner", 30)
    bridge.store.transition("owned", State.RUNNING, {"test": True})
    await publish(config, **{**ORDER, "state": "running"})
    (entry,) = board.glob("*.json")
    assert "private" not in entry.read_text()
    assert "running" in entry.read_text()


async def test_late_answer_stored_once_and_not_overwritten(bridge, bound):
    config, board, _ = bound
    bridge.store.claim("test-runner", 30)
    bridge.store.transition("owned", State.RUNNING, {"test": True})
    bridge.store.transition(
        "owned", State.COMPLETED, {"test": True}, result={"text": "private result"}
    )
    order = ORDER
    await publish(config, **{**order, "result": None})
    assert (await publish(config, **order))["threaddesk"]["appended"]
    assert (await publish(config, **order))["threaddesk"]["duplicate"]
    conflict = await publish(config, **{**order, "result": "different"})
    assert conflict["threaddesk"]["reason"] == "conflict"
    assert len(list(board.glob("*.json"))) == 2


async def test_other_principal_task_cannot_be_projected(bridge, bound):
    config, board, _ = bound
    submit(bridge, request(task_id="other-task", arguments={"path": "private"}), principal="other")
    response = await publish(config, **{**ORDER, "task_id": "other-task"})
    assert response["threaddesk"]["status"] == "user_binding_required"
    assert not list(board.iterdir())
