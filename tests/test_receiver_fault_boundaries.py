"""Reproduce independent review findings without live terminals or providers."""

# Imported pytest fixture is intentionally used as a test parameter.
# ruff: noqa: F811
import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from receiver_fixtures import immediate_receiver
from test_visible_dispatch_wait import enqueue, fake_receiver
from test_visible_handoff import visible  # noqa: F401

from kirabridge.bridge_core.config import ReceiverConfig
from kirabridge.bridge_core.models import BridgeError

started_receiver = immediate_receiver("grok", "codex")


@pytest.mark.parametrize("wait_reason", ["desktop_locked", "visible_target_working"])
@pytest.mark.usefixtures("started_receiver")
async def test_not_ready_target_discards_at_once_without_connecting(
    visible, monkeypatch, wait_reason
):
    bridge, transport = visible
    fake_receiver(monkeypatch, bridge, [])
    sent = enqueue(bridge, key="retry-visible-flapping")
    attempts = []

    async def ready(*args):
        raise BridgeError(wait_reason, "A busy or locked target never makes the message wait")

    async def connect(*args):
        attempts.append(True)
        raise BridgeError("peer_connection", "Secret connection details")

    monkeypatch.setattr(bridge.visible_handoffs, "dispatch_ready", ready)
    monkeypatch.setattr("kirabridge.message_manager.direct.MCPClientPool.connect", connect)
    await bridge.message_receiver.direct.active[sent["id"]]
    ended = bridge.messages.get("chatgpt", sent["id"])["processing"]
    assert ended["state"] == "failed" and ended["error"] == wait_reason
    assert attempts == [] and not transport["calls"]
    assert "receiver_retry" not in ended["evidence"]
    assert not await bridge.message_receiver._dispatch_next()
    assert attempts == []


@pytest.mark.parametrize(
    "error", [OSError("secret"), TimeoutError("secret"), json.JSONDecodeError("secret", "", 0)]
)
async def test_unexpected_preclaim_error_does_not_cancel_running_sibling(
    visible, monkeypatch, error
):
    bridge, transport = visible
    receiver = bridge.message_receiver
    fake_receiver(monkeypatch, bridge, [])
    for target in ("codex", "grok"):
        bridge.config.messaging.receivers[target] = ReceiverConfig(cwd="/tmp", timeout=3)
    entered, release, cancelled = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def ready(sender, recipient):
        if recipient == "codex":
            await entered.wait()
            raise error

    async def process(pool, message, run_id, *, delivery_event, delivery_binding):
        assert message["id"] == grok["id"]
        entered.set()
        delivery_event.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise
        with bridge.store.transaction():
            receiver._finish(message["id"], "completed", {})

    monkeypatch.setattr(bridge.visible_handoffs, "dispatch_ready", ready)
    monkeypatch.setattr(receiver, "_process", process)
    await receiver.start()
    try:
        codex = enqueue(bridge, target="codex", key="fault-codex")
        grok = enqueue(bridge, target="grok", key="fault-grok")
        await asyncio.wait_for(entered.wait(), 1)

        async def settled():
            while not cancelled.is_set() and not receiver.worker.done():
                if bridge.messages.get("chatgpt", codex["id"])["processing"]["state"] == "failed":
                    return
                await asyncio.sleep(0)

        await asyncio.wait_for(settled(), 1)
        assert not cancelled.is_set() and not receiver.worker.done()
        failed = bridge.messages.get("chatgpt", codex["id"])["processing"]
        assert failed["error"] == "delivery_failed"
        assert failed["claimed"] is None and "secret" not in str(failed)
        assert failed["evidence"]["phase"] == "direct_admission"
        assert failed["evidence"]["terminal_input_attempted"] is False
        assert failed["evidence"]["automatic_retry"] is False
        assert bridge.messages.get("chatgpt", grok["id"])["processing"]["state"] == "running"
        assert not transport["calls"]
    finally:
        release.set()
        await asyncio.gather(*tuple(receiver.direct.active.values()), return_exceptions=True)
        await asyncio.gather(receiver.stop(), return_exceptions=True)
    assert bridge.messages.get("chatgpt", grok["id"])["processing"]["state"] == "completed"


