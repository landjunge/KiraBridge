"""Authenticated Team Work reporter. Writers recheck authority inside the work transaction."""

from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.session_identity import reporter_identity


def automatic_route(teams, principal):
    """Only an explicit host-to-thread assignment can identify a native CLI."""
    worker = teams.config.team.workers[principal]
    routes = teams.config.visible_handoffs
    target = routes.codex_return
    if principal != "codex" or worker.agent != "codex" or not target:
        return None
    if worker.execution_scope == "existing_native_codex_root":
        binding = routes.native_codex
        if not binding or binding.source != "cli" or binding.thread_id != target.thread_id:
            return None
    elif worker.execution_scope == "existing_visible_terminal":
        binding = routes.bindings.get("codex")
        if not routes.enabled or not binding or binding.codex_thread_id != target.thread_id:
            return None
    else:
        return None
    return target.host_session, digest(
        [worker.execution_scope, binding.model_dump(), target.model_dump()]
    )


def _identity(teams, principal, session):
    worker = teams.config.team.workers.get(principal)
    if worker is None or (session is None and (worker.agent or principal in teams.config.agents)):
        raise BridgeError("session_unauthorized", "An authenticated worker session is required")
    return reporter_identity(teams.store, principal, session)


# ac9f33c8 allows sessionless completion in both public manual states.
# Keep targeted items outside those states until terminal, even after a valid claim.
_TARGET_STATES = {"queued_targeted": "queued_manual", "accepted_targeted": "accepted_manual"}


def public_state(state):
    return _TARGET_STATES.get(state, state)


def public_target(work):
    """Expose the intended session separately from a worker receipt."""
    if work["state"] in _TARGET_STATES:
        if not work.get("assignee_session"):
            raise BridgeError("session_unauthorized", "Missing manual assignment target")
        work["state"] = public_state(work["state"])
    if work.get("assignee_session") is None:
        work.pop("assignee_session", None)


def reserve(teams, work_id, request):
    identity = reporter_identity(teams.store, request.assignee, request.assignee_session)
    generation = teams._generation(request.team_id, request.assignee)
    teams.store.db.execute(
        "INSERT INTO team_work_targets(work_id,session,generation,identity_hash) VALUES(?,?,?,?)",
        (work_id, request.assignee_session, generation, identity),
    )


def require_parent(teams, parent, session):
    """Check even on a retry. Automatic delegation keeps its own dispatcher authority."""
    if parent.get("assignee_session") or (
        parent["core_task_id"] is None
        and teams.store.db.execute(
            "SELECT 1 FROM team_work_reporters WHERE work_id=? AND session IS NOT NULL",
            (parent["id"],),
        ).fetchone()
    ):
        require(teams, parent, session)


def bind(teams, work, session, generation, route=None):
    identity = _identity(teams, work["assignee"], session)
    if work.get("assignee_session") is not None:
        target = teams.store.db.execute(
            "SELECT 1 FROM team_work_targets WHERE work_id=? AND session=? "
            "AND generation=? AND identity_hash=?",
            (work["id"], session, generation, identity),
        ).fetchone()
        if not target:
            raise BridgeError("session_unauthorized", "Manual assignment target does not match")
    teams.store.db.execute(
        "INSERT INTO team_work_reporters(work_id,session,generation,identity_hash,route_hash) "
        "VALUES(?,?,?,?,?)",
        (work["id"], session, generation, identity, route),
    )
    return {"worker_session": session, "session_generation": generation}


def bind_automatic(teams, work, generation):
    route = automatic_route(teams, work["assignee"])
    if not route:
        return {}
    try:
        return bind(teams, work, route[0], generation, route[1])
    except BridgeError:
        # Reporting authority is optional and cannot prevent Core execution.
        return {}


def require(teams, work, session):
    principal = work["assignee"]
    generation = teams._generation(work["team_id"], principal)
    identity = _identity(teams, principal, session)
    bound = teams.store.db.execute(
        "SELECT * FROM team_work_reporters WHERE work_id=?", (work["id"],)
    ).fetchone()
    worker = teams.config.team.workers[principal]
    route = automatic_route(teams, principal) if worker.agent else None
    if (
        not bound
        or bound["session"] != session
        or bound["identity_hash"] != identity
        or bound["generation"] != generation
        or work["session_generation"] != generation
        or (worker.agent and route != (session, bound["route_hash"]))
        or (not worker.agent and bound["route_hash"] is not None)
    ):
        raise BridgeError(
            "session_unauthorized", "Worker session or generation does not match the claim"
        )
    return {"worker_session": session, "session_generation": generation}
