"""Small, read-only snapshot of shared team work."""

import json
import math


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


def snapshot(db, team_id, after, limit, terminal):
    marks = ",".join("?" for _ in terminal)
    rows = db.execute(
        "SELECT id,seq,team_id,assigned_by,assignee,title,state,parent_id,root_id,"
        "created,claimed,started,finished,error,"
        "json_extract(evidence,'$.metering') AS counters, "
        "(SELECT json_object('seq',e.seq,'status',json_extract(e.metadata,'$.status'),"
        "'summary',json_extract(e.metadata,'$.summary')) FROM team_events e "
        "WHERE e.team_id=team_work.team_id AND e.object_id=team_work.id "
        "AND e.principal=team_work.assignee AND e.kind='team.work_progress' "
        "ORDER BY e.seq DESC LIMIT 1) AS progress "
        "FROM team_work WHERE team_id=? AND seq>? "
        f"ORDER BY state IN ({marks}), seq DESC LIMIT ?",
        (team_id, after, *terminal, limit + 1),
    ).fetchall()
    work = []
    for row in rows[:limit]:
        item = dict(row)
        progress = item.pop("progress")
        if progress and item["state"] in {"accepted_manual", "running"}:
            item["progress"] = json.loads(progress)
        counters = item.pop("counters")
        if counters:
            item.update(metering(json.loads(counters)))
        work.append(item)
    return {"work": work, "truncated": len(rows) > limit}
