"""Exact targeted TeamWork events for the existing signed webhook sender."""

import json
import re
import sqlite3
import time
from contextlib import closing

from kirabridge import return_channel as channel

NAME = "kirabridge.team.work"
TARGET = "team-push:"
WORK_ID = re.compile(r"tw-[0-9a-f]{32}")
KINDS = {
    "team.work_received": "accepted",
    "team.work_progress": "progress",
    "team.work_completed": "completed",
    "team.work_failed": "failed",
}


def source(path, *, timeout=5):
    connection = sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=timeout)
    connection.row_factory = sqlite3.Row
    return closing(connection)


def verified_chat_subscription(config, work) -> str | None:
    """Read the exact active callback from the same private journal as the sender."""
    host = channel.system()
    if host not in {"macos", "debian"}:
        return None
    try:
        path = channel.private_journal_path()
        if path is None:
            return None
        identity = channel.identity(config.state_path / "bridge.sqlite3", host)
        with source(path, timeout=1) as db:
            db.execute("BEGIN")
            pulse = channel.setting(db, channel.PULSE)
            now = time.time()
            if pulse.get("source") != identity or not 0 <= now - pulse["at"] < 20:
                return None
            rows = db.execute(
                "SELECT id,target FROM subscriptions WHERE principal='chatgpt' AND task_id=? "
                "AND target=?||id AND state='active' AND verified>0 AND verified<=? AND expires>? "
                "LIMIT 2",
                (work["id"], TARGET, now, now),
            ).fetchall()
            if len(rows) != 1:
                return None
            binding = channel.setting(db, rows[0]["target"])
            expected = {
                "host": host,
                "source": identity,
                "team_id": work["team_id"],
                "work_id": work["id"],
                "assignee": work["assignee"],
                "session": work["assignee_session"],
            }
            if all(binding.get(key) == value for key, value in expected.items()):
                return rows[0]["id"]
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, AttributeError):
        return None


def latest(path, work_id):
    with source(path) as connection:
        return connection.execute(
            "SELECT COALESCE(max(seq),0) FROM team_events WHERE object_id=?", (work_id,)
        ).fetchone()[0]


def events(path, binding):
    with source(path) as connection:
        rows = connection.execute(
            "SELECT seq,at,kind,principal,metadata FROM team_events "
            "WHERE team_id=? AND object_id=? AND seq>? AND kind IN ("
            "'team.work_received','team.work_progress','team.work_completed','team.work_failed') "
            "ORDER BY seq LIMIT 32",
            (binding["team_id"], binding["work_id"], binding["cursor"]),
        ).fetchall()
    for row in rows:
        meta = json.loads(row["metadata"])
        payload = None
        if (
            row["principal"] == binding["assignee"]
            and meta.get("worker_session") == binding["session"]
            and type(meta.get("session_generation")) is int
        ):
            status = KINDS[row["kind"]]
            if status == "progress" and meta.get("status") == "blocked":
                status = "blocked"
            payload = {
                "task_id": binding["work_id"],
                "event_seq": row["seq"],
                "host": binding["host"],
                "team_id": binding["team_id"],
                "work_id": binding["work_id"],
                "worker_session": binding["session"],
                "session_generation": meta["session_generation"],
                "status": status,
            }
            if status in {"progress", "blocked"} and isinstance(meta.get("summary"), str):
                payload["summary"] = meta["summary"][:240]
        yield row["seq"], row["at"], payload


def payload_schema():
    fields = {
        key: {"type": "string"}
        for key in (
            "host",
            "team_id",
            "task_id",
            "work_id",
            "worker_session",
            "subscription_id",
            "completion_id",
            "receipt_token",
        )
    }
    fields.update(
        event_seq={"type": "integer", "minimum": 1},
        session_generation={"type": "integer", "minimum": 0},
        status={"enum": [*KINDS.values(), "blocked"]},
    )
    return {
        "type": "object",
        "properties": {**fields, "summary": {"type": "string", "maxLength": 240}},
        "required": list(fields),
        "additionalProperties": False,
    }


def evidence(db, sub_id, binding, after):
    rows = db.execute(
        "SELECT event_id,body,state,attempts,http_status,assistant_receipt,reason "
        "FROM deliveries WHERE subscription_id=? AND json_extract(body,'$.data.event_seq')>? "
        "ORDER BY rowid LIMIT 51",
        (sub_id, after),
    ).fetchall()
    events = []
    for row in rows[:50]:
        data = json.loads(row["body"])["data"]
        events.append(
            {
                **{
                    key: row[key]
                    for key in ("event_id", "state", "attempts", "http_status", "reason")
                },
                **{key: data[key] for key in ("event_seq", "status", "session_generation")},
                "payload_received_at": row["assistant_receipt"],
            }
        )
    return {
        "subscription_id": sub_id,
        **{key: binding[key] for key in ("host", "team_id", "work_id", "assignee")},
        "worker_session": binding["session"],
        "events": events,
        "has_more": len(rows) > 50,
        "receipt_scope": "authenticated_payload_possession",
        "chat_ui_receipt_independently_verified": False,
    }
