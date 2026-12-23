"""One owner-confirmed Kira callback. Never infer a chat from the last subscription."""

import hashlib
import hmac
import json
import os
import sqlite3
import time
from contextlib import closing
from uuid import UUID

from kirabridge import return_channel as channel
from kirabridge.bridge_core.models import BridgeError, canonical, digest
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


def legacy_enabled(teams, session, assignee):
    """A legacy grant can never override an agent switch or a paired channel."""
    try:
        row = teams.store.db.execute(
            "SELECT agent FROM host_sessions WHERE id=? AND principal=?", (session, assignee)
        ).fetchone()
        if not row or not enabled(teams.config, row[0], session):
            return False
        path = channel.private_journal_path()
        if path:
            with source(path, timeout=1) as db:
                if channel.setting(db, channel.PAIR).get("wake_capable"):
                    return False
        return True
    except (OSError, sqlite3.Error, TypeError, ValueError, KeyError, ImportError, BridgeError):
        return False


def subscription_id(key, principal, name, arguments, url):
    identity = canonical([principal, name, arguments, url])
    return "sub_" + hmac.digest(key, identity.encode(), "sha256").hex()


def _route(db, path, work, session, *, online=True):
    host = channel.system()
    pair = channel.setting(db, channel.PAIR)
    pulse = channel.setting(db, channel.PULSE)
    identity = channel.identity(path, host)
    if (
        host not in ("macos", "debian")
        or pair.get("source") != identity
        or pulse.get("source") != identity
        or not pair.get("wake_capable")
        or not pair.get("origin_hash")
        or channel.snapshot(db, host, not online or 0 <= time.time() - pulse["at"] < 20)["state"]
        != "connected"
    ):
        return None
    rows = db.execute(
        "SELECT id,url FROM subscriptions WHERE task_id=? AND principal='chatgpt' "
        "AND target='kira:'||id AND state='active' AND verified>0 AND expires>?",
        (pair["id"], time.time()),
    ).fetchall()
    if len(rows) != 1 or rows[0]["id"] != pair["target"]:
        return None
    journal = db.execute("PRAGMA database_list").fetchone()["file"]
    key = db.execute("SELECT value FROM settings WHERE key='identity_key'").fetchone()
    if not journal or not key or not key[0]:
        return None
    if (
        subscription_id(
            bytes.fromhex(key[0]), "chatgpt", channel.WAKE, {"task_id": pair["id"]}, rows[0]["url"]
        )
        != pair["target"]
    ):
        return None
    return dict(
        source=identity,
        journal=digest([journal, key[0]]),
        origin=pair["origin_hash"],
        pair=pair["id"],
        challenge=pair["event"],
        subscription=pair["target"],
        callback=digest(rows[0]["url"]),
        team=work["team_id"],
        work=work["id"],
        agent=work["assignee"],
        session=session,
    )


def _bound(db, route):
    rows = db.execute(
        "SELECT principal,json_extract(metadata,'$.kira_target') FROM team_events "
        "WHERE team_id=? AND object_id=? AND kind='team.work_created'",
        (route["team"], route["work"]),
    ).fetchall()
    return len(rows) == 1 and tuple(rows[0]) == ("chatgpt", digest(route))


def paired_work(push, binding):
    with source(push.source_db) as db:
        return bool(
            db.execute(
                "SELECT 1 FROM team_events WHERE team_id=? AND object_id=? "
                "AND kind='team.work_created' AND principal='chatgpt' "
                "AND json_extract(metadata,'$.kira_target') IS NOT NULL",
                (binding["team_id"], binding["work_id"]),
            ).fetchone()
        )


def core_evidence_only(push, task_id):
    if push.principal != "chatgpt":
        return False
    with source(push.source_db) as db:
        return bool(
            db.execute(
                "SELECT 1 FROM team_work WHERE assigned_by='chatgpt' AND (core_task_id=? OR id=?)",
                (task_id, task_id),
            ).fetchone()
        )