async def test_outer_recipient_fault_does_not_stop_other_workers(visible, monkeypatch):
    bridge, transport = visible
    receiver = bridge.message_receiver
    fake_receiver(monkeypatch, bridge, [])
    for target in ("codex", "grok"):
        bridge.config.messaging.receivers[target] = ReceiverConfig(cwd="/tmp", timeout=3)
    entered, release, faulted = asyncio.Event(), asyncio.Event(), asyncio.Event()
    calls = []

    def reconcile(recipient=None):
        if recipient == "codex" and entered.is_set():
            calls.append(recipient)
            faulted.set()
            raise OSError("Secret database observation failure")

    async def process(pool, message, run_id, *, delivery_event, delivery_binding):
        assert message["id"] == sibling["id"]
        entered.set()
        bridge.messages.wake.set()
        delivery_event.set()
        await release.wait()
        receiver._finish(message["id"], "completed", {})

    # Runtime observation must never scan or resume a visible backlog.
    scan = AsyncMock(return_value=False)
    monkeypatch.setattr(receiver, "_dispatch_next", scan)
    monkeypatch.setattr(receiver, "_reconcile_recovered_handoffs", reconcile)
    monkeypatch.setattr(receiver, "_process", process)
    await receiver.start()
    try:
        sibling = enqueue(bridge, target="grok", key="loop-sibling")
        await asyncio.wait_for(entered.wait(), 1)
        bridge.messages.wake.set()
        await asyncio.wait_for(faulted.wait(), 1)
        for _ in range(5):
            await asyncio.sleep(0)
        assert not receiver.worker.done()
        assert bridge.messages.get("chatgpt", sibling["id"])["processing"]["state"] == "running"
        audit = bridge.store.db.execute(
            "SELECT metadata FROM audit WHERE kind='message.receiver_loop_failed'"
        ).fetchall()
        assert audit and all(
            json.loads(row[0])["reason"] == "receiver_loop_failed" for row in audit
        )
        assert "Secret" not in str([tuple(row) for row in audit])
        assert not transport["calls"]
    finally:
        release.set()
        await asyncio.gather(*tuple(receiver.direct.active.values()), return_exceptions=True)
        await asyncio.gather(receiver.stop(), return_exceptions=True)
    scan.assert_not_called()
    assert calls
    assert bridge.messages.get("chatgpt", sibling["id"])["processing"]["state"] == "completed"


@pytest.mark.usefixtures("started_receiver")
async def test_unexpected_postclaim_error_is_unknown_and_never_replayed(visible, monkeypatch):
    bridge, transport = visible
    receiver = bridge.message_receiver
    fake_receiver(monkeypatch, bridge, [])
    sent = enqueue(bridge, key="claimed-fault")
    attempts = []

    async def process(pool, message, run_id, **kwargs):
        attempts.append(message["id"])
        raise OSError("Secret uncertain result")

    monkeypatch.setattr(receiver, "_process", process)
    await receiver.direct.active[sent["id"]]
    current = bridge.messages.get("chatgpt", sent["id"])["processing"]
    assert current["state"] == "unknown" and current["error"] == "delivery_failed"
    assert current["evidence"]["automatic_retry"] is False
    assert not await receiver._dispatch_next()
    assert attempts == [sent["id"]] and not transport["calls"]
    assert "Secret" not in str(current)


async def test_stop_clears_failed_worker_handle(visible, monkeypatch):
    receiver = visible[0].message_receiver
    enqueue(visible[0], key="worker-stop-fault")

    async def fail():
        raise OSError("Synthetic worker failure")

    monkeypatch.setattr(receiver, "_loop", fail)
    await receiver.start()
    for _ in range(3):
        await asyncio.sleep(0)
    with pytest.raises(OSError):
        await receiver.stop()
    assert receiver.worker is None


async def test_start_replaces_finished_worker_handle(visible, monkeypatch):
    receiver = visible[0].message_receiver
    enqueue(visible[0], key="worker-start-fault")

    async def fail():
        raise OSError("Synthetic worker failure")

    monkeypatch.setattr(receiver, "_loop", fail)
    await receiver.start()
    failed = receiver.worker
    for _ in range(3):
        await asyncio.sleep(0)
    assert failed.done()
    failed.exception()
    await receiver.start()
    try:
        assert receiver.worker is not failed
    finally:
        await asyncio.gather(receiver.stop(), return_exceptions=True)
