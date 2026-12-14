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


# Only the two local CLI profiles can opt into a manual receipt. A host
# session proves neither a requested model nor the execution of a tool grant.
_CLI_PROFILES = {
    "codex": ("codex", "existing_native_codex_root"),
    "claude": ("claude_code", "separate_managed_session"),
}


def _target_identity(teams, work, session, identity):
    principal = work["assignee"]
    worker = teams.config.team.workers[principal]
    if not worker.agent:
        # Keep the original digest for existing manual inbox assignments.
        return identity
    if principal not in _CLI_PROFILES or worker.agent != principal:
        raise BridgeError("invalid_request", "Target requires a matching Codex or Claude worker")
    teams._team(principal, work["team_id"], "team.read")
    teams._automatic(principal)
    teams._execution_allowed(work)
    profile = teams.config.agents[worker.agent]
    if (
        (profile.kind, worker.execution_scope) != _CLI_PROFILES[principal]
        or worker.routing is not None
        or worker.local_tools
        or worker.mcp_grants
        or worker.mcp_read_roots
        or worker.mcp_operations
        or profile.model is not None
    ):
        raise BridgeError("team_worker_denied", "Worker requires its configured execution route")
    if not teams.store.db.execute(
        "SELECT 1 FROM host_sessions WHERE id=? AND principal=? AND agent=?",
        (session, principal, worker.agent),
    ).fetchone():
        raise BridgeError("session_unauthorized", "Session does not belong to this CLI profile")
    # A switch to a manual inbox, a different executable, cwd or profile must
    # never turn this reservation into authority for a different worker.
    return digest(["targeted-cli-v1", identity, worker.model_dump(), profile.model_dump()])


def reserve(teams, work_id, request, principal):
    work = {"team_id": request.team_id, "assignee": request.assignee, "assigned_by": principal}
    session = request.assignee_session
    identity = _identity(teams, work["assignee"], session)
    target = _target_identity(teams, work, session, identity)
    generation = teams._generation(work["team_id"], work["assignee"])
    teams.store.db.execute(
        "INSERT INTO team_work_targets(work_id,session,generation,identity_hash) VALUES(?,?,?,?)",
        (work_id, session, generation, target),
    )


def _check_target(teams, work, session, generation, identity):
    target = _target_identity(teams, work, session, identity)
    if not teams.store.db.execute(
        "SELECT 1 FROM team_work_targets WHERE work_id=? AND session=? "
        "AND generation=? AND identity_hash=?",
        (work["id"], session, generation, target),
    ).fetchone():
        raise BridgeError("session_unauthorized", "Manual assignment target does not match")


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
        _check_target(teams, work, session, generation, identity)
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
    targeted = work.get("assignee_session") is not None
    if targeted:
        _check_target(teams, work, session, generation, identity)
    automatic = worker.agent and not targeted
    route = automatic_route(teams, principal) if automatic else None
    if (
        not bound
        or bound["session"] != session
        or bound["identity_hash"] != identity
        or bound["generation"] != generation
        or work["session_generation"] != generation
        or (automatic and route != (session, bound["route_hash"]))
        or (not automatic and bound["route_hash"] is not None)
    ):
        raise BridgeError(
            "session_unauthorized", "Worker session or generation does not match the claim"
        )
    return {"worker_session": session, "session_generation": generation}
