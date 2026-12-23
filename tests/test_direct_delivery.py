"""Immediate admission uses isolated message stores and fake terminal transports."""
# Imported fixture is supplied by pytest.
# ruff: noqa: F811

import asyncio
import json
import time
from types import SimpleNamespace

import pytest
from test_visible_handoff import visible  # noqa: F401

from kirabridge.bridge_core.config import ReceiverConfig
from kirabridge.bridge_core.models import BridgeError, canonical
from kirabridge.message_manager import MessageSend


@pytest.fixture
async def delivery(visible, monkeypatch):
    bridge, transport = visible
    direct = bridge.message_receiver.direct
    direct.accepting = True
    connected = []
    for recipient in ("grok", "codex"):
        bridge.config.messaging.receivers[recipient] = ReceiverConfig(cwd="/tmp", timeout=3)

    class Pool:
        def __init__(self, **kwargs):
            self.recipient = None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def connect(self, recipient):
            self.recipient = recipient
            connected.append(recipient)

        async def call(self, peer_name, tool, arguments):
            assert peer_name == "daemon"
            if tool == "message_receive":
                result = bridge.messages.receive(self.recipient, **arguments)
            elif tool == "message_get":
                result = bridge.messages.get(self.recipient, **arguments)
            elif tool == "message_ack":
                result = bridge.messages.ack(self.recipient, **arguments)
            else:
                raise AssertionError(tool)
            return SimpleNamespace(structuredContent=result, isError=False)

    monkeypatch.setattr("kirabridge.message_manager.direct.MCPClientPool", Pool)
    monkeypatch.setattr(
        "kirabridge.message_manager.direct.peer", lambda config, recipient: recipient
    )
    yield bridge, transport, direct, connected, Pool
    await direct.stop()


def new_message(bridge, key="direct", recipient="grok"):
    return bridge.messages.send(
        "chatgpt",
        MessageSend(
            recipient=recipient,
            conversation_id=key,
            idempotency_key=key,
            body="One newly authorized test request",
            kind="work",
            dispatch=True,
        ),
    )


def job(bridge, sent):
    return bridge.messages.get("chatgpt", sent["id"])["processing"]


async def settled(direct):
    async with asyncio.timeout(3):
        while direct.active:
            await asyncio.sleep(0)


def claimed_event(bridge, message_id):
    row = bridge.store.db.execute(
        "SELECT evidence FROM message_events WHERE message_id=? "
        "AND kind='message.processing_claimed'",
        (message_id,),
    ).fetchone()
    return json.loads(row[0])


@pytest.mark.parametrize("limit", ["conversation", "hourly"])
async def test_run_limit_is_noted_and_the_message_is_still_delivered(delivery, limit):
    bridge, transport, direct, _, _ = delivery
    prior = new_message(bridge, "limit-history")
    bridge.store.db.execute(
        "UPDATE message_jobs SET state='completed',claimed=? WHERE message_id=?",
        (time.time(), prior["id"]),
    )
    request = MessageSend(
        recipient="grok",
        conversation_id=prior["conversation_id"],
        idempotency_key="new-over-limit",
        body="This request is still admitted",
        kind="work",
        dispatch=True,
    )
    if limit == "conversation":
        bridge.config.messaging.max_runs_per_conversation = 1
    else:
        bridge.config.messaging.max_runs_per_hour = 1
    sent = bridge.messages.send("chatgpt", request)
    direct.submit("chatgpt", sent["id"])
    await direct.wait_delivery(sent["id"])
    await settled(direct)
    current = job(bridge, sent)
    assert current["state"] == "completed"
    assert current["evidence"].get("reason") != limit + "_run_limit"
    assert transport["calls"] == ["insert", "return"]
    assert (
        bridge.store.db.execute(
            "SELECT 1 FROM queue_holds WHERE queue_id='messages' AND item_id=?", (sent["id"],)
        ).fetchone()
        is None
    )
    noted = claimed_event(bridge, sent["id"])
    assert noted["limit_notes"] == [limit + "_run_limit"]
    assert noted[limit + "_runs" if limit == "hourly" else "conversation_runs"] >= 1


def message_in(bridge, conversation, key, *, recipient="grok"):
    return bridge.messages.send(
        "chatgpt",
        MessageSend(
            recipient=recipient,
            conversation_id=conversation,
            idempotency_key=key,
            body="A fresh request in an ongoing handover",
            kind="work",
            dispatch=True,
        ),
    )


