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
