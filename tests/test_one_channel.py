"""team send is the one send path: it hands a ticket to the delivery machine, once."""

import json
import time

import pytest
from test_team_manager import create as create_team
from test_team_manager import domain as imported_domain
from test_team_manager import message, role

from kirabridge.bridge_core.config import (
    AgentConfig,
    ReceiverConfig,
    VisibleHandoffConfig,
    VisibleTerminalBinding,
)
from kirabridge.bridge_core.models import BridgeError
from kirabridge.message_manager import MessageSend
from kirabridge.message_overview import inbox

domain = imported_domain


def wire(domain, *names):
    domain.config.visible_handoffs = VisibleHandoffConfig(
        bindings={
            name: VisibleTerminalBinding(
                pane_id="terminal:1:ttys001", expected_pid=1, agent_pid=2, ready_pattern="ready"
            )
            for name in names
        }
    )
    for name in ("codex", "grok", "local", "chatgpt"):
        domain.config.messaging.receivers[name] = ReceiverConfig(
            cwd=domain.config.principals["local"].roots[0], timeout=3
        )
        domain.config.agents.setdefault(name, AgentConfig(kind="codex"))
        policy = domain.config.principals[name]
        policy.agents = sorted(set(policy.agents) | {name})
        policy.capabilities = list(set(policy.capabilities) | {"message.send", "message.read"})
        policy.capabilities = list(set(policy.capabilities) | {"agent.execute"})
        policy.message_peers = ["chatgpt", "codex", "grok", "local"]


def tickets(domain):
    return domain.store.db.execute(
        "SELECT * FROM messages WHERE idem LIKE 'team:%' ORDER BY seq"
    ).fetchall()


def to_coordinator(domain, key, sender="grok"):
    return domain.send(sender, message(recipient="coordinator", idempotency_key=key))


def test_message_to_the_coordinator_creates_exactly_one_hidden_ticket(domain):
    wire(domain, "chatgpt")  # chatgpt is the coordinator of the test team
    sent = to_coordinator(domain, "k1")
    to_coordinator(domain, "k1")  # replay
    rows = tickets(domain)
    assert len(rows) == 1
    assert rows[0]["idem"] == "team:" + sent["id"] and rows[0]["recipient"] == "chatgpt"
    assert all(i["id"] != rows[0]["id"] for i in inbox(domain.bridge, "chatgpt")["items"])


def test_role_change_moves_the_delivery_target(domain):
    wire(domain, "chatgpt", "grok")
    to_coordinator(domain, "k2", sender="codex")
    role(domain, "grok", "coordinator")
    to_coordinator(domain, "k3", sender="codex")
    assert [r["recipient"] for r in tickets(domain)] == ["chatgpt", "grok"]


def test_coordinator_without_a_terminal_binding_only_has_a_historical_record(domain):
    wire(domain, "grok")
    sent = to_coordinator(domain, "k4")
    assert tickets(domain) == []
    assert domain.messages("chatgpt", "test-team")["messages"][-1]["id"] == sent["id"]


def _available_coordinator(domain):
    from kirabridge.bridge_core.models import canonical

    wire(domain, "chatgpt")
    binding = domain.config.visible_handoffs.bindings["chatgpt"]
    domain.store.db.execute(
        "INSERT INTO receiver_presence VALUES(?,?,?,?,?)",
        ("chatgpt", "available", canonical(binding.model_dump()), "{}", time.time()),
    )


def _record_admissions(receiver, monkeypatch):
    admitted = []

    def submit(principal, message_id):
        admitted.append((principal, message_id))
        return True

    monkeypatch.setattr(receiver.direct, "submit", submit)
    return admitted


@pytest.fixture
async def admissions(domain, monkeypatch):
    receiver = domain.bridge.message_receiver
    admitted = _record_admissions(receiver, monkeypatch)

    async def start():
        await receiver.start()
        return admitted

    try:
        yield start
    finally:
        await receiver.stop()


async def test_ticket_and_coordinator_notification_never_both_fire(domain, monkeypatch):
    _available_coordinator(domain)
    receiver = domain.bridge.message_receiver
    admitted = _record_admissions(receiver, monkeypatch)
    await receiver.start()
    try:
        sent = to_coordinator(domain, "k5")
        assert to_coordinator(domain, "k5")["id"] == sent["id"]
        (ticket,) = tickets(domain)
        assert ticket["idem"] == "team:" + sent["id"]
        assert ticket["recipient"] == "chatgpt"
        assert admitted == [("grok", ticket["id"])]
        assert not domain.store.db.execute(
            "SELECT 1 FROM team_coordinator_notifications"
        ).fetchone()
        assert not domain.store.db.execute("SELECT 1 FROM team_work").fetchone()
    finally:
        await receiver.stop()


