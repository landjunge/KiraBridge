"""Small, read-only snapshot of shared team work."""

import json
import math

from kirabridge.bridge_core.models import BridgeError
from kirabridge.team_manager import work_reporter


def metering(evidence):
    """Copy only measured counters and explicit limits, never estimates or free text."""
    if not isinstance(evidence, dict):
        return {}
    result = {}
    for group, keys in (
        (
            "usage",
            ("input_tokens", "output_tokens", "prompt_tokens", "completion_tokens", "total_tokens"),
        ),
        ("budget", ("limit_tokens", "remaining_tokens", "limit_usd", "remaining_usd", "spent_usd")),
    ):
        source = evidence.get(group, evidence if group == "usage" else {})
        if not isinstance(source, dict):
            continue
        values = {}
        for key in keys:
            value = source.get(key)
            if type(value) is int and 0 <= value < 2**63:
                values[key] = value
            elif (
                key.endswith("_usd")
                and type(value) is float
                and math.isfinite(value)
                and value >= 0
            ):
                values[key] = value
        if values:
            result[group] = values
    return result


def snapshot(teams, team_id, after, limit, terminal):
    marks = ",".join("?" for _ in terminal)
    rows = teams.store.db.execute(
        "SELECT id,seq,team_id,assigned_by,assignee,title,state,parent_id,root_id,"
        "created,claimed,started,finished,error,session_generation,"
        "(SELECT session FROM team_work_targets WHERE work_id=team_work.id) AS assignee_session,"
        "json_extract(evidence,'$.metering') AS counters, "
        "(SELECT json_object('seq',e.seq,'status',json_extract(e.metadata,'$.status'),"
        "'summary',json_extract(e.metadata,'$.summary'),"
        "'worker_session',json_extract(e.metadata,'$.worker_session')) FROM team_events e "
        "WHERE e.team_id=team_work.team_id AND e.object_id=team_work.id "
        "AND e.principal=team_work.assignee AND e.kind='team.work_progress' "
        "AND json_extract(e.metadata,'$.session_generation')=team_work.session_generation "
        "ORDER BY e.seq DESC LIMIT 1) AS progress "
        "FROM team_work WHERE team_id=? AND seq>? "
        f"ORDER BY state IN ({marks}), seq DESC LIMIT ?",
        (team_id, after, *terminal, limit + 1),
    ).fetchall()
    work = []
    for row in rows[:limit]:
        item = dict(row)
        work_reporter.public_target(item)
        progress = item.pop("progress")
        if progress and item["state"] in {"accepted_manual", "running"}:
            report = json.loads(progress)
            try:
                work_reporter.require(teams, item, report.pop("worker_session"))
            except BridgeError:
                pass  # Historical reports remain in events only.
            else:
                item["progress"] = report
        item.pop("session_generation")
        counters = item.pop("counters")
        if counters:
            item.update(metering(json.loads(counters)))
        work.append(item)
    return {"work": work, "truncated": len(rows) > limit}


def progress_evidence(teams, work):
    """Project only the newest report for a still-authorized targeted receipt."""
    session = work.get("assignee_session")
    receipt = work["evidence"]
    generation = work["session_generation"]
    principal = work["assignee"]
    if (
        work["state"] != "accepted_manual"
        or not session
        or work["claimed"] is None
        or work["finished"] is not None
        or work["core_task_id"] is not None
        or not isinstance(receipt, dict)
        or receipt.get("kind") != "assignee_receipt"
        or receipt.get("principal") != principal
        or receipt.get("worker_session") != session
        or type(receipt.get("session_generation")) is not int
        or receipt["session_generation"] != generation
    ):
        return None

    # Select first, validate second. Filtering out a mismatched report before
    # LIMIT would silently resurrect a previous report from the same work.
    team_id = work["team_id"]
    row = teams.store.db.execute(
        "SELECT e.seq,CASE WHEN json_valid(e.metadata) THEN json_extract("
        "e.metadata,'$.status','$.worker_session','$.session_generation') END AS proof "
        "FROM team_events e WHERE e.seq=("
        "SELECT seq FROM team_events WHERE team_id=? AND object_id=? "
        "AND kind='team.work_progress' ORDER BY seq DESC LIMIT 1) "
        "AND e.principal=? AND NOT EXISTS (SELECT 1 FROM team_events later "
        "WHERE later.team_id=e.team_id AND later.seq>e.seq AND (later.kind IN ("
        "'team.role_changed','team.coordinator_bound','team.coordinator_session_refreshed',"
        "'team.coordinator_handoff_accepted') OR "
        "(later.kind='team.work_received' AND later.object_id=e.object_id)))",
        (team_id, work["id"], principal),
    ).fetchone()
    if not row or row["seq"] <= 0 or not row["proof"]:
        return None
    status, reported_session, reported_generation = json.loads(row["proof"])
    if (
        status not in ("progress", "blocked")
        or reported_session != session
        or type(reported_generation) is not int
        or reported_generation != generation
    ):
        return None
    try:
        teams._team(principal, team_id)
        teams._team(principal, team_id, "team.write", write=True)
        proof = work_reporter.require(teams, work, session)
    except BridgeError:
        return None
    return {"seq": row["seq"], "status": status, "principal": principal, **proof}
