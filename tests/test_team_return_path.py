"""Team return path: history is reported truthfully; only real recipient ACK counts.

#369/#370 shape: a stored, directed reply is retrievable by its authenticated recipient,
but neither storage, retrieval nor a status read is an ACK, and no push exists.
"""

# ruff: noqa: F811
import pytest
from test_direct_delivery import delivery, new_message  # noqa: F401
from test_team_coordinator_roles import TEAM, finish, handoff, record, role_message, setup_team
from test_team_coordinator_roles import domain as roles_domain
from test_team_gateway import http_bridge  # noqa: F401
from test_team_gateway import setup_team as gateway_team
from test_visible_handoff import callback, visible  # noqa: F401

from kirabridge.bridge_core.models import BridgeError
from kirabridge.mcp_gateway.client import Peer
from kirabridge.message_manager.receiver import MessageReceiver
from kirabridge.session_identity import issue
from kirabridge.team_manager.models import TeamMessageSend

domain = roles_domain


async def channel(pool, peer):
    result = await pool.call(peer, "message_channel_status", {})
    assert not result.isError, result
    return result.structuredContent["team_return_path"]


def grant_message_read(bridge):
    for policy in bridge.config.principals.values():
        if "message.read" not in policy.capabilities:
            policy.capabilities.append("message.read")


async def test_directed_reply_is_pull_only_and_counts_only_real_recipient_ack(http_bridge):
    bridge, _, pool = await gateway_team(http_bridge)
    grant_message_read(bridge)
    try:
        question = await pool.call(
            "peer",
            "team_message_send",
            {
                "request": {
                    "team_id": "gateway",
                    "recipient": "local",
                    "body": "Question #369 shape",
                    "kind": "question",
                    "idempotency_key": "rp-question",
                }
            },
        )
        question_id = question.structuredContent["id"]
        owner = await channel(pool, "owner")
        assert owner["delivery_mode"] == "history_only"
        assert owner["push"]["team_reply_push"] == "not_supported"
        assert owner["incoming"]["unacknowledged"] == 1
        reference = owner["incoming"]["references"][0]
        assert reference["message_id"] == question_id and "body" not in reference
        outgoing = (await channel(pool, "peer"))["outgoing"]
        assert outgoing["awaiting_recipient_ack"] == 0
        assert outgoing["historical_unacknowledged"] == 1

        # The sender cannot acknowledge on the recipient's behalf.
        forged = await pool.call(
            "peer", "team_message_ack", {"team_id": "gateway", "message_id": question_id}
        )
        assert forged.structuredContent["error"]["code"] == "not_found"
        assert (await channel(pool, "peer"))["outgoing"]["recipient_acknowledged"] == 0

        # Retrieval and status reads are not acknowledgement.
        pulled = await pool.call("owner", "team_messages", {"team_id": "gateway"})
        assert (
            bridge.store.db.execute(
                "SELECT acknowledged FROM team_messages WHERE id=?", (question_id,)
            ).fetchone()[0]
            is None
        )
        assert "error" not in pulled.structuredContent
        assert any(m["id"] == question_id for m in pulled.structuredContent["messages"])
        assert (await channel(pool, "owner"))["incoming"]["unacknowledged"] == 1

        # Real recipient ACK, then a directed reply (#370 shape) stays unacknowledged.
        acked = await pool.call(
            "owner", "team_message_ack", {"team_id": "gateway", "message_id": question_id}
        )
        assert acked.structuredContent["acknowledged"] is not None
        assert (await channel(pool, "peer"))["outgoing"]["recipient_acknowledged"] == 1
        assert (await channel(pool, "peer"))["outgoing"]["historical_unacknowledged"] == 0
        reply = await pool.call(
            "owner",
            "team_message_send",
            {
                "request": {
                    "team_id": "gateway",
                    "recipient": "other",
                    "body": "Directed reply #370 shape",
                    "kind": "answer",
                    "reply_to": question_id,
                    "idempotency_key": "rp-reply",
                }
            },
        )
        reply_id = reply.structuredContent["id"]
        peer = await channel(pool, "peer")
        assert peer["incoming"]["unacknowledged_replies"] == 1
        assert peer["incoming"]["references"][0]["reply_to"] == question_id
        stored = bridge.store.db.execute(
            "SELECT acknowledged FROM team_messages WHERE id=?", (reply_id,)
        ).fetchone()
        assert stored["acknowledged"] is None  # no synthetic ACK anywhere
    finally:
        await pool.__aexit__(None, None, None)