async def test_conversation_run_limit_is_a_rolling_hour(delivery):
    bridge, _, _, _, _ = delivery
    bridge.config.messaging.max_runs_per_conversation = 4
    conversation = "rolling-window"
    older_than_window = time.time() - 3601
    for n in range(4):
        sent = message_in(bridge, conversation, f"old-run-{n}")
        assert bridge.message_receiver._claim(sent["id"])
        bridge.store.db.execute(
            "UPDATE message_jobs SET claimed=? WHERE message_id=?",
            (older_than_window, sent["id"]),
        )
    fresh = message_in(bridge, conversation, "fresh-run")
    assert bridge.message_receiver._claim(fresh["id"])
    assert bridge.messages.get("chatgpt", fresh["id"])["processing"]["state"] == "running"


async def test_hourly_run_limit_is_scoped_to_the_recipient(delivery):
    bridge, _, _, _, _ = delivery
    bridge.config.messaging.max_runs_per_hour = 1
    busy = message_in(bridge, "busy-grok", "busy-grok", recipient="grok")
    assert bridge.message_receiver._claim(busy["id"])
    second = message_in(bridge, "busy-grok-2", "busy-grok-2", recipient="grok")
    assert bridge.message_receiver._claim(second["id"])
    noted = bridge.messages.get("chatgpt", second["id"])["processing"]
    assert noted["state"] == "running"
    assert noted["evidence"]["limit_notes"] == ["hourly_run_limit"]
    assert noted["evidence"]["hourly_runs"] >= 1
    other = message_in(bridge, "fresh-codex", "fresh-codex", recipient="codex")
    assert bridge.message_receiver._claim(other["id"])
    assert (
        "limit_notes" not in bridge.messages.get("chatgpt", other["id"])["processing"]["evidence"]
    )


async def test_default_limits_fit_an_eight_round_handover(delivery):
    bridge, _, _, _, _ = delivery
    assert bridge.config.messaging.max_runs_per_conversation == 16
    assert bridge.config.messaging.max_conversation_messages == 64
    conversation = "eight-rounds"
    for n in range(8):
        request = message_in(bridge, conversation, f"request-{n}")
        assert bridge.message_receiver._claim(request["id"])
        answer = bridge.messages.send(
            "grok",
            MessageSend(
                recipient="chatgpt",
                conversation_id=conversation,
                idempotency_key=f"answer-{n}",
                body="Round complete",
                kind="answer",
                reply_to=request["id"],
            ),
        )
        assert answer["position"] == 2 * n + 2
    assert (
        bridge.store.db.execute(
            "SELECT count(*) FROM messages WHERE conversation_id=?", (conversation,)
        ).fetchone()[0]
        == 16
    )


async def test_ready_target_gets_exactly_one_paste_return_and_authenticated_answer(delivery):
    bridge, transport, direct, connected, _ = delivery
    sent = new_message(bridge)
    assert sent["body"] == "One newly authorized test request"
    assert sent["delivered"] is None and sent["acknowledged"] is None
    assert direct.submit("chatgpt", sent["id"])
    await direct.wait_delivery(sent["id"])
    await settled(direct)
    stored = bridge.messages.get("grok", sent["id"])
    assert stored["body"] == transport["inserted_body"] == sent["body"]
    assert stored["delivered"] is not None and stored["acknowledged"] is not None
    assert job(bridge, sent)["state"] == "completed"
    assert transport["calls"] == ["insert", "return"]
    assert connected == ["grok"]
    assert not direct.submit("chatgpt", sent["id"])
    assert transport["calls"] == ["insert", "return"]


async def test_coordinator_handoff_during_visible_preinput_callback_is_refused(
    delivery, monkeypatch
):
    bridge, transport, direct, connected, _ = delivery
    current = {
        "principal": "grok",
        "session": {"principal": "grok", "session_id": "grok-session-1"},
        "team_id": "team-one",
        "revision": 3,
    }
    bridge.messages.coordinator_resolver = lambda: current
    bridge.config.visible_handoffs.native_codex = None

    async def dispatch_ready(*_args):
        return None

    async def execute(_task, _args, _policy, running, _progress, **_options):
        # Model a handoff completing during awaited visible-session setup,
        # immediately before the adapter's running/pre-input callback.
        current.update(
            principal="codex",
            session={"principal": "codex", "session_id": "codex-session-2"},
            revision=4,
        )
        await running({"terminal_input_attempted": True})
        transport["calls"].append("input_should_not_run")
        return {"success": True, "scope": "visible_input_delivery"}

    monkeypatch.setattr(bridge.visible_handoffs, "dispatch_ready", dispatch_ready)
    monkeypatch.setattr(bridge.agents, "execute", execute)
    sent = bridge.messages.send(
        "chatgpt",
        MessageSend(
            recipient="coordinator",
            conversation_id="coordinator-visible-preinput-race",
            idempotency_key="coordinator-visible-preinput-race",
            body="Do not paste after a coordinator change",
            kind="work",
            dispatch=True,
        ),
    )

    assert sent["body"] == "Do not paste after a coordinator change"
    assert sent["receipt"] is None and sent["delivered"] is None
    assert direct.submit("chatgpt", sent["id"])
    await direct.wait_delivery(sent["id"])
    result = job(bridge, sent)
    stored = bridge.messages.get("chatgpt", sent["id"])
    assert result["state"] == "failed"
    assert result["error"] == "coordinator_route_changed"
    assert result["evidence"]["terminal_input_attempted"] is False
    assert stored["delivered"] is None and stored["receipt"] is not None
    with pytest.raises(BridgeError) as error:
        bridge.messages.ack("grok", sent["id"], stored["receipt"])
    assert error.value.code == "receipt_conflict"
    assert stored["acknowledged"] is None
    assert stored["recipient"] == "grok" and stored["body"] == sent["body"]
    with pytest.raises(BridgeError) as rejected:
        bridge.messages.ack("grok", sent["id"], stored["receipt"])
    assert rejected.value.code == "receipt_conflict"
    assert bridge.messages.get("chatgpt", sent["id"]) == stored
    assert (
        bridge.store.db.execute(
            "SELECT 1 FROM message_events WHERE message_id=? AND kind='message.acknowledged'",
            (sent["id"],),
        ).fetchone()
        is None
    )
    assert connected == ["grok"]
    assert not transport["calls"]


