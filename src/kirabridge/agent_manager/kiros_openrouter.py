"""Resolve a named OpenRouter access from a live, operator-approved KirOS member."""

from uuid import UUID

from kirabridge.agent_manager.openrouter import ScopedCredentials
from kirabridge.agent_manager.openrouter_budget import (
    OpenRouterBudgetGrant,
    TollGateOpenRouterDispatcher,
)
from kirabridge.model_router.credentials import CredentialIdentity, CredentialStatus
from kirabridge.process_lifecycle import process_generation


def read_kiros_identity():
    from kiros import host, host_session

    return host.load(), host_session.read_registry()


class KirosOpenRouterAuthority:
    def __init__(self, bridge, *, read_identity=read_kiros_identity):
        self.bridge = bridge
        self.read_identity = read_identity

    def _live_member(self, session, model=None):
        grants = self.bridge.config.workflow_control.openrouter_workers
        if not session or not grants:
            return None
        workspace, registry = self.read_identity()
        matches = [row for row in registry if session in (row.get("id"), row.get("bridge_session"))]
        if len(matches) != 1:
            return None
        row = matches[0]
        if (
            row.get("id") != session
            or row.get("bridge_session") != session
            or row.get("state") != "running"
            or row.get("owner_confirmed") is not True
            or row.get("ended") is not None
        ):
            return None
        workspace_id, member_id = UUID(row["team_id"]), UUID(row["member_id"])
        lane = grants.get(member_id)
        if lane is None or lane.workspace_id != workspace_id:
            return None
        if any(
            other is not row
            and other.get("state") != "ended"
            and str(other.get("team_id")).lower() == str(workspace_id)
            and str(other.get("member_id")).lower() == str(member_id)
            for other in registry
        ):
            return None
        generation = process_generation(row.get("pid"))
        if generation is None or row.get("generation") != (
            f"{generation['boot']}:{generation['pid']}:{generation['birth']}"
        ):
            return None
        teams = [team for team in workspace["teams"] if UUID(team["id"]) == workspace_id]
        if len(teams) != 1:
            return None
        members = [member for member in teams[0]["members"] if UUID(member["id"]) == member_id]
        if len(members) != 1 or members[0]["cli"] != row.get("cli"):
            return None
        member = members[0]
        if model is not None and member.get("model") != model:
            return None
        access = member.get("accessReference") or {}
        account = access.get("accessID")
        if access.get("providerID") != "openrouter" or account not in lane.accounts:
            return None
        if len(set(lane.accounts.values())) != len(lane.accounts):
            return None
        return member_id, lane, account, lane.accounts[account]

    def selectable_models(self, session, profile):
        """Return the exact access's routes, or an empty set for an unconfirmed worker."""
        try:
            member = self._live_member(session)
            if member and member[1].profile == profile:
                reference = member[3]
                config = self.bridge.config.agents[profile]
                return {
                    model
                    for model, route in (config.openrouter_credential_routes or {}).items()
                    if any(source.reference == reference for source in route.sources)
                }
        except Exception:
            pass
        return set()

    def _resolved(self, task, model=None):
        try:
            session = self.bridge.tasks.credential_session(task["id"], task["principal"])
            member = self._live_member(session, model)
            if member and task["args"]["agent"] == member[1].profile:
                return session, member
        except Exception:
            pass
        return None

    def identity_for(self, task):
        resolved = self._resolved(task)
        if resolved:
            return CredentialIdentity(str(resolved[1][0]), resolved[0])
        return None

    def status(self, reference, provider, model, identity):
        try:
            if provider == "openrouter":
                member = self._live_member(identity.session_id, model)
                if member and str(member[0]) == identity.agent_id and member[3] == reference:
                    return CredentialStatus.AVAILABLE
        except Exception:
            pass
        return CredentialStatus.DENIED

    def grant_for(self, task, model):
        resolved = self._resolved(task, model)
        if resolved:
            _, (member_id, lane, account, reference) = resolved
            return OpenRouterBudgetGrant(
                lane.project_id,
                lane.workflow_id,
                str(member_id),
                lane.consumer_id,
                account,
                reference,
            )
        return None

    def attach(self, adapter):
        adapter.scoped_credentials = ScopedCredentials(self.identity_for, self.status)
        adapter.paid_dispatcher = TollGateOpenRouterDispatcher(
            self.bridge.config.workflow_control, self.grant_for
        )
