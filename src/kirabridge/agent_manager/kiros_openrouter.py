"""Resolve a named OpenRouter access from a live, operator-approved KirOS member."""

from uuid import UUID

from kirabridge.agent_manager.openrouter import ScopedCredentials
from kirabridge.agent_manager.openrouter_budget import (
    OpenRouterBudgetGrant,
    TollGateOpenRouterDispatcher,
)
from kirabridge.bridge_core.config import is_kiros_local, is_vault_reference
from kirabridge.bridge_core.models import UncertainExecution, digest
from kirabridge.model_router.credentials import CredentialIdentity, CredentialStatus
from kirabridge.openrouter_models import OPENROUTER_TOOL_MODELS
from kirabridge.process_lifecycle import process_generation


def read_kiros_identity():
    from kiros import host, host_session

    return host.load(), host_session.read_registry()


def _bound(reference):
    return is_kiros_local(reference) or is_vault_reference(reference)


class KirosOpenRouterAuthority:
    def __init__(self, bridge, *, read_identity=read_kiros_identity, vault_executor=None):
        self.executor = vault_executor
        self.bridge = bridge
        self.read_identity = read_identity

    def bound_profile(self, profile):
        return any(
            lane.profile == profile and any(map(_bound, lane.accounts.values()))
            for lane in self.bridge.config.workflow_control.openrouter_workers.values()
        )

    def worker_access(self, workspace_id, member_id, team, choices):
        members = [m for m in team["members"] if UUID(m["id"]) == member_id]
        if len(members) != 1 or UUID(team["id"]) != workspace_id:
            return None
        lane = self.bridge.config.workflow_control.openrouter_workers.get(member_id)
        member = members[0]
        model = member.get("model")
        account = (member.get("accessReference") or {}).get("accessID")
        if (
            lane
            and lane.workspace_id == workspace_id
            and model in choices.get("models", [])
            and self._permitted(member_id, lane, member, account)
        ):
            profile = self.bridge.config.agents[lane.profile]
            return dict(
                state="available",
                model=model,
                profile=lane.profile,
                tools=bool(
                    model in choices.get("tool_models", [])
                    and profile.bridge_tools
                    and profile.openrouter_mcp_tools
                    and model in OPENROUTER_TOOL_MODELS
                ),
            )
        return None

    def _permitted(self, member_id, lane, member, account):
        try:
            from kirabridge.agent_manager.openrouter_vault import bound_models

            config = self.bridge.config
            model = member["model"]
            ref = lane.accounts[account]
            return (
                member["role"] == "worker"
                and member["cli"] == "kiros"
                and member["accessReference"]["providerID"] == "openrouter"
                and model in bound_models(config, lane, account, ref)
                and (
                    is_kiros_local(ref)
                    or (
                        self.executor is not None
                        and self.executor.available(
                            grant=self._grant(member_id, lane, account, ref), model=model
                        )
                        is True
                    )
                )
            )
        except Exception:
            return False

    @staticmethod
    def _grant(member_id, lane, account, reference):
        return OpenRouterBudgetGrant(
            lane.project_id, lane.workflow_id, str(member_id), lane.consumer_id, account, reference
        )

    def _binding(self, task, identity, grant, model):
        if (
            not grant
            or not identity
            or self.identity_for(task) != identity
            or self.grant_for(task, model) != grant
        ):
            raise ValueError
        member = self._live_member(identity.session_id, model, include_generation=True)
        if not member or str(member[0]) != identity.agent_id or self._grant(*member[:4]) != grant:
            raise ValueError
        return member[4], task["receipt"], task["request_sha256"]

    async def prepare_protected(self, task, identity, grant, body, turn):
        from kirabridge.bridge_core.models import BridgeError

        try:
            (model,) = body["models"]
            binding = self._binding(task, identity, grant, model)
            packet = await self.executor.prepare(task, body, turn, grant)
            if binding == self._binding(task, identity, grant, model):
                return packet, binding
        except Exception:
            pass
        raise BridgeError("issuer_unavailable", "Protected acceptance unavailable") from None

    async def protected_send(
        self, task, identity, grant, body, turn, attempt_id, request_hash, prepared=None
    ):
        try:
            if (
                "model" in body
                or not isinstance(body["models"], list)
                or body["provider"]["allow_fallbacks"] is not False
            ):
                raise ValueError
            (model,) = body["models"]
            if (
                not grant
                or not is_vault_reference(grant.credential_ref)
                or digest(body) != request_hash
                or self.identity_for(task) != identity
                or self.grant_for(task, model) != grant
            ):
                raise ValueError
            extra = {}
            if prepared is not None:
                packet, binding = prepared
                if binding != self._binding(task, identity, grant, model):
                    raise ValueError
                extra["prepared"] = packet
                attempt_id = task["receipt"]
            raw = await self.executor.send(
                **extra,
                grant=grant,
                task_id=task["id"],
                principal=task["principal"],
                session_id=identity.session_id,
                model=model,
                body=body,
                turn=turn,
                attempt_id=attempt_id,
                request_hash=request_hash,
            )
            if prepared is not None and (
                binding != self._binding(task, identity, grant, model)
                or digest(body) != request_hash
            ):
                raise ValueError
            if isinstance(raw, bytes) and 0 < len(raw) <= 1048576:
                return raw
        except Exception:
            pass
        raise UncertainExecution(
            "provider_unconfirmed", "Protected operation could not be confirmed"
        ) from None

    def _live_member(self, session, model=None, *, include_generation=False):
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
        if _bound(lane.accounts[account]):
            if not self._permitted(member_id, lane, member, account):
                return None
        result = member_id, lane, account, lane.accounts[account]
        return (*result, row["generation"]) if include_generation else result

    def verified_bound_access(self, session, model):
        try:
            member = self._live_member(session, model)
            return bool(member and _bound(member[3]))
        except Exception:
            return False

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
                    and (not _bound(reference) or self._live_member(session, model) == member)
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
        adapter.protected_send = self.protected_send
        if callable(getattr(self.executor, "prepare", None)):
            adapter.prepare_protected = self.prepare_protected
        adapter.scoped_credentials = ScopedCredentials(self.identity_for, self.status)
        adapter.paid_dispatcher = TollGateOpenRouterDispatcher(
            self.bridge.config.workflow_control, self.grant_for
        )
