"""Rank models from TollGate catalogue rows; never executes a request and never blocks by itself.

A candidate is rejected only for facts the catalogue states (capability missing,
retired, context too small) or for a paid price the caller did not allow. Every
decision lists the reason for each rejected model.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from kirabridge.model_router.providers import ProviderConnector

_RETIRED = {"retired", "shutdown", "deprecated_removed"}


FIXED = "fixed"
AUTO_FREE = "auto_free"


@dataclass(frozen=True)
class RouteRequest:
    """``mode=FIXED`` keeps ``pinned=(provider, model)``; it is never replaced.

    ``mode=AUTO_FREE`` only considers approved connectors with provably free
    models and ignores every paid allowance.
    """

    mode: str = AUTO_FREE
    pinned: tuple[str, str] | None = None
    exclude: tuple[str, ...] = ()  # provider ids that failed or hit their free limit
    need: tuple[str, ...] = ("text",)
    min_context: int | None = None
    allow_paid: bool = False
    max_usd_per_mtok_output: Decimal | None = None
    providers: tuple[str, ...] = ()  # empty = all connectors


@dataclass
class RouteDecision:
    selected: dict | None
    ranked: list = field(default_factory=list)
    rejected: list = field(default_factory=list)
    sources: dict = field(default_factory=dict)  # provider -> catalogue status/revision
    mode: str = AUTO_FREE
    pause_reason: str | None = None  # set when nothing may run (never spends money)


def _usd_per_mtok(prices, component):
    """Current USD price per 1M tokens, or None when absent/unknown/unconvertible."""
    for price in prices:
        if price.get("component") != component or price.get("currency") != "USD":
            continue
        if price.get("status") not in (None, "current", "ok", "official"):
            continue
        try:
            amount = Decimal(price["amount"])
        except (InvalidOperation, TypeError, KeyError):
            return None
        unit = str(price.get("unit", "")).lower()
        if "1m" in unit or "million" in unit:
            return amount
        if "1k" in unit or "thousand" in unit:
            return amount * 1000
        if "token" in unit:
            return amount * 1_000_000
        return None
    return None


class ModelRouter:
    """``catalog`` is any object with ``async read_provider(provider_id, models) -> dict``."""

    def __init__(
        self, connectors: dict[str, ProviderConnector], catalog, credential_available=None
    ):
        """``credential_available(ref)`` asks 4AllPass if a credential exists, never its value."""
        self.connectors = connectors
        self.catalog = catalog
        self.credential_available = credential_available

    def _plan(self, request):
        """Return ({provider: [models]}, early_rejections)."""
        if request.mode == FIXED:
            if not request.pinned:
                raise ValueError("fixed mode needs a pinned (provider, model)")
            provider, model = request.pinned
            if provider not in self.connectors:
                return {}, [{"provider": provider, "model": model, "reason": "unknown_provider"}]
            return {provider: [model]}, []
        if request.mode != AUTO_FREE:
            raise ValueError(f"unknown routing mode: {request.mode}")
        plan, early = {}, []
        for c in self.connectors.values():
            if not c.candidate_models or (
                request.providers and c.provider_id not in request.providers
            ):
                continue
            if c.provider_id in request.exclude:
                reason = "excluded_after_failure"
            elif not c.auto_route_approved:
                reason = "auto_route_not_approved"
            else:
                plan[c.provider_id] = list(c.candidate_models)
                continue
            early += [
                {"provider": c.provider_id, "model": m, "reason": reason}
                for m in c.candidate_models
            ]
        return plan, early

    async def route(self, request: RouteRequest) -> RouteDecision:
        plan, early = self._plan(request)
        wanted = [self.connectors[p] for p in plan]
        results = await asyncio.gather(
            *(self.catalog.read_provider(c.provider_id, plan[c.provider_id]) for c in wanted)
        )
        decision = RouteDecision(selected=None, mode=request.mode, rejected=early)
        for connector, cat in zip(wanted, results, strict=True):
            decision.sources[connector.provider_id] = {
                "status": cat.get("status"),
                "reason": cat.get("reason"),
                "catalog_revision": cat.get("catalog_revision"),
            }
            rows = {m["model"]: m for m in cat.get("models", [])}
            for model in plan[connector.provider_id]:
                row = rows.get(model)
                why = self._reject(
                    request, connector, row, model in cat.get("unknown_model_ids", [])
                )
                if not why and self.credential_available:
                    if not self.credential_available(connector.credential_ref):
                        why = "no_credential"
                if why:
                    decision.rejected.append(
                        {"provider": connector.provider_id, "model": model, "reason": why}
                    )
                    continue
                out = _usd_per_mtok(row["prices"], "output")
                decision.ranked.append(
                    {
                        "provider": connector.provider_id,
                        "model": model,
                        "credential_ref": connector.credential_ref,
                        "endpoint": connector.endpoint,
                        "usd_per_mtok_output": None if out is None else str(out),
                        "free": out == 0,
                        "context_tokens": row.get("context_tokens"),
                    }
                )
        decision.ranked.sort(
            key=lambda r: (
                not r["free"],
                Decimal(r["usd_per_mtok_output"])
                if r["usd_per_mtok_output"] is not None
                else Decimal("Infinity"),
                -(r["context_tokens"] or 0),
                r["provider"],
                r["model"],
            )
        )
        decision.selected = decision.ranked[0] if decision.ranked else None
        if decision.selected is None and request.mode == AUTO_FREE:
            decision.pause_reason = "no_free_provider"
        return decision

    @staticmethod
    def _reject(request, connector, row, unknown):
        if row is None:
            return "capabilities_unknown" if unknown else "not_in_catalog"
        if str(row.get("lifecycle") or "").lower() in _RETIRED:
            return "retired"
        if not set(request.need) <= set(row.get("capabilities") or ()):
            return "capability_missing"
        if request.min_context and (row.get("context_tokens") or 0) < request.min_context:
            return "context_too_small"
        prices = row.get("prices") or []
        out = _usd_per_mtok(prices, "output")
        if request.mode == AUTO_FREE:
            # Provably free: input and output both priced at zero in the catalogue.
            return None if out == 0 and _usd_per_mtok(prices, "input") == 0 else "not_provably_free"
        if out == 0:
            return None
        if not (request.allow_paid and connector.allow_paid):
            return "paid_not_allowed"
        if out is None:
            return "price_unknown"
        if request.max_usd_per_mtok_output is not None and out > request.max_usd_per_mtok_output:
            return "over_price_ceiling"
        return None
