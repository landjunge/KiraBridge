"""Archive acknowledged mail without moving the canonical rows or their historical keys."""

import time

from kirabridge.bridge_core.models import BridgeError, digest

MESSAGE_TABLES = {"messages": "messages", "team-messages": "team_messages"}


def current_message_count(db, family):
    table = MESSAGE_TABLES[family]
    return db.execute(
        f"SELECT count(*) FROM {table} m WHERE NOT EXISTS (SELECT 1 FROM message_archives a "
        "WHERE a.queue_id=? AND a.item_id=m.id)",
        (family,),
    ).fetchone()[0]


def _team_confirmation(db, team_id, message_id, recipient):
    return db.execute(
        "SELECT seq,kind FROM team_events WHERE team_id=? AND object_id=? AND principal=? "
        "AND kind IN ('team.message_acknowledged','team.message_auto_acknowledged') "
        "ORDER BY seq LIMIT 1",
        (team_id, message_id, recipient),
    ).fetchone()


def _ticket(db, message):
    return db.execute(
        "SELECT id FROM messages WHERE idem=? AND sender=?",
        ("team:" + message["id"], message["sender"]),
    ).fetchone()


def _direct_unresolved(db, message_id):
    return (
        db.execute(
            "SELECT 1 FROM message_jobs WHERE message_id=? "
            "AND state NOT IN ('completed','failed','blocked','cancelled') "
            "UNION ALL SELECT 1 FROM visible_handoffs WHERE message_id=? "
            "AND state NOT IN ('completed','interrupted') LIMIT 1",
            (message_id, message_id),
        ).fetchone()
        is not None
    )


def _team_unresolved(db, message):
    team_id, message_id = message["team_id"], message["id"]
    return (
        db.execute(
            "SELECT 1 FROM team_coordinator_notifications n JOIN team_work w ON w.id=n.work_id "
            "LEFT JOIN tasks t ON t.id=w.core_task_id WHERE n.message_id=? "
            "AND (w.state NOT IN ('completed','failed','blocked','cancelled') OR ("
            "w.core_task_id IS NOT NULL AND "
            "(t.id IS NULL OR t.state NOT IN ('completed','failed','cancelled')))) "
            "UNION ALL SELECT 1 FROM team_events e WHERE e.team_id=? AND e.object_id=? AND ("
            "e.kind='team.message_native_ping_unknown' OR ("
            "e.kind='team.message_native_ping_submitting' AND NOT EXISTS ("
            "SELECT 1 FROM team_events done WHERE done.team_id=e.team_id "
            "AND done.object_id=e.object_id AND done.seq>e.seq "
            "AND done.kind='team.message_native_ping_submitted'))) LIMIT 1",
            (message_id, team_id, message_id),
        ).fetchone()
        is not None
    )


def _direct_confirmation(db, message):
    identifier = message["id"]
    idem = db.execute("SELECT idem FROM messages WHERE id=?", (identifier,)).fetchone()[0]
    if idem.startswith("team:"):
        parent = db.execute(
            "SELECT id,team_id FROM team_messages WHERE id=? AND sender=? AND recipient=? "
            "AND acknowledged IS NOT NULL",
            (idem[5:], message["sender"], message["recipient"]),
        ).fetchone()
        if parent:
            return _team_confirmation(db, parent["team_id"], parent["id"], message["recipient"])
        return None
    return db.execute(
        "SELECT e.seq,e.kind FROM message_events e JOIN messages m ON m.id=e.message_id "
        "WHERE m.id=? AND m.delivered IS NOT NULL AND m.receipt IS NOT NULL "
        "AND e.kind IN ('message.acknowledged','message.auto_acknowledged') "
        "AND CASE WHEN json_valid(e.evidence) THEN json_extract(e.evidence,'$.receipt') "
        "END=m.receipt "
        "ORDER BY e.seq LIMIT 1",
        (identifier,),
    ).fetchone()


def archive_message(store, principal, family, entry, reason):
    if family not in MESSAGE_TABLES:
        raise BridgeError("state_conflict", "Archive is only for acknowledged direct or team mail")
    if entry["archive"]:
        return entry["archive"]
    db = store.db
    message = entry["detail"]
    identifier, acknowledged = entry["id"], message["acknowledged"]
    if acknowledged is None:
        raise BridgeError("state_conflict", "A recorded recipient acknowledgement is required")
    if family == "messages":
        proof = _direct_confirmation(db, message)
        unresolved = _direct_unresolved(db, identifier)
    else:
        proof = _team_confirmation(db, message["team_id"], identifier, message["recipient"])
        ticket = _ticket(db, message)
        unresolved = bool(ticket and _direct_unresolved(db, ticket["id"])) or _team_unresolved(
            db, message
        )
    if proof is None or unresolved:
        raise BridgeError("state_conflict", "An ACK record and settled delivery are required")
    marker = {
        "actor": principal,
        "created": time.time(),
        "acknowledged": acknowledged,
        "ack_kind": proof["kind"],
        "ack_seq": proof["seq"],
        "reason_sha256": digest(reason),
    }
    db.execute(
        "INSERT INTO message_archives(queue_id,item_id,actor,created,acknowledged,"
        "ack_kind,ack_seq,reason_sha256) VALUES(:queue_id,:item_id,:actor,:created,:acknowledged,"
        ":ack_kind,:ack_seq,:reason_sha256)",
        {"queue_id": family, "item_id": identifier, **marker},
    )
    store.audit(
        "queue.archive", principal, None, {"queue": family, "item_id": identifier, **marker}
    )
    return marker


def require_unstarted_team_delivery(db, message):
    """The team hold alone cannot stop a claimed/native delivery or a linked ticket."""
    ticket = _ticket(db, message)
    if ticket:
        pristine_hold = db.execute(
            "SELECT 1 FROM messages m JOIN queue_holds h ON h.item_id=m.id "
            "AND h.queue_id='messages' "
            "WHERE m.id=? AND m.delivered IS NULL AND m.receipt IS NULL AND m.acknowledged IS NULL "
            "AND NOT EXISTS (SELECT 1 FROM message_jobs j WHERE j.message_id=m.id "
            "AND (j.run_id IS NOT NULL OR j.claimed IS NOT NULL OR j.started IS NOT NULL "
            "OR j.state NOT IN ('queued','failed','blocked'))) "
            "AND NOT EXISTS (SELECT 1 FROM visible_handoffs v WHERE v.message_id=m.id)",
            (ticket["id"],),
        ).fetchone()
        if not pristine_hold:
            raise BridgeError("execution_unresolved", "Reconcile the linked delivery ticket first")
    if (
        _team_unresolved(db, message)
        or db.execute(
            "SELECT 1 FROM team_events WHERE team_id=? AND object_id=? "
            "AND kind IN ('team.message_native_ping_submitting',"
            "'team.message_native_ping_submitted','team.message_delivered') LIMIT 1",
            (message["team_id"], message["id"]),
        ).fetchone()
    ):
        raise BridgeError("execution_unresolved", "Reconcile the team's delivery attempt first")
