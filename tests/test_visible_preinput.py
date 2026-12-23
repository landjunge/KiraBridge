# Imported fixtures are used through pytest's dependency injection.
# ruff: noqa: F811
from types import SimpleNamespace

import pytest
from receiver_fixtures import observe_addressed
from test_visible_dispatch_wait import enqueue
from test_visible_handoff import callback, visible  # noqa: F401

from kirabridge.bridge_core.models import AgentInput, BridgeError


def become_busy_before_paste(monkeypatch, bridge, transport):
    original = bridge.visible_handoffs.check_target
    checks = []

    async def check(principal, target, binding, *, ready=False):
        if ready:
            checks.append(target)
            if len(checks) == 2:
                transport["text"] = "╭──────╮\nThinking… [stop]\n│ ❯      │\n╰────── Grok 1.0 ─╯"
        return await original(principal, target, binding, ready=ready)

    monkeypatch.setattr(bridge.visible_handoffs, "check_target", check)
    return original, checks


@pytest.mark.parametrize("sender", ["chatgpt", "grok_app", "codex", "grok"])
async def test_second_preinput_check_preserves_newly_busy_agent_and_records_no_input(
    visible, monkeypatch, sender
):
    bridge, transport = visible
    _, checks = become_busy_before_paste(monkeypatch, bridge, transport)
    with pytest.raises(BridgeError) as exc:
        await bridge.visible_handoffs.execute(
            {"id": "became-busy-before-input", "principal": sender},
            AgentInput(agent="grok", prompt="One authorized task", cwd="/tmp"),
            callback,
            callback,
        )
    assert exc.value.code == "visible_target_working"
    assert checks == ["grok", "grok"] and transport["calls"] == []
    status = bridge.visible_handoffs.status(sender, "became-busy-before-input")
    assert status["state"] == "interrupted"
    assert status["evidence"] == {
        "reason": "visible_target_working",
        "preinput_abort": True,
        "terminal_input_attempted": False,
        "automatic_retry": False,
    }
    assert all(
        event["state"] not in {"inserting", "inserted", "submitting", "return_sent", "sent"}
        for event in status["events"]
    )
    message = bridge.messages.get(sender, status["message_id"])
    assert message["acknowledged"] is None


class LocalRecipientPool:
    def __init__(self, bridge, recipient):
        self.bridge, self.recipient = bridge, recipient

    async def call(self, connection, tool, arguments):
        assert connection == "daemon"
        if tool == "message_receive":
            value = self.bridge.messages.receive(self.recipient, **arguments)
        elif tool == "message_get":
            value = self.bridge.messages.get(self.recipient, arguments["message_id"])
        elif tool == "message_ack":
            value = self.bridge.messages.ack(
                self.recipient, arguments["message_id"], arguments["receipt"]
            )
        else:
            raise AssertionError("Unexpected recipient operation: " + tool)
        return SimpleNamespace(structuredContent=value, isError=False)


@pytest.mark.parametrize("sender", ["chatgpt", "grok_app"])
async def test_proven_preinput_abort_is_discarded_and_never_resumed_or_replayed(
    visible, monkeypatch, sender
):
    bridge, transport = visible
    sent = enqueue(bridge, sender=sender, key="preinput-race-then-ready")
    receiver = bridge.message_receiver
    message, first_run = receiver._claim(sent["id"])
    original, checks = become_busy_before_paste(monkeypatch, bridge, transport)
    pool = LocalRecipientPool(bridge, "grok")
    await receiver._process(pool, message, first_run)
    queued = bridge.messages.get(sender, sent["id"])
    assert checks == ["grok", "grok"] and transport["calls"] == []
    assert queued["processing"]["state"] == "failed"
    assert queued["processing"]["started"] is None
    assert bridge.visible_handoffs.status(sender, first_run)["state"] == "interrupted"
    # The abort is reported to the sender once as a failure, never as a completed turn.
    assert bridge.store.db.execute("SELECT count(*) FROM completion_notices").fetchone()[0] == 1

    # Queues are off: the aborted message is never requeued, resumed or replayed.
    assert receiver._claim(sent["id"]) is None
    assert transport["calls"] == []
    assert bridge.messages.get(sender, sent["id"])["processing"]["state"] == "failed"