def test_non_members_get_no_message_and_no_ticket(domain):
    wire(domain, "chatgpt")
    with pytest.raises(BridgeError):
        domain.send("outsider", message(recipient="coordinator", idempotency_key="k6"))
    assert tickets(domain) == []


def test_message_to_a_bound_worker_creates_one_ticket_and_replay_none(domain):
    wire(domain, "grok")
    sent = domain.send("local", message(recipient="grok", idempotency_key="w1"))
    domain.send("local", message(recipient="grok", idempotency_key="w1"))
    rows = tickets(domain)
    assert [r["idem"] for r in rows] == ["team:" + sent["id"]]
    assert rows[0]["recipient"] == "grok"


async def test_automatic_worker_without_a_terminal_still_gets_the_headless_ticket(
    domain, admissions
):
    """codex is an automatic worker (team.workers + messaging.receivers) with no visible
    binding here; it must still get exactly one ticket, delivered through the headless
    (separate_managed_session) receiver lane, not left inbox-only like a true manual member.
    """
    wire(domain, "grok")
    admitted = await admissions()
    sent = domain.send("local", message(recipient="codex", idempotency_key="w2"))
    assert admitted == [("local", tickets(domain)[0]["id"])]
    assert (sent["wake_state"], sent["wake_reason"]) == ("waking", "delivery_ticket")
    rows = tickets(domain)
    assert [r["idem"] for r in rows] == ["team:" + sent["id"]]
    assert rows[0]["recipient"] == "codex"


def test_non_member_gets_no_ticket_and_no_new_message(domain):
    wire(domain, "grok")
    with pytest.raises(BridgeError):
        domain.send("outsider", message(recipient="grok", idempotency_key="w3"))
    assert tickets(domain) == []


def test_message_send_alias_lands_in_the_team_log_with_one_ticket(domain):
    wire(domain, "grok")
    request = MessageSend(
        recipient="grok", conversation_id="c", idempotency_key="a1", body="hi", kind="note"
    )
    stored = domain.alias_send("local", request)
    assert stored["deprecated"] and stored["team_id"] == "test-team"
    domain.config.visible_handoffs.bindings.clear()
    assert domain.alias_send("local", request)["id"] == stored["id"]
    assert len(tickets(domain)) == 1


def test_message_send_alias_keeps_the_legacy_path_where_no_ticket_delivers(domain):
    wire(domain, "grok")
    for recipient in ("unknown", "local"):
        request = MessageSend(
            recipient=recipient, conversation_id="c", idempotency_key="a2", body="hi"
        )
        assert domain.alias_send("local", request) is None


def test_message_send_alias_now_routes_an_automatic_worker_through_team_send(domain):
    """codex is automatic-execution (team.workers + messaging.receivers); the alias must
    route it through team send and its headless ticket, not silently drop to no-op.
    """
    wire(domain, "grok")
    request = MessageSend(
        recipient="codex", conversation_id="c", idempotency_key="a3", body="hi", kind="note"
    )
    stored = domain.alias_send("local", request)
    assert stored is not None and stored["deprecated"] and stored["team_id"] == "test-team"
    assert len(tickets(domain)) == 1
    assert tickets(domain)[0]["recipient"] == "codex"


async def test_delivery_outcome_is_written_back_to_the_team_log(domain, admissions):
    _available_coordinator(domain)
    admitted = await admissions()
    sent = to_coordinator(domain, "k7")
    assert sent["wake_state"] == "waking"
    ticket = tickets(domain)[0]
    assert admitted == [("grok", tickets(domain)[0]["id"])]
    with domain.store.transaction():
        domain.bridge.message_receiver._finish(ticket["id"], "completed", {})
    event = domain.store.db.execute(
        "SELECT kind,object_id FROM team_events WHERE kind LIKE 'team.message_deliver%'"
    ).fetchone()
    assert tuple(event) == ("team.message_delivered", sent["id"])
    assert domain.messages("chatgpt", "test-team")["messages"][-1]["acknowledged"] is None


