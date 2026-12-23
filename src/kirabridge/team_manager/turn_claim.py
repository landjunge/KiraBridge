"""One direct KirOS handoff. Only a new send can create a connection-local grant."""

import hashlib
import time

from kirabridge.bridge_core.models import BridgeError
from kirabridge.session_identity import sessions
from kirabridge.team_manager.models import WAKING_MESSAGE_KINDS, VisibleWorkerTurnClaim

WINDOW_SECONDS = 30.0


def _available(teams, entry):
    row = entry["detail"]
    if (
        entry["state"] != "queued"
        or entry["delivery_active"]
        or any(entry[key] is not None for key in ("hold", "withdrawal", "archive"))
        or row["acknowledged"] is not None
        or row["recipient"] != "kiros"
        or row["kind"] not in {"question", "work"}
        or row["reply_to"] is not None
    ):
        return False
    for party in ("sender", "recipient"):
        if not any(
            item["id"] == row[party + "_session"]
            and item["state"] == "active"
            and item["lifecycle"] != "archived"
            and (party != "recipient" or item["agent"] == "kiros")
            for item in sessions(teams.store, row[party])
        ):
            return False
    return True


def offer(teams, identifier, session):
    """Inside the creating transaction, after idempotency and history checks."""
    try:
        teams._automatic("kiros")
        entry = teams.bridge.queues.get("kiros", "team-messages", identifier, session=session)
        teams._team("kiros", entry["detail"]["team_id"], "team.write", write=True)
    except BridgeError:
        return False
    if not _available(teams, entry):
        return False
    db = teams.store.db
    now = time.monotonic()
    db.execute("DELETE FROM temp.kiros_turn_grants WHERE issued<=?", (now - WINDOW_SECONDS,))
    db.execute(
        "INSERT INTO temp.kiros_turn_grants(message_id,revision,issued) VALUES(?,?,?)",
        (identifier, entry["revision"], now),
    )
    return True


def _worker_entry(teams, principal, session, identifier):
    entry = teams.bridge.queues.get(principal, "team-messages", identifier, session=session)
    row = entry["detail"]
    if (
        row["recipient"] != principal
        or row["recipient_session"] != session
        or row["kind"] not in WAKING_MESSAGE_KINDS
        or row["reply_to"] is not None
        or row["acknowledged"] is not None
        or entry["state"] != "queued"
        or entry["delivery_active"]
        or any(entry[key] is not None for key in ("hold", "withdrawal", "archive"))
        or not 0 <= time.time() - row["created"] < WINDOW_SECONDS
    ):
        raise BridgeError("team_claim_unavailable", "No matching fresh worker handoff")
    team_id, sender = row["team_id"], row["sender"]
    teams._team(principal, team_id, "team.write", write=True)
    teams._team(sender, team_id, "team.write", write=True)
    identity = next(
        (
            item
            for item in sessions(teams.store, principal)
            if item["id"] == session
            and item["state"] == "active"
            and item["lifecycle"] != "archived"
        ),
        None,
    )
    if not identity:
        raise BridgeError("team_claim_unavailable", "Worker session ended")
    if row["sender_session"]:
        teams._active_session(row["sender_session"], sender)
    same_session = principal == sender and row["sender_session"] == session
    sender_policy = teams.security.principal(sender, "message.send")
    worker_policy = teams.security.principal(principal, "message.read")
    if (
        same_session
        or (
            sender != principal
            and (
                principal not in sender_policy.message_peers
                or sender not in worker_policy.message_peers
            )
        )
        or (sender == principal and not row["sender_session"])
    ):
        raise BridgeError("message_peer_denied", "Worker is not an authorized peer")
    teams.security.principal(sender, "session.inspect")
    teams.security.principal(sender, "session.input")
    teams._automatic(sender, "agent.execute")
    teams._automatic(principal, "agent.execute")
    agent = identity["agent"]
    if (
        agent not in teams.config.agents
        or agent not in sender_policy.agents
        or agent not in worker_policy.agents
    ):
        raise BridgeError("agent_denied", "Worker agent is not authorized")
    return entry


