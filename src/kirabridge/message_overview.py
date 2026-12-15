"""Read-only direct and team message history.

Observing the log must never deliver or acknowledge a message. The live receiver
alone knows which direct attempt has not yet reached an outcome.
"""

from __future__ import annotations

from datetime import datetime

from kirabridge.bridge_core.models import BridgeError

OBSERVE_CAPABILITY = "messages.observe"
MAX_LIMIT = 200
MAX_BODY_CHARS = 4000
_KIND_DE = {
    "work": "ein Auftrag",
    "question": "eine Frage",
    "answer": "eine Antwort",
    "result": "ein Ergebnis",
    "note": "eine Notiz",
}


def _local(created: float) -> datetime:
    return datetime.fromtimestamp(created).astimezone()


def _item(source, row, body_chars):
    body = row["body"] or ""
    shown = body[:body_chars]
    at = _local(row["created"])
    preview = " ".join(body[:160].split())
    kind = _KIND_DE.get(row["kind"], "eine Nachricht")
    keys = row.keys()
    from_session = row["sender_session"] if "sender_session" in keys else None
    to_session = row["recipient_session"] if "recipient_session" in keys else None
    return {
        "source": source,
        "seq": row["seq"],
        "id": row["id"],
        "at": at.isoformat(timespec="seconds"),
        "from": row["sender"],
        "to": row["recipient"],
        "from_session": from_session,
        "to_session": to_session,
        "kind": row["kind"],
        "thread": row["thread"],
        "acknowledged": row["acknowledged"] is not None,
        "acknowledged_at": (
            None
            if row["acknowledged"] is None
            else _local(row["acknowledged"]).isoformat(timespec="seconds")
        ),
        "body": shown,
        "body_truncated": len(body) > len(shown),
        # One sentence the assistant can read aloud as it is.
        "speech": (
            f"Um {at:%H:%M} Uhr wurde für {from_session or row['sender']} an "
            f"{to_session or row['recipient']} {kind} protokolliert"
            + (f": {preview}" if preview else ".")
            + ("" if row["acknowledged"] is None else " (bereits quittiert)")
        ),
        "untrusted_content": True,
    }


MAX_LATEST = 50


# Mail of the caller's principal for another session never enters a page (before LIMIT).
_FOREIGN_SESSION = (
    " AND NOT (recipient=:caller AND recipient_session IS NOT NULL "
    "AND recipient_session IS NOT :session)"
)


def latest(db, recipients, count, body_chars=1200, *, caller=None, session=None):
    """The newest messages addressed to these recipients, newest first.

    One question a voice assistant can answer in a single call: "is there a message for us,
    read me the newest". No cursor: the newest are always on the first and only page.
    """
    count = max(1, min(int(count), MAX_LATEST))
    body_chars = max(0, min(int(body_chars), MAX_BODY_CHARS))
    marks = ",".join(f":r{index}" for index in range(len(recipients)))
    bound = {f"r{index}": name for index, name in enumerate(recipients)}
    direct = db.execute(
        "SELECT seq,id,conversation_id AS thread,sender,recipient,kind,body,created,acknowledged "
        f"FROM messages WHERE recipient IN ({marks}) AND idem NOT LIKE 'team:%' "
        "ORDER BY created DESC LIMIT :count",
        {**bound, "count": count},
    ).fetchall()
    team = db.execute(
        "SELECT seq,id,team_id AS thread,sender,recipient,kind,body,created,acknowledged,"
        "sender_session,recipient_session "
        f"FROM team_messages WHERE recipient IN ({marks}){_FOREIGN_SESSION} "
        "ORDER BY created DESC LIMIT :count",
        {**bound, "count": count, "caller": caller, "session": session},
    ).fetchall()
    merged = sorted(
        [("direct", row) for row in direct] + [("team", row) for row in team],
        key=lambda pair: pair[1]["created"],
        reverse=True,
    )[:count]
    items = [_item(source, row, body_chars) for source, row in merged]
    return {
        "read_only": True,
        "order": "newest_first",
        "recipients": list(recipients),
        "items": items,
        "count": len(items),
        "next": None,
        "more": False,
    }


