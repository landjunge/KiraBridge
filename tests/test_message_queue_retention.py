"""Confirmed archive, pending admission and explicit holds through their normal entry points."""

import time

import pytest
from receiver_fixtures import start_delivery
from test_mcp import http_bridge as http_bridge_fixture
from test_queue_management import command
from test_queue_management import queues as queue_fixture

from kirabridge.bridge_core.bridge import Bridge
from kirabridge.bridge_core.config import TeamConfig, TeamWorkerConfig
from kirabridge.bridge_core.models import BridgeError
from kirabridge.mcp_gateway.client import MCPClientPool, Peer
from kirabridge.message_manager import MessageSend, internal_ticket_keys
from kirabridge.session_identity import issue
from kirabridge.team_manager.models import TeamCreate, TeamMessageSend

queues = queue_fixture
http_bridge = http_bridge_fixture


@pytest.fixture
def team(bridge, config, queues):
    for name in ("local", "other"):
        policy = config.principals[name]
        policy.capabilities += ["team.manage", "team.read", "team.write"]
        policy.permission_level = "full"
    config.team = TeamConfig(
        enabled=True, workers={name: TeamWorkerConfig() for name in ("local", "other")}
    )
    bridge.teams.create(
        "local",
        TeamCreate(
            team_id="retention-test",
            name="Synthetic retention test",
            members={"other": "worker"},
            coordinator="local",
            idempotency_key="create",
        ),
    )
    return bridge.teams


def direct(identifier, *, dispatch=False, **kwargs):
    return MessageSend(
        recipient="other",
        conversation_id="retention",
        message_id=identifier,
        idempotency_key=identifier,
        body="Synthetic original message",
        dispatch=dispatch,
        **kwargs,
    )


def team_request(key, **kwargs):
    return TeamMessageSend(
        team_id="retention-test",
        recipient="other",
        idempotency_key=key,
        body=f"Synthetic {key}",
        **kwargs,
    )


async def test_direct_archive_frees_storage_preserves_receipt_reply_dedupe_and_history(
    queues, bridge, config
):
    config.principals["other"].capabilities += ["message.send"]
    config.principals["other"].approval_mode = "automatic"
    config.messaging.max_total = 1
    old = direct("confirmed", kind="question", dispatch=True)
    original, observed = start_delivery(bridge, old)
    bridge.message_receiver._finish(original["id"], "completed", {})
    with pytest.raises(BridgeError, match="recipient acknowledgement"):
        await queues.control("local", command(queues, "messages", original["id"], "archive"))
    ack = bridge.messages.ack("other", original["id"], observed["receipt"])
    with pytest.raises(BridgeError) as exc:
        bridge.messages.send("local", direct("at-limit"))
    assert exc.value.code == "message_store_full"
    before = queues.get("local", "messages", original["id"])
    archive = command(queues, "messages", original["id"], "archive")
    result = await queues.control("local", archive)
    proof = result["results"][0]["archive"]
    assert proof["ack_kind"] == "message.acknowledged"
    assert proof["acknowledged"] == ack["acknowledged"]
    assert not result["execution_stop_claimed"]
    assert queues.get("local", "messages", original["id"])["revision"] != before["revision"]
    with pytest.raises(BridgeError) as exc:
        await queues.control("local", archive)
    assert exc.value.code == "queue_changed"
    assert (
        await queues.control("local", command(queues, "messages", original["id"], "archive"))
        == result
    )
    bridge.messages.ack("other", original["id"], observed["receipt"])
    db = bridge.store.db
    assert db.execute("SELECT count(*) FROM audit WHERE kind='queue.archive'").fetchone()[0] == 1
    assert (
        db.execute(
            "SELECT count(*) FROM message_events WHERE kind='message.acknowledged'"
        ).fetchone()[0]
        == 1
    )
    reopened = Bridge(config)
    try:
        assert reopened.messages.send("local", old)["id"] == original["id"]
        reply = reopened.messages.send(
            "other",
            MessageSend(
                recipient="local",
                conversation_id=old.conversation_id,
                idempotency_key="reply",
                body="Synthetic reply",
                dispatch=False,
                kind="answer",
                reply_to=original["id"],
            ),
        )
        assert reply["position"] == original["position"] + 1
        assert reply["reply_to"] == original["id"]
        assert (
            reopened.queues.entries("local", "messages", active_only=False)["entries"][0]["archive"]
            == proof
        )
        assert reply["processing_route"] == "history_only"
        assert reply["receipt"] is None and reply["acknowledged"] is None
        assert not reopened.queues.entries("local", "messages")["entries"]
        assert not reopened.messages.receive("local")["messages"]
        history = reopened.messages.conversation("local", old.conversation_id)["messages"]
        assert [item["id"] for item in history] == [original["id"], reply["id"]]
        recalled = history[0]
        assert recalled["body"] == old.body and recalled["receipt"] == observed["receipt"]
    finally:
        reopened.store.close()


