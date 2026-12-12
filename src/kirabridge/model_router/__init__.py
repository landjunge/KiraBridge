"""Model router: ranks candidate models across separate provider connectors.

TollGate supplies capabilities, prices and lifecycle (information only); 4AllPass
owns credentials (the router holds only a reference name, never a secret).
"""

from kirabridge.model_router.providers import (
    GROQ,
    OPENROUTER,
    ProviderConnector,
    default_connectors,
)
from kirabridge.model_router.router import ModelRouter, RouteDecision, RouteRequest

__all__ = [
    "GROQ",
    "OPENROUTER",
    "ModelRouter",
    "ProviderConnector",
    "RouteDecision",
    "RouteRequest",
    "default_connectors",
]