@pytest.mark.parametrize(
    "code",
    [
        "session_selection_changed",
        "forbidden",
    ],
)
async def test_blocked_target_fails_once_without_claim_or_private_error_text(
    delivery, monkeypatch, code
):
    bridge, transport, direct, connected, _ = delivery

    async def refuse(*args):
        error = BridgeError(code, "PRIVATE EXCEPTION CONTENT MUST NOT APPEAR")
        error.observation = {
            "state": "reserved",
            "handoff_id": "old-handoff",
            "text": "PRIVATE SCREEN",
        }
        raise error

    monkeypatch.setattr(bridge.visible_handoffs, "dispatch_ready", refuse)
    sent = new_message(bridge)
    direct.submit("chatgpt", sent["id"])
    await direct.wait_delivery(sent["id"])
    current = job(bridge, sent)
    assert current["state"] == "failed" and current["error"] == code
    assert current["claimed"] is None and current["started"] is None
    assert current["evidence"]["phase"] == "direct_admission"
    assert current["evidence"]["terminal_input_attempted"] is False
    assert current["evidence"]["automatic_retry"] is False
    assert current["evidence"]["observation"]["handoff_id"] == "old-handoff"
    assert "PRIVATE" not in json.dumps(current)
    assert not transport["calls"] and not connected
    assert not direct.submit("chatgpt", sent["id"])


async def test_selection_race_after_internal_receipt_is_failed_without_requeue(
    delivery, monkeypatch
):
    bridge, transport, direct, _, _ = delivery

    async def refuse(*args, **kwargs):
        raise BridgeError("session_selection_changed", "changed before any handoff or input")

    monkeypatch.setattr(bridge.agents, "execute", refuse)
    sent = new_message(bridge)
    direct.submit("chatgpt", sent["id"])
    await direct.wait_delivery(sent["id"])
    current = job(bridge, sent)
    assert current["claimed"] is not None and current["started"] is None
    stored = bridge.messages.get("chatgpt", sent["id"])
    assert stored["receipt"] and stored["delivered"] is None
    with pytest.raises(BridgeError) as error:
        bridge.messages.ack("grok", sent["id"], stored["receipt"])
    assert error.value.code == "receipt_conflict"
    assert bridge.messages.get("chatgpt", sent["id"])["acknowledged"] is None
    assert current["state"] == "failed" and current["error"] == "session_selection_changed"
    assert current["evidence"]["terminal_input_attempted"] is False
    assert not transport["calls"]
    assert not bridge.store.db.execute(
        "SELECT 1 FROM message_events WHERE message_id=? AND kind='message.unsent_requeued'",
        (sent["id"],),
    ).fetchone()


async def test_return_uncertainty_is_never_repeated(delivery):
    bridge, transport, direct, _, _ = delivery
    transport["fail"] = True
    sent = new_message(bridge)
    direct.submit("chatgpt", sent["id"])
    await direct.wait_delivery(sent["id"])
    assert job(bridge, sent)["state"] == "unknown"
    assert job(bridge, sent)["evidence"]["automatic_retry"] is False
    assert transport["calls"] == ["insert", "return"]
    transport["fail"] = False
    assert not direct.submit("chatgpt", sent["id"])
    repeated = new_message(bridge)
    assert repeated["id"] == sent["id"] and repeated["processing"]["state"] == "unknown"
    assert transport["calls"] == ["insert", "return"]


