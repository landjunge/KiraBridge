"""Regression coverage for receiver isolation, preflight failures and final replies.

Only test adapters are replaced; no live terminal, credentials or service is used.
"""
# Imported fixture is supplied by pytest.
# ruff: noqa: F811

import asyncio

import pytest
from test_visible_dispatch_wait import enqueue
from test_visible_handoff import visible  # noqa: F401

from kirabridge.bridge_core.config import ReceiverConfig
from kirabridge.bridge_core.models import BridgeError, canonical
from kirabridge.message_manager import MessageSend
from kirabridge.message_manager.receiver import MessageReceiver


def _running_handoff(bridge, key, state):
    sent = enqueue(bridge, key=key)
    binding = bridge.config.visible_handoffs.bindings["grok"]
    handoff_id = "channel-" + key
    bridge.store.db.execute(
        "UPDATE message_jobs SET state='running',run_id=?,evidence=? WHERE message_id=?",
        (handoff_id, canonical({"handoff_id": handoff_id, "state": state}), sent["id"]),
    )
    bridge.store.db.execute(
        "INSERT INTO visible_handoffs VALUES(?,?, 'grok','hash',?,?, ?,1,1,?)",
        (
            handoff_id,
            "chatgpt",
            canonical(binding.model_dump()),
            sent["id"],
            state,
            canonical({"automatic_retry": False}),
        ),
    )
    return sent


@pytest.mark.parametrize("state", ["return_sent", "sent", "confirmed", "completed"])
@pytest.mark.parametrize("acknowledged", [False, True])
async def test_restart_requires_ack_and_stored_reply_for_completion(visible, state, acknowledged):
    bridge, transport = visible
    sent = _running_handoff(bridge, "answered", state)
    if acknowledged:
        incoming = _receive_handoff(bridge, sent)
        bridge.messages.ack("grok", incoming["id"], incoming["receipt"])
    bridge.messages.send(
        "grok",
        MessageSend(
            recipient="chatgpt",
            conversation_id=sent["conversation_id"],
            idempotency_key="reply-" + sent["id"],
            body="stored",
            kind="result",
            reply_to=sent["id"],
            request_reply=False,
            dispatch=False,
        ),
    )
    receiver = MessageReceiver(bridge)
    await receiver.start()
    try:
        job = bridge.messages.get("chatgpt", sent["id"])["processing"]
        if acknowledged:
            assert job["state"] == "completed"
            assert job["evidence"]["reason"] == "reply_already_recorded"
            assert job["evidence"]["automatic_retry"] is False
            assert job["reply_id"]
        else:
            assert job["state"] == "running"
            assert job["reply_id"] is None
        assert not transport["calls"]
    finally:
        await receiver.stop()


@pytest.mark.parametrize("state,kept", [("sent", True), ("completed", True), ("inserting", False)])
async def test_restart_keeps_only_a_delivered_handoff(visible, state, kept):
    bridge, transport = visible
    sent = _running_handoff(bridge, state, state)
    receiver = MessageReceiver(bridge)
    await receiver.start()
    try:
        job = bridge.messages.get("chatgpt", sent["id"])["processing"]
        if kept:
            assert job["state"] == "running"
        else:
            assert job["state"] == "unknown" and job["error"] == "interrupted"
            assert job["evidence"]["reason"] == "receiver_restart"
        assert not transport["calls"]
    finally:
        await receiver.stop()


def _receive_handoff(bridge, sent):
    target = sent["recipient"]
    ticket = bridge.messages.claim_receipt(target, sent["id"])
    assert ticket and ticket["receipt"] and ticket["delivered"] is None
    assert ticket["conversation_id"] == sent["conversation_id"]
    bridge.messages.mark_input_started(target, sent["id"])
    return ticket


def _store_reply(bridge, sent, kind="result"):
    return bridge.messages.send(
        "grok",
        MessageSend(
            recipient="chatgpt",
            conversation_id=sent["conversation_id"],
            idempotency_key=kind + "-" + sent["id"],
            body="stored reply",
            kind=kind,
            reply_to=sent["id"],
            request_reply=False,
            dispatch=False,
        ),
    )


