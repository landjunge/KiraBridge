import json
import time

import pytest
from test_event_push import SECRET, URL, SimulatedHost
from test_team_manager import domain as domain_fixture
from test_team_manager import work
from test_team_work_wake import TEAM, setup

from kirabridge import kira_wake
from kirabridge import return_channel as channel
from kirabridge.event_push import EVENT_NAME, EventJournal, EventPush
from kirabridge.session_identity import issue
from kirabridge.team_manager.models import TeamWorkClaim, TeamWorkComplete

domain = domain_fixture


@pytest.fixture
async def route(domain, tmp_path, monkeypatch):
    monkeypatch.setattr(channel, "system", lambda: "debian")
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

        kira_wake.set_agent_preference(config, "codex", True)
        sender.calls.clear()
        yield push, sender, finish, sid
    finally:
        journal.db.close()


def duplicate(db, identifier, kind="team.work_completed"):
    db.execute(
        "INSERT INTO team_events(team_id,at,kind,principal,object_id,metadata) "
        "SELECT team_id,at,kind,principal,object_id,metadata FROM team_events "
        "WHERE object_id=? AND kind=?",
        (identifier, kind),
    )


async def ordinary(push, task):
    async def allow(identifier):
        return identifier == task

    push.authorize_task = allow
    sid = (
        await push.subscribe(
            EVENT_NAME, {"task_id": task}, dict(mode="webhook", url=URL + "B", secret=SECRET)
        )
    )["id"]
    push.sender.calls.clear()
    return push.journal.subscription("chatgpt", sid)


@pytest.mark.parametrize(
    "case",
    [
        "origin",
        "url",
        "expired",
        "ambiguous",
        "duplicate",
        "foreign",
        "session",
        "generation",
        "result",
        "source",
        "pair",
        "sub",
        "envelope",
        "redirect",
        "stale_result",
        "stale_generation",
    ],
)
async def test_no_fallback(route, domain, case):
    push, sender, finish, sid = route
    finish("valid")
    event = kira_wake.stage(push)
    assert event
    db = push.db
    old = push.authorize_work

    async def change(team, identifier):
        result = await old(team, identifier)
        if case in ("origin", "pair", "source"):
            pair = channel.setting(db, channel.PAIR)
            pair[dict(origin="origin_hash", pair="id", source="source")[case]] = "other"
            channel.save(db, channel.PAIR, pair)
        elif case == "url":
            db.execute("UPDATE subscriptions SET url=url||'B'")
        elif case == "expired":
            db.execute("UPDATE subscriptions SET expires=0")
        elif case == "ambiguous":
            db.execute(
                "INSERT INTO subscriptions SELECT 'other',principal,task_id,'kira:other',url,"
                "secret,NULL,0,expires,verified,state FROM subscriptions"
            )
        elif case == "stale_result":
            domain.store.db.execute(
                "UPDATE team_work SET result='changed' WHERE id=?", (identifier,)
            )
        elif case == "stale_generation":
            domain.store.db.execute(
                "UPDATE team_work SET session_generation=session_generation+1 WHERE id=?",
                (identifier,),
            )
        elif case == "duplicate":
            duplicate(domain.store.db, identifier, "team.work_created")
        return result

    push.authorize_work = change
    if case == "redirect":
        other = await ordinary(push, "other")
        db.execute("UPDATE deliveries SET subscription_id=? WHERE event_id=?", (other["id"], event))
    fields = dict(
        foreign="work_id",
        session="worker_session",
        generation="session_generation",
        result="result",
        sub="subscription_id",
        envelope="completion_id",
    )
    if case in fields:
        db.execute(
            "UPDATE deliveries SET body=json_set(body,?,'foreign') WHERE event_id=?",
            ("$.data." + fields[case], event),
        )
    await push.deliver_once()
    assert not sender.calls
    assert not db.execute("SELECT 1 FROM settings WHERE key LIKE 'kira.once.%'").fetchone()


async def test_journal_copy(route, tmp_path):
    push, sender, finish, sid = route
    finish("valid")
    other = EventJournal(tmp_path / "other")
    try:
        push.db.backup(other.db)
        copy = EventPush(other, push.source_db, "chatgpt", sender, None, push.authorize_work)
        assert not kira_wake.stage(copy)
        assert not other.db.execute(
            "SELECT 1 FROM deliveries WHERE notice_id LIKE 'kira:%'"
        ).fetchone()
        assert kira_wake.stage(push)
        push.db.backup(other.db)
        await copy.deliver_once()
        assert not [
            1 for _, body, _ in sender.calls if "work_id" in json.loads(body).get("data", {})
        ]
    finally:
        other.db.close()


