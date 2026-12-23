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

from kirabridge.bridge_core.models import BridgeError, canonical, digest
from kirabridge.process_lifecycle import (
    boot_identity,
    process_generation,
    same_generation,
    valid_generation,
)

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
CREATE TABLE IF NOT EXISTS host_session_launches (
 session_id TEXT PRIMARY KEY REFERENCES host_sessions(id), task_id TEXT NOT NULL UNIQUE,
 process_generation TEXT, archived_at REAL, archive_reason TEXT
);
"""


def _ensure(db):
    # Plain statements: executescript would commit an open transaction first.
    for statement in SCHEMA.split(";"):
        if statement.strip():
            db.execute(statement)


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def issue(
    store,
    principal: str,
    agent: str,
    *,
    launch_task_id: str | None = None,
    data_dir: Path | None = None,
) -> tuple[str, str]:
    """A new, never reused session id for this agent and its key (returned once)."""
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,40}", agent):
        raise BridgeError("invalid_request", "Agent names use lowercase letters, digits, - and _")
    key = secrets.token_urlsafe(32)
    with store.transaction() as db:
        _ensure(db)
        if (
            launch_task_id is not None
            and db.execute(
                "SELECT 1 FROM host_session_launches WHERE task_id=?", (launch_task_id,)
            ).fetchone()
        ):
            raise BridgeError("session_launch_exists", "This launch already has a session")
        row = db.execute(
            "SELECT last FROM host_session_counters WHERE agent=?", (agent,)
        ).fetchone()
        number = (row[0] if row else 0) + 1
        db.execute(
            "INSERT INTO host_session_counters(agent,last) VALUES(?,?) "
            "ON CONFLICT(agent) DO UPDATE SET last=excluded.last",
            (agent, number),
        )
    # Commit the number first so even an interrupted delivery cannot reuse
    # a credential path. The identity becomes visible only after provisioning.
    session_id = f"{agent}#{number}"
    if not SESSION_ID.fullmatch(session_id):
        raise BridgeError("session_unavailable", "Session range exhausted")
    with store.transaction() as db:
        if (
            launch_task_id is not None
            and db.execute(
                "SELECT 1 FROM host_session_launches WHERE task_id=?", (launch_task_id,)
            ).fetchone()
        ):
            raise BridgeError("session_launch_exists", "This launch already has a session")
        db.execute(
            "INSERT INTO host_sessions(id,principal,agent,key_sha256,state,created) "
            "VALUES(?,?,?,?,'active',?)",
            (session_id, principal, agent, _hash(key), time.time()),
        )
        if launch_task_id is not None:
            db.execute(
                "INSERT INTO host_session_launches(session_id,task_id) VALUES(?,?)",
                (session_id, launch_task_id),
            )
        if data_dir is not None:
            write_file(credential_path(data_dir, session_id), session_id, key)
    return session_id, key


def end(store, session_id: str) -> bool:
    with store.transaction() as db:
        _ensure(db)
        changed = db.execute(
            "UPDATE host_sessions SET state='ended', ended=? WHERE id=? AND state='active'",
            (time.time(), session_id),
        ).rowcount
    return bool(changed)


def _table(db, table):
    return (
        db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        is not None
    )


def reporter_identity(store, principal, session):
    """Revalidate a verified header inside the work transaction, including archival."""
    db = store.db
    issued = _table(db, "host_sessions")
    if session is None:
        # A manual inbox without any CLI history still uses principal authentication.
        if (
            not issued
            or not db.execute(
                "SELECT 1 FROM host_sessions WHERE principal=? LIMIT 1", (principal,)
            ).fetchone()
        ):
            return None
    elif issued:
        row = db.execute(
            "SELECT id,agent,created FROM host_sessions WHERE id=? AND principal=? "
            "AND state='active' AND ended IS NULL",
            (session, principal),
        ).fetchone()
        if row:
            launch = None
            if _table(db, "host_session_launches"):
                launch = db.execute(
                    "SELECT task_id,process_generation,archived_at FROM host_session_launches "
                    "WHERE session_id=?",
                    (session,),
                ).fetchone()
            if not launch or (
                launch["archived_at"] is None
                and launch["process_generation"]
                and db.execute(
                    "SELECT 1 FROM tasks WHERE id=? AND state='completed' "
                    "AND principal='local' AND operation='session.open'",
                    (launch["task_id"],),
                ).fetchone()
            ):
                return digest([list(row), list(launch) if launch else None])
    raise BridgeError("session_unauthorized", "Active worker session required")


def completed_supervisor_identity(store, principal, session, finished):
    """Historical identity for a previously committed supervisor receipt only."""
    row = store.db.execute(
        "SELECT id,agent,created FROM host_sessions WHERE id=? AND principal=? "
        "AND state='ended' AND ended>=? AND NOT EXISTS "
        "(SELECT 1 FROM host_session_launches WHERE session_id=host_sessions.id)",
        (session, principal, finished),
    ).fetchone()
    if not row:
        raise BridgeError("session_unauthorized", "No matching completed worker identity")
    return digest([list(row), None])


def sessions(store, principal: str | None = None) -> list[dict]:
    """Read issued identities and their lifecycle without credentials or process data."""
    db = store.db
    if not _table(db, "host_sessions"):
        return []
    lifecycle = (
        "l.archived_at, l.archive_reason, t.state AS launch_state, "
        "l.process_generation IS NOT NULL AS process_observed "
        "FROM host_sessions h LEFT JOIN host_session_launches l ON l.session_id=h.id "
        "LEFT JOIN tasks t ON t.id=l.task_id"
        if _table(db, "host_session_launches")
        else "NULL AS archived_at, NULL AS archive_reason, NULL AS launch_state, "
        "0 AS process_observed FROM host_sessions h"
    )
    rows = db.execute(
        "SELECT h.id,h.principal,h.agent,h.state,h.created,h.ended,"
        + lifecycle
        + " WHERE (? IS NULL OR h.principal=?) ORDER BY h.created",
        (principal, principal),
    ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        launch_state = item.pop("launch_state")
        process_observed = item.pop("process_observed")
        if item["state"] == "ended":
            item.update(
                lifecycle="archived",
                archived_at=item["archived_at"] or item["ended"],
                archive_reason=item["archive_reason"] or "owner_ended",
            )
        elif item["archived_at"] is not None:
            item["lifecycle"] = "archived"
        elif launch_state == "completed" and process_observed:
            item["lifecycle"] = "current"
        else:
            item["lifecycle"] = "unknown"
        result.append(item)
    return result


def _launch_uses_credential(argv, path):
    codex_setting = f"mcp_servers.kirabridge.env.{ENVIRONMENT}="
    opencode_setting = "OPENCODE_CONFIG_CONTENT="
    for option, value in zip(argv[:-1], argv[1:], strict=True):
        if option == "--session-file" and value == path:
            return True
        try:
            if option == "-c" and value.startswith(codex_setting):
                if json.loads(value.removeprefix(codex_setting)) == path:
                    return True
            if option in {"--mcp-config", "--additional-mcp-config"}:
                if json.loads(value)["mcpServers"]["kirabridge"]["env"][ENVIRONMENT] == path:
                    return True
            if option.startswith(opencode_setting):
                config = json.loads(option.removeprefix(opencode_setting))
                if config["mcp"]["kirabridge"]["environment"][ENVIRONMENT] == path:
                    return True
        except (ValueError, KeyError, TypeError):
            continue
    return False


def launch_agent(store, task, data_dir):
    """Match a Core launch to the owner-issued credential file in its exact argv."""
    if (
        task["principal"] != "local"
        or task["operation"] != "session.open"
        or not task["args"].get("window_authorization")
        or not _table(store.db, "host_session_launches")
    ):
        return None
    row = store.db.execute(
        "SELECT h.id,h.agent FROM host_session_launches l "
        "JOIN host_sessions h ON h.id=l.session_id "
        "WHERE l.task_id=? AND h.state='active' AND l.process_generation IS NULL",
        (task["id"],),
    ).fetchone()
    if row is None:
        return None
    path = str(credential_path(data_dir, row["id"]))
    if not _launch_uses_credential(task["args"]["argv"], path):
        return None
    return row["agent"]


def record_launch(store, task_id, generation):
    if not valid_generation(generation):
        return
    with store.transaction() as db:
        db.execute(
            "UPDATE host_session_launches SET process_generation=? "
            "WHERE task_id=? AND process_generation IS NULL "
            "AND EXISTS (SELECT 1 FROM host_sessions h WHERE h.id=session_id AND h.state='active') "
            "AND EXISTS (SELECT 1 FROM tasks t WHERE t.id=task_id AND t.state='running' "
            "AND t.operation='session.open' AND t.principal='local')",
            (canonical({key: generation[key] for key in ("boot", "pid", "birth")}), task_id),
        )


async def archive_ended_launches(store, observe_pids):
    """Archive only when two host-wide observations prove the exact process gone."""
    if not _table(store.db, "host_session_launches"):
        return 0
    rows = store.db.execute(
        "SELECT l.session_id,l.task_id,l.process_generation,t.updated FROM host_session_launches l "
        "JOIN host_sessions h ON h.id=l.session_id JOIN tasks t ON t.id=l.task_id "
        "WHERE l.archived_at IS NULL AND l.process_generation IS NOT NULL "
        "AND h.state='active' AND t.state='completed' "
        "AND t.principal='local' AND t.operation='session.open'"
    ).fetchall()
    if not rows:
        return 0
    boot = boot_identity()
    if boot is None:
        return 0
    candidates = []
    for row in rows:
        try:
            generation = json.loads(row["process_generation"])
        except (ValueError, TypeError):
            continue
        if valid_generation(generation) and generation["boot"] == boot:
            candidates.append((row, generation))
    if not candidates:
        return 0

    async def observe():
        pids = await observe_pids()
        if (
            not isinstance(pids, (set, frozenset))
            or not pids
            or any(type(pid) is not int or pid < 0 for pid in pids)
        ):
            raise BridgeError("session_end_unproven", "The host PID catalogue is incomplete")
        return {
            pid: process_generation(pid, boot) if pid in pids else None
            for pid in {recorded["pid"] for _, recorded in candidates}
        }, pids

    try:
        first, first_pids = await observe()
        second, second_pids = await observe()
    except (BridgeError, OSError, TimeoutError):
        return 0
    if boot_identity() != boot:
        return 0

    archived = 0
    with store.transaction() as db:
        for row, generation in candidates:
            pid = generation["pid"]
            if pid not in first_pids and pid not in second_pids:
                reason = "process_absent"
            elif same_generation(first[pid], second[pid]) and not same_generation(
                generation, second[pid]
            ):
                reason = "pid_reused"
            else:
                continue
            archived += db.execute(
                "UPDATE host_session_launches SET archived_at=?, archive_reason=? "
                "WHERE session_id=? AND task_id=? AND process_generation=? "
                "AND archived_at IS NULL "
                "AND EXISTS (SELECT 1 FROM host_sessions h WHERE h.id=session_id "
                "AND h.state='active') "
                "AND EXISTS (SELECT 1 FROM tasks t WHERE t.id=task_id "
                "AND t.state='completed' AND t.updated=?)",
                (
                    time.time(),
                    reason,
                    row["session_id"],
                    row["task_id"],
                    row["process_generation"],
                    row["updated"],
                ),
            ).rowcount
    return archived


def credential_path(data_dir, session_id):
    return Path(data_dir) / "sessions" / (session_id.replace("#", "-") + ".json")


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
    row = (
        store.db.execute(
            "SELECT principal,key_sha256,state FROM host_sessions WHERE id=?", (session_id,)
        ).fetchone()
        if _table(store.db, "host_sessions")
        else None
    )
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