async def test_cancelled_caller_does_not_cancel_delivery(delivery, monkeypatch):
    bridge, transport, direct, _, pool = delivery
    entered, release = asyncio.Event(), asyncio.Event()
    connect = pool.connect

    async def gated_connect(self, recipient):
        entered.set()
        await release.wait()
        await connect(self, recipient)

    monkeypatch.setattr(pool, "connect", gated_connect)
    sent = new_message(bridge)
    direct.submit("chatgpt", sent["id"])
    await entered.wait()
    caller = asyncio.create_task(direct.wait_delivery(sent["id"]))
    await asyncio.sleep(0)
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller
    assert sent["id"] in direct.active
    release.set()
    await settled(direct)
    assert job(bridge, sent)["state"] == "completed"
    assert transport["calls"] == ["insert", "return"]


@pytest.mark.parametrize(
    "code,phase",
    [
        ("session_observation_timeout", "native_process_identity"),
        ("session_observation_invalid", "native_process_catalog"),
        ("visible_absence_unproven", None),
    ],
)
async def test_postclaim_observation_timeout_stays_an_unretried_failure(
    delivery, monkeypatch, code, phase
):
    """Unlike the pre-claim case above, an observation failure that happens after the
    job was claimed (started/receipt/terminal_input_attempted=unconfirmed) must stay
    exactly as final and unretried as the existing #337 delivery_timeout behavior,
    for every sibling of this error class.
    """
    bridge, transport, direct, _, _ = delivery

    async def raise_after_claim(pool, message, run_id, *, delivery_event, delivery_binding=None):
        error = BridgeError(code, "Read-only terminal observation failed")
        if phase is not None:
            error.provider_error = {"phase": phase, "reason": "timeout"}
        raise error

    monkeypatch.setattr(bridge.message_receiver, "_process", raise_after_claim)
    sent = new_message(bridge)
    direct.submit("chatgpt", sent["id"])
    await settled(direct)
    current = job(bridge, sent)
    assert current["claimed"] is not None  # proves this happened after claim
    assert current["state"] == "unknown" and current["error"] == code
    assert current["evidence"]["terminal_input_attempted"] == "unconfirmed"
    assert current["evidence"]["automatic_retry"] is False
    assert "observation_retry" not in current["evidence"]
    assert not direct.submit("chatgpt", sent["id"])
    assert not transport["calls"]


async def test_old_message_discarded_fresh_work_runs_once_and_evidenced_input_stays_blocked(
    delivery,
):
    bridge, transport, direct, _, _ = delivery
    stale = time.time() - bridge.config.queue_stale_seconds - 5
    sent = new_message(bridge, "aged-unsent")
    bridge.store.db.execute("UPDATE messages SET created=? WHERE id=?", (stale, sent["id"]))
    assert not direct.submit("chatgpt", sent["id"])
    discarded = job(bridge, sent)
    assert discarded["state"] == "failed" and discarded["error"] == "queue_disabled"
    assert discarded["evidence"]["automatic_retry"] is False
    assert discarded["evidence"]["terminal_input_attempted"] is False
    assert not transport["calls"] and not direct.active
    assert not direct.submit("chatgpt", sent["id"])

    # Only a fresh, independently authorized request can cause an input.
    sent = new_message(bridge, "fresh-work")
    assert direct.submit("chatgpt", sent["id"])
    await direct.wait_delivery(sent["id"])
    await settled(direct)
    assert job(bridge, sent)["state"] == "completed"
    assert transport["calls"] == ["insert", "return"]
    assert not direct.submit("chatgpt", sent["id"])
    assert job(bridge, sent)["state"] == "failed"
    assert not transport["calls"]

    evidenced = new_message(bridge, "aged-uncertain")
    bridge.store.db.execute("UPDATE messages SET created=? WHERE id=?", (stale, evidenced["id"]))
    bridge.store.db.execute(
        "UPDATE message_jobs SET evidence=? WHERE message_id=?",
        (json.dumps({"terminal_input_attempted": "unconfirmed"}), evidenced["id"]),
    )
    assert bridge.message_receiver._claim(evidenced["id"]) is None
    blocked = job(bridge, evidenced)
    assert blocked["state"] == "blocked"
    assert blocked["evidence"]["reason"] == "stale_queue_expired"
    assert bridge.message_receiver._claim(evidenced["id"]) is None
    assert not transport["calls"]