def _terminal(db, route, data):
    row = db.execute(
        """SELECT w.result,e.metadata FROM team_work w
        JOIN team_work_targets t ON t.work_id=w.id
        JOIN team_events e ON e.team_id=w.team_id AND e.object_id=w.id
        WHERE w.team_id=? AND w.id=? AND w.assigned_by='chatgpt' AND w.assignee=?
        AND t.session=? AND w.session_generation=? AND w.state=?
        AND e.seq=? AND e.kind='team.work_'||w.state AND e.principal=w.assignee""",
        (
            route["team"],
            route["work"],
            route["agent"],
            route["session"],
            data["session_generation"],
            data["status"],
            data["event_seq"],
        ),
    ).fetchone()
    if not row:
        return False
    meta = json.loads(row["metadata"])
    expected = digest(row["result"])
    return (
        meta.get("kira_subscription") == route["subscription"]
        and meta.get("worker_session") == route["session"]
        and meta.get("session_generation") == data["session_generation"]
        and meta.get("result_sha256") == expected
        and (
            data["result"] == row["result"]
            if "result" in data
            else data.get("result_sha256") == expected
        )
    )


def reserve(push, sub, row):
    """Inside the journal claim transaction. An uncertain attempt stays reserved."""
    try:
        body = json.loads(row["body"])
        data = body["data"]
        route = _route(
            push.db,
            push.source_db,
            dict(id=data["work_id"], team_id=data["team_id"], assignee=data["agent"]),
            data["worker_session"],
        )
        if (
            push.principal != "chatgpt"
            or not route
            or route["subscription"] != sub["id"]
            or route["pair"] != sub["task_id"]
            or body["eventId"] != row["event_id"]
            or body["name"] != channel.WAKE
            or data["subscription_id"] != sub["id"]
            or data["completion_id"] != row["notice_id"]
            or row["notice_id"] != "kira:" + str(data["event_seq"])
            or hashlib.sha256(data["receipt_token"].encode()).hexdigest() != row["receipt_hash"]
        ):
            return False
        with source(push.source_db) as db:
            db.execute("BEGIN")
            if not _bound(db, route) or not _terminal(db, route, data):
                return False
    except (OSError, sqlite3.Error, TypeError, ValueError, KeyError, AttributeError):
        return False
    # Journal-local, independent of subscription rotation and event sequence.
    return (
        push.db.execute(
            "INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)",
            ("kira.once." + digest([route["team"], route["work"]]), json.dumps(row["event_id"])),
        ).rowcount
        == 1
    )


def target(teams, work, session, *, creating=False, origin=None):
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
        path = channel.private_journal_path()
        if not path:
            return None
        with source(path, timeout=1) as db:
            db.execute("BEGIN")
            route = _route(
                db, teams.config.state_path / "bridge.sqlite3", work, session, online=creating
            )
            if not route:
                return None
            if creating:
                # The caller persists only digest(route) on team.work_created.
                if origin and hmac.compare_digest(
                    route["origin"], hashlib.sha256(origin.encode()).hexdigest()
                ):
                    return route
            elif _bound(teams.store.db, route):
                return route["subscription"]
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
            route = _route(
                push.db,
                push.source_db,
                dict(id=data["work_id"], team_id=data["team_id"], assignee=data["agent"]),
                data["worker_session"],
            )
            with source(push.source_db) as db:
                if not route or route["subscription"] != sid or not _bound(db, route):
                    continue
            if len(json.dumps(data).encode()) > 260000:
                data["result_sha256"] = digest(data.pop("result"))
                data["retrieve_result"] = "team_work_get"
            return push._stage(sub, "kira:" + str(row["seq"]), row["at"], data, channel.WAKE)


async def permitted(push, sub, row):
    try:
        data = json.loads(row["body"])["data"]
        if (
            not data["work_id"]
            or data["work_id"] != data["task_id"]
            or type(data["event_seq"]) is not int
            or data["event_seq"] <= 0
            or type(data["session_generation"]) is not int
            or data["session_generation"] < 0
            or data["status"] not in ("completed", "failed")
            or not all(
                isinstance(data[k], str) and data[k]
                for k in ("work_id", "team_id", "agent", "worker_session")
            )
            or ("result" in data and ("result_sha256" in data or "retrieve_result" in data))
            or ("result" not in data and data.get("retrieve_result") != "team_work_get")
        ):
            return False
    except (TypeError, KeyError, ValueError):
        return False
    if not push.authorize_work or not channel.pairing_matches(push, sub["task_id"], sub["id"]):
        return False
    work = await push.authorize_work(data["team_id"], data["work_id"])
    return bool(
        work
        and channel.pairing_matches(push, sub["task_id"], sub["id"])
        and work.get("kira_completion")
        == {"subscription_id": sub["id"], "event_seq": data["event_seq"]}
        and work["id"] == data["work_id"] == data["task_id"]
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