def overview(
    db,
    *,
    after_direct=0,
    after_team=0,
    limit=50,
    body_chars=1200,
    recipient=None,
    caller=None,
    session=None,
):
    """Return the next messages after the given per-store cursors, oldest first.

    recipient limits both stores to one mailbox (the single inbox view, team_messages).
    """
    limit = max(1, min(int(limit), MAX_LIMIT))
    body_chars = max(0, min(int(body_chars), MAX_BODY_CHARS))
    direct = db.execute(
        "SELECT seq,id,conversation_id AS thread,sender,recipient,kind,body,created,acknowledged "
        "FROM messages WHERE seq>:after AND (:rcpt IS NULL OR recipient=:rcpt) "
        "AND idem NOT LIKE 'team:%' ORDER BY seq LIMIT :limit",
        {"after": int(after_direct), "rcpt": recipient, "limit": limit},
    ).fetchall()
    team = db.execute(
        "SELECT seq,id,team_id AS thread,sender,recipient,kind,body,created,acknowledged,"
        "sender_session,recipient_session "
        "FROM team_messages WHERE seq>:after AND (:rcpt IS NULL OR recipient=:rcpt)"
        f"{_FOREIGN_SESSION} ORDER BY seq LIMIT :limit",
        {
            "after": int(after_team),
            "rcpt": recipient,
            "limit": limit,
            "caller": caller,
            "session": session,
        },
    ).fetchall()
    merged = sorted(
        [("direct", row) for row in direct] + [("team", row) for row in team],
        key=lambda pair: (pair[1]["created"], pair[0], pair[1]["seq"]),
    )[:limit]
    items = [_item(source, row, body_chars) for source, row in merged]
    # Cursors only advance over what was returned, so nothing is skipped on the next call.
    next_direct = max([i["seq"] for i in items if i["source"] == "direct"], default=after_direct)
    next_team = max([i["seq"] for i in items if i["source"] == "team"], default=after_team)
    more = len(direct) + len(team) > len(items) or len(direct) == limit or len(team) == limit
    return {
        "read_only": True,
        "items": items,
        "count": len(items),
        "next": {"after_direct": next_direct, "after_team": next_team},
        "more": more,
    }


def _history(bridge, result, *, team=False):
    """Legacy unread/new fields remain empty. A missing ACK never creates work."""
    active = bridge.messages.in_flight()
    rows = result["messages" if team else "items"]
    for row in rows:
        if team:
            key = ("team", row["id"], row["sender"], row["recipient"])
            row["read"] = row["acknowledged"] is not None
            row["acknowledged_now"] = False
        else:
            key = (row["source"], row["id"], row["from"], row["to"])
            row["read"] = row["acknowledged"]
        row["active"] = key in active and not row["read"]
        row["new"] = False
    result.update(
        read_only=True,
        history_only=True,
        active_count=sum(row["active"] for row in rows),
        new_count=0,
        unread_count=0,
        acknowledged_by_read={"direct": [], "team": []},
    )
    return result


def _total(db, principal, session):
    return db.execute(
        "SELECT (SELECT count(*) FROM messages WHERE recipient=:caller "
        "AND idem NOT LIKE 'team:%') + (SELECT count(*) FROM team_messages "
        f"WHERE recipient=:caller{_FOREIGN_SESSION})",
        {"caller": principal, "session": session},
    ).fetchone()[0]


def inbox(bridge, principal, *, latest_count=None, to=None, session=None, **arguments):
    """Read the caller's history, or others' with messages.observe."""
    try:
        bridge.security.principal(principal, OBSERVE_CAPABILITY)
        observer = True
    except BridgeError:
        observer = False
    if latest_count is not None:
        recipients = [principal] if to is None else list(dict.fromkeys(to))
        if (
            not recipients
            or len(recipients) > 8
            or any(not isinstance(item, str) or not item for item in recipients)
        ):
            raise BridgeError("invalid_request", "Name one to eight recipients")
        if not observer and recipients != [principal]:
            raise BridgeError("not_found", "Only your own mailbox is readable")
        result = latest(
            bridge.store.db,
            recipients,
            latest_count,
            arguments.get("body_chars", 1200),
            caller=principal,
            session=session,
        )
    elif not observer:
        result = overview(
            bridge.store.db, recipient=principal, caller=principal, session=session, **arguments
        )
    else:
        result = overview(bridge.store.db, caller=principal, session=session, **arguments)
    # Another session's mail of the same principal stays with that session.
    result["items"] = [
        item
        for item in result["items"]
        if item["to"] != principal or not item["to_session"] or item["to_session"] == session
    ]
    result["count"] = len(result["items"])
    result["session"] = session
    result["total"] = _total(bridge.store.db, principal, session)
    if latest_count is not None:
        result["unread_for_recipients"] = 0
    result["notice"] = "Read-only history of team_messages and direct messages. No delivery."
    return _history(bridge, result)


def team_read(
    bridge,
    principal,
    team_id,
    after=0,
    limit=50,
    *,
    session=None,
    session_inbox=False,
):
    """Read a team log without generating receipts or acknowledging delivery tickets."""
    result = bridge.teams.messages(
        principal,
        team_id,
        after,
        limit,
        session=session,
        latest=session_inbox and not after,
        session_inbox=session_inbox,
    )
    if session_inbox:
        return {"session": session, "read_only": True, **result}
    result["total"] = _total(bridge.store.db, principal, session)
    return _history(bridge, result, team=True)


def observe(bridge, principal, **arguments):
    """Capability-checked history for the operator."""
    bridge.security.principal(principal, OBSERVE_CAPABILITY)
    result = overview(bridge.store.db, caller=principal, **arguments)
    return _history(bridge, result)
