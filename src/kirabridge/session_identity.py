"""One identity per running CLI session, beside the principal (e.g. claude#2 of claude).

A principal name such as ``claude`` is shared by every Claude window, so a reply to one
window could be read and acknowledged by another. KiraBridge therefore issues a session
id with its own key when it starts a CLI. The key lives in a private file whose path is
handed to the CLI (never the key itself in argv); ``kirabridge connect`` sends it as the
``X-KiraBridge-Session`` header. Session ids are never reused, so a late reply cannot
reach a newer window under an old name.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path

from kirabridge.bridge_core.models import BridgeError

HEADER = "x-kirabridge-session"
ENVIRONMENT = "KIRABRIDGE_SESSION_FILE"
SESSION_ID = re.compile(r"[a-z][a-z0-9_-]{0,40}#[1-9][0-9]{0,6}")

SCHEMA = """
CREATE TABLE IF NOT EXISTS host_sessions (
 id TEXT PRIMARY KEY, principal TEXT NOT NULL, agent TEXT NOT NULL,
 key_sha256 TEXT NOT NULL, state TEXT NOT NULL, created REAL NOT NULL, ended REAL
);
CREATE TABLE IF NOT EXISTS host_session_counters (
 agent TEXT PRIMARY KEY, last INTEGER NOT NULL
);
"""


def _ensure(db):
    # Plain statements: executescript would commit an open transaction first.
    for statement in SCHEMA.split(";"):
        if statement.strip():
            db.execute(statement)


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def issue(store, principal: str, agent: str) -> tuple[str, str]:
    """A new, never reused session id for this agent and its key (returned once)."""
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,40}", agent):
        raise BridgeError("invalid_request", "Agent names use lowercase letters, digits, - and _")
    key = secrets.token_urlsafe(32)
    with store.transaction() as db:
        _ensure(db)
        row = db.execute(
            "SELECT last FROM host_session_counters WHERE agent=?", (agent,)
        ).fetchone()
        number = (row[0] if row else 0) + 1
        db.execute(
            "INSERT INTO host_session_counters(agent,last) VALUES(?,?) "
            "ON CONFLICT(agent) DO UPDATE SET last=excluded.last",
            (agent, number),
        )
        session_id = f"{agent}#{number}"
        db.execute(
            "INSERT INTO host_sessions(id,principal,agent,key_sha256,state,created) "
            "VALUES(?,?,?,?,'active',?)",
            (session_id, principal, agent, _hash(key), time.time()),
        )
    return session_id, key


def end(store, session_id: str) -> bool:
    with store.transaction() as db:
        _ensure(db)
        changed = db.execute(
            "UPDATE host_sessions SET state='ended', ended=? WHERE id=? AND state='active'",
            (time.time(), session_id),
        ).rowcount
    return bool(changed)


def sessions(store, principal: str | None = None) -> list[dict]:
    _ensure(store.db)
    rows = store.db.execute(
        "SELECT id,principal,agent,state,created,ended FROM host_sessions "
        "WHERE (? IS NULL OR principal=?) ORDER BY created",
        (principal, principal),
    ).fetchall()
    return [dict(row) for row in rows]


def verify(store, principal: str, header: str | None) -> str | None:
    """The authenticated session of this request, or None without a header.

    A header that does not match an active session of this principal is refused, never
    silently treated as "no session".
    """
    if not header:
        return None
    session_id, _, key = header.partition(":")
    if not SESSION_ID.fullmatch(session_id) or not key or len(key) > 256:
        raise BridgeError("session_unauthorized", "Invalid session credential")
    _ensure(store.db)
    row = store.db.execute(
        "SELECT principal,key_sha256,state FROM host_sessions WHERE id=?", (session_id,)
    ).fetchone()
    if (
        row is None
        or row["principal"] != principal
        or row["state"] != "active"
        or not hmac.compare_digest(row["key_sha256"], _hash(key))
    ):
        raise BridgeError("session_unauthorized", "Session is unknown, ended or not yours")
    return session_id


def write_file(path: Path, session_id: str, key: str) -> None:
    """The credential file a started CLI receives by path (owner-only, created once)."""
    from kirabridge.private_files import write_private

    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    write_private(path, json.dumps({"session": session_id, "key": key}))


def header_from_environment(environ=None) -> str | None:
    """``id:key`` for the X-KiraBridge-Session header, read from KIRABRIDGE_SESSION_FILE."""
    location = (environ if environ is not None else os.environ).get(ENVIRONMENT)
    if not location:
        return None
    try:
        value = json.loads(Path(location).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BridgeError("session_file", "Session credential file is unreadable") from exc
    session_id, key = value.get("session"), value.get("key")
    if not isinstance(session_id, str) or not SESSION_ID.fullmatch(session_id):
        raise BridgeError("session_file", "Session credential file is invalid")
    if not isinstance(key, str) or not key:
        raise BridgeError("session_file", "Session credential file is invalid")
    return f"{session_id}:{key}"
