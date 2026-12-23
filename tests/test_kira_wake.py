import json

import pytest
from test_event_push import SECRET, URL, SimulatedHost
from test_team_manager import domain as domain_fixture
from test_team_manager import work
from test_team_work_wake import TEAM, setup

from kirabridge import kira_wake
from kirabridge import return_channel as channel
from kirabridge.event_push import EventError, EventJournal, EventPush
from kirabridge.session_identity import issue
from kirabridge.team_manager.models import TeamWorkClaim, TeamWorkComplete

domain = domain_fixture


@pytest.mark.parametrize("platform", ["macos", "debian"])
async def test_single_pair_without_coordinator(domain, tmp_path, monkeypatch, platform):
    monkeypatch.setattr(channel, "system", lambda: platform)
    monkeypatch.setattr("kirabridge.kiros_workspace._host_registry", lambda: None)
    setup(domain, tmp_path)
    domain.store.db.execute("UPDATE teams SET coordinator='' WHERE id=?", (TEAM,))
    domain.store.db.execute(
        "UPDATE team_members SET role='worker' WHERE team_id=? AND principal='codex'", (TEAM,)
    )
    domain.store.db.execute("DELETE FROM team_coordinator_bindings WHERE team_id=?", (TEAM,))
    assert domain.coordinator_roles.binding(TEAM) is None
    domain.store.db.execute("INSERT INTO team_members VALUES(?, 'chatgpt', 'worker', 1)", (TEAM,))
    worker = issue(domain.store, "codex", "codex")[0]
    sender = SimulatedHost()
    sender.key = SECRET
    path = tmp_path / "events"
    journal = EventJournal(path)
    monkeypatch.setenv("KIRABRIDGE_CHAT_EVENTS_STATE", str(path))

    async def authorize(team, identifier):
        return domain.work_get("chatgpt", team, identifier)

    config = domain.config
    push = EventPush(
        journal, config.state_path / "bridge.sqlite3", "chatgpt", sender, None, authorize
    )
    try:
        channel.sender_pulse(push)
        pair = channel.control(config, dict(action="connect"))["pairing_id"]
        args = {"task_id": pair}
        delivery = dict(mode="webhook", url=URL, secret=SECRET)
        sid = (await push.subscribe(channel.WAKE, args, delivery))["id"]
        assert (
            channel.control(
                config, dict(action="probe", pairing_id=pair, target=sid, consent=True)
            )["state"]
            == "pending"
        )
        assert await push.deliver_once()
        challenge = json.loads(sender.calls[-1][1])
        push.receipt(sid, challenge["eventId"], pair, challenge["data"]["receipt_token"])
        assert channel.control(
            config,
            dict(action="confirm", pairing_id=pair, target=sid, code=challenge["data"]["code"]),
        )["wake_capable"]
        assert (await push.subscribe(channel.WAKE, args, delivery))["id"] == sid

        def finish(key):
            item = domain.delegate(
                "chatgpt",
                work(
                    team_id=TEAM,
                    assignee_session=worker,
                    idempotency_key=key,
                    notify_chatgpt=True,
                    kira_origin=(
                        None
                        if key == "missing"
                        else "0" * 64
                        if key == "wrong"
                        else challenge["data"]["kira_origin"]
                    ),
                ),
            )
            ref = dict(team_id=TEAM, work_id=item["id"])
            domain.work_claim(
                "codex", TeamWorkClaim(**ref, idempotency_key="claim" + key), session=worker
            )
            domain.work_complete(
                "codex",
                TeamWorkComplete(**ref, result="Antwort " + key, idempotency_key="done" + key),
                session=worker,
            )
            return item["id"]

        finish("disabled")
        assert not await push.deliver_once()
        assert kira_wake.set_agent_preference(config, "codex", True) == {"codex": True}
        for key in ("wrong", "missing"):
            identifier = finish(key)
            assert not domain.work_get("chatgpt", TEAM, identifier).get("chatgpt_return")
            assert not await push.deliver_once()
        for key in ["one", "two"]:
            assert kira_wake.enabled(config, "codex", worker)
            assert channel.control(config)["state"] == "connected"
            identifier = finish(key)
            if key == "two":
                assert kira_wake.stage(push)
            push = EventPush(
                journal, config.state_path / "bridge.sqlite3", "chatgpt", sender, None, authorize
            )
            push.recover()
            assert await push.deliver_once()
            assert not await push.deliver_once()
            event = json.loads(sender.calls[-1][1])
            data = event["data"]
            assert data["subscription_id"] == sid and data["work_id"] == identifier
            assert data["result"] == "Antwort " + key and data["worker_session"] == worker
            with pytest.raises(EventError):
                push.receipt(sid, event["eventId"], pair, data["receipt_token"])
            push.receipt(sid, event["eventId"], identifier, data["receipt_token"])
        finish("revoked")
        kira_wake.set_agent_preference(config, "codex", False)
        await push.deliver_once()
        assert len(sender.calls) == 6
    finally:
        journal.db.close()


async def test_notify_cannot_override_off_switch(domain, tmp_path, monkeypatch):
    setup(domain, tmp_path)
    domain.store.db.execute("INSERT INTO team_members VALUES(?, 'chatgpt', 'worker', 1)", (TEAM,))
    worker = issue(domain.store, "codex", "codex")[0]
    monkeypatch.delenv("KIRABRIDGE_CHAT_EVENTS_STATE", raising=False)
    monkeypatch.setattr("kirabridge.kiros_workspace._host_registry", lambda: None)
    kira_wake.set_agent_preference(domain.config, "codex", False)
    item = domain.delegate(
        "chatgpt", work(team_id=TEAM, assignee_session=worker, notify_chatgpt=True)
    )
    assert not domain.work_get("chatgpt", TEAM, item["id"]).get("chatgpt_return")
    assert not domain._chat_return_requested(item)
