"""Synthetic KirOS handoffs, including the actual authenticated MCP facade."""

import asyncio
import hashlib
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_mcp import http_bridge  # noqa: F401

from kirabridge import kiros_api
from kirabridge.bridge_core.bridge import Bridge
from kirabridge.bridge_core.config import PrincipalConfig, TeamConfig, TeamWorkerConfig
from kirabridge.bridge_core.models import BridgeError
from kirabridge.mcp_gateway.client import MCPClientPool, Peer
from kirabridge.session_identity import end, issue
from kirabridge.team_manager import turn_claim
from kirabridge.team_manager.models import TeamCreate, TeamMessageSend, TeamTurnClaim


@pytest.fixture
def route(bridge, monkeypatch):
    cfg = bridge.config
    cfg.team = TeamConfig(enabled=True, workers={p: TeamWorkerConfig() for p in ("local", "kiros")})
    for name in cfg.team.workers:
        cfg.principals[name] = PrincipalConfig(
            token_env="TEST_CLAIM_" + name.upper(),
            capabilities=["team.read", "team.write", "team.manage"],
            approval_mode="automatic",
        )
        monkeypatch.setenv(cfg.principals[name].token_env, "synthetic-" + name * 12)
    bridge.teams.create(
        "local",
        TeamCreate(
            team_id="pilot",
            name="pilot",
            coordinator="local",
            members={"kiros": "worker"},
            idempotency_key="create",
        ),
    )
    sender = issue(bridge.store, "local", "local")[0]
    target, key = issue(bridge.store, "kiros", "kiros")

    def send(key="one", **changes):
        request = TeamMessageSend(
            **{
                "team_id": "pilot",
                "recipient": "kiros",
                "recipient_session": target,
                "body": "Frische Grüße 🌱",
                "kind": "question",
                "idempotency_key": key,
                **changes,
            }
        )
        return bridge.teams.send("local", request, session=sender)

    def binding(sent):
        entry = bridge.queues.read_entry(
            "kiros", "team-messages", sent["id"], session=target, max_chars=1
        )
        return TeamTurnClaim(
            team_id="pilot",
            message_id=sent["id"],
            sender_session=sender,
            recipient_session=target,
            body_sha256=hashlib.sha256(sent["body"].encode()).hexdigest(),
            revision=entry["revision"],
            nonce=uuid.uuid4().hex,
        )

    return SimpleNamespace(send=send, binding=binding, target=target, key=key, sender=sender)


def claim(bridge, request):
    return turn_claim.consume(bridge.teams, "kiros", request.recipient_session, request)


async def test_exact_authenticated_claim_has_one_winner(route, http_bridge):  # noqa: F811
    bridge, endpoint = http_bridge
    sent = route.send()
    assert sent["wake_state"] == "offered"
    request = route.binding(sent)
    async with MCPClientPool() as pool:
        await pool.connect(
            Peer(
                "daemon",
                url=endpoint,
                token="synthetic-" + "kiros" * 12,
                session=f"{route.target}:{route.key}",
            )
        )
        bindings = [request.model_dump(), {**request.model_dump(), "nonce": uuid.uuid4().hex}]
        results = await asyncio.gather(
            *(kiros_api.claim_team_turn(pool, **b) for b in bindings), return_exceptions=True
        )
        assert sum(isinstance(r, BridgeError) for r in results) == 1, results
        for binding, result in zip(bindings, results, strict=True):
            if not isinstance(result, BridgeError):
                assert result == {**binding, "state": "newly_claimed"}
    assert bridge.teams._message("pilot", sent["id"])["acknowledged"] is None
    assert route.send()["id"] == sent["id"]
    with pytest.raises(BridgeError):
        claim(bridge, route.binding(sent))


def test_history_and_restart_never_recreate_grant(route, bridge):
    sent = route.send()
    request = route.binding(sent)
    reopened = Bridge(bridge.config)
    try:
        assert (
            reopened.queues.get("kiros", "team-messages", sent["id"], session=route.target)[
                "revision"
            ]
            == request.revision
        )
        with pytest.raises(BridgeError):
            claim(reopened, request)
    finally:
        reopened.store.close()


def test_consumption_survives_lost_result_and_nonce_reuse(route, bridge):
    first = route.binding(route.send())
    claim(bridge, first)
    second = route.binding(route.send("two", kind="work"))
    for replay in (
        first,
        first.model_copy(update={"nonce": uuid.uuid4().hex}),
        second.model_copy(update={"nonce": first.nonce}),
    ):
        with pytest.raises(BridgeError):
            claim(bridge, replay)
    assert claim(bridge, second)["state"] == "newly_claimed"