async def test_watchdog_keeps_a_claimed_ambiguous_attempt_unknown(delivery, monkeypatch):
    bridge, transport, direct, _, _ = delivery
    direct.delivery_timeout = 0.02

    async def unresolved(pool, message, run_id, *, delivery_event, delivery_binding=None):
        await asyncio.Event().wait()

    monkeypatch.setattr(bridge.message_receiver, "_process", unresolved)
    sent = new_message(bridge)
    direct.submit("chatgpt", sent["id"])
    await settled(direct)
    current = job(bridge, sent)
    assert current["state"] == "unknown" and current["error"] == "delivery_timeout"
    assert current["evidence"]["terminal_input_attempted"] == "unconfirmed"
    assert not direct.submit("chatgpt", sent["id"]) and not transport["calls"]


async def test_watchdog_grants_a_fresh_window_once_a_message_is_claimed(delivery, monkeypatch):
    """A slow readiness check must not starve the typing/confirmation phase.

    In production, finding a ready terminal (dispatch_ready) can itself consume
    most of the admission deadline. If the claim then lands just before that
    deadline, the remaining confirmation step needs its own room to finish
    instead of racing the leftovers of the readiness check. Before this fix,
    a claim landing late still let the original deadline kill a confirmation
    that was genuinely still in flight, producing an unretried delivery_timeout
    even though nothing was actually stuck.
    """
    bridge, transport, direct, _, _ = delivery
    direct.delivery_timeout = 2
    claimed = asyncio.Event()
    extended = asyncio.Event()
    watch = direct._watch

    async def expire_after_claim(message_id, task, event, deadline):
        await claimed.wait()
        # Expire the first window deterministically, even on a loaded CI runner.
        waits = 0
        wait = event.wait

        async def observe_wait():
            nonlocal waits
            waits += 1
            if waits == 2:
                extended.set()
            await wait()

        monkeypatch.setattr(event, "wait", observe_wait)
        await watch(message_id, task, event, asyncio.get_running_loop().time() - 1)

    monkeypatch.setattr(direct, "_watch", expire_after_claim)

    async def slow_to_confirm(pool, message, run_id, *, delivery_event, delivery_binding=None):
        claimed.set()
        await extended.wait()
        delivery_event.set()
        return {"success": True, "scope": "visible_input_delivery", "evidence": {}}

    monkeypatch.setattr(bridge.message_receiver, "_process", slow_to_confirm)
    sent = new_message(bridge)
    direct.submit("chatgpt", sent["id"])
    await settled(direct)
    current = job(bridge, sent)
    assert extended.is_set()
    assert current["state"] != "unknown"
    assert current.get("error") != "delivery_timeout"


async def test_delivery_deadline_does_not_cancel_a_sent_reply_waiter(delivery, monkeypatch):
    bridge, _, direct, connected, _ = delivery
    release = asyncio.Event()

    async def pending_reply(pool, message, run_id, *, delivery_event, delivery_binding=None):
        delivery_event.set()
        await release.wait()
        bridge.message_receiver._finish(message["id"], "completed", {"reply_observed": True})

    monkeypatch.setattr(bridge.message_receiver, "_process", pending_reply)
    sent = new_message(bridge)
    assert direct.submit("chatgpt", sent["id"])
    # The deadline also gates admission. Observe the actual watchdog exiting
    # while the reply is blocked instead of racing readiness against a sleep.
    watchdog = direct._watchdogs[sent["id"]]
    async with asyncio.timeout(3):
        await direct.wait_delivery(sent["id"])
        await asyncio.shield(watchdog)
    assert connected == ["grok"]
    assert sent["id"] in direct.active and job(bridge, sent)["state"] == "running"
    release.set()
    await settled(direct)
    assert job(bridge, sent)["state"] == "completed"


async def test_new_message_does_not_select_or_dispatch_historical_queued_work(
    delivery, monkeypatch
):
    bridge, transport, direct, _, _ = delivery
    previous = new_message(bridge, "historical")
    original = job(bridge, previous)
    processed = []

    async def finish_new(pool, message, run_id, *, delivery_event, delivery_binding=None):
        processed.append(message["id"])
        bridge.message_receiver._finish(message["id"], "completed", {})
        delivery_event.set()

    monkeypatch.setattr(bridge.message_receiver, "_process", finish_new)
    sent = new_message(bridge, "new")
    direct.submit("chatgpt", sent["id"])
    await settled(direct)
    assert processed == [sent["id"]]
    assert job(bridge, previous) == original
    assert not transport["calls"]