async def test_context_and_return_status_use_authenticated_session_before_page_limits(http_bridge):
    bridge, endpoint, pool = await gateway_team(http_bridge)
    grant_message_read(bridge)
    bridge.config.team.max_pending_per_member = 100
    team_id = "gateway"
    try:
        scopes = {}
        for label in ("target", "sibling"):
            session_id, key = issue(bridge.store, "other", "other")
            scopes[label] = session_id
            await pool.connect(
                Peer(
                    label,
                    url=endpoint,
                    token="other-test-" + "b" * 40,
                    session=f"{session_id}:{key}",
                )
            )
        await pool.connect(
            Peer(
                "invalid",
                url=endpoint,
                token="other-test-" + "b" * 40,
                session=f"{scopes['target']}:wrong",
            )
        )

        def send(key, recipient_session=None, sender_session=None):
            sender, recipient = ("other", "local") if sender_session else ("local", "other")
            request = TeamMessageSend(
                team_id=team_id,
                recipient=recipient,
                recipient_session=recipient_session,
                kind="result",
                body=key,
                idempotency_key=key,
            )
            return bridge.teams.send(sender, request, session=sender_session)["id"]

        old_target = send("target-recent-context", recipient_session=scopes["target"])
        bridge.teams.ack("other", team_id, old_target, session=scopes["target"])
        foreign = {
            send(f"sibling-{index}", recipient_session=scopes["sibling"]) for index in range(17)
        }
        target = send("target-pending", recipient_session=scopes["target"])
        legacy = send("principal-pending")
        outgoing = send("target-outgoing", sender_session=scopes["target"])
        send("sibling-outgoing", sender_session=scopes["sibling"])
        bridge.teams.ack("local", team_id, outgoing)

        async def context(peer):
            response = await pool.call(peer, "team_context", {"team_id": team_id})
            return {row["id"] for row in response.structuredContent["messages"]}

        own = await context("target")
        assert {old_target, target, legacy} <= own and own.isdisjoint(foreign)
        assert own != await context("sibling")
        legacy_context = await context("peer")
        assert legacy in legacy_context
        assert legacy_context.isdisjoint(foreign | {old_target, target})
        # Another authorized Team member retains the existing shared log view.
        assert target in await context("owner")

        status = await channel(pool, "target")
        assert status["incoming"]["unacknowledged"] == 2
        assert [ref["message_id"] for ref in status["incoming"]["references"]] == [target, legacy]
        assert not status["incoming"]["references_truncated"]
        assert status["outgoing"]["sent"] == status["outgoing"]["recipient_acknowledged"] == 1
        status = await channel(pool, "sibling")
        assert status["incoming"]["unacknowledged"] == len(foreign) + 1
        assert status["incoming"]["references_truncated"]
        assert {ref["message_id"] for ref in status["incoming"]["references"]} <= foreign
        assert status["outgoing"]["sent"] == 1 and not status["outgoing"]["recipient_acknowledged"]
        status = await channel(pool, "peer")
        assert status["incoming"]["unacknowledged"] == 1
        assert status["incoming"]["references"][0]["message_id"] == legacy
        assert status["outgoing"]["sent"] == 0
        for tool, args in (
            ("team_context", {"team_id": team_id}),
            ("message_channel_status", {}),
        ):
            result = await pool.call("invalid", tool, args)
            assert result.structuredContent["error"]["code"] == "session_unauthorized"
    finally:
        await pool.__aexit__(None, None, None)


async def test_coordinator_status_alias_matches_canonical_tool_and_errors(http_bridge):
    bridge, _, pool = await gateway_team(http_bridge)
    try:
        for peer in ("owner", "peer"):
            canonical = await pool.call(peer, "team_coordinator_status", {"team_id": "gateway"})
            alias = await pool.call(peer, "coordinator_status", {"team_id": "gateway"})
            assert alias.structuredContent == canonical.structuredContent
        missing = await pool.call("peer", "coordinator_status", {"team_id": "absent"})
        expected = await pool.call("peer", "team_coordinator_status", {"team_id": "absent"})
        assert missing.structuredContent == expected.structuredContent
        assert missing.structuredContent["error"]["code"] == "not_found"
    finally:
        await pool.__aexit__(None, None, None)


def test_role_handoff_never_lets_the_new_coordinator_ack_old_role_mail(domain):
    setup_team(domain, coordinator="codex")
    record(domain, "codex")
    record(domain, "grok")
    original = role_message(domain, "before-handoff")
    assert original["recipient"] == "codex"
    finish(domain, domain.request_coordinator_handoff("local", handoff(domain)))
    assert domain.coordinator_status("local", TEAM)["coordinator"] == "grok"
    with pytest.raises(BridgeError) as error:
        domain.ack("grok", TEAM, original["id"])
    assert error.value.code == "not_found"
    acked = domain.ack("codex", TEAM, original["id"])
    assert acked["recipient"] == "codex" and acked["acknowledged"] is not None
    # An ACK is a message fact; it never moves the role.
    assert domain.coordinator_status("local", TEAM)["coordinator"] == "grok"
    assert role_message(domain, "after-handoff")["recipient"] == "grok"


async def test_public_pull_after_direct_claim_has_no_second_automatic_effect(delivery):
    """A direct claim stays private and stable across repeated public pulls."""
    bridge, transport, direct, _, _ = delivery
    sent = new_message(bridge, "after-claim")
    claimed = bridge.message_receiver._claim(sent["id"], direct=True)
    assert claimed is not None

    def claim_state():
        return tuple(
            bridge.store.db.execute(
                "SELECT m.id,m.receipt,j.run_id FROM messages m JOIN message_jobs j "
                "ON m.id=j.message_id WHERE m.id=?",
                (sent["id"],),
            ).fetchone()
        )

    before = claim_state()
    assert before[0] == sent["id"] and before[2] == claimed[1]
    first = bridge.messages.receive("grok")
    assert claim_state() == before
    second = bridge.messages.receive("grok")
    assert first == second == {"messages": [], "next_cursor": 0, "redelivery": False}
    assert claim_state() == before
    assert bridge.messages.get("chatgpt", sent["id"])["acknowledged"] is None
    assert not direct.submit("chatgpt", sent["id"])
    assert not await MessageReceiver(bridge)._dispatch_next("grok", include_visible=False)
    assert transport["calls"] == []


async def test_channel_reports_the_message_grant_independently_of_task_defaults(http_bridge):
    bridge, _, pool = await gateway_team(http_bridge)
    grant_message_read(bridge)
    policy = bridge.config.principals["local"]
    policy.approval_mode = "manual"
    try:
        for level, expected in [(None, "manual"), ("full", "automatic"), ("medium", "automatic")]:
            policy.permission_level = level
            result = await pool.call("owner", "message_channel_status", {})
            assert not result.isError
            assert result.structuredContent["approval_mode"] == expected
    finally:
        await pool.__aexit__(None, None, None)
