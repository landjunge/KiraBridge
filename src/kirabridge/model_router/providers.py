"""Separate provider connectors: endpoint, model candidates, credential reference."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ProviderConnector:
    """Static description of one provider connection.

    ``credential_ref`` names the 4AllPass-managed credential. The router never
    resolves or stores it; execution adapters resolve it at call time.
    """

    provider_id: str  # TollGate provider id
    endpoint: str  # fixed; a profile cannot redirect credentials elsewhere
    credential_ref: str
    candidate_models: tuple[str, ...] = ()
    allow_paid: bool = False
    # Daniel's explicit release for automatic switching to this provider.
    auto_route_approved: bool = False

    def with_models(self, models, *, allow_paid=None, auto_route_approved=None):
        return ProviderConnector(
            self.provider_id,
            self.endpoint,
            self.credential_ref,
            tuple(models),
            self.allow_paid if allow_paid is None else allow_paid,
            self.auto_route_approved if auto_route_approved is None else auto_route_approved,
        )


OPENROUTER = ProviderConnector(
    "openrouter",
    "https://openrouter.ai/api/v1/chat/completions",
    "4allpass:openrouter",
)
GROQ = ProviderConnector(
    "groq",
    "https://api.groq.com/openai/v1/chat/completions",
    "4allpass:groq",
)


def default_connectors(**models_by_provider):
    """Connectors keyed by provider id."""
    out = {}
    for base in (OPENROUTER, GROQ):
        out[base.provider_id] = base.with_models(models_by_provider.get(base.provider_id, ()))
    return out
