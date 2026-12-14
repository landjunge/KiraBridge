"""One real KiraBridge task, isolated terminal and signing peer. No Dot wake claim."""

import json
import sys
from copy import deepcopy

import pytest
from conftest import request
from test_codex_reply import (
    BODY,
    THREAD,
    TURN,
    append,
    bound,  # noqa: F401
    events,
    prepared,
)
from test_event_push import SECRET, URL, SimulatedHost
from test_visible_handoff import visible  # noqa: F401

from kirabridge.bridge_core.config import AgentConfig
from kirabridge.event_push import EVENT_NAME, EventJournal, EventPush, signed_headers
from kirabridge.platform_adapters.codex_reply import _answer


def marker(kind, number):
    row = deepcopy(events()[2])
    item = row["payload"]["item"]
    item.update(phase="commentary", id=f"status-{number}")
    item["content"][0]["text"] = f"KB_EVENT {kind} {number}"
    return row


async def test_progress_needs_a_verified_writer_and_exact_turn(bound):  # noqa: F811
    cursor = await prepared(bound)
    append(bound.path, events()[:2] + [marker("blocked", 1)])

    async def read():
        return await bound.observer.observe(
            cursor,
            bound.binding,
            body=BODY,
            process_identity=bound.observe_identity,
            reported_steps=set(),
        )

    observed = await read()
    assert observed["state"] == "pending"
    assert observed["milestones"] == [(1, "blocked")]
    bound.writer_access = "r"
    assert "milestones" not in await read()


def test_wrong_turn_or_unstructured_text_cannot_supply_a_milestone():
    row = marker("blocked", 1)
    row["payload"]["turn_id"] = "alien"
    with pytest.raises(ValueError, match="item_turn_mismatch"):
        _answer(events()[:2] + [row], THREAD, BODY, watch_progress=True)
    row = marker("blocked", 1)
    row["payload"]["item"]["content"][0]["text"] += " RAW LOG"
    assert "milestones" not in _answer(events()[:2] + [row], THREAD, BODY, watch_progress=True)


