"""Versioned team inputs. Acting identities always come from authentication."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator

from kirabridge.bridge_core.models import Input
from kirabridge.roles import TeamRole as Role

WAKING_MESSAGE_KINDS = ("question", "work", "note")


class TeamCreate(Input):
    team_id: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(min_length=1, max_length=256)
    members: dict[str, Role] = Field(min_length=1, max_length=16)
    coordinator: str | None = Field(
        default=None, min_length=1, max_length=80, pattern=r"^[a-z][a-z0-9_-]*$"
    )
    idempotency_key: str = Field(min_length=1, max_length=128)


class TeamRoleSet(Input):
    team_id: str = Field(min_length=1, max_length=128)
    member: str = Field(min_length=1, max_length=80, pattern=r"^[a-z][a-z0-9_-]*$")
    role: Role
    active: bool = True
    expected_revision: int = Field(ge=1)
    idempotency_key: str = Field(min_length=1, max_length=128)


class TeamCoordinatorHandoff(Input):
    team_id: str = Field(min_length=1, max_length=128)
    principal: str = Field(min_length=1, max_length=80, pattern=r"^[a-z][a-z0-9_-]*$")
    session_id: str = Field(min_length=1, max_length=256, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
    generation: int = Field(ge=0)
    expected_revision: int = Field(ge=1)
    idempotency_key: str = Field(min_length=1, max_length=128)
    work_state: str = Field(default="", max_length=16384)


class TeamOnboardRegister(Input):
    """Owner-only registration of a new identity in config and credentials.

    Re-running is safe: existing sections and tokens are kept untouched.
    """

    identity: str = Field(min_length=1, max_length=80, pattern=r"^[a-z][a-z0-9_-]*$")
    config_path: str = Field(min_length=1, max_length=512)
    credentials_path: str = Field(min_length=1, max_length=512)
    approval_mode: Literal["automatic", "ask"] = "automatic"
    capabilities: list[str] = Field(default_factory=list, max_length=16)
    message_peers: list[str] = Field(default_factory=lambda: ["local"], max_length=16)


class TeamMessageSend(Input):
    team_id: str = Field(min_length=1, max_length=128)
    recipient: str = Field(min_length=1, max_length=80, pattern=r"^[a-z][a-z0-9_-]*$")
    body: str = Field(min_length=1, max_length=65536)
    kind: Literal["question", "answer", "work", "result", "note"] = "note"
    reply_to: str | None = Field(default=None, min_length=1, max_length=128)
    idempotency_key: str = Field(min_length=1, max_length=128)
    # One CLI session of the recipient (e.g. claude#2); a reply goes back to the asking one.
    recipient_session: str | None = Field(
        default=None,
        pattern=r"^[a-z][a-z0-9_-]{0,40}#[1-9][0-9]{0,6}$",
        exclude_if=lambda value: value is None,
    )


class TeamTurnClaim(Input):
    team_id: str = Field(min_length=1, max_length=128)
    message_id: str = Field(pattern=r"^tm-[0-9a-f]{32}$")
    sender_session: str = Field(min_length=1, max_length=80)
    recipient_session: str = Field(pattern=r"^kiros#[1-9][0-9]{0,6}$")
    body_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    nonce: str = Field(pattern=r"^[0-9a-f]{32}$")


class VisibleWorkerTurnClaim(Input):
    visible_worker: Literal[True]
    team_id: str = Field(min_length=1, max_length=128)
    message_id: str = Field(pattern=r"^tm-[0-9a-f]{32}$")
    recipient_session: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,40}#[1-9][0-9]{0,6}$")
    nonce: str = Field(pattern=r"^[0-9a-f]{32}$")


class TeamWorkCreate(Input):
    # Preserve pre-session operation digests, including an explicit null parent_id.
    assignee_session: str | None = Field(
        default=None,
        pattern=r"^[a-z][a-z0-9_-]{0,40}#[1-9][0-9]{0,6}$",
        exclude_if=lambda value: value is None,
    )
    kira_origin: str | None = Field(
        default=None,
        pattern=r"^[a-f0-9]{64}$",
        repr=False,
        exclude_if=lambda value: value is None,
        description="Private origin proof from the paired Kira callback. Never display or guess.",
    )
    notify_chatgpt: Literal[True] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    team_id: str = Field(min_length=1, max_length=128)
    assignee: str = Field(min_length=1, max_length=80, pattern=r"^[a-z][a-z0-9_-]*$")
    title: str = Field(min_length=1, max_length=256)
    body: str = Field(min_length=1, max_length=65536)
    parent_id: str | None = Field(default=None, min_length=1, max_length=128)
    idempotency_key: str = Field(min_length=1, max_length=128)


class TeamWorkClaim(Input):
    team_id: str = Field(min_length=1, max_length=128)
    work_id: str = Field(min_length=1, max_length=128)
    idempotency_key: str = Field(min_length=1, max_length=128)


class TeamWorkProgress(TeamWorkClaim):
    summary: str = Field(min_length=1, max_length=240)
    status: Literal["progress", "blocked"] = "progress"

    @field_validator("summary")
    @classmethod
    def single_line(cls, value):
        if not value.strip() or not value.isprintable():
            raise ValueError("Provide a short, printable, single-line status")
        return value.strip()


class TeamWorkComplete(Input):
    team_id: str = Field(min_length=1, max_length=128)
    work_id: str = Field(min_length=1, max_length=128)
    result: str = Field(max_length=65536)
    success: bool = True
    idempotency_key: str = Field(min_length=1, max_length=128)


class TeamWorkReprocess(Input):
    team_id: str = Field(min_length=1, max_length=128)
    work_id: str = Field(min_length=1, max_length=128)
    core_task_id: str = Field(min_length=1, max_length=128)
    expected_result_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    idempotency_key: str = Field(min_length=1, max_length=128)
    expected_request_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    expected_core_receipt: str | None = Field(default=None, min_length=1, max_length=128)
    expected_core_attempt: int | None = Field(default=None, ge=1, strict=True)


class TeamSessionGet(Input):
    team_id: str = Field(min_length=1, max_length=128)
    member: str | None = Field(default=None, min_length=1, max_length=80)


class TeamSessionClear(Input):
    team_id: str = Field(min_length=1, max_length=128)
    member: str | None = Field(default=None, min_length=1, max_length=80)
    idempotency_key: str = Field(min_length=1, max_length=128)