def test_the_local_binding_matches_the_claude_process(domain):
    from kirabridge.session_manager import SessionManager

    binding = VisibleTerminalBinding(
        pane_id="terminal:1:ttys001", expected_pid=10, agent_pid=11, ready_pattern="❯"
    )
    selected = {
        "pane_id": "terminal:1:ttys001",
        "expected_pid": 10,
        "processes": [{"pid": 11, "name": "claude"}],
    }
    assert SessionManager.binding_matches(selected, binding, "local")
    assert not SessionManager.binding_matches(selected, binding, "grok")


async def test_ticket_to_the_coordinator_always_gets_a_job_even_when_presence_is_not_live(
    domain, admissions
):
    from kirabridge.bridge_core.models import canonical

    wire(domain, "grok")
    role(domain, "grok", "coordinator")
    admitted = await admissions()
    # History without exact live presence must never become deferred input.
    domain.send("chatgpt", message(recipient="coordinator", idempotency_key="live0"))
    assert len(tickets(domain)) == 1
    assert not admitted and not domain.store.db.execute("SELECT 1 FROM message_jobs").fetchone()
    binding = domain.config.visible_handoffs.bindings["grok"]
    domain.store.db.execute(
        "INSERT INTO receiver_presence VALUES(?,?,?,?,?)",
        ("grok", "available", canonical(binding.model_dump()), "{}", time.time()),
    )
    domain.send("chatgpt", message(recipient="coordinator", idempotency_key="live0"))
    assert domain.store.db.execute("SELECT count(*) FROM message_jobs").fetchone()[0] == 0
    domain.send("chatgpt", message(recipient="coordinator", idempotency_key="live1"))
    assert len(tickets(domain)) == 2
    assert admitted == [("chatgpt", tickets(domain)[1]["id"])]
    assert domain.store.db.execute("SELECT count(*) FROM message_jobs").fetchone()[0] == 1


def test_tickets_never_appear_in_message_receive_get_or_overview(domain):
    wire(domain, "chatgpt")
    sent = to_coordinator(domain, "r1")
    ticket = tickets(domain)[0]
    assert domain.bridge.messages.receive("chatgpt")["messages"] == []
    with pytest.raises(BridgeError):
        domain.alias_get("chatgpt", ticket["id"])
    assert all(i["id"] != ticket["id"] for i in inbox(domain.bridge, "chatgpt")["items"])
    assert domain.alias_get("chatgpt", sent["id"])["id"] == sent["id"]


def test_message_ack_on_a_team_message_is_the_team_ack(domain):
    wire(domain, "chatgpt")
    sent = to_coordinator(domain, "r2")
    acked = domain.alias_ack("chatgpt", sent["id"])
    assert acked["acknowledged"] is not None
    assert domain.alias_ack("chatgpt", "legacy-uuid") is None


def test_terminal_bound_coordinator_route_validates_and_still_detects_a_change(domain):
    wire(domain, "grok")
    role(domain, "grok", "coordinator")
    domain.send("chatgpt", message(recipient="coordinator", idempotency_key="v1"))
    ticket = tickets(domain)[0]
    queued = json.loads(
        domain.store.db.execute(
            "SELECT evidence FROM message_events WHERE message_id=? AND kind='message.queued'",
            (ticket["id"],),
        ).fetchone()[0]
    )
    assert queued["recipient_role"] == "coordinator"
    assert queued["coordinator_session_sha256"] is None  # no session record: binding only
    current = {
        "principal": "grok",
        "session": None,
        "team_id": queued["coordinator_scope_team_id"],
        "revision": queued["coordinator_role_revision"],
    }
    direct = domain.bridge.message_receiver.direct
    domain.bridge.messages.coordinator_resolver = lambda: dict(current)
    direct._verify_coordinator_route(dict(ticket))  # unchanged: accepted
    for change in ({"principal": "codex"}, {"revision": current["revision"] + 1}):
        domain.bridge.messages.coordinator_resolver = lambda change=change: {**current, **change}
        with pytest.raises(BridgeError) as moved:
            direct._verify_coordinator_route(dict(ticket))
        assert moved.value.code == "coordinator_route_changed"


