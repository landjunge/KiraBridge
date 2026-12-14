"""Regular Mac task route with synthetic OS, Codex file and callback peer."""

import json
import sys
from types import SimpleNamespace

import pytest
from conftest import request
from test_codex_reply import BODY, THREAD, TURN, append, bound, events  # noqa: F401
from test_event_push import SimulatedHost, subscribe
from test_visible_handoff import visible  # noqa: F401
from test_visible_selection import new_native_selection, new_row

from kirabridge.bridge_core.config import AgentConfig
from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.completion_manager import record_notice, record_task_completion
from kirabridge.event_push import EventError, EventJournal, EventPush


@pytest.mark.parametrize("case", ["manual", "changed_pid", "wrong_thread", "no_writer", "revoked"])
async def test_mac_completion(visible, bound, tmp_path, monkeypatch, case):  # noqa: F811
    bridge, terminal = visible
    monkeypatch.setattr("kirabridge.bridge_core.bridge.sys", SimpleNamespace(platform="darwin"))
    config = bridge.config
    config.agents["codex"] = AgentConfig(kind="codex", executable=sys.executable)
    config.principals["chatgpt"].roots = [str(tmp_path)]
    original = config.visible_handoffs.bindings["codex"].model_copy(deep=True)
    terminal.update(target="codex", text="› ", ack=False, reply=False)
    row = new_row()
    row.update(expected_pid=100)
    row["processes"][0].update(pid=100)
    row["processes"][1].update(pid=101, ppid=100)
    await new_native_selection(bridge, monkeypatch, row)
    bridge.visible_handoffs.generation_observer = lambda pids: {
        pid: {"boot": "test-boot", "pid": pid, "birth": str(pid)} for pid in pids
    }
    bridge.visible_handoffs.codex_reply = bound.observer
    if case == "no_writer":
        bound.writer_access = "r"
        monkeypatch.setattr(bound.observer, "_recent", lambda started: [])
    submit = bridge.sessions.press_return

    async def submitted(*args, **kwargs):
        await submit(*args, **kwargs)
        append(bound.path, events())

    monkeypatch.setattr(bridge.sessions, "press_return", submitted)
    if case == "wrong_thread":
        observe = bound.observer.observe

        async def changed(*args, **kwargs):
            result = await observe(*args, **kwargs)
            result["evidence"]["protocol_binding"]["thread_id"] = "alien"
            return result

        monkeypatch.setattr(bound.observer, "observe", changed)

    host = SimulatedHost()
    journal = EventJournal(tmp_path / "events")

    async def authorized(task_id):
        return case != "revoked" and bridge.task("chatgpt", task_id)["principal"] == "chatgpt"

    push = EventPush(journal, config.state_path / "bridge.sqlite3", "chatgpt", host, authorized)
    sub = await subscribe(push)
    other = await subscribe(push, url="https://callbacks.example.test/other")
    job = request(
        "agent.execute",
        {
            "agent": "codex",
            "prompt": BODY,
            "cwd": str(tmp_path),
            "timeout": 3.0,
            "mac_codex_session": {
                "pane_id": row["pane_id"],
                "expected_pid": 100,
                "agent_pid": 102 if case == "changed_pid" else 101,
            },
        },
    )
    route = push.route_submission(
        {"request": job.model_dump(), "completion_target": "push:" + sub["id"]}
    )["completion_target"]
    with pytest.raises(EventError):
        push.binding("different", sub["id"])
    with pytest.raises(EventError, match="explicit_verified"):
        push.route_submission({"request": job.model_dump()})
    child = job.model_copy(update={"parent_id": "unrelated"})
    with pytest.raises(BridgeError, match="this task"):
        bridge.prepare("chatgpt", child)
    bridge.tasks.native.accepting = True
    bridge.prepare("chatgpt", job, completion_target=route)
    with pytest.raises(BridgeError, match="Original return target"):
        bridge.prepare("chatgpt", job, completion_target="push:" + other["id"])
    assert bridge.tasks.native.targets == {("pane", row["pane_id"]): job.task_id}
    await bridge.tasks.native.active[job.task_id]
    done = bridge.store.get(job.task_id)
    assert config.visible_handoffs.bindings["codex"] == original
    if case in ("changed_pid", "no_writer"):
        assert not terminal["calls"]
        assert done["error"]["code"] == (
            "visible_target_changed" if case == "changed_pid" else "codex_writer_unverified"
        ), done["error"]
    else:
        assert done["state"] == "completed", (done["error"], done["evidence"])
        assert terminal["calls"] == ["insert", "return"]
        assert terminal["inserted_body"] == BODY
    if case == "manual":
        with bridge.store.transaction():
            record_task_completion(bridge.store, job.task_id, 9997)
    assert await push.deliver_once()
    push.recover()
    assert not await push.deliver_once()
    calls = [
        (url, json.loads(body)["data"]) for url, body, _ in host.calls if "data" in json.loads(body)
    ]
    journal.db.close()
    if case == "revoked":
        assert not calls
        return
    assert len(calls) == 1
    url, data = calls[0]
    assert data["subscription_id"] == sub["id"] and not url.endswith("/other")
    assert data["task_id"] == job.task_id
    assert data["phase"] == ("final" if case == "manual" else "unconfirmed")
    if case == "manual":
        assert data["turn_ref"] == digest([THREAD, TURN])
        assert data["agent_turn_completed"]
    assert str(tmp_path) not in json.dumps(data) and BODY not in str(data)
    if case == "manual":
        with bridge.store.transaction():
            record_notice(
                bridge.store, "chatgpt", route, "task", job.task_id, 9998, {"phase": "unconfirmed"}
            )
            record_task_completion(bridge.store, job.task_id, 9999)
            assert not bridge.store.db.execute(
                "SELECT 1 FROM completion_notices WHERE event_seq=9999"
            ).fetchone()
