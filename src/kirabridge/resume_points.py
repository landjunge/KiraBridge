"""Persistent resume points for each project, written into its existing board.

A resume point records where a project stands for the next agent: last completed
step, next open step, who worked, local state, and why it stopped. It is appended
only when that picture actually changed, so an idle project costs nothing.
"""

from __future__ import annotations

import hashlib
import json
import re
import time

OPEN_STATES = (
    "queued",
    "queued_manual",
    "dispatching",
    "accepted",
    "accepted_manual",
    "running",
    "processing_result",
)
# Only these explain a stop without the operator having to read a log line.
_INTERRUPTS = {
    "quota_exhausted": "Budget aufgebraucht",
    "quota_rejected": "Budget abgelehnt",
    "timeout": "Zeitlimit",
    "cancelled": "abgebrochen",
    "blocked": "blockiert",
    "approval_required": "wartet auf Freigabe",
    "lease_expired": "lease verloren",
    "stale_queue_expired": "Auftrag zu alt",
}
_ENTRY_LIMIT = 8000
# whiteboard_read._optional_id only accepts [A-Za-z0-9][A-Za-z0-9_-]{0,127}, so the
# key is slugged rather than built from arbitrary project names.
_KEY_SAFE = re.compile(r"[^A-Za-z0-9_-]+")


def external_key(resume: dict) -> str:
    slug = _KEY_SAFE.sub("-", resume["project"]).strip("-_")[:80] or "project"
    return f"resume-{slug}-{resume['phase_sha256'][:16]}"


def _loads(value, fallback):
    if isinstance(value, dict):
        return value
    if not isinstance(value, str) or not value:
        return fallback
    try:
        parsed = json.loads(value)
    except ValueError:
        return fallback
    return parsed if isinstance(parsed, dict) else fallback


def interrupt_reason(row: dict) -> str | None:
    """Name the stop in operator words; a bare error code is not an explanation."""
    error = _loads(row.get("error"), {})
    code = error.get("code") or row.get("error_code")
    if not code:
        return None
    if code in _INTERRUPTS:
        return _INTERRUPTS[code]
    quota = _loads(row.get("quota_diagnosis"), {})
    if quota.get("exhausted"):
        return "Budget aufgebraucht"
    return str(code)[:60]


def orders_for_project(store, project_cwds: dict[str, list[str]], *, stale_seconds: float):
    """Team orders grouped by project through the cwd of the task that runs them.

    team_work carries no project key, so the join goes over core_task_id into
    tasks.args.cwd and over team_sessions.cwd for sessions without a core task.
    """
    from kirabridge.team_manager.work_reporter import public_state

    if not project_cwds:
        return {}
    rows = store.db.execute(
        "SELECT w.id, w.title, w.state, w.assignee, w.created, w.started, w.finished,"
        " w.error, w.evidence, t.args AS task_args, s.cwd AS session_cwd,"
        " t.error AS task_error"
        " FROM team_work w"
        " LEFT JOIN tasks t ON t.id = w.core_task_id"
        " LEFT JOIN team_sessions s ON s.work_id = w.id"
        " AND s.team_id = w.team_id AND s.principal = w.assignee"
        " ORDER BY w.seq DESC LIMIT 4000"
    ).fetchall()
    grouped: dict[str, list[dict]] = {}
    now = time.time()
    for row in rows:
        cwd = _loads(row["task_args"], {}).get("cwd") or row["session_cwd"]
        project = next(
            (
                name
                for name, prefixes in project_cwds.items()
                if cwd and any(str(cwd).startswith(prefix) for prefix in prefixes)
            ),
            None,
        )
        if project is None:
            continue
        started = row["started"] or row["created"]
        # An order that was created but never timed can carry no time at all.
        # Subtracting None from now is a TypeError, and an unhandled one here would
        # kill the daemon's refresh loop for the rest of its life.
        since = started if isinstance(started, (int, float)) else None
        state = public_state(row["state"])
        grouped.setdefault(project, []).append(
            {
                "id": row["id"],
                "title": row["title"],
                "state": state,
                "assignee": row["assignee"],
                "since": since,
                "age_hours": round((now - since) / 3600, 1) if since else None,
                "stale": state in OPEN_STATES
                and since is not None
                and (now - since) > stale_seconds,
                "error": row["task_error"] or row["error"],
                "evidence": _loads(row["evidence"], {}),
            }
        )
    return grouped