def test_team_ack_closes_the_delivery_ticket_so_it_is_never_typed_again(domain):
    """Ticket waits (no live presence); the agent reads+acks the team message; the ticket ends."""
    wire(domain, "chatgpt")
    sent = to_coordinator(domain, "ack-closes")
    ticket = tickets(domain)[0]
    assert ticket["acknowledged"] is None
    domain.alias_ack("chatgpt", sent["id"])
    row = domain.store.db.execute(
        "SELECT acknowledged FROM messages WHERE id=?", (ticket["id"],)
    ).fetchone()
    assert row["acknowledged"] is not None  # receiver._claim now finishes it as acknowledged


def test_history_read_never_acknowledges_delivery_ticket(domain):
    wire(domain, "chatgpt")
    domain.config.team.auto_ack_on_observe = ["grok"]
    to_coordinator(domain, "auto-closes", sender="grok")
    ticket = tickets(domain)[0]
    inbox(domain.bridge, "chatgpt")
    row = domain.store.db.execute(
        "SELECT acknowledged FROM messages WHERE id=?", (ticket["id"],)
    ).fetchone()
    assert row["acknowledged"] is None


def _fail_ticket_once(domain, monkeypatch):
    real = domain.bridge.messages.send

    def refuse(*args, **kwargs):
        raise BridgeError("receiver_unavailable", "draining")

    monkeypatch.setattr(domain.bridge.messages, "send", refuse)
    return real


def test_replay_does_not_restore_a_ticket_after_drain(domain, monkeypatch):
    wire(domain, "chatgpt")
    real = _fail_ticket_once(domain, monkeypatch)
    first = to_coordinator(domain, "lost-ticket")
    assert tickets(domain) == []  # message stored, ticket refused (draining)
    monkeypatch.setattr(domain.bridge.messages, "send", real)
    again = to_coordinator(domain, "lost-ticket")  # the caller retries with the same key
    assert again["id"] == first["id"]
    assert first["wake_state"] == "failed"
    assert not tickets(domain)
    assert not domain.store.db.execute("SELECT 1 FROM message_jobs").fetchone()


async def test_restart_never_retries_failed_open_acknowledged_or_old_messages(domain, monkeypatch):
    wire(domain, "chatgpt")
    real = _fail_ticket_once(domain, monkeypatch)
    keys = ("r-open", "r-acked", "r-old")
    sent = [to_coordinator(domain, key) for key in keys]
    assert all(
        (m["wake_state"], m["wake_reason"]) == ("failed", "receiver_unavailable") for m in sent
    )
    monkeypatch.setattr(domain.bridge.messages, "send", real)
    domain.alias_ack("chatgpt", sent[1]["id"])
    domain.store.db.execute(
        "UPDATE team_messages SET created=? WHERE id=?", (time.time() - 10**6, sent[2]["id"])
    )
    receiver = domain.bridge.message_receiver
    admitted = _record_admissions(receiver, monkeypatch)
    for _ in range(2):
        await receiver.start()
        try:
            for key, original in zip(keys, sent, strict=True):
                assert to_coordinator(domain, key)["id"] == original["id"]
        finally:
            await receiver.stop()
    assert not admitted and not tickets(domain)
    assert not domain.store.db.execute("SELECT 1 FROM message_jobs").fetchone()
    rows = domain.store.db.execute(
        "SELECT id,acknowledged FROM team_messages ORDER BY seq"
    ).fetchall()
    assert [row["id"] for row in rows] == [m["id"] for m in sent]
    assert [row["acknowledged"] is not None for row in rows] == [False, True, False]
    failures = domain.store.db.execute(
        "SELECT object_id,metadata FROM team_events "
        "WHERE kind='team.message_delivery_failed' ORDER BY seq"
    ).fetchall()
    assert [row["object_id"] for row in failures] == [m["id"] for m in sent]
    assert all(json.loads(row["metadata"])["automatic_retry"] is False for row in failures)