async def _wait_for_completion(bridge, sent):
    async with asyncio.timeout(3):
        while bridge.messages.get("chatgpt", sent["id"])["processing"]["state"] != "completed":
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("receipt_last", [False, True])
async def test_restart_finishes_late_reply_or_ack_without_input(visible, receipt_last):
    bridge, transport = visible
    sent = _running_handoff(bridge, "late", "sent")
    incoming = _receive_handoff(bridge, sent)
    if receipt_last:
        reply = _store_reply(bridge, sent)
    else:
        bridge.messages.ack("grok", sent["id"], incoming["receipt"])
    receiver = MessageReceiver(bridge)
    await receiver.start()
    try:
        assert bridge.messages.get("chatgpt", sent["id"])["processing"]["state"] == "running"
        # Let the replacement worker observe the still-incomplete evidence first.
        await asyncio.sleep(0)
        if receipt_last:
            bridge.messages.ack("grok", sent["id"], incoming["receipt"])
        else:
            reply = _store_reply(bridge, sent)
        await _wait_for_completion(bridge, sent)
        job = bridge.messages.get("chatgpt", sent["id"])["processing"]
        assert job["reply_id"] == reply["id"]
        assert job["evidence"]["handoff_id"] == "channel-late"
        assert job["evidence"]["reconciled_without_input"] is True
        assert job["evidence"]["automatic_retry"] is False
        handoff = bridge.visible_handoffs.status("chatgpt", "channel-late")
        assert handoff["state"] == "completed"
        assert handoff["evidence"]["reply_id"] == reply["id"]
        # A second observation and a second receiver start cannot duplicate completion.
        await receiver.stop()
        await receiver.start()
        await asyncio.sleep(0)
        assert bridge.store.db.execute("SELECT count(*) FROM completion_notices").fetchone()[0] == 1
        assert not transport["calls"]
    finally:
        await receiver.stop()


async def test_recovered_handoff_waits_for_final_reply(visible):
    bridge, transport = visible
    sent = _running_handoff(bridge, "nonfinal", "confirmed")
    incoming = _receive_handoff(bridge, sent)
    bridge.messages.ack("grok", sent["id"], incoming["receipt"])
    receiver = MessageReceiver(bridge)
    await receiver.start()
    try:
        _store_reply(bridge, sent, "note")
        await asyncio.sleep(0.02)
        assert bridge.messages.get("chatgpt", sent["id"])["processing"]["state"] == "running"
        reply = _store_reply(bridge, sent)
        await _wait_for_completion(bridge, sent)
        assert bridge.messages.get("chatgpt", sent["id"])["processing"]["reply_id"] == reply["id"]
        assert not transport["calls"]
    finally:
        await receiver.stop()


@pytest.mark.parametrize(
    "change",
    [
        "new_running",
        "unknown",
        "blocked",
        "unknown_on_start",
        "blocked_on_start",
        "handoff_unknown",
    ],
)
async def test_restart_recovery_preserves_other_execution_states(visible, change):
    bridge, transport = visible
    receiver = MessageReceiver(bridge)
    if change == "new_running":
        bridge.config.messaging.receivers["grok"] = ReceiverConfig(cwd="/tmp", timeout=3)
        await receiver.start()
        await asyncio.sleep(0)
    sent = _running_handoff(bridge, "preserved", "sent")
    incoming = _receive_handoff(bridge, sent)
    if change in {"unknown_on_start", "blocked_on_start"}:
        bridge.store.db.execute(
            "UPDATE message_jobs SET state=? WHERE message_id=?",
            (change.removesuffix("_on_start"), sent["id"]),
        )
    if change != "new_running":
        await receiver.start()
    try:
        if change in {"unknown", "blocked"}:
            bridge.store.db.execute(
                "UPDATE message_jobs SET state=? WHERE message_id=?", (change, sent["id"])
            )
        if change == "handoff_unknown":
            bridge.visible_handoffs.transition(
                "channel-preserved", "unknown", {"reason": "uncertain", "automatic_retry": False}
            )
        bridge.messages.ack("grok", sent["id"], incoming["receipt"])
        _store_reply(bridge, sent)
        await asyncio.sleep(0.02)
        expected = change.removesuffix("_on_start")
        expected = expected if expected in {"unknown", "blocked"} else "running"
        assert bridge.messages.get("chatgpt", sent["id"])["processing"]["state"] == expected
        handoff = bridge.visible_handoffs.status("chatgpt", "channel-preserved")
        assert handoff["state"] == ("unknown" if change == "handoff_unknown" else "sent")
        assert bridge.store.db.execute("SELECT count(*) FROM completion_notices").fetchone()[0] == 0
        assert not transport["calls"]
    finally:
        await receiver.stop()


