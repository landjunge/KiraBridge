"""Model router: ranks candidate models across separate provider connectors.

TollGate supplies capabilities, prices and lifecycle. Credential sources supply
authorization metadata. The router holds reference names only.
"""

from kirabridge.model_router.credentials import (
    CredentialIdentity,
    CredentialRoute,
    CredentialSource,
    CredentialStatus,
)
from kirabridge.model_router.failover import Failure, Outcome, next_route
from kirabridge.model_router.providers import (
    GROQ,
    OPENROUTER,
    ProviderConnector,
    default_connectors,
)
from kirabridge.model_router.router import (
    AUTO_FREE,
    FIXED,
    ModelRouter,
    RouteDecision,
    RouteRequest,
)

__all__ = [
    "AUTO_FREE",
    "FIXED",
    "CredentialIdentity",
    "CredentialRoute",
    "CredentialSource",
    "CredentialStatus",
    "Failure",
    "Outcome",
    "next_route",
    "GROQ",
    "OPENROUTER",
    "ModelRouter",
    "ProviderConnector",
    "RouteDecision",
    "RouteRequest",
    "default_connectors",
]
