"""Metadata-only selection of one explicitly authorized credential source."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

_REFERENCE = re.compile(r"[a-z0-9][a-z0-9_]{0,31}:[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,94}")


class CredentialStatus(StrEnum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    EXPIRED = "expired"
    REVOKED = "revoked"
    DENIED = "denied"


@dataclass(frozen=True)
class CredentialIdentity:
    agent_id: str
    session_id: str

    def __post_init__(self):
        if not self.agent_id.strip() or not self.session_id.strip():
            raise ValueError("Credential authorization requires an agent and a session")


@dataclass(frozen=True)
class CredentialSource:
    reference: str
    fallback_on: frozenset[CredentialStatus] = frozenset()

    def __post_init__(self):
        if not _REFERENCE.fullmatch(self.reference):
            raise ValueError("Invalid credential source reference")
        if any(not isinstance(status, CredentialStatus) for status in self.fallback_on) or (
            self.fallback_on & {CredentialStatus.AVAILABLE, CredentialStatus.DENIED}
        ):
            raise ValueError("Invalid credential fallback status")


@dataclass(frozen=True)
class CredentialRoute:
    sources: tuple[CredentialSource, ...]

    def __post_init__(self):
        if not self.sources or len({source.reference for source in self.sources}) != len(
            self.sources
        ):
            raise ValueError("Credential sources must be nonempty and distinct")


CredentialCheck = Callable[[str, str, str, CredentialIdentity], CredentialStatus]


def select_credential(
    route: CredentialRoute,
    provider: str,
    model: str,
    identity: CredentialIdentity | None,
    check: CredentialCheck | None,
) -> tuple[str | None, str | None]:
    if identity is None or check is None:
        return None, "credential_scope_unconfirmed"
    for source in route.sources:
        try:
            status = check(source.reference, provider, model, identity)
        except Exception:
            return None, "credential_status_unknown"
        if not isinstance(status, CredentialStatus):
            return None, "credential_status_unknown"
        if status is CredentialStatus.AVAILABLE:
            return source.reference, None
        if status not in source.fallback_on:
            break
    return None, "credential_" + status.value
