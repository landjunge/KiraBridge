"""Immediate returns for newly addressed work. No scanner or durable send queue."""

import json

from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.session_identity import reporter_identity
from kirabridge.team_manager import work_reporter


def _route(teams, work_id, origin_session=None):
    if teams.config.team.coordinator_resume or not teams.config.team.enabled:
        return None
    row = teams.store.db.execute(
        "SELECT w.team_id,w.assignee,x.* FROM team_work w "
        "JOIN team_work_targets x ON x.work_id=w.id "
        "WHERE w.id=? AND w.assigned_by='codex' "
        "AND NOT EXISTS (SELECT 1 FROM team_work_reprocess_history WHERE work_id=w.id)",
        (work_id,),
    ).fetchone()
    if not row:
        return None
    team_id, sender = row["team_id"], row["assignee"]
    team = teams._team("codex", team_id, "team.write", write=True)
    worker = teams._team(sender, team_id, "team.write", write=True)
    if not teams.config.team.workers[sender].agent:
        return None
    if team["coordinator"] != "codex" or team["role"] != "coordinator":
        return None
    target = teams.coordinator_roles.codex_return_target(team_id)
    if not target or target["host_session"] == row["session"]:
        return None
    session = target["host_session"]
    if origin_session is not None and session != origin_session:
        return None
    identity = reporter_identity(teams.store, "codex", session)
    teams._automatic("codex")
    teams._automatic(sender)
    teams._principal("codex", "team.read")
    if target["scope"] == "existing_visible_terminal":
        teams.bridge.security.principal(sender, "terminal.execute")
    check_grants(teams.bridge, sender, origin=session, worker=row["session"])
    origin = digest(
        ["targeted-return-v1", dict(row), team["revision"], worker["role"], target, identity]
    )
    return target, origin, team["revision"]


def enroll(teams, work_id, principal, session):
    if principal != "codex" or not session:
        return
    try:
        route = _route(teams, work_id, session)
    except BridgeError:
        return
    if route:
        _, origin, revision = route
        teams.store.db.execute(
            "INSERT INTO team_work_wakes(work_id,origin,revision) VALUES(?,?,?)",
            (work_id, origin, revision),
        )


def origin_active(teams, work_id):
    bound = teams.store.db.execute(
        "SELECT origin,revision FROM team_work_wakes WHERE work_id=?", (work_id,)
    ).fetchone()
    route = _route(teams, work_id) if bound else None
    return bool(route and route[1:] == (bound["origin"], bound["revision"]))


def destination(teams, work_id, seq):
    row = teams.store.db.execute(
        "SELECT a.origin,a.revision,e.kind,e.metadata,w.team_id,w.assignee,x.session,"
        # A receipt is not work. Only the first ordinary report signals a start,
        # even if a blocker was reported first or delivery of the start failed.
        "p.attempt,CASE WHEN e.kind!='team.work_progress' THEN w.state "
        "WHEN json_extract(e.metadata,'$.status')='blocked' THEN 'blocked' "
        "WHEN EXISTS (SELECT 1 FROM team_events prev WHERE prev.team_id=w.team_id "
        "AND prev.object_id=w.id AND prev.principal=w.assignee AND prev.seq<e.seq "
        "AND prev.kind='team.work_progress' AND json_extract(prev.metadata,'$.status')='progress') "
        "THEN 'progress' ELSE 'started' END state "
        "FROM team_work_wakes a JOIN team_work w ON w.id=a.work_id "
        "JOIN team_work_targets x ON x.work_id=w.id "
        "JOIN team_events e ON e.object_id=w.id AND e.team_id=w.team_id AND e.principal=w.assignee "
        "LEFT JOIN team_work_wake_events p ON p.work_id=w.id AND p.event_seq=e.seq "
        "WHERE w.id=? AND e.seq=? AND a.attempt IS NULL AND ("
        # Reserve only the current report. A reserved event stays valid for its
        # live writer even if the worker has already reported the next step.
        "(e.kind='team.work_progress' AND json_extract(e.metadata,'$.status') "
        "IN ('progress','blocked') AND ("
        "(p.attempt IS NOT NULL AND w.state IN ('accepted_targeted','completed','failed')) OR "
        "(w.state='accepted_targeted' AND NOT EXISTS ("
        "SELECT 1 FROM team_events n WHERE n.team_id=w.team_id AND n.object_id=w.id "
        "AND n.seq>e.seq AND n.kind='team.work_progress')))) OR "
        "(w.state IN ('completed','failed') AND e.kind='team.work_'||w.state "
        "AND json_extract(e.metadata,'$.evidence')='assignee_report'))",
        (work_id, seq),
    ).fetchone()
    if not row:
        return None
    try:
        route = _route(teams, work_id)
        if not route or route[1:] != (row["origin"], row["revision"]):
            return None
        proof = work_reporter.require(teams, teams._work(work_id), row["session"])
    except BridgeError:
        return None
    metadata = json.loads(row["metadata"])
    if all(metadata.get(k) == v for k, v in proof.items()):
        return row, route[0]
    return None


def check_grants(bridge, sender, *, origin=None, worker=None):
    """Peer lists govern cross-principal routes. Only a verified pair can return internally."""
    distinct_sessions = origin and worker and origin != worker
    sender_policy = bridge.security.principal(sender, "message.send")
    target_policy = bridge.security.principal("codex", "message.read")
    if (sender == "codex" and not distinct_sessions) or (
        sender != "codex"
        and (
            "codex" not in sender_policy.message_peers or sender not in target_policy.message_peers
        )
    ):
        raise BridgeError("message_peer_denied", "Codex is not an authorized message peer")
    execution_policy = bridge.security.principal(sender, "agent.execute")
    if "codex" not in execution_policy.agents:
        raise BridgeError("agent_denied", "Codex is not granted to this identity")
    for capability in ("session.inspect", "session.input"):
        bridge.security.principal(sender, capability)