@pytest.mark.parametrize("order", ["before", "after", "timeout", "unrelated"])
async def test_core_and_duplicate(route, domain, order):
    push, sender, finish, sid = route
    task = "task_core"
    sub = await ordinary(push, task)

    def core():
        with push.journal.transaction():
            push._stage(sub, "notice", time.time(), {"task_id": task}, EVENT_NAME)

    if order == "before":
        # Queue before the mapping is visible. Check it again at claim time.
        core()
    identifier = finish("valid")
    domain.store.db.execute(
        "UPDATE team_work SET core_task_id=? WHERE id=?",
        ("other" if order == "unrelated" else task, identifier),
    )
    sender.timeout = order == "timeout"
    if order == "before":
        assert await push.deliver_once()
        await push.deliver_once()
    else:
        assert await push.deliver_once()
        core()
        await push.deliver_once()
    duplicate(domain.store.db, identifier)
    push.recover()
    assert await push.deliver_once()
    assert not await push.deliver_once()
    assert len(sender.calls) == (2 if order == "unrelated" else 1)
    assert json.loads(sender.calls[0][1])["data"]["work_id"] == identifier
    assert (
        push.db.execute("SELECT count(*) FROM settings WHERE key LIKE 'kira.once.%'").fetchone()[0]
        == 1
    )
    assert (
        push.db.execute(
            "SELECT sum(attempts) FROM deliveries WHERE notice_id LIKE 'kira:%'"
        ).fetchone()[0]
        == 1
    )


async def test_two_connections(route, tmp_path):
    push, sender, finish, sid = route
    finish("valid")
    assert kira_wake.stage(push)
    second = EventJournal(tmp_path / "events")
    try:
        rival = EventPush(second, push.source_db, "chatgpt", sender, None, push.authorize_work)
        original = push.authorize_work

        async def interleave(team, identifier):
            work = await original(team, identifier)
            assert await rival.deliver_once()
            return work

        push.authorize_work = interleave
        assert not await push.deliver_once()
        assert (
            sum("work_id" in json.loads(body).get("data", {}) for _, body, _ in sender.calls) == 1
        )
    finally:
        second.db.close()


async def test_crash_and_reopen(route, tmp_path, domain, monkeypatch):
    push, sender, finish, sid = route
    identifier = finish("valid")

    async def crash(*args):
        raise RuntimeError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(sender, "post", crash)
        with pytest.raises(RuntimeError, match="interrupted"):
            await push.deliver_once()
    push.db.close()
    duplicate(domain.store.db, identifier)
    journal = EventJournal(tmp_path / "events")
    try:
        restarted = EventPush(journal, push.source_db, "chatgpt", sender, None, push.authorize_work)
        restarted.recover()
        assert await restarted.deliver_once()
        assert not await restarted.deliver_once()
        assert [
            tuple(row)
            for row in journal.db.execute(
                "SELECT state,attempts FROM deliveries WHERE notice_id LIKE 'kira:%' ORDER BY rowid"
            )
        ] == [("unknown", 1), ("rejected", 0)]
        assert not any("work_id" in json.loads(body).get("data", {}) for _, body, _ in sender.calls)
    finally:
        journal.db.close()


@pytest.mark.parametrize("case", ["ambiguous", "url", "offline"])
async def test_no_grant(route, domain, case):
    push, sender, finish, sid = route
    if case == "ambiguous":
        push.db.execute(
            "INSERT INTO subscriptions SELECT 'other',principal,task_id,'kira:other',url,"
            "secret,NULL,0,expires,verified,state FROM subscriptions"
        )
    elif case == "url":
        push.db.execute("UPDATE subscriptions SET url=url||'B'")
    else:
        pulse = channel.setting(push.db, channel.PULSE)
        channel.save(push.db, channel.PULSE, dict(pulse, at=0))
    identifier = finish("valid")
    assert (
        domain.store.db.execute(
            "SELECT json_extract(metadata,'$.kira_target') FROM team_events "
            "WHERE object_id=? AND kind='team.work_created'",
            (identifier,),
        ).fetchone()[0]
        is None
    )
    assert not await push.deliver_once()
    assert not sender.calls
