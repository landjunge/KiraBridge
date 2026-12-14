"""One direct KirOS handoff. Only a new send can create a connection-local grant."""

import hashlib
import time

from kirabridge.bridge_core.models import BridgeError
from kirabridge.session_identity import sessions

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
        "INSERT INTO temp.kiros_turn_grants VALUES(?,?,?)",
        (identifier, entry["revision"], now),
    )
    return True


def consume(teams, principal, session, request):
    """Commit consumption before returning proof. Lost responses are never reissued."""
    denied = BridgeError("team_claim_unavailable", "No matching fresh KirOS handoff")
    if principal != "kiros" or session != request.recipient_session:
        raise denied
    mid = request.message_id
    with teams.store.transaction() as db:
        teams.store.assert_accepting()
        teams._automatic(principal)
        teams._team(principal, request.team_id, "team.write", write=True)
        grant = db.execute(
            "SELECT issued FROM temp.kiros_turn_grants WHERE message_id=? AND revision=?",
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
        if (
            db.execute(
                "INSERT INTO kiros_turn_claims VALUES(?,?) ON CONFLICT DO NOTHING",
                (mid, request.nonce),
            ).rowcount
            != 1
        ):
            raise denied
        db.execute("DELETE FROM temp.kiros_turn_grants WHERE message_id=?", (mid,))
        teams._event(
            request.team_id,
            principal,
            "team.turn_claimed",
            mid,
            **request.model_dump(exclude={"team_id", "message_id", "nonce"}),
        )
    return {**request.model_dump(), "state": "newly_claimed"}
