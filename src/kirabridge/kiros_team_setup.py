"""Owner-scoped metadata operations for the existing KirOS team workspace."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from kirabridge.bridge_core.models import BridgeError, Input, digest
from kirabridge.kiros_workspace import member_models

KirosCLI = Literal["codex", "claude", "qwen", "grok", "kiros", "opencode"]
KirosID = Annotated[
    str, Field(pattern=r"^(?:[0-9A-Fa-f]{8}-)(?:[0-9A-Fa-f]{4}-){3}[0-9A-Fa-f]{12}$")
]
KirosAccountID = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")]


class KirosModelPrice(Input):
    free: bool = Field(strict=True)
    input: str = Field(max_length=100)
    output: str = Field(max_length=100)


class KirosNamedAccess(Input):
    account_id: KirosAccountID
    expected_pricing: KirosModelPrice


class KirosTeamMember(Input):
    member_id: KirosID
    cli: KirosCLI
    role: Literal["worker", "coordinator"]
    model: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}$")
    name: str = Field(default="", max_length=120)
    named_access: KirosNamedAccess | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    def access_reference(self):
        if self.named_access is not None:
            return {"providerID": "openrouter", "accessID": self.named_access.account_id}
        return None

    def saved(self):
        return {
            "id": str(self.member_id).upper(),
            "name": self.name,
            "cli": self.cli,
            "role": self.role,
            "model": self.model,
        }


class KirosTeamCreate(Input):
    team_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    workspace_id: KirosID
    idempotency_key: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=120)
    members: list[KirosTeamMember]


class KirosTeamMemberAdd(Input):
    team_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    workspace_id: KirosID
    idempotency_key: str = Field(min_length=1, max_length=128)
    expected_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    member: KirosTeamMember


class KirosWorkerModelSet(Input):
    team_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    workspace_id: KirosID
    member_id: KirosID
    model: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}$")
    expected_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_access_binding: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_pricing: KirosModelPrice


def _host():
    try:
        from kiros import host
        from kiros.errors import KirosError
    except ImportError as error:
        raise BridgeError("kiros_setup_unavailable", "KirOS workspace is unavailable") from error
    return host, KirosError


def _linked_team(workspace, team_id, workspace_id, *, required):
    linked = [row for row in workspace["teams"] if row.get("bridgeTeamID") == team_id]
    target = str(workspace_id).upper()
    if not linked and not required:
        if any(row["id"].upper() == target for row in workspace["teams"]):
            raise BridgeError("kiros_team_conflict", "Workspace ID is in use")
        return None
    if len(linked) != 1 or linked[0]["id"].upper() != target:
        raise BridgeError("kiros_team_conflict", "Read the exact linked KirOS workspace first")
    return linked[0]


def _matching_member(saved, requested):
    current = {key: value for key, value in saved.items() if key != "accessReference"}
    current["id"] = current["id"].upper()
    access = requested.access_reference()
    return current == requested.saved() and (
        access is None or saved.get("accessReference") == access
    )


def _match(team, request):
    if isinstance(request, KirosTeamCreate):
        if (
            team["name"] != request.name.strip()
            or len(team["members"]) != len(request.members)
            or not all(
                _matching_member(saved, member)
                for saved, member in zip(team["members"], request.members, strict=True)
            )
        ):
            raise BridgeError("kiros_team_conflict", "The linked team already exists")
        return True
    member = request.member
    saved = next(
        (row for row in team["members"] if row["id"].upper() == member.member_id.upper()), None
    )
    if saved is not None and not _matching_member(saved, member):
        raise BridgeError("kiros_team_conflict", "The member ID already exists with other settings")
    return saved is not None


def _readback(team, selected_team_id, state):
    return {
        "team_id": team["bridgeTeamID"],
        "workspace_id": team["id"],
        "workspace_revision": digest(team),
        "name": team["name"],
        "selected": team["id"] == selected_team_id,
        "members": [
            {key: member.get(key) for key in ("id", "name", "cli", "role", "model")}
            for member in team["members"]
        ],
        "state": state,
        "start_state": "not_requested",
    }


def _read_workspace():
    host, kiros_error = _host()
    try:
        return host.load()
    except kiros_error as error:
        raise BridgeError("kiros_setup_unavailable", "Cannot read KirOS workspace") from error


def linked_model_workspace(team_id, workspace_id):
    workspace = _read_workspace()
    team = _linked_team(workspace, team_id, workspace_id, required=True)
    return {"teams": [team]}


def proposed_model_workspace(team_id, workspace_id, member_id, account_id):
    workspace = _read_workspace()
    team = _linked_team(workspace, team_id, workspace_id, required=False)
    if any(
        UUID(member["id"]) == UUID(member_id)
        for group in workspace["teams"]
        for member in group["members"]
    ):
        raise BridgeError(
            "kiros_team_conflict", "This member ID already exists; read the saved worker"
        )
    proposed = {
        "id": member_id,
        "cli": "kiros",
        "accessReference": {"providerID": "openrouter", "accessID": account_id},
    }
    return {"teams": [{"id": workspace_id, "members": [proposed]}]}, digest(team) if team else None


def save_worker_model(request):
    """Update only the saved model under KirOS's existing workspace lock."""
    host, kiros_error = _host()
    try:
        with host.edit() as workspace:
            team = _linked_team(workspace, request.team_id, request.workspace_id, required=True)
            if digest(team) != request.expected_revision:
                raise BridgeError("kiros_team_changed", "Read the current KirOS workspace again")
            members = [
                row for row in team["members"] if row["id"].lower() == request.member_id.lower()
            ]
            if len(members) != 1 or members[0]["cli"] != "kiros":
                raise BridgeError(
                    "kiros_model_unconfirmed", "The managed KirOS worker is unavailable"
                )
            members[0]["model"] = request.model
            result = {
                "workspace_revision": digest(team),
                "member_id": members[0]["id"],
                "model": request.model,
                "state": "saved",
            }
    except kiros_error as error:
        raise BridgeError("kiros_setup_rejected", "KirOS rejected this model change") from error
    return result