async def test_start_discards_pristine_and_waiting_tickets_without_replay(domain, monkeypatch):
    _available_coordinator(domain)
    # Simulate a stop after the insert hook but before either job was claimed.
    inserted = []
    monkeypatch.setattr(domain.bridge.messages, "delivery_hook", lambda p, m: inserted.append(m))
    to_coordinator(domain, "pristine")
    to_coordinator(domain, "waiting")
    pristine, waiting = tickets(domain)
    assert inserted == [pristine["id"], waiting["id"]]
    domain.store.db.execute(
        "UPDATE message_jobs SET evidence=? WHERE message_id=? AND state='queued'",
        ('{"waiting_for_visible_target": true}', waiting["id"]),
    )
    assert (
        domain.store.db.execute(
            "SELECT count(*) FROM message_jobs WHERE state='queued'"
        ).fetchone()[0]
        == 2
    )
    receiver = domain.bridge.message_receiver
    admitted = _record_admissions(receiver, monkeypatch)
    await receiver.start()
    try:
        jobs = domain.store.db.execute("SELECT * FROM message_jobs").fetchall()
        assert {job["message_id"] for job in jobs} == set(inserted)
        for job in jobs:
            assert (job["state"], job["error"]) == ("failed", "queue_disabled")
            evidence = json.loads(job["evidence"])
            assert evidence["discarded"] is True
            assert evidence["automatic_retry"] is False
            assert evidence["terminal_input_attempted"] is False
        assert not admitted
        fresh = to_coordinator(domain, "fresh")
        assert tickets(domain)[-1]["idem"] == "team:" + fresh["id"]
        assert admitted == [("grok", tickets(domain)[-1]["id"])]
    finally:
        await receiver.stop()


def test_team_prefix_idempotency_key_is_reserved_for_internal_tickets(domain):
    with pytest.raises(ValueError):
        MessageSend(
            recipient="grok", conversation_id="c", idempotency_key="team:x", body="b", kind="note"
        )
    # the internal ticket path still works
    wire(domain, "chatgpt")
    to_coordinator(domain, "reserved-ok")
    assert len(tickets(domain)) == 1


def test_restore_tickets_failure_is_visible_not_swallowed(domain, monkeypatch):
    wire(domain, "chatgpt")
    _fail_ticket_once(domain, monkeypatch)
    sent = to_coordinator(domain, "restore-boom")

    assert sent["wake_state"] == "failed"
    event = domain.store.db.execute(
        "SELECT metadata FROM team_events WHERE kind='team.message_delivery_failed' "
        "AND object_id=?",
        (sent["id"],),
    ).fetchone()
    assert event is not None
    evidence = json.loads(event["metadata"])
    assert evidence["error_code"] == "receiver_unavailable"
    assert evidence["automatic_retry"] is False
    assert not tickets(domain)


async def test_double_start_restores_exactly_one_ticket_and_one_job(domain, monkeypatch):
    """Only the fresh attempt has authority. Neither restart can restore it."""
    _available_coordinator(domain)
    receiver = domain.bridge.message_receiver
    admitted = _record_admissions(receiver, monkeypatch)
    for _ in range(2):
        await receiver.start()
        try:
            sent = to_coordinator(domain, "double")
        finally:
            await receiver.stop()
    (ticket,) = tickets(domain)
    assert ticket["idem"] == "team:" + sent["id"]
    assert admitted == [("grok", ticket["id"])]
    job = domain.store.db.execute(
        "SELECT state,error FROM message_jobs WHERE message_id=?", (ticket["id"],)
    ).fetchone()
    assert tuple(job) == ("failed", "queue_disabled")
    assert domain.store.db.execute("SELECT count(*) FROM message_jobs").fetchone()[0] == 1


async def test_automatic_worker_ticket_survives_restart_restore_as_exactly_one_job(
    domain, monkeypatch
):
    """A refused ticket must not be reconstructed on restart or duplicate send."""
    wire(domain, "grok")
    real = _fail_ticket_once(domain, monkeypatch)
    request = message(recipient="codex", idempotency_key="auto-once")
    sent = domain.send("local", request)
    assert sent["wake_state"] == "failed" and not tickets(domain)
    monkeypatch.setattr(domain.bridge.messages, "send", real)
    receiver = domain.bridge.message_receiver
    admitted = _record_admissions(receiver, monkeypatch)
    await receiver.start()
    try:
        assert domain.send("local", request)["id"] == sent["id"]
        assert not admitted and not tickets(domain)
        assert not domain.store.db.execute("SELECT 1 FROM message_jobs").fetchone()
        fresh = domain.send("local", request.model_copy(update={"idempotency_key": "new-work"}))
        (ticket,) = tickets(domain)
        assert ticket["idem"] == "team:" + fresh["id"]
        assert admitted == [("local", ticket["id"])]
        assert domain.store.db.execute("SELECT count(*) FROM message_jobs").fetchone()[0] == 1
    finally:
        await receiver.stop()