@pytest.mark.parametrize("change", ["unknown", "claimed", "receipt", "foreign", "evidence", "hold"])
async def test_submit_cannot_reactivate_an_old_or_conflicting_record(delivery, change):
    bridge, transport, direct, connected, _ = delivery
    sent = new_message(bridge)
    if change == "unknown":
        bridge.store.db.execute(
            "UPDATE message_jobs SET state='unknown' WHERE message_id=?", (sent["id"],)
        )
    elif change == "claimed":
        bridge.store.db.execute(
            "UPDATE message_jobs SET claimed=1 WHERE message_id=?", (sent["id"],)
        )
    elif change == "receipt":
        # A persisted legacy receipt alone must prevent admission, even without an ACK.
        bridge.store.db.execute(
            "UPDATE messages SET receipt='legacy-receipt' WHERE id=?", (sent["id"],)
        )
    elif change == "evidence":
        bridge.store.db.execute(
            "UPDATE message_jobs SET evidence=? WHERE message_id=?",
            (canonical({"terminal_input_attempted": False, "reason": "historical"}), sent["id"]),
        )
    elif change == "hold":
        bridge.store.db.execute(
            "INSERT INTO queue_holds(queue_id,item_id,actor,created,reason) "
            "VALUES('messages',?,?,1,'test hold')",
            (sent["id"], "chatgpt"),
        )
    original = job(bridge, sent)
    assert not direct.submit("grok" if change == "foreign" else "chatgpt", sent["id"])
    assert not direct.active and job(bridge, sent) == original
    assert not transport["calls"] and not connected


async def test_stop_before_task_entry_preserves_other_tasks_and_never_replays(delivery):
    bridge, transport, direct, _, _ = delivery
    unrelated_event = asyncio.Event()
    unrelated = asyncio.create_task(unrelated_event.wait())
    try:
        sent = new_message(bridge)
        direct.submit("chatgpt", sent["id"])
        await direct.stop()
        assert job(bridge, sent)["state"] == "failed"
        assert job(bridge, sent)["evidence"]["terminal_input_attempted"] is False
        assert not unrelated.done() and not transport["calls"]
        direct.accepting = True
        assert not direct.submit("chatgpt", sent["id"])
    finally:
        unrelated_event.set()
        await unrelated


async def test_stop_preserves_delivered_running_handoff_for_existing_reply_recovery(
    delivery, monkeypatch
):
    bridge, transport, direct, _, _ = delivery

    async def sent_waiter(pool, message, run_id, *, delivery_event, delivery_binding=None):
        binding = bridge.config.visible_handoffs.bindings[message["recipient"]]
        evidence = {"handoff_id": run_id, "state": "sent"}
        bridge.store.db.execute(
            "INSERT INTO visible_handoffs VALUES(?,?,?,?,?,?,'sent',1,1,?)",
            (
                run_id,
                message["sender"],
                message["recipient"],
                "hash",
                canonical(binding.model_dump()),
                message["id"],
                canonical(evidence),
            ),
        )
        bridge.store.db.execute(
            "UPDATE message_jobs SET started=1,evidence=? WHERE message_id=?",
            (canonical(evidence), message["id"]),
        )
        delivery_event.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(bridge.message_receiver, "_process", sent_waiter)
    sent = new_message(bridge)
    direct.submit("chatgpt", sent["id"])
    await direct.wait_delivery(sent["id"])
    original = job(bridge, sent)
    await direct.stop()
    assert job(bridge, sent) == original and original["state"] == "running"
    assert not transport["calls"] and not direct.submit("chatgpt", sent["id"])


@pytest.mark.parametrize("phase", ["before_entry", "during_preflight", "after_claim"])
async def test_concurrent_claim_cannot_be_overwritten_by_old_direct_driver(
    delivery, monkeypatch, phase
):
    bridge, transport, direct, connected, _ = delivery
    sent = new_message(bridge)

    def foreign_claim():
        bridge.store.db.execute(
            "UPDATE message_jobs SET state='running',run_id='foreign-run',claimed=2,evidence=? "
            "WHERE message_id=?",
            (canonical({"owner": "another admitted execution"}), sent["id"]),
        )

    if phase == "during_preflight":

        async def observe_then_change(*args):
            foreign_claim()

        monkeypatch.setattr(bridge.visible_handoffs, "dispatch_ready", observe_then_change)
    elif phase == "after_claim":

        async def change_owner(pool, message, run_id, **kwargs):
            foreign_claim()
            raise BridgeError("visible_target_busy", "A different owner now holds this record")

        monkeypatch.setattr(bridge.message_receiver, "_process", change_owner)
    direct.submit("chatgpt", sent["id"])
    if phase == "before_entry":
        foreign_claim()
    await settled(direct)
    current = job(bridge, sent)
    assert current["state"] == "running" and current["run_id"] == "foreign-run"
    assert current["evidence"] == {"owner": "another admitted execution"}
    assert current["error"] is None and not transport["calls"]
    if phase != "after_claim":
        assert not connected