@pytest.mark.parametrize("sender", ["chatgpt", "grok_app", "codex", "grok"])
async def test_legacy_ack_is_never_replayed_or_mistaken_for_execution(visible, monkeypatch, sender):
    bridge, transport = visible
    recipient = "codex" if sender == "grok" else "grok"
    sent = enqueue(bridge, sender=sender, target=recipient, key="externally-received")
    assert not bridge.messages.receive(recipient)["messages"]
    bridge.store.db.execute(
        "UPDATE messages SET delivered=1,receipt='legacy' WHERE id=?", (sent["id"],)
    )
    bridge.messages.ack(recipient, sent["id"], "legacy")

    async def forbidden(*args, **kwargs):
        raise AssertionError("Already acknowledged work must not observe or operate a terminal")

    def forbidden_pool(*args, **kwargs):
        raise AssertionError("Already acknowledged work must not start a receiver transport")

    monkeypatch.setattr(bridge.visible_handoffs, "dispatch_ready", forbidden)
    monkeypatch.setattr(bridge.sessions, "read", forbidden)
    monkeypatch.setattr(bridge.sessions, "insert", forbidden)
    monkeypatch.setattr(bridge.sessions, "press_return", forbidden)
    monkeypatch.setattr("kirabridge.message_manager.direct.MCPClientPool", forbidden_pool)
    assert bridge.message_receiver._claim(sent["id"]) is None
    assert not await bridge.message_receiver._dispatch_next()
    result = bridge.messages.get(sender, sent["id"])
    assert result["processing"]["state"] == "completed"
    assert result["processing"]["evidence"]["externally_acknowledged"] is True
    assert result["processing"]["evidence"]["automatic_retry"] is False
    assert result["processing"]["evidence"]["terminal_input_attempted"] is False
    assert bridge.store.db.execute(
        "SELECT 1 FROM completion_notices WHERE principal=? AND source='message' AND source_id=?",
        (sender, sent["id"]),
    ).fetchone()
    assert result["processing"]["started"] is None
    assert result["processing"]["run_id"] is None
    assert result["processing"]["reply_id"] is None
    assert transport["calls"] == []
    assert bridge.store.db.execute("SELECT count(*) FROM visible_handoffs").fetchone()[0] == 0
    notices = bridge.store.db.execute("SELECT payload FROM completion_notices").fetchall()
    assert len(notices) == 1 and '"outcome":"not_executed"' in notices[0][0]
    assert not await bridge.message_receiver._dispatch_next()
    assert bridge.store.db.execute("SELECT count(*) FROM completion_notices").fetchone()[0] == 1


@pytest.mark.parametrize(
    "fault", ["absent", "receipt", "owner", "duplicate", "started", "malformed"]
)
async def test_external_ack_requires_exact_unclaimed_proof(visible, fault):
    bridge, transport = visible
    db = bridge.store.db
    mid = enqueue(bridge)["id"]
    if fault != "absent":
        observe_addressed(bridge, "grok", mid)
    # Damage only the isolated fixture after a real authenticated observation.
    if fault == "receipt":
        db.execute("UPDATE messages SET receipt='foreign' WHERE id=?", (mid,))
    elif fault == "owner":
        db.execute("UPDATE audit SET principal='codex' WHERE kind='message.auto_acknowledged'")
    elif fault == "duplicate":
        db.execute(
            "INSERT INTO message_events(message_id,at,kind,evidence) "
            "SELECT message_id,at,kind,evidence FROM message_events "
            "WHERE message_id=? AND kind='message.auto_acknowledged'",
            (mid,),
        )
    elif fault == "started":
        db.execute("UPDATE message_jobs SET started=1 WHERE message_id=?", (mid,))
    elif fault == "malformed":
        db.execute(
            "UPDATE message_events SET evidence='{' WHERE message_id=? "
            "AND kind='message.delivered'",
            (mid,),
        )
    assert not await bridge.message_receiver._dispatch_next()
    job = bridge.messages.get("chatgpt", mid)["processing"]
    assert job["state"] == "failed" and job["error"] == "queue_disabled"
    assert job["evidence"]["automatic_retry"] is False
    assert not job["evidence"].get("externally_acknowledged")
    assert transport["calls"] == []


async def test_external_ack_respects_owner_and_atomic_notice(visible, monkeypatch):
    bridge, transport = visible
    receiver = bridge.message_receiver
    mid = enqueue(bridge)["id"]
    observe_addressed(bridge, "grok", mid)
    with monkeypatch.context() as patch:
        patch.setitem(receiver.direct.active, mid, object())
        assert not await receiver._dispatch_next()
    assert not await receiver._dispatch_next("codex")
    assert bridge.messages.get("chatgpt", mid)["processing"]["state"] == "queued"

    def unavailable(*args, **kwargs):
        raise RuntimeError("notice unavailable")

    with monkeypatch.context() as patch:
        patch.setattr("kirabridge.completion_manager.record_notice", unavailable)
        with pytest.raises(RuntimeError, match="notice unavailable"):
            await receiver._dispatch_next("grok")
    assert bridge.messages.get("chatgpt", mid)["processing"]["state"] == "queued"
    assert not bridge.store.db.execute("SELECT 1 FROM completion_notices").fetchone()
    assert not await receiver._dispatch_next("grok")
    assert bridge.messages.get("chatgpt", mid)["processing"]["state"] == "completed"
    assert bridge.store.db.execute("SELECT count(*) FROM completion_notices").fetchone()[0] == 1
    assert transport["calls"] == []