async def test_team_archive_and_pending_limit_are_independent(team, queues, bridge, config):
    config.team.max_messages = 2
    config.team.max_pending_per_member = 1
    confirmed_req = team_request("confirmed", kind="result")
    confirmed = team.send("local", confirmed_req)
    team.ack("other", confirmed["team_id"], confirmed["id"])
    overdue = team.send("local", team_request("overdue", kind="work"))
    db = bridge.store.db
    db.execute(
        "UPDATE team_messages SET created=? WHERE id=?", (time.time() - 3 * 86400, overdue["id"])
    )
    assert queues.get("local", "team-messages", overdue["id"])["counts_toward_pending"]
    await queues.control("local", command(queues, "team-messages", confirmed["id"], "archive"))
    newer = team.send("local", team_request("new", kind="result"))
    assert newer["limit_notes"] == ["message_queue_full"]
    assert team.send("local", confirmed_req)["id"] == confirmed["id"]
    assert team.messages("other", confirmed["team_id"])["messages"][0]["id"] == confirmed["id"]
    with pytest.raises(BridgeError, match="recipient acknowledgement"):
        await queues.control("local", command(queues, "team-messages", overdue["id"], "archive"))
    choice = command(queues, "team-messages", overdue["id"], "cancel")
    result = await queues.control("local", choice)
    assert result["fully_removed"] and not result["execution_stop_claimed"]
    retained = queues.get("local", "team-messages", overdue["id"])
    assert retained["detail"]["acknowledged"] is None
    assert retained["awaiting_ack"] and not retained["counts_toward_pending"]
    assert team.send("local", team_request("after-hold", kind="result"))["limit_notes"] == [
        "message_store_full",
        "message_queue_full",
    ]


async def test_targeted_team_archive_keeps_original_access(team, queues, bridge):
    addressed, _ = issue(bridge.store, "other", "other")
    sibling, _ = issue(bridge.store, "other", "other")
    request = team_request("targeted", kind="result", recipient_session=addressed)
    history = team.send("local", request)
    team.ack("other", history["team_id"], history["id"], session=addressed)
    await queues.control("local", command(queues, "team-messages", history["id"], "archive"))
    for identity, session in (("local", None), ("other", addressed)):
        proof = queues.read_entry(identity, "team-messages", history["id"], session=session)
        assert proof["archive"]["ack_kind"] == "team.message_acknowledged"
    with pytest.raises(BridgeError) as exc:
        queues.read_entry("other", "team-messages", history["id"], session=sibling)
    assert exc.value.code == "not_found"
    assert not queues.entries("other", "team-messages", active_only=False, session=sibling)[
        "entries"
    ]
    assert team.send("local", request)["id"] == history["id"]


async def test_team_hold_refuses_an_attempt_and_suppresses_pre_attempt_paths(team, queues, bridge):
    request = team_request("about-to-retry", kind="work")
    parent = team.send("local", request)
    db = bridge.store.db
    team._event(parent["team_id"], "local", "team.message_native_ping_queued", parent["id"])
    assert team.pending_native_pings() == []
    await queues.control("local", command(queues, "team-messages", parent["id"], "cancel"))
    assert queues.entries("local", "team-messages")["entries"] == []
    with internal_ticket_keys():
        ticket = direct("ticket").model_copy(update={"idempotency_key": "team:" + parent["id"]})
    with pytest.raises(BridgeError) as exc:
        bridge.messages.send("local", ticket)
    assert exc.value.code == "team_ticket_inactive"
    assert team.send("local", request)["id"] == parent["id"]
    assert not db.execute("SELECT 1 FROM messages").fetchall()
    with pytest.raises(BridgeError, match="cannot be restored"):
        await queues.control("local", command(queues, "team-messages", parent["id"], "restore"))
    assert team.pending_native_pings() == []
    parent = team.send("local", team_request("fresh-attempt", kind="work"))
    team._event(parent["team_id"], "local", "team.message_native_ping_submitting", parent["id"])
    with pytest.raises(BridgeError) as exc:
        await queues.control("local", command(queues, "team-messages", parent["id"], "cancel"))
    assert exc.value.code == "execution_unresolved"
    team.ack("other", parent["team_id"], parent["id"])
    with pytest.raises(BridgeError, match="settled delivery"):
        await queues.control("local", command(queues, "team-messages", parent["id"], "archive"))
    assert not db.execute("SELECT 1 FROM message_archives").fetchall()


