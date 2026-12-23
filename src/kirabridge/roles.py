"""Role profiles shared by KiraBridge and its clients.

A profile describes duties and permission requirements. Team membership, session
proof, task ownership, and authorization still come from their existing services.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

TeamRole = Literal["coordinator", "worker", "reviewer", "observer"]
TEAM_ROLE_IDS = get_args(TeamRole)
RoleID = TeamRole | Literal["housekeeper"]
ProductID = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,40}$")]
ProfileReference = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.-]{0,95}$")]


class ProductRoleSpec(BaseModel):
    """One product's additive references for a shared role."""

    model_config = ConfigDict(extra="forbid")
    tasks: tuple[ProfileReference, ...] = Field(default=(), max_length=32)
    permissions: tuple[ProfileReference, ...] = Field(default=(), max_length=32)
    tools: tuple[ProfileReference, ...] = Field(default=(), max_length=32)
    communication: tuple[ProfileReference, ...] = Field(default=(), max_length=32)


class HousekeeperBinding(BaseModel):
    """Optional operator selection of one already issued KiraBridge session."""

    model_config = ConfigDict(extra="forbid")
    principal: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,79}$")
    session_id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,40}#[1-9][0-9]{0,6}$")


class RoleProfilesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    products: dict[ProductID, dict[RoleID, ProductRoleSpec]] = Field(
        default_factory=dict, max_length=32
    )
    housekeeper: HousekeeperBinding | None = None


@dataclass(frozen=True)
class RoleProfile:
    id: RoleID
    scope: Literal["team", "global"]
    team_selectable: bool
    tasks: tuple[str, ...]
    permissions: tuple[str, ...]
    tools: tuple[str, ...]
    communication: tuple[str, ...]
    team_writer: bool = False


_TEAM_CHANNEL = ("team_channel", "address_exact_session", "ack_after_processing")
_TEAM_READ = ("team_list", "team_get", "team_context", "team_messages", "team_work_get")
_TEAM_WORK = (
    *_TEAM_READ,
    "team_work_claim",
    "team_work_progress",
    "team_work_complete",
    "team_message_send",
)

_PROFILES = (
    RoleProfile(
        "coordinator",
        "team",
        True,
        ("prioritize", "delegate", "verify_results", "handoff"),
        ("team.read", "team.write", "team.manage"),
        (*_TEAM_WORK, "team_work_create", "team_set_role", "team_coordinator_handoff"),
        (*_TEAM_CHANNEL, "reply_with_evidence"),
        team_writer=True,
    ),
    RoleProfile(
        "worker",
        "team",
        True,
        ("accept_assigned_work", "execute_authorized_work", "report_results"),
        ("team.read", "team.write"),
        _TEAM_WORK,
        (*_TEAM_CHANNEL, "reply_with_evidence"),
        team_writer=True,
    ),
    RoleProfile(
        "housekeeper",
        "global",
        False,
        ("inspect_authorized_sources", "document_findings", "suggest_improvements"),
        (),
        (),
        ("team_channel", "reply_with_evidence"),
    ),
    RoleProfile(
        "reviewer",
        "team",
        False,
        ("review_assigned_work", "report_findings"),
        ("team.read", "team.write"),
        _TEAM_WORK,
        (*_TEAM_CHANNEL, "reply_with_evidence"),
        team_writer=True,
    ),
    RoleProfile(
        "observer",
        "team",
        False,
        ("read_shared_team_state",),
        ("team.read",),
        _TEAM_READ,
        ("team_channel",),
    ),
)

TEAM_WRITERS = frozenset(role.id for role in _PROFILES if role.team_writer)


def profiles(
    settings: RoleProfilesConfig | None = None, *, product: str | None = None
) -> list[dict]:
    """Return the base profiles plus the selected product's additive specification."""
    specs = settings.products.get(product, {}) if settings is not None and product else {}
    items = []
    for role in _PROFILES:
        spec = specs.get(role.id)
        item = {
            "id": role.id,
            "scope": role.scope,
            "team_selectable": role.team_selectable,
            "product": product if spec is not None else None,
        }
        for field in ("tasks", "permissions", "tools", "communication"):
            base = getattr(role, field)
            extra = getattr(spec, field) if spec is not None else ()
            item[field] = list(dict.fromkeys((*base, *extra)))
        items.append(item)
    return items


def housekeeper_assignment(
    settings: RoleProfilesConfig, principal: str, verified_session: str | None
) -> dict | None:
    """Project a binding only for its authenticated principal and exact session."""
    binding = settings.housekeeper
    if binding is None or (binding.principal, binding.session_id) != (principal, verified_session):
        return None
    return {
        "role": "housekeeper",
        "scope": "global",
        "principal": principal,
        "agent": binding.session_id.partition("#")[0],
        "session_id": binding.session_id,
    }