def test_full_conversation_only_allows_one_final_reply_per_accepted_request(visible):  # noqa: F811
    bridge, _ = visible
    bridge.config.messaging.max_conversation_messages = 2
    bridge.config.messaging.receivers["codex"] = ReceiverConfig(
        cwd=bridge.config.principals["codex"].roots[0], timeout=3
    )
    requests = []
    for n in range(2):
        requests.append(
            bridge.messages.send(
                "chatgpt",
                MessageSend(
                    recipient="codex",
                    conversation_id="bounded-replies",
                    idempotency_key=f"request-{n}",
                    kind="question",
                    dispatch=False,
                    body="Question",
                ),
            )
        )
    for n, request in enumerate(requests):
        reply = MessageSend(
            recipient="chatgpt",
            conversation_id="bounded-replies",
            idempotency_key=f"reply-{n}",
            kind="answer",
            dispatch=False,
            reply_to=request["id"],
            body="Answer",
        )
        result = bridge.messages.send("codex", reply)
        assert bridge.messages.send("codex", reply)["id"] == result["id"]
        with pytest.raises(BridgeError, match="message limit"):
            bridge.messages.send(
                "codex", reply.model_copy(update={"idempotency_key": f"extra-{n}"})
            )
        with pytest.raises(BridgeError, match="message limit"):
            bridge.messages.send(
                "codex",
                reply.model_copy(
                    update={
                        "idempotency_key": f"note-{n}",
                        "kind": "note",
                    }
                ),
            )
    assert bridge.store.db.execute("SELECT count(*) FROM messages").fetchone()[0] == 4
    with pytest.raises(BridgeError, match="message limit"):
        bridge.messages.send(
            "chatgpt",
            MessageSend(
                recipient="codex",
                conversation_id="bounded-replies",
                idempotency_key="new-work",
                kind="question",
                dispatch=False,
                body="More work",
            ),
        )


async def test_final_reply_at_limit_releases_the_visible_reservation(visible):  # noqa: F811
    from test_visible_preinput import LocalRecipientPool

    bridge, transport = visible
    bridge.config.messaging.max_conversation_messages = 2
    note = bridge.messages.send(
        "chatgpt",
        MessageSend(
            recipient="grok",
            conversation_id="full-visible",
            idempotency_key="initial-note",
            body="Earlier context",
            kind="note",
            dispatch=False,
        ),
    )
    # Undispatched context counts towards the limit but has no delivery ticket.
    history = bridge.messages.get("grok", note["id"])
    assert history["processing_route"] == "history_only"
    assert history["receipt"] is None and history["acknowledged"] is None
    sent = enqueue(bridge, key="full-visible")
    message, run_id = bridge.message_receiver._claim(sent["id"])
    await bridge.message_receiver._process(LocalRecipientPool(bridge, "grok"), message, run_id)
    completed = bridge.messages.get("chatgpt", sent["id"])["processing"]
    assert completed["state"] == "completed" and completed["reply_id"]
    assert bridge.visible_handoffs.status("chatgpt", run_id)["state"] == "completed"
    await bridge.visible_handoffs.dispatch_ready("chatgpt", "grok")
    assert transport["calls"] == ["insert", "return"]


def test_accepted_request_leaves_capacity_for_its_answer(visible):  # noqa: F811
    bridge, _ = visible
    conversation = "audit-full-conversation"
    for position in range(bridge.config.messaging.max_conversation_messages - 1):
        bridge.messages.send(
            "chatgpt",
            MessageSend(
                recipient="codex",
                conversation_id=conversation,
                idempotency_key=f"audit-note-{position}",
                body="Synthetic note",
                kind="note",
                request_reply=False,
                dispatch=False,
            ),
        )
    sent = enqueue(bridge, target="codex", key=conversation)
    assert sent["request_reply"]
    claimed, _ = bridge.message_receiver._claim(sent["id"], direct=True)
    assert claimed["id"] == sent["id"]
    incoming = _receive_handoff(bridge, sent)
    bridge.messages.ack("codex", sent["id"], incoming["receipt"])
    try:
        bridge.messages.send(
            "codex",
            MessageSend(
                recipient="chatgpt",
                conversation_id=conversation,
                idempotency_key="audit-final-answer",
                reply_to=sent["id"],
                body="The requested result",
                kind="result",
                request_reply=False,
                dispatch=False,
            ),
        )
    except BridgeError as exc:
        pytest.fail(
            f"Accepted request at position {sent['position']} cannot be answered: {exc.code}"
        )