async def test_confirmed_binding_is_pinned_across_peer_connection(delivery, monkeypatch):
    bridge, transport, direct, _, pool = delivery
    original = bridge.config.visible_handoffs.bindings["grok"].model_copy(deep=True)
    connect = pool.connect

    async def change_config(self, recipient):
        await connect(self, recipient)
        bridge.config.visible_handoffs.bindings[recipient].pane_id = "terminal:999:ttys009"

    async def inspect_binding(pool, message, run_id, *, delivery_event, delivery_binding):
        assert delivery_binding == original
        assert delivery_binding != bridge.config.visible_handoffs.bindings["grok"]
        assert ("pane", original.pane_id) in direct.targets
        bridge.message_receiver._finish(message["id"], "completed", {})
        delivery_event.set()

    monkeypatch.setattr(pool, "connect", change_config)
    monkeypatch.setattr(bridge.message_receiver, "_process", inspect_binding)
    sent = new_message(bridge)
    direct.submit("chatgpt", sent["id"])
    await settled(direct)
    assert job(bridge, sent)["state"] == "completed" and not transport["calls"]


def public_request(key):
    return MessageSend(
        recipient="grok",
        conversation_id=key,
        idempotency_key=key,
        body="One public receiver-send request",
        kind="work",
        dispatch=True,
    )


async def test_public_send_observes_one_ready_delivery(delivery):
    bridge, transport, direct, _, _ = delivery
    receiver = bridge.message_receiver
    await receiver.start()
    try:
        result = await receiver.send("chatgpt", public_request("public-ready"))
        assert "error" not in result
        assert result["processing"]["state"] in {"running", "completed"}
        assert transport["calls"] == ["insert", "return"]
        await settled(direct)
        assert job(bridge, result)["state"] == "completed"
    finally:
        await receiver.stop()


async def test_public_send_without_active_receiver_returns_durable_unavailable(delivery):
    bridge, transport, direct, connected, _ = delivery
    direct.accepting = False
    result = await bridge.message_receiver.send("chatgpt", public_request("not-running"))
    assert result["error"]["code"] == "receiver_unavailable"
    current = job(bridge, result)
    assert current["state"] == "failed" and current["claimed"] is None
    assert current["evidence"]["terminal_input_attempted"] is False
    assert current["evidence"]["automatic_retry"] is False
    assert not direct.active and not connected and not transport["calls"]


@pytest.mark.parametrize(
    "code",
    [
        "visible_target_busy",
        "visible_target_working",
        "visible_target_unknown",
        "session_busy",
        "desktop_locked",
        "desktop_session_inactive",
        "visible_input_not_empty",
        "session_observation_timeout",
        "session_observation_invalid",
        "visible_absence_unproven",
    ],
)
async def test_queues_off_not_ready_target_discards_without_input_or_retry(
    delivery, monkeypatch, code
):
    bridge, transport, direct, connected, _ = delivery

    async def refuse(*args):
        error = BridgeError(code, "PRIVATE EXCEPTION CONTENT MUST NOT APPEAR")
        error.observation = {"state": "working", "ready": False, "input_empty": True}
        raise error

    monkeypatch.setattr(bridge.visible_handoffs, "dispatch_ready", refuse)
    sent = new_message(bridge)
    direct.submit("chatgpt", sent["id"])
    await direct.wait_delivery(sent["id"])
    current = job(bridge, sent)
    assert current["state"] == "failed" and current["error"] == code
    assert current["claimed"] is None and current["started"] is None
    assert current["evidence"]["terminal_input_attempted"] is False
    assert current["evidence"]["automatic_retry"] is False
    assert current["evidence"]["discarded"] is True
    assert "waiting_for_visible_target" not in current["evidence"]
    assert "observation_retry" not in current["evidence"]
    assert "PRIVATE" not in json.dumps(current)
    assert not transport["calls"] and not connected
    from kirabridge.message_manager.receiver import MessageReceiver

    assert not await MessageReceiver(bridge)._dispatch_next("grok", include_visible=False)
    assert job(bridge, sent)["state"] == "failed"


async def test_queues_off_failed_message_is_never_requeued(delivery):
    bridge, _, _, _, _ = delivery
    receiver = bridge.message_receiver
    sent = new_message(bridge, "no-requeue")
    receiver._finish(sent["id"], "failed", {}, "visible_target_busy")
    assert receiver._claim(sent["id"]) is None
    assert job(bridge, sent)["state"] == "failed"


async def test_queues_off_preflight_failure_is_terminal_even_for_connection_errors(delivery):
    bridge, _, _, _, _ = delivery
    sent = new_message(bridge, "preflight")
    bridge.message_receiver._preflight_failed(sent["id"], "grok", "peer_connection")
    current = job(bridge, sent)
    assert current["state"] == "failed" and current["error"] == "peer_connection"
    assert "waiting_for_receiver" not in current["evidence"]


