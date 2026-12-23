"""An independent receiver acquires the exact ticket during the direct connect.

The competing receiver uses the real claim and receipt APIs. It starts simulated
input without ACK. The original driver must not claim or type anything.
"""

# ruff: noqa: F811
from test_codex_interim import arguments, setup_input
from test_direct_delivery import delivery, settled  # noqa: F401
from test_visible_handoff import callback, visible  # noqa: F401

from kirabridge.message_manager import MessageSend


def snapshot(bridge, message_id):
    db = bridge.store.db
    return (
        tuple(db.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()),
        tuple(
            bridge.store.db.execute(
                "SELECT * FROM message_jobs WHERE message_id=?", (message_id,)
            ).fetchone()
        ),
    )


async def test_interim_recipient_pull_during_connect_prevents_direct_claim(delivery, monkeypatch):
    bridge, transport, direct, _, pool = delivery
    bridge.config.session_input_policy.enabled = False
    row = await setup_input(bridge, transport, monkeypatch)
    claims = []
    original_claim = bridge.message_receiver._claim

    def counting_claim(message_id, **options):
        claims.append(options)
        return original_claim(message_id, **options)

    monkeypatch.setattr(bridge.message_receiver, "_claim", counting_claim)
    message = MessageSend(
        recipient="codex",
        conversation_id="interim-race",
        idempotency_key="interim-race",
        body="Kurzer Zwischenstand?",
        kind="question",
        request_reply=False,
        interim_session={
            k: v
            for k, v in arguments(row).items()
            if k in {"pane_id", "expected_pid", "expected_agent_pid"}
        },
    )
    sent = bridge.messages.send("chatgpt", message)
    barrier = {}

    class RacingPool(pool):
        async def connect(self, recipient):
            await super().connect(recipient)
            assert recipient == "codex"
            assert original_claim(sent["id"], direct=True, interim=True)
            ticket = bridge.messages.claim_receipt(recipient, sent["id"])
            assert ticket["receipt"] and ticket["delivered"] is None
            bridge.messages.mark_input_started(recipient, ticket["id"])
            barrier["pulled"] = [ticket["id"]]
            barrier["after_pull"] = snapshot(bridge, sent["id"])

    monkeypatch.setattr("kirabridge.message_manager.direct.MCPClientPool", RacingPool)
    assert direct.submit("chatgpt", sent["id"])
    await direct.wait_delivery(sent["id"])
    await settled(direct)

    # Precondition: the real recipient obtained the receipt inside the barrier.
    assert sent["id"] in barrier["pulled"]
    current = bridge.messages.get("chatgpt", sent["id"])
    assert current["delivered"] is not None and current["acknowledged"] is None
    # Outcome: zero direct claim attempts, zero input, durable record untouched.
    assert claims == []
    assert transport["literal_calls"] == []
    assert snapshot(bridge, sent["id"]) == barrier["after_pull"]
    # Idempotency: neither a resend nor a second submit re-admits it.
    assert bridge.messages.send("chatgpt", message)["id"] == sent["id"]
    assert not direct.submit("chatgpt", sent["id"])
    assert claims == [] and transport["literal_calls"] == []