def test_ack_closes_only_the_ticket_of_that_sender_and_recipient(domain):
    wire(domain, "chatgpt")
    sent = to_coordinator(domain, "scoped")
    ticket = tickets(domain)[0]
    # a legacy message that merely uses the same idem text from another sender stays untouched
    domain.store.db.execute("UPDATE messages SET sender='codex' WHERE id=?", (ticket["id"],))
    domain.alias_ack("chatgpt", sent["id"])
    row = domain.store.db.execute(
        "SELECT acknowledged FROM messages WHERE id=?", (ticket["id"],)
    ).fetchone()
    assert row["acknowledged"] is None


async def test_wake_state_is_in_the_send_result_for_ticket_failure_and_inbox_only(
    domain, monkeypatch, admissions
):
    _available_coordinator(domain)
    admitted = await admissions()
    ok = to_coordinator(domain, "w-ticket")
    assert admitted == [("grok", tickets(domain)[0]["id"])]
    assert (ok["wake_state"], ok["wake_reason"]) == ("waking", "delivery_ticket")
    real = _fail_ticket_once(domain, monkeypatch)
    failed = to_coordinator(domain, "w-failed")
    assert (failed["wake_state"], failed["wake_reason"]) == ("failed", "receiver_unavailable")
    monkeypatch.setattr(domain.bridge.messages, "send", real)
    domain.config.team.workers["grok"].agent = None
    quiet = domain.send(
        "chatgpt", message(team_id="test-team", recipient="grok", idempotency_key="w-quiet")
    )
    assert (quiet["wake_state"], quiet["wake_reason"]) == ("failed", "no_visible_binding")


def _worker_team(domain, worker):
    """A team whose coordinator is chatgpt and whose worker is the given bound principal."""
    from kirabridge.bridge_core.config import TeamWorkerConfig

    wire(domain)  # message capabilities and receivers of the four standard principals
    cfg = domain.config
    if worker not in cfg.principals:
        cfg.principals[worker] = cfg.principals["local"].model_copy(deep=True)
    root = cfg.principals["local"].roots[0]
    policy = cfg.principals[worker]
    policy.capabilities = list(set(policy.capabilities) | {"message.send", "message.read"})
    policy.capabilities = list(set(policy.capabilities) | {"agent.execute", "team.write"})
    policy.message_peers = ["chatgpt", "codex", "grok", "local", "qwen"]
    policy.agents = sorted(set(policy.agents) | {worker})
    cfg.team.workers[worker] = TeamWorkerConfig(agent=worker, cwd=root)
    cfg.agents.setdefault(worker, AgentConfig(kind="codex"))
    cfg.messaging.receivers[worker] = ReceiverConfig(cwd=root, timeout=3)
    for name in ("chatgpt", "local"):
        cfg.principals[name].message_peers = sorted(
            set(cfg.principals[name].message_peers) | {worker}
        )
        cfg.principals[name].agents = sorted(set(cfg.principals[name].agents) | {worker})
    cfg.visible_handoffs.enabled = True
    cfg.visible_handoffs.bindings[worker] = VisibleTerminalBinding(
        pane_id="terminal:7:ttys00" + str(len(worker) % 9),
        expected_pid=11,
        agent_pid=12,
        ready_pattern="ready",
        busy_pattern="esc to interrupt",
    )
    team_id = "wteam-" + worker
    domain.create(
        "local",
        create_team(
            team_id=team_id,
            members={"local": "worker", "chatgpt": "coordinator", worker: "worker"},
            idempotency_key="create-" + worker,
        ),
    )
    return team_id