def _current(request, *, required):
    workspace = _read_workspace()
    return workspace, _linked_team(
        workspace, request.team_id, request.workspace_id, required=required
    )


def read_existing(request):
    """Reconcile a reserved operation by its stable saved IDs without replaying it."""
    workspace, team = _current(request, required=False)
    if team is None or not _match(team, request):
        raise BridgeError("kiros_save_unconfirmed", "Read the current KirOS workspace again")
    return _readback(team, workspace.get("selectedTeamID"), "already_saved")


async def prepare(request, config):
    """Check current saved state and validate new selections before any write."""
    workspace, team = _current(request, required=isinstance(request, KirosTeamMemberAdd))
    if team is not None and _match(team, request):
        return _readback(team, workspace.get("selectedTeamID"), "already_saved")
    if isinstance(request, KirosTeamMemberAdd):
        if digest(team) != request.expected_revision:
            raise BridgeError("kiros_team_changed", "KirOS changed. Read the current team again")
        members = [request.member]
    else:
        members = request.members
    if sum(member.role == "coordinator" for member in members) > 1:
        raise BridgeError("kiros_team_conflict", "Select at most one coordinator")
    if len({member.member_id.upper() for member in members}) != len(members):
        raise BridgeError("kiros_team_conflict", "Member IDs must be unique")
    by_cli = {}
    for member in members:
        access = member.access_reference()
        if access is not None:
            if member.cli != "kiros":
                raise BridgeError(
                    "kiros_model_unconfirmed", "This CLI cannot use a named TollGate access"
                )
            proposed = {**member.saved(), "accessReference": access}
            choices = await member_models(
                member.cli,
                config,
                workspace_id=UUID(request.workspace_id),
                member_id=UUID(member.member_id),
                load_workspace=lambda proposed=proposed: {
                    "teams": [{"id": request.workspace_id, "members": [proposed]}]
                },
            )
            if (
                choices.get("credential_status") != "configured_access"
                or member.model not in choices["models"]
                or choices.get("pricing", {}).get(member.model)
                != member.named_access.expected_pricing.model_dump()
            ):
                raise BridgeError(
                    "kiros_model_unconfirmed",
                    "The named TollGate access or price was not confirmed",
                )
            continue
        if member.cli not in by_cli:
            by_cli[member.cli] = await member_models(member.cli, config)
        choices = by_cli[member.cli]
        if member.model not in choices["models"]:
            raise BridgeError(
                "kiros_model_unconfirmed", "Select a current TollGate model for the CLI"
            )
        price = choices.get("pricing", {}).get(member.model)
        # New profiles in this request have no saved named access binding.
        if price is None or price.get("free") is not True:
            raise BridgeError(
                "kiros_model_unconfirmed",
                "New profiles without a named access require a confirmed free TollGate model",
            )
    return None


def save(request):
    """Use KirOS's own lock and edit operations. Saving never requests a launch."""
    host, kiros_error = _host()
    creating = isinstance(request, KirosTeamCreate)
    try:
        with host.edit() as workspace:
            team = _linked_team(
                workspace, request.team_id, request.workspace_id, required=not creating
            )
            if team is not None and _match(team, request):
                return _readback(team, workspace.get("selectedTeamID"), "already_saved")
            if creating:
                team = host.create_team(
                    workspace,
                    request.name,
                    bridge_team_id=request.team_id,
                    team_id=str(request.workspace_id).upper(),
                )
                members = request.members
            else:
                if digest(team) != request.expected_revision:
                    raise BridgeError(
                        "kiros_team_changed", "KirOS changed. Read the current team again"
                    )
                members = [request.member]
            registered = {
                row["id"].upper() for item in workspace["teams"] for row in item["members"]
            }
            if any(member.saved()["id"] in registered for member in members):
                raise BridgeError("kiros_team_conflict", "A profile ID exists in another team")
            for member in members:
                saved = host.add_member(
                    team,
                    member.cli,
                    name=member.name,
                    model=member.model,
                    role=member.role,
                    member_id=str(member.member_id).upper(),
                    create_pane=False,
                )
                access = member.access_reference()
                if access is not None:
                    saved["accessReference"] = access
        workspace = host.load()
        team = _linked_team(workspace, request.team_id, request.workspace_id, required=True)
        if not _match(team, request):
            raise BridgeError("kiros_save_unconfirmed", "Read the current KirOS workspace again")
        return _readback(team, workspace.get("selectedTeamID"), "saved")
    except kiros_error as error:
        raise BridgeError("kiros_setup_rejected", "KirOS rejected this team edit") from error
