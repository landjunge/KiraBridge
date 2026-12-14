"""Exact targeted TeamWork events for the existing signed webhook sender."""

import json
import re
import sqlite3
from contextlib import closing

NAME = "kirabridge.team.work"
TARGET = "team-push:"
WORK_ID = re.compile(r"tw-[0-9a-f]{32}")
KINDS = {
    "team.work_received": "accepted",
    "team.work_progress": "progress",
    "team.work_completed": "completed",
    "team.work_failed": "failed",
}


def source(path):
    connection = sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return closing(connection)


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
                "team_id": binding["team_id"],
                "work_id": binding["work_id"],
                "worker_session": binding["session"],
                "session_generation": meta["session_generation"],
                "status": status,
            }
            if status in {"progress", "blocked"} and isinstance(meta.get("summary"), str):
                payload["summary"] = meta["summary"][:240]
        yield row["seq"], row["at"], payload