@pytest.mark.parametrize("worker", ["codex", "qwen"])
async def test_worker_with_a_bound_terminal_gets_the_hidden_ticket_and_one_job(
    domain, worker, admissions
):
    team_id = _worker_team(domain, worker)
    admitted = await admissions()
    sent = domain.send(
        "chatgpt", message(team_id=team_id, recipient=worker, idempotency_key="wk-" + worker)
    )
    assert admitted == [("chatgpt", tickets(domain)[0]["id"])]
    assert (sent["wake_state"], sent["wake_reason"]) == ("waking", "delivery_ticket")
    rows = tickets(domain)
    assert [r["idem"] for r in rows] == ["team:" + sent["id"]]
    assert rows[0]["recipient"] == worker
    job_count = domain.store.db.execute(
        "SELECT count(*) FROM message_jobs WHERE message_id=?", (rows[0]["id"],)
    ).fetchone()[0]
    assert job_count == 1
    assert (
        domain.store.db.execute(
            "SELECT state FROM message_jobs WHERE message_id=?", (rows[0]["id"],)
        ).fetchone()[0]
        == "failed"
    )
    # replay: no second ticket, no second job
    domain.send(
        "chatgpt", message(team_id=team_id, recipient=worker, idempotency_key="wk-" + worker)
    )
    assert len(tickets(domain)) == 1
    assert admitted == [("chatgpt", rows[0]["id"])]
    assert domain.store.db.execute("SELECT count(*) FROM message_jobs").fetchone()[0] == 1
    # answers and results never wake
    answer = domain.send(
        "chatgpt",
        message(team_id=team_id, recipient=worker, kind="answer", idempotency_key="ans-" + worker),
    )
    assert "wake_state" not in answer and len(tickets(domain)) == 1
    # the worker's team ack closes the ticket (no double delivery later)
    domain.ack(worker, team_id, sent["id"])
    closed = domain.store.db.execute(
        "SELECT acknowledged FROM messages WHERE id=?", (rows[0]["id"],)
    ).fetchone()
    assert closed["acknowledged"] is not None


async def test_automatic_worker_without_a_binding_still_gets_the_headless_ticket(
    domain, admissions
):
    """qwen is both bound and automatic in _worker_team. Removing only the visible binding
    must not drop it to inbox-only: its automatic (messaging.receivers) lane still wakes it,
    exactly the incident this step fixes (team send to an automatic worker going unanswered).
    """
    team_id = _worker_team(domain, "qwen")
    del domain.config.visible_handoffs.bindings["qwen"]
    admitted = await admissions()
    sent = domain.send(
        "chatgpt", message(team_id=team_id, recipient="qwen", idempotency_key="wk-nobinding")
    )
    assert admitted == [("chatgpt", tickets(domain)[0]["id"])]
    assert (sent["wake_state"], sent["wake_reason"]) == ("waking", "delivery_ticket")
    rows = tickets(domain)
    assert [r["idem"] for r in rows] == ["team:" + sent["id"]]
    assert rows[0]["recipient"] == "qwen"
    with pytest.raises(BridgeError):  # not a member of this team: nothing is created at all
        domain.send(
            "chatgpt", message(team_id=team_id, recipient="grok", idempotency_key="wk-stranger")
        )
    assert len(tickets(domain)) == 1


def test_truly_manual_worker_without_binding_or_receiver_fails_once(domain):
    team_id = _worker_team(domain, "qwen")
    domain.config.team.workers["qwen"].agent = None
    del domain.config.visible_handoffs.bindings["qwen"]
    sent = domain.send(
        "chatgpt", message(team_id=team_id, recipient="qwen", idempotency_key="wk-manual")
    )
    assert (sent["wake_state"], sent["wake_reason"]) == ("failed", "no_visible_binding")
    assert tickets(domain) == []


def test_a_one_line_program_gets_the_routing_note_on_the_same_line(domain, monkeypatch):
    import kirabridge.cli_adapters as cli_adapters
    from kirabridge.cli_adapters import Capabilities

    wire(domain, "grok", "codex")
    original = cli_adapters.adapter_for
    one_line = type("OneLine", (), {"capabilities": Capabilities(text=True, single_line=True)})()
    monkeypatch.setattr(
        cli_adapters, "adapter_for", lambda name: one_line if name == "grok" else original(name)
    )
    single = domain.send("local", message(recipient="grok", idempotency_key="sl1"))
    multi = domain.send("local", message(recipient="codex", idempotency_key="sl2"))
    by_recipient = {row["recipient"]: row["body"] for row in tickets(domain)}
    assert "\n" not in by_recipient["grok"]
    assert by_recipient["grok"].endswith(
        f" [Team test-team, Nachricht {single['id']}; Antwort mit: team send]"
    )
    assert by_recipient["codex"].endswith(
        f"\n\n[Team test-team, Nachricht {multi['id']}; Antwort mit: team send]"
    )


def test_kiros_reads_one_line():
    from kirabridge.cli_adapters import adapter_for

    assert adapter_for("kiros").capabilities.single_line
    assert not adapter_for("claude").capabilities.single_line
