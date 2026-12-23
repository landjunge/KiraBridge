"""Synthetic receiver boundaries, with no external transport."""

import pytest

from kirabridge.bridge_core.config import AgentConfig, ReceiverConfig


def start_delivery(bridge, request, *, sender="local"):
    """Claim the synthetic delivery and cross the input boundary before any ACK."""
    config = bridge.config
    recipient = request.recipient
    target = config.principals[recipient]
    assert request.dispatch is True
    if recipient not in target.agents:
        target.agents.append(recipient)
    target.approval_mode = "automatic"
    config.agents[recipient] = AgentConfig(kind="grok_acp")
    config.messaging.receivers[recipient] = ReceiverConfig(cwd=target.roots[0])
    sent = bridge.messages.send(sender, request)
    claimed, _ = bridge.message_receiver._claim(sent["id"], direct=True)
    assert claimed["id"] == sent["id"] and claimed["recipient"] == recipient
    ticket = bridge.messages.claim_receipt(recipient, sent["id"])
    assert ticket["receipt"] and ticket["delivered"] is None
    bridge.messages.mark_input_started(recipient, sent["id"])
    observed = bridge.messages.get(recipient, sent["id"])
    assert observed["receipt"] == ticket["receipt"] and observed["delivered"] is not None
    assert observed["acknowledged"] is None
    return sent, observed


def observe_addressed(bridge, recipient, message_id):
    """Independent internal observer, distinct from the passive MCP history reader."""
    from kirabridge.message_overview import OBSERVE_CAPABILITY, observe

    original = bridge.messages.get(recipient, message_id)
    assert original["recipient"] == recipient and original["acknowledged"] is None
    assert original["delivered"] is None and original["receipt"] is None
    policy = bridge.config.principals[recipient]
    capabilities = policy.capabilities
    observers = bridge.config.team.auto_ack_on_observe
    try:
        if OBSERVE_CAPABILITY not in capabilities:
            policy.capabilities = [*capabilities, OBSERVE_CAPABILITY]
        if recipient not in observers:
            bridge.config.team.auto_ack_on_observe = [*observers, recipient]
        page = observe(
            bridge, recipient, recipient=recipient, after_direct=original["seq"] - 1, limit=1
        )
    finally:
        policy.capabilities = capabilities
        bridge.config.team.auto_ack_on_observe = observers
    assert [row["id"] for row in page["items"]] == [message_id]
    assert page["acknowledged_by_read"] == {"direct": [original["seq"]], "team": []}
    stored = bridge.messages.get(recipient, message_id)
    assert stored["delivered"] and stored["receipt"] and stored["acknowledged"]
    return stored


def immediate_receiver(*targets):
    @pytest.fixture
    async def started(bridge):
        """Start before planting legacy records. Only fresh sends own delivery tasks."""
        for target in targets:
            bridge.config.messaging.receivers[target] = ReceiverConfig(cwd="/tmp", timeout=3)
        receiver = bridge.message_receiver
        await receiver.start()
        try:
            yield receiver
        finally:
            await receiver.stop()

    return started