def offer_worker(teams, principal, identifier, session):
    """Offer the existing claim to the exact authenticated worker only."""
    try:
        entry = _worker_entry(teams, principal, session, identifier)
    except BridgeError:
        return False
    db = teams.store.db
    now = time.monotonic()
    db.execute("DELETE FROM temp.kiros_turn_grants WHERE issued<=?", (now - WINDOW_SECONDS,))
    db.execute(
        "INSERT INTO temp.kiros_turn_grants VALUES(?,?,?,1)",
        (identifier, entry["revision"], now),
    )
    return True


def _consume_worker(teams, principal, session, request):
    denied = BridgeError("team_claim_unavailable", "No matching fresh worker handoff")
    if session != request.recipient_session:
        raise denied
    mid = request.message_id
    with teams.store.transaction() as db:
        teams.store.assert_accepting()
        grant = db.execute(
            "SELECT revision,issued FROM temp.kiros_turn_grants "
            "WHERE message_id=? AND visible_worker=1",
            (mid,),
        ).fetchone()
        if grant is None or not 0 <= time.monotonic() - grant["issued"] < WINDOW_SECONDS:
            raise denied
        entry = _worker_entry(teams, principal, session, mid)
        if entry["detail"]["team_id"] != request.team_id or entry["revision"] != grant["revision"]:
            raise denied
        _record_claim(teams, principal, request)
    return {**request.model_dump(), "state": "newly_claimed"}


def _record_claim(teams, principal, request):
    db = teams.store.db
    mid = request.message_id
    if (
        db.execute(
            "INSERT INTO kiros_turn_claims VALUES(?,?) ON CONFLICT DO NOTHING",
            (mid, request.nonce),
        ).rowcount
        != 1
    ):
        raise BridgeError("team_claim_unavailable", "No matching fresh KirOS handoff")
    db.execute("DELETE FROM temp.kiros_turn_grants WHERE message_id=?", (mid,))
    teams._event(
        request.team_id,
        principal,
        "team.turn_claimed",
        mid,
        **request.model_dump(exclude={"team_id", "message_id", "nonce"}),
    )


def consume(teams, principal, session, request):
    """Commit consumption before returning proof. Lost responses are never reissued."""
    if isinstance(request, VisibleWorkerTurnClaim):
        return _consume_worker(teams, principal, session, request)
    denied = BridgeError("team_claim_unavailable", "No matching fresh KirOS handoff")
    if principal != "kiros" or session != request.recipient_session:
        raise denied
    mid = request.message_id
    with teams.store.transaction() as db:
        teams.store.assert_accepting()
        teams._automatic(principal)
        teams._team(principal, request.team_id, "team.write", write=True)
        grant = db.execute(
            "SELECT issued FROM temp.kiros_turn_grants "
            "WHERE message_id=? AND revision=? AND visible_worker=0",
            (mid, request.revision),
        ).fetchone()
        if grant is None:
            raise denied
        entry = teams.bridge.queues.get(principal, "team-messages", mid, session=session)
        row = entry["detail"]
        if (
            row["team_id"] != request.team_id
            or row["sender_session"] != request.sender_session
            or row["recipient_session"] != session
            or entry["revision"] != request.revision
            or hashlib.sha256(row["body"].encode("utf-8")).hexdigest() != request.body_sha256
            or not _available(teams, entry)
        ):
            raise denied
        teams._member(request.team_id, row["sender"], writable=True)
        # Any competing attempt, failure or ambiguous outcome invalidates this handoff.
        events = db.execute(
            "SELECT kind FROM team_events WHERE team_id=? AND object_id=?",
            (request.team_id, mid),
        ).fetchall()
        if (
            [r[0] for r in events] != ["team.message_recorded"]
            or db.execute("SELECT 1 FROM messages WHERE idem=?", ("team:" + mid,)).fetchone()
            or db.execute("SELECT 1 FROM team_messages WHERE reply_to=?", (mid,)).fetchone()
            or not 0 <= time.time() - row["created"] < WINDOW_SECONDS
            or not 0 <= time.monotonic() - grant["issued"] < WINDOW_SECONDS
        ):
            raise denied
        _record_claim(teams, principal, request)
    return {**request.model_dump(), "state": "newly_claimed"}