async def test_direct_ack_with_unknown_job_keeps_history_and_reservation(queues, bridge):
    original, observed = start_delivery(bridge, direct("unknown", dispatch=True))
    db = bridge.store.db
    bridge.message_receiver._finish(original["id"], "unknown", {}, "visible_reply_unknown")
    bridge.messages.ack("other", original["id"], observed["receipt"])
    before = tuple(db.iterdump())
    with pytest.raises(BridgeError, match="settled delivery"):
        await queues.control("local", command(queues, "messages", original["id"], "archive"))
    assert tuple(db.iterdump()) == before


async def test_http_queue_archive_with_real_session_readback(http_bridge, team):
    bridge, endpoint = http_bridge
    recipient, secret = issue(bridge.store, "other", "other")
    sibling, sibling_secret = issue(bridge.store, "other", "other")
    stored = team.send("local", team_request("http", kind="result", recipient_session=recipient))
    team.ack("other", stored["team_id"], stored["id"], session=recipient)
    target = {"queue_id": "team-messages", "item_id": stored["id"]}
    async with MCPClientPool() as clients:
        await clients.connect(Peer("local", url=endpoint, token="local-test-" + "a" * 40))
        for name, session in (
            ("recipient", f"{recipient}:{secret}"),
            ("sibling", f"{sibling}:{sibling_secret}"),
        ):
            await clients.connect(
                Peer(name, url=endpoint, token="other-test-" + "b" * 40, session=session)
            )
        view = (await clients.call("local", "queue_entry", target)).structuredContent
        sent = await clients.call(
            "local",
            "queue_control",
            {
                "request": {
                    **target,
                    "action": "archive",
                    "revision": view["revision"],
                    "reason": "isolated HTTP",
                },
                "task_id": "archive-http",
                "idempotency_key": "archive-http",
            },
        )
        assert not sent.isError
        settled = await bridge.tasks.wait("local", "archive-http", 10)
        assert settled["state"] == "completed", settled
        readback = (await clients.call("recipient", "queue_entry", target)).structuredContent
        assert readback["archive"]["ack_kind"] == "team.message_acknowledged"
        assert readback["archive"]["ack_seq"] > 0
        redacted = (await clients.call("sibling", "queue_entry", target)).structuredContent
        assert redacted["error"]["code"] == "not_found"


async def test_team_original_and_existing_ticket_are_held_and_restored_in_safe_order(
    team, queues, bridge
):
    parent = team.send("local", team_request("linked", kind="work"))
    with internal_ticket_keys():
        delivery = direct("linked-ticket").model_copy(
            update={"idempotency_key": "team:" + parent["id"]}
        )
    ticket = bridge.messages.send("local", delivery)
    db = bridge.store.db
    db.execute("INSERT INTO message_jobs(message_id,state) VALUES(?, 'queued')", (ticket["id"],))
    with pytest.raises(BridgeError, match="linked delivery ticket"):
        await queues.control("local", command(queues, "team-messages", parent["id"], "cancel"))
    await queues.control("local", command(queues, "messages", ticket["id"], "cancel"))
    await queues.control("local", command(queues, "team-messages", parent["id"], "cancel"))
    assert bridge.message_receiver._claim(ticket["id"]) is None
    for family, item in (("messages", ticket), ("team-messages", parent), ("messages", ticket)):
        with pytest.raises(BridgeError, match="cannot be restored"):
            await queues.control("local", command(queues, family, item["id"], "restore"))
        assert not queues.get("local", family, item["id"])["delivery_active"]
    assert team.send("local", team_request("linked", kind="work"))["id"] == parent["id"]
    assert bridge.messages.send("local", delivery)["id"] == ticket["id"]
    assert db.execute("SELECT count(*) FROM messages").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM queue_holds").fetchone()[0] == 2


async def test_archive_schema_is_additive_for_an_existing_acknowledged_database(
    queues, bridge, config
):
    original, received = start_delivery(bridge, direct("existing", dispatch=True))
    bridge.message_receiver._finish(original["id"], "completed", {})
    bridge.messages.ack("other", original["id"], received["receipt"])
    observed = queues.get("local", "messages", original["id"])
    # This fixture represents a DB written by a version predating archive markers.
    bridge.store.db.execute("DROP TABLE message_archives")
    reopened = Bridge(config)
    try:
        prior = reopened.queues.get("local", "messages", original["id"])
        assert prior["revision"] == observed["revision"]
        assert prior["archive"] is None
        plan = command(reopened.queues, "messages", original["id"], "archive")
        result = await reopened.queues.control("local", plan)
        assert result["results"][0]["archive"]["ack_seq"] > 0
    finally:
        reopened.store.close()