def test_binding_and_authenticated_session_are_both_required(route, bridge):
    request = route.binding(route.send())
    sibling = issue(bridge.store, "kiros", "kiros")[0]
    for principal, session in [("local", route.target), ("kiros", None), ("kiros", sibling)]:
        with pytest.raises(BridgeError):
            turn_claim.consume(bridge.teams, principal, session, request)
    for field, value in dict(
        team_id="other",
        message_id="tm-" + "a" * 32,
        sender_session="local#9",
        recipient_session=sibling,
        body_sha256="b" * 64,
        revision="c" * 64,
    ).items():
        with pytest.raises(BridgeError):
            claim(bridge, request.model_copy(update={field: value}))
    assert claim(bridge, request)["state"] == "newly_claimed"


@pytest.mark.parametrize(
    "case",
    [
        "expired",
        "held",
        "withdrawn",
        "archived",
        "ack",
        "ended",
        "sender_ended",
        "changed",
        "failed",
        "unknown",
        "inflight",
        "answered",
    ],
)
def test_unavailable_request_cannot_be_claimed(route, bridge, case, monkeypatch):
    sent = route.send()
    req = route.binding(sent)
    mid = sent["id"]
    db = bridge.store.db
    if case == "expired":
        monkeypatch.setattr(turn_claim, "WINDOW_SECONDS", 0)
        assert route.send()["id"] == mid
    elif case == "held":
        db.execute("INSERT INTO queue_holds VALUES('team-messages',?,'local',1,'hold')", (mid,))
    elif case == "withdrawn":
        db.execute(
            "INSERT INTO queue_withdrawals VALUES('team-messages',?,'local',1,'hash')", (mid,)
        )
    elif case == "archived":
        db.execute(
            "INSERT INTO message_archives VALUES('team-messages',?,'local',1,1,'ack',1,'hash')",
            (mid,),
        )
    elif case == "ack":
        bridge.teams.ack("kiros", "pilot", mid, session=route.target)
    elif case in {"ended", "sender_ended"}:
        end(bridge.store, route.sender if case == "sender_ended" else route.target)
    elif case == "changed":
        db.execute("UPDATE team_messages SET body='different' WHERE id=?", (mid,))
    elif case == "inflight":
        monkeypatch.setattr(bridge.messages, "in_flight", lambda: {("team", mid, "local", "kiros")})
    elif case == "answered":
        bridge.teams.send(
            "kiros",
            TeamMessageSend(
                team_id="pilot",
                recipient="local",
                reply_to=mid,
                kind="answer",
                body="done",
                idempotency_key="reply",
            ),
            session=route.target,
        )
    else:
        bridge.teams._event("pilot", "local", "team.message_delivery_" + case, mid)
    with pytest.raises(BridgeError):
        claim(bridge, req)
    assert db.execute("SELECT COUNT(*) FROM kiros_turn_claims").fetchone()[0] == 0


async def test_facade_does_not_retry_lost_or_ambiguous_proof(route):
    binding = route.binding(route.send()).model_dump()
    pool = SimpleNamespace(call=AsyncMock(side_effect=TimeoutError))
    with pytest.raises(TimeoutError):
        await kiros_api.claim_team_turn(pool, **binding)
    pool.call.assert_awaited_once()
    pool.call = AsyncMock(
        return_value=SimpleNamespace(
            isError=False, structuredContent={**binding, "state": "newly_claimed", "nonce": "stale"}
        )
    )
    with pytest.raises(BridgeError):
        await kiros_api.claim_team_turn(pool, **binding)
    pool.call.assert_awaited_once()


def test_history_only_record_cannot_be_promoted_by_retry_or_read(route, bridge):
    from kirabridge.team_manager import SENDER_SESSION

    request = TeamMessageSend(
        team_id="pilot",
        recipient="kiros",
        recipient_session=route.target,
        body="History",
        kind="work",
        idempotency_key="history",
    )
    token = SENDER_SESSION.set(route.sender)
    try:
        stored = bridge.teams._send("local", request, history_only=True)
    finally:
        SENDER_SESSION.reset(token)
    again = bridge.teams.send("local", request, session=route.sender)
    assert again["id"] == stored["id"]
    binding = route.binding(again)
    with pytest.raises(BridgeError):
        claim(bridge, binding)


def test_no_grant_for_unbound_origin_or_note(route, bridge):
    note = route.send(kind="note")
    missing = bridge.teams.send(
        "local",
        TeamMessageSend(
            team_id="pilot",
            recipient="kiros",
            recipient_session=route.target,
            body="No session",
            kind="work",
            idempotency_key="no-session",
        ),
    )
    for sent in (note, missing):
        with pytest.raises(BridgeError):
            claim(bridge, route.binding(sent))


def test_monotonic_deadline_is_not_extended_by_duplicate_send(route, bridge):
    sent = route.send()
    request = route.binding(sent)
    bridge.store.db.execute("UPDATE temp.kiros_turn_grants SET issued=issued-31")
    assert route.send()["id"] == sent["id"]
    with pytest.raises(BridgeError):
        claim(bridge, request)