async def test_queues_off_late_message_is_discarded_not_delivered(delivery, monkeypatch):
    bridge, transport, _, connected, _ = delivery
    sent = new_message(bridge, "late")
    bridge.store.db.execute(
        "UPDATE messages SET created=? WHERE id=?", (time.time() - 3600, sent["id"])
    )
    from kirabridge.message_manager.receiver import MessageReceiver

    assert not await MessageReceiver(bridge)._dispatch_next("grok", include_visible=False)
    current = job(bridge, sent)
    assert current["state"] == "failed" and current["error"] == "queue_disabled"
    assert not transport["calls"] and not connected


async def test_queues_off_start_discards_every_leftover_queued_job(delivery):
    bridge, transport, _, connected, _ = delivery
    sent = new_message(bridge, "leftover")
    assert job(bridge, sent)["state"] == "queued"
    from kirabridge.message_manager.receiver import MessageReceiver

    receiver = MessageReceiver(bridge)
    await receiver.start()
    try:
        current = job(bridge, sent)
        assert current["state"] == "failed" and current["error"] == "queue_disabled"
        assert not transport["calls"] and not connected
    finally:
        await receiver.stop()


async def test_queues_off_busy_recipient_discards_new_message_at_once(delivery, monkeypatch):
    bridge, transport, _, connected, _ = delivery
    bridge.config.visible_handoffs.enabled = False
    first = new_message(bridge, "busy-first")
    bridge.store.db.execute(
        "UPDATE message_jobs SET state='running',claimed=? WHERE message_id=?",
        (time.time(), first["id"]),
    )
    second = new_message(bridge, "busy-second")
    bridge.message_receiver._submit_new("chatgpt", second["id"])
    current = job(bridge, second)
    assert current["state"] == "failed" and current["error"] == "execution_busy"
    assert current["evidence"]["terminal_input_attempted"] is False
    assert current["evidence"]["automatic_retry"] is False
    assert not transport["calls"] and not connected


@pytest.mark.parametrize("fail", [False, True])
async def test_public_send_waits_for_terminal_receipt_before_returning(delivery, monkeypatch, fail):
    bridge, transport, direct, _, _ = delivery
    receiver = bridge.message_receiver
    transport.update(fail=fail, ack=True, reply=False)
    submit = bridge.sessions.press_return
    entered, release = asyncio.Event(), asyncio.Event()

    async def delayed_submit(*args, **kwargs):
        entered.set()
        await release.wait()
        await submit(*args, **kwargs)

    monkeypatch.setattr(bridge.sessions, "press_return", delayed_submit)
    await receiver.start()
    try:
        request = public_request("delayed-return").model_copy(update={"request_reply": False})
        caller = asyncio.create_task(receiver.send("chatgpt", request))
        try:
            await asyncio.wait_for(entered.wait(), 3)
            await asyncio.sleep(0)
            assert not caller.done(), "Receiver exposed delivery before Return"
        finally:
            release.set()
            result = await asyncio.wait_for(caller, 3)
        await settled(direct)
        assert transport["calls"] == ["insert", "return"]
        if fail:
            assert result["processing"]["state"] == "unknown"
            assert result["error"]["code"] == "visible_handoff_unknown"
        else:
            assert result["processing"]["state"] == "completed"
            assert result["processing"]["agent_confirmed"] is True
    finally:
        await receiver.stop()


@pytest.mark.parametrize("case", ["idle", "busy", "wrong_target", "uncertain"])
async def test_one_attempt_has_no_active_or_recoverable_mail(delivery, case):
    bridge, transport, direct, _, _ = delivery
    receiver = bridge.message_receiver
    request = public_request("single-" + case)
    if case == "busy":
        transport["text"] = "Already working with a draft"
    if case == "wrong_target":
        bridge.config.visible_handoffs.bindings["grok"].expected_pid = 9999
    transport["fail"] = case == "uncertain"
    await receiver.start()
    try:
        sent = await receiver.send("chatgpt", request)
        await settled(direct)
        expected = {"idle": "completed", "uncertain": "unknown"}.get(case, "failed")
        assert job(bridge, sent)["state"] == expected
        calls = ["insert", "return"] if case in {"idle", "uncertain"} else []
        assert transport["calls"] == calls
        assert not bridge.messages.in_flight()
        assert not bridge.messages.receive("grok")["messages"]
        assert not bridge.queues.entries("chatgpt", "messages")["entries"]
        assert not bridge.queues.entries("chatgpt", "handoffs")["entries"]
        assert bridge.messages.get("grok", sent["id"])["body"] == request.body
        await receiver.stop()
        await receiver.start()
        replay = await receiver.send("chatgpt", request)
        assert replay["id"] == sent["id"]
        assert job(bridge, sent)["state"] == expected
        assert transport["calls"] == calls
    finally:
        await receiver.stop()
