"""Rank models from TollGate catalogue rows; never executes a request and never blocks by itself.

A candidate is rejected only for facts the catalogue states (capability missing,
retired, context too small) or for a paid price the caller did not allow. Every
decision lists the reason for each rejected model.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from kirabridge.model_router.credentials import (
    CredentialCheck,
    CredentialIdentity,
    CredentialRoute,
    select_credential,
)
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
    credential_identity: CredentialIdentity | None = None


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
    units = {
        "1m_tokens": 1,
        "usd per 1m tokens": 1,
        "usd per million tokens": 1,
        "1k_tokens": 1000,
        "usd per 1k tokens": 1000,
        "usd per thousand tokens": 1000,
        "token": 1000000,
        "usd per token": 1000000,
    }
    amounts = []
    for price in prices:
        if price.get("component") != component:
            continue
        if price.get("currency") != "USD" or price.get("status") not in (
            "current",
            "ok",
            "official",
        ):
            return None
        try:
            amount = Decimal(price["amount"])
            multiplier = units[str(price["unit"]).strip().lower()]
        except (InvalidOperation, TypeError, KeyError):
            return None
        if not amount.is_finite() or amount < 0 or not -100 <= amount.adjusted() <= 100:
            return None
        amounts.append(amount * multiplier)
    # A zero base variant is insufficient if another applicable tier costs money.
    return max(amounts, default=None)


class ModelRouter:
    """``catalog`` is any object with ``async read_provider(provider_id, models) -> dict``."""

    def __init__(
        self,
        connectors: dict[str, ProviderConnector],
        catalog,
        credential_available=None,
        *,
        credential_routes: dict[tuple[str, str], CredentialRoute] | None = None,
        credential_status: CredentialCheck | None = None,
    ):
        """Scoped checks return authorization status only. Legacy checks report presence."""
        self.connectors = connectors
        self.catalog = catalog
        self.credential_available = credential_available
        self.credential_routes = dict(credential_routes or {})
        self.credential_status = credential_status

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
        return self._evaluate(request, plan, early, results)

    def preview_catalog(self, request, catalog):
        """Use the same routing policy on a single already read provider page."""
        plan, early = self._plan(request)
        if len(plan) > 1:
            raise ValueError("A preview covers one provider")
        return self._evaluate(request, plan, early, [catalog] if plan else [])

    def _evaluate(self, request, plan, early, results):
        wanted = [self.connectors[p] for p in plan]
        decision = RouteDecision(selected=None, mode=request.mode, rejected=early)
        for connector, cat in zip(wanted, results, strict=True):
            decision.sources[connector.provider_id] = {
                "status": cat.get("status"),
                "reason": cat.get("reason"),
                "catalog_revision": cat.get("catalog_revision"),
            }
            sync = cat.get("sync") or {}
            revision = (cat.get("catalog_revision") or {}).get("revision")
            verified = (
                cat.get("status") == "available"
                and cat.get("provider") == connector.provider_id
                and sync.get("synced") is True
                and sync.get("stale_warning") is False
                and type(revision) is int
                and revision > 0
            )
            rows = {m["model"]: m for m in cat.get("models", [])}
            for model in plan[connector.provider_id]:
                row = rows.get(model)
                why = self._reject(
                    request, connector, row, model in cat.get("unknown_model_ids", [])
                )
                if row and sum(item["model"] == model for item in cat["models"]) != 1:
                    why = "ambiguous_model"
                if not verified:
                    why = "catalog_unverified"
                elif row and row.get("provider") != connector.provider_id:
                    why = "provider_mismatch"
                credential_ref = connector.credential_ref
                if not why:
                    route = self.credential_routes.get((connector.provider_id, model))
                    if route is not None:
                        credential_ref, why = select_credential(
                            route,
                            connector.provider_id,
                            model,
                            request.credential_identity,
                            self.credential_status,
                        )
                    elif request.credential_identity is not None:
                        why = "credential_route_unconfigured"
                    elif self.credential_available and not self.credential_available(
                        credential_ref
                    ):
                        why = "no_credential"
                if why:
                    decision.rejected.append(
                        {"provider": connector.provider_id, "model": model, "reason": why}
                    )
                    continue
                inp = _usd_per_mtok(row["prices"], "input")
                out = _usd_per_mtok(row["prices"], "output")
                decision.ranked.append(
                    {
                        "provider": connector.provider_id,
                        "model": model,
                        "credential_ref": credential_ref,
                        "endpoint": connector.endpoint,
                        "usd_per_mtok_output": None if out is None else str(out),
                        "usd_per_mtok_input": str(inp),
                        "free": inp == out == 0,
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
        if unknown:
            return "capabilities_unknown"
        if row is None:
            return "not_in_catalog"
        if str(row.get("lifecycle") or "").lower() in _RETIRED:
            return "retired"
        if not set(request.need) <= set(row.get("capabilities") or ()):
            return "capability_missing"
        if request.min_context and (row.get("context_tokens") or 0) < request.min_context:
            return "context_too_small"
        out = _usd_per_mtok(row.get("prices") or [], "output")
        inp = _usd_per_mtok(row.get("prices") or [], "input")
        if inp == out == 0:
            # Ancillary tiers (e.g. cache reads) must not hide a charge.
            components = {p["component"] for p in row["prices"]}
            if any(_usd_per_mtok(row["prices"], c) != 0 for c in components):
                return "not_provably_free"
        if request.mode == AUTO_FREE:
            # Provably free: input and output both priced at zero in the catalogue.
            return None if out == 0 and inp == 0 else "not_provably_free"
        if inp is None or out is None:
            return "price_unknown"
        if inp == out == 0:
            return None
        if not (request.allow_paid and connector.allow_paid):
            return "paid_not_allowed"
        if request.max_usd_per_mtok_output is not None and out > request.max_usd_per_mtok_output:
            return "over_price_ceiling"
        return None
