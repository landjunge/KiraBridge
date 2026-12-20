"""One owner-confirmed Kira callback. Never infer a chat from the last subscription."""

import json
import os
import sqlite3
from contextlib import closing
from uuid import UUID

from kirabridge import return_channel as channel
from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.team_work_event_push import source


def agent_preferences(config):
    path = config.state_path / "kira-wake.sqlite3"
    if not path.exists():
        return {}
    with source(path, timeout=1) as db:
        return {
            key: bool(value)
            for key, value in db.execute("SELECT agent,enabled FROM preferences")
            if key in config.agents
        }


def set_agent_preference(config, agent_id, enabled):
    if not isinstance(agent_id, str) or agent_id not in config.agents or type(enabled) is not bool:
        raise BridgeError("invalid_arguments", "Unknown agent or invalid wake option")
    path = config.state_path / "kira-wake.sqlite3"
    os.close(os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600))
    with closing(sqlite3.connect(path, timeout=1)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS preferences("
            "agent TEXT PRIMARY KEY,enabled INTEGER NOT NULL)"
        )
        db.execute("INSERT OR REPLACE INTO preferences VALUES(?,?)", (agent_id, int(enabled)))
    return agent_preferences(config)


def enabled(config, agent, session):
    from kirabridge.kiros_workspace import _host_registry, _saved_model_access

    registry = _host_registry()
    if registry and session:
        from kiros.errors import KirosError

        try:
            rows = registry.read_registry(private=True)
        except KirosError:
            return False
        matches = [
            r
            for r in rows
            if isinstance(r, dict) and session in (r.get("id"), r.get("bridge_session"))
        ]
        if matches:
            if len(matches) != 1 or matches[0].get("bridge_session") != session:
                return False
            row = matches[0]
            if not row.get("member_id") or not row.get("team_id"):
                return False
            member = _saved_model_access(UUID(row["team_id"]), UUID(row["member_id"]))
            return member.get("wakeKiraOnCompletion") is True
    return agent_preferences(config).get(agent, False)


def target(teams, work, session, *, creating=False):
    """The assignment and the callback must both belong to the requesting chat channel."""
    if work["assigned_by"] != "chatgpt" or not session or not work.get("assignee_session"):
        return None
    try:
        teams._team("chatgpt", work["team_id"], "team.read")
        row = teams.store.db.execute(
            "SELECT agent FROM host_sessions WHERE id=? AND principal=?",
            (session, work["assignee"]),
        ).fetchone()
        if (
            not row
            or session != work["assignee_session"]
            or not enabled(teams.config, row[0], session)
        ):
            return None
        status = channel.control(teams.config)
        if status["state"] == "connected" and status.get("wake_capable"):
            if (
                creating
                or teams.store.db.execute(
                    "SELECT 1 FROM team_events WHERE team_id=? AND object_id=? "
                    "AND kind='team.work_created' AND principal='chatgpt' "
                    "AND json_extract(metadata,'$.kira_target')=?",
                    (work["team_id"], work["id"], digest(status["target"])),
                ).fetchone()
            ):
                return status["target"]
    except (OSError, sqlite3.Error, TypeError, ValueError, KeyError, ImportError, BridgeError):
        return None


def authorize(teams, work):
    if work["state"] not in ("completed", "failed"):
        return None
    session = work.get("assignee_session")
    sid = target(teams, work, session)
    if not sid:
        return None
    row = teams.store.db.execute(
        """SELECT seq,metadata FROM team_events WHERE team_id=? AND object_id=?
        AND principal=? AND kind=? ORDER BY seq DESC LIMIT 1""",
        (work["team_id"], work["id"], work["assignee"], "team.work_" + work["state"]),
    ).fetchone()
    if row:
        meta = json.loads(row["metadata"])
        if (
            meta.get("kira_subscription") == sid
            and meta.get("worker_session") == session
            and meta.get("session_generation") == work["session_generation"]
            and meta.get("result_sha256") == digest(work["result"])
        ):
            return {"subscription_id": sid, "event_seq": row["seq"]}


def recover(push):
    if push.principal != "chatgpt":
        return
    if not channel.setting(push.db, channel.PAIR).get("wake_capable"):
        return
    with push.journal.transaction():
        push.db.execute("""UPDATE deliveries SET state='unknown',reason='sender_restart'
        WHERE state='pending' AND notice_id LIKE 'kira:%'""")
        with source(push.source_db) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='team_events'").fetchone():
                channel.save(
                    push.db,
                    channel.WAKE,
                    {
                        "cursor": db.execute(
                            "SELECT coalesce(max(seq),0) FROM team_events"
                        ).fetchone()[0]
                    },
                )


def stage(push):
    if push.principal != "chatgpt" or not push.authorize_work:
        return
    pair = channel.setting(push.db, channel.PAIR)
    if not pair.get("confirmed_at") or pair.get("revoked") or not pair.get("wake_capable"):
        return
    sid = pair["target"]
    if (
        not channel.pairing_matches(push, pair["id"], sid)
        or channel.snapshot(push.db, channel.system(), True)["state"] != "connected"
    ):
        return
    sub = push.journal.subscription(push.principal, sid)
    cursor = channel.setting(push.db, channel.WAKE).get("cursor", 0)
    with source(push.source_db) as db:
        rows = db.execute(
            """SELECT e.seq,e.at,e.team_id,e.object_id,e.principal,e.metadata,w.result,w.state
        FROM team_events e
        JOIN team_work w ON w.id=e.object_id AND w.team_id=e.team_id AND w.assignee=e.principal
        WHERE e.seq>? AND e.at>=? AND e.kind IN ('team.work_completed','team.work_failed')
        AND w.assigned_by='chatgpt'
        AND json_extract(e.metadata,'$.kira_subscription')=? ORDER BY e.seq LIMIT 16""",
            (cursor, pair["confirmed_at"], sid),
        ).fetchall()
    for row in rows:
        meta = json.loads(row["metadata"])
        with push.journal.transaction():
            channel.save(push.db, channel.WAKE, {"cursor": row["seq"]})
            if meta["result_sha256"] != digest(row["result"]):
                continue
            data = {
                "task_id": row["object_id"],
                "work_id": row["object_id"],
                "team_id": row["team_id"],
                "agent": row["principal"],
                "worker_session": meta["worker_session"],
                "session_generation": meta["session_generation"],
                "event_seq": row["seq"],
                "status": row["state"],
                "result": row["result"],
            }
            if len(json.dumps(data).encode()) > 260000:
                data["result_sha256"] = digest(data.pop("result"))
                data["retrieve_result"] = "team_work_get"
            return push._stage(sub, "kira:" + str(row["seq"]), row["at"], data, channel.WAKE)


async def permitted(push, sub, row):
    data = json.loads(row["body"])["data"]
    if not push.authorize_work or not channel.pairing_matches(push, sub["task_id"], sub["id"]):
        return False
    work = await push.authorize_work(data["team_id"], data["work_id"])
    return bool(
        work
        and work.get("kira_completion")
        == {"subscription_id": sub["id"], "event_seq": data["event_seq"]}
        and work["id"] == data["task_id"]
        and work["team_id"] == data["team_id"]
        and work["assignee"] == data["agent"]
        and work["assignee_session"] == data["worker_session"]
        and work["session_generation"] == data["session_generation"]
        and work["state"] == data["status"]
        and (
            work["result"] == data["result"]
            if "result" in data
            else digest(work["result"]) == data.get("result_sha256")
        )
    )
