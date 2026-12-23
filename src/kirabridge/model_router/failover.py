"""Decide what happens after an attempt failed. Never spends money, never repeats blindly."""

from __future__ import annotations

from dataclasses import dataclass, replace

from kirabridge.model_router.router import AUTO_FREE, FIXED, ModelRouter, RouteRequest

SWITCH_KINDS = {"provider_unavailable", "free_limit_reached"}
NOT_STARTED = "not_started"  # the provider confirmed it did nothing (e.g. refused, rate-limited)

_TEXT = {
    "provider_unavailable": "ist ausgefallen",
    "free_limit_reached": "hat sein Gratislimit erreicht",
}


@dataclass(frozen=True)
class Failure:
    kind: str  # provider_unavailable | free_limit_reached | anything else (never switches)
    execution: str  # not_started | started | unknown


@dataclass
class Outcome:
    action: str  # switched | paused | stay | no_retry
    reason: str
    target: dict | None = None
    notice: dict | None = None  # what the app shows Daniel: where to and why


async def next_route(
    router: ModelRouter, request: RouteRequest, current: tuple[str, str], failure: Failure
) -> Outcome:
    if request.mode == FIXED:
        return Outcome("stay", "fixed_model")  # Daniel's choice stays; surface the failure as is
    if failure.kind not in SWITCH_KINDS:
        return Outcome("stay", "not_a_provider_failure")
    if failure.execution != NOT_STARTED:
        # Something may already have run: a repeat could duplicate side effects.
        reason = (
            "attempt_may_have_executed"
            if failure.execution == "started"
            else "execution_state_unknown"
        )
        return Outcome("no_retry", reason)
    provider, model = current
    nxt = replace(request, mode=AUTO_FREE, exclude=(*request.exclude, provider))
    decision = await router.route(nxt)
    if decision.selected is None:
        return Outcome(
            "paused",
            "no_free_provider",
            notice={
                "from": {"provider": provider, "model": model},
                "to": None,
                "reason": failure.kind,
                "text": f"{provider} {_TEXT.get(failure.kind, failure.kind)}; "
                "kein Gratis-Anbieter verfügbar, Auftrag pausiert (keine Kosten).",
            },
        )
    target = decision.selected
    return Outcome(
        "switched",
        failure.kind,
        target=target,
        notice={
            "from": {"provider": provider, "model": model},
            "to": {"provider": target["provider"], "model": target["model"]},
            "reason": failure.kind,
            "text": f"{provider} {_TEXT[failure.kind]}; gewechselt zu "
            f"{target['provider']} / {target['model']} (kostenlos).",
        },
    )