@pytest.mark.parametrize("final_thread", [THREAD, "other-thread"])
async def test_one_bound_task_progress_and_final(
    visible,  # noqa: F811
    config,
    tmp_path,
    monkeypatch,
    final_thread,
):
    bridge, terminal = visible
    config.agents["codex"] = AgentConfig(kind="codex", executable=sys.executable)
    terminal.update(target="codex", text="› ", ack=False, reply=False)
    host = SimulatedHost()
    host.key = SECRET
    journal = EventJournal(tmp_path / "events")

    async def authorize(task_id):
        return task_id == "probe"

    push = EventPush(journal, config.state_path / "bridge.sqlite3", "chatgpt", host, authorize)
    delivery = {"mode": "webhook", "url": URL, "secret": SECRET}
    sub = await push.subscribe(EVENT_NAME, {"task_id": "probe"}, delivery)
    await push.subscribe(EVENT_NAME, {"task_id": "probe"}, dict(delivery, url=URL + "-other"))
    value = request(
        "agent.execute",
        {
            "agent": "codex",
            "prompt": BODY,
            "cwd": config.principals["chatgpt"].roots[0],
            "timeout": 10.0,
        },
        task_id="probe",
    )
    bridge.prepare("chatgpt", value, completion_target=push.binding("probe", sub["id"]))
    task = bridge.store.claim(bridge.tasks.owner, 30)
    assert task and task["id"] == "probe"
    observer = bridge.visible_handoffs.codex_reply
    samples = events()[:2]
    frames = [
        marker("plan_changed", 1),
        marker("blocked", 2),
        marker("blocked", 2),
        marker("check_passed", 3),
    ]

    async def prepare(*args, **kwargs):
        return {"state": "ready", "cursor": {"thread_id": THREAD}}

    async def observe_turn(cursor, binding, *, body, process_identity, reported_steps):
        assert terminal["calls"] == ["insert", "return"]
        if frames:
            samples.append(frames.pop(0))
            return _answer(samples, THREAD, body, watch_progress=True)
        assert reported_steps == {1, 2, 3}
        assert bridge.store.get("probe")["state"] == "running"
        for _ in range(3):
            assert await push.deliver_once()
        assert not await push.deliver_once()
        assert push.db.execute("SELECT count(*) FROM deliveries").fetchone()[0] == 3
        return {
            **_answer(samples + events()[2:], THREAD, body, watch_progress=True),
            "evidence": {
                "turn_id": TURN,
                "process_writer_verified": True,
                "task_complete_observed": True,
                "reply_source": "bound_local_codex_rollout",
                "final_item_id": "new-final",
                "user_item_id": "new-user",
                "protocol_binding": {"thread_id": final_thread, "rollout_path": "RAW LOG"},
            },
        }

    monkeypatch.setattr(observer, "prepare", prepare)
    monkeypatch.setattr(observer, "before_submit", prepare)
    monkeypatch.setattr(observer, "observe", observe_turn)
    await bridge.tasks._execute(task)
    done = bridge.store.get("probe")
    assert done["state"] == "completed", (done["error"], done["evidence"])
    assert terminal["calls"] == ["insert", "return"]
    assert await push.deliver_once()
    assert not await push.deliver_once()
    data = []
    for url, body, headers in host.calls:
        event = json.loads(body)
        if event.get("type") == "verification":
            continue
        assert url == URL and event["name"] == EVENT_NAME and b"RAW LOG" not in body
        assert (
            signed_headers(
                {"id": sub["id"], "secret": SECRET},
                event["eventId"],
                body,
                timestamp=int(headers["webhook-timestamp"]),
            )["webhook-signature"]
            == headers["webhook-signature"]
        )
        data.append(event["data"])
    if final_thread != THREAD:
        assert data[-1]["phase"] == "unconfirmed"
        assert not data[-1]["agent_turn_completed"] and not data[-1]["request_reply_satisfied"]
        journal.db.close()
        return
    assert [v["phase"] for v in data] == ["progress"] * 3 + ["final"]
    assert [v["milestone"] for v in data[:3]] == ["plan_changed", "blocked", "check_passed"]
    assert len({v["turn_ref"] for v in data}) == 1
    assert len({v["completion_id"] for v in data}) == 4
    assert all(v["task_id"] == "probe" for v in data)
    assert not any(v["agent_turn_completed"] for v in data[:3])
    assert data[-1]["agent_turn_completed"] and "supersedes" not in data[-1]
    assert not push.status()["chat_ui_receipt_independently_verified"]
    journal.db.close()


def test_conflicting_markers_are_rejected():
    original = marker("blocked", 1)
    for conflict in [marker("plan_changed", 1), marker("check_passed", 2)]:
        conflict["payload"]["item"]["id"] = original["payload"]["item"]["id"]
        with pytest.raises(ValueError, match="ambiguous_codex_milestone"):
            _answer(events()[:2] + [original, conflict], THREAD, BODY, watch_progress=True)


def test_paste_is_not_a_codex_completion(bridge, config):
    from kirabridge.bridge_core.models import State

    config.principals["local"].approval_mode = "automatic"
    config.agents["codex"] = AgentConfig(kind="codex", executable=sys.executable)
    job = request(
        "agent.execute",
        {
            "agent": "codex",
            "prompt": BODY,
            "cwd": config.principals["local"].roots[0],
            "timeout": 10.0,
        },
        task_id="paste",
    )
    bridge.prepare("local", job, completion_target="push:sub_" + "a" * 64)
    bridge.store.claim("worker", 30)
    bridge.store.transition("paste", State.RUNNING, {"paste": True}, owner="worker")
    bridge.store.transition(
        "paste",
        State.COMPLETED,
        {"return_sent": True},
        owner="worker",
        result={"scope": "visible_input_delivery", "stdout": "RAW LOG"},
    )
    row = bridge.store.db.execute(
        "SELECT payload FROM completion_notices WHERE source_id='paste'"
    ).fetchone()
    data = json.loads(row[0])
    assert data["phase"] == "unconfirmed" and data["outcome"] == "unconfirmed"
    assert not data["agent_turn_completed"] and "RAW LOG" not in row[0]