def resume_for(
    project: str,
    row: dict,
    orders: list[dict],
    *,
    take_over: list[str] | None = None,
) -> dict:
    """The one record another agent needs to continue without asking first."""
    open_orders = [item for item in orders if item["state"] in OPEN_STATES]
    closed = [item for item in orders if item["state"] == "completed"]
    failed = [item for item in orders if item["state"] in {"failed", "blocked", "unknown"}]
    agents = row.get("agents") or []
    last_step = closed[0]["title"] if closed else None
    next_step = open_orders[0]["title"] if open_orders else None
    interrupted = None
    if not open_orders and failed:
        interrupted = interrupt_reason(failed[0]) or failed[0]["state"]
    claim = "abgeschlossen" if closed and not open_orders else "offen"
    phase = "|".join(
        (
            project,
            last_step or "",
            next_step or "",
            ",".join(sorted(agents)),
            interrupted or "",
            str(len(open_orders)),
            str((row.get("git") or {}).get("branch")),
            str((row.get("git") or {}).get("uncommitted", {}).get("total")),
        )
    )
    # A claim changes responsibility even when title and open count stay fixed.
    # Keep phases without manual receipts stable and exclude identity and timing data.
    accepted = sorted(item["id"] for item in open_orders if item["state"] == "accepted_manual")
    if accepted:
        phase += "|accepted_manual=" + json.dumps(accepted, separators=(",", ":"))
    return {
        "project": project,
        "last_step": last_step,
        "next_step": next_step,
        "agent": agents[0] if agents else None,
        "agent_running": bool(row.get("agent_running")),
        "working_state": {
            "branch": (row.get("git") or {}).get("branch"),
            "uncommitted": (row.get("git") or {}).get("uncommitted"),
        },
        "interrupted": interrupted,
        "claim": claim,
        "open_orders": len(open_orders),
        "waiting_orders": open_orders,
        "taking_over": list(take_over or []),
        "phase_sha256": hashlib.sha256(phase.encode("utf-8")).hexdigest(),
        "observed_at": row.get("observed_at"),
    }


def render_entry(resume: dict) -> str:
    lines = [
        "[LIVE-RESUME] " + resume["project"],
        f"Letzter Schritt: {resume['last_step'] or 'keiner belegt'}",
        f"Nächster Schritt: {resume['next_step'] or 'keiner offen'}",
        f"Agent: {resume['agent'] or 'keiner'}" + (" (läuft)" if resume["agent_running"] else ""),
        f"Lokaler Stand: {resume['working_state']['branch'] or '–'}, "
        f"{(resume['working_state']['uncommitted'] or {}).get('total', 0)} ungecommitet",
        f"Unterbrechung: {resume['interrupted'] or 'keine'}",
        f"Offene Aufträge: {resume['open_orders']}"
        + (
            f", übernehmen könnte: {', '.join(resume['taking_over'])}"
            if resume["taking_over"]
            else ""
        ),
        f"Zeitstempel: {time.strftime('%Y-%m-%d %H:%M', time.gmtime())}Z",
    ]
    return "\n".join(lines)[:_ENTRY_LIMIT]


def write_resume_point(workspace: str, thread_id: str, resume: dict, *, actor: str) -> dict:
    """Append once per changed phase; an identical phase stays silent."""
    from kirabridge.whiteboard_read import append_whiteboard

    key = external_key(resume)
    result = append_whiteboard(
        workspace,
        thread_id,
        actor=actor,
        actor_type="local-assistant",
        entry_type="progress",
        content=render_entry(resume),
        external_key=key,
    )
    return {
        "written": not result.get("duplicate"),
        "entry_id": (result.get("entry") or {}).get("id") or result.get("id"),
        "external_key": key,
    }
