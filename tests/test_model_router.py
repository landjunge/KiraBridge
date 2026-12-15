import asyncio
from decimal import Decimal

import pytest

from kirabridge.model_router import (
    AUTO_FREE,
    FIXED,
    GROQ,
    OPENROUTER,
    CredentialIdentity,
    CredentialRoute,
    CredentialSource,
    CredentialStatus,
    Failure,
    ModelRouter,
    RouteRequest,
    default_connectors,
    next_route,
)


def row(
    model,
    caps=("text",),
    out="0",
    inp=None,
    ctx=8000,
    lifecycle="active",
    status="current",
    unit="USD per 1M tokens",
):
    inp = out if inp is None else inp
    inp = None if inp == "-" else inp
    prices = []
    for comp, amount in (("input", inp), ("output", out)):
        if amount is not None:
            prices.append(
                {
                    "component": comp,
                    "amount": amount,
                    "currency": "USD",
                    "unit": unit,
                    "status": status,
                }
            )
    return {
        "provider": "x",
        "model": model,
        "capabilities": list(caps),
        "context_tokens": ctx,
        "lifecycle": lifecycle,
        "prices": prices,
    }


class FakeCatalog:
    def __init__(self, data):
        self.data, self.calls = data, []

    async def read_provider(self, provider_id, models):
        self.calls.append((provider_id, tuple(models)))
        d = self.data.get(provider_id)
        if d is None:
            return {
                "status": "unavailable",
                "reason": "catalog_unavailable",
                "models": [],
                "unknown_model_ids": [],
                "catalog_revision": None,
            }
        return {
            "status": "available",
            "provider": provider_id,
            "sync": {"synced": True, "stale_warning": False},
            "models": [dict(m, provider=provider_id) for m in d.get("rows", [])],
            "unknown_model_ids": d.get("unknown", []),
            "catalog_revision": {"revision": 1},
        }


def conns(approved=True, paid=False, **kw):
    out = default_connectors(**kw)
    return {
        k: v.with_models(v.candidate_models, allow_paid=paid, auto_route_approved=approved)
        for k, v in out.items()
    }


def run(coro):
    return asyncio.run(coro)


def route(c, cat, req, **kw):
    return run(ModelRouter(c, cat, **kw).route(req))


# --- connectors / TollGate / 4AllPass -------------------------------------------------------
def test_providers_are_separate_connectors_with_own_endpoint_and_credential():
    assert OPENROUTER.endpoint != GROQ.endpoint
    assert OPENROUTER.credential_ref != GROQ.credential_ref
    cat = FakeCatalog({"openrouter": {"rows": [row("a:free")]}, "groq": {"rows": [row("g1")]}})
    d = route(conns(openrouter=["a:free"], groq=["g1"]), cat, RouteRequest())
    assert sorted(cat.calls) == [("groq", ("g1",)), ("openrouter", ("a:free",))]
    assert {r["provider"]: r["credential_ref"] for r in d.ranked} == {
        "openrouter": "4allpass:openrouter",
        "groq": "4allpass:groq",
    }


def test_missing_4allpass_credential_skips_provider_and_asks_only_for_presence():
    asked = []

    def available(ref):
        asked.append(ref)
        return ref == "4allpass:groq"

    cat = FakeCatalog({"openrouter": {"rows": [row("a")]}, "groq": {"rows": [row("g")]}})
    d = route(
        conns(openrouter=["a"], groq=["g"]), cat, RouteRequest(), credential_available=available
    )
    assert d.selected["provider"] == "groq"
    assert {"provider": "openrouter", "model": "a", "reason": "no_credential"} in d.rejected
    assert set(asked) <= {"4allpass:openrouter", "4allpass:groq"}


@pytest.mark.parametrize(
    ("status", "fallback_on", "selected"),
    [
        (CredentialStatus.AVAILABLE, frozenset(), "vault:team-a"),
        (CredentialStatus.EXPIRED, frozenset({CredentialStatus.EXPIRED}), "service:team-b"),
        (CredentialStatus.REVOKED, frozenset({CredentialStatus.EXPIRED}), None),
        (CredentialStatus.REVOKED, frozenset({CredentialStatus.REVOKED}), "service:team-b"),
        (CredentialStatus.DENIED, frozenset({CredentialStatus.REVOKED}), None),
    ],
)
def test_fixed_route_credential_order_checks_exact_scope(status, fallback_on, selected):
    observed = []
    identity = CredentialIdentity("agent-1", "codex#13")
    pinned = ("openrouter", "mine")
    sources = CredentialRoute(
        (CredentialSource("vault:team-a", fallback_on), CredentialSource("service:team-b"))
    )

    def check(reference, provider, model, target):
        assert (provider, model, target) == (*pinned, identity)
        observed.append(reference)
        return status if reference == "vault:team-a" else CredentialStatus.AVAILABLE

    catalogue = FakeCatalog(
        {"openrouter": {"rows": [row("mine")]}, "groq": {"rows": [row("other")]}}
    )
    decision = route(
        conns(openrouter=["mine"], groq=["other"]),
        catalogue,
        RouteRequest(mode=FIXED, pinned=pinned, credential_identity=identity),
        credential_routes={pinned: sources},
        credential_status=check,
    )
    assert catalogue.calls == [("openrouter", ("mine",))]
    assert observed == (
        ["vault:team-a", "service:team-b"] if selected == "service:team-b" else ["vault:team-a"]
    )
    if selected:
        assert decision.selected["credential_ref"] == selected
        assert (decision.selected["provider"], decision.selected["model"]) == pinned
    else:
        assert decision.selected is None
        assert decision.rejected[0]["reason"] == f"credential_{status.value}"


def test_scoped_route_never_uses_unconfigured_credentials_or_checks_unapproved_paid_model():
    def unexpected_check(*_):
        pytest.fail("Credentials must not be checked for an unapproved or unconfigured route")

    decision = route(
        conns(openrouter=["paid"], groq=["legacy-free"]),
        FakeCatalog(
            {"openrouter": {"rows": [row("paid", out="1")]}, "groq": {"rows": [row("legacy-free")]}}
        ),
        RouteRequest(credential_identity=CredentialIdentity("agent-1", "codex#13")),
        credential_routes={
            ("openrouter", "paid"): CredentialRoute((CredentialSource("service:team-a"),))
        },
        credential_status=unexpected_check,
        credential_available=unexpected_check,
    )
    assert decision.selected is None
    assert {item["reason"] for item in decision.rejected} == {
        "credential_route_unconfigured",
        "not_provably_free",
    }


def test_configured_route_with_unconfirmed_session_does_not_use_legacy_presence():
    def unexpected_check(*_):
        pytest.fail("The router must not check credentials without a session binding")

    pinned = ("openrouter", "mine")
    decision = route(
        conns(openrouter=["mine"]),
        FakeCatalog({"openrouter": {"rows": [row("mine")]}}),
        RouteRequest(mode=FIXED, pinned=pinned),
        credential_routes={pinned: CredentialRoute((CredentialSource("service:team-a"),))},
        credential_status=unexpected_check,
        credential_available=unexpected_check,
    )
    assert decision.selected is None
    assert decision.rejected[0]["reason"] == "credential_scope_unconfirmed"


def test_unknown_source_status_cannot_fallback_or_echo_checker_failure():
    observed = []
    pinned = ("openrouter", "mine")

    def broken_check(reference, *_):
        observed.append(reference)
        raise ValueError("synthetic-secret-in-source-error")

    decision = route(
        conns(openrouter=["mine"]),
        FakeCatalog({"openrouter": {"rows": [row("mine")]}}),
        RouteRequest(
            mode=FIXED, pinned=pinned, credential_identity=CredentialIdentity("agent-1", "codex#13")
        ),
        credential_routes={
            pinned: CredentialRoute(
                (
                    CredentialSource("service:a", frozenset({CredentialStatus.UNAVAILABLE})),
                    CredentialSource("service:b"),
                )
            )
        },
        credential_status=broken_check,
    )
    assert observed == ["service:a"]
    assert decision.selected is None
    assert decision.rejected[0]["reason"] == "credential_status_unknown"
    assert "synthetic-secret" not in repr(decision)


def test_unavailable_catalogue_is_explicit_and_other_provider_still_routes():
    cat = FakeCatalog({"groq": {"rows": [row("g")]}})
    d = route(conns(openrouter=["a"], groq=["g"]), cat, RouteRequest())
    assert d.sources["openrouter"]["reason"] == "catalog_unavailable"
    assert d.selected["model"] == "g"


# --- fixed mode ------------------------------------------------------------------------------
def test_fixed_mode_keeps_pinned_model_even_if_others_are_better():
    cat = FakeCatalog(
        {"openrouter": {"rows": [row("mine")]}, "groq": {"rows": [row("better", ctx=999999)]}}
    )
    c = conns(openrouter=["mine"], groq=["better"])
    d = route(c, cat, RouteRequest(mode=FIXED, pinned=("openrouter", "mine")))
    assert d.selected["model"] == "mine" and cat.calls == [("openrouter", ("mine",))]


def test_fixed_mode_never_substitutes_when_pinned_is_rejected():
    cat = FakeCatalog(
        {
            "openrouter": {"rows": [row("mine", lifecycle="retired")]},
            "groq": {"rows": [row("free-alt")]},
        }
    )
    d = route(
        conns(openrouter=["mine"], groq=["free-alt"]),
        cat,
        RouteRequest(mode=FIXED, pinned=("openrouter", "mine")),
    )
    assert d.selected is None and d.pause_reason is None
    assert d.rejected == [{"provider": "openrouter", "model": "mine", "reason": "retired"}]
    assert ("groq", ("free-alt",)) not in cat.calls


def test_fixed_paid_model_needs_both_allowances_and_unknown_price_is_rejected():
    rows = {"openrouter": {"rows": [row("paid", out="2"), row("unk", out=None)]}}
    req = RouteRequest(mode=FIXED, pinned=("openrouter", "paid"), allow_paid=True)
    assert route(conns(openrouter=["paid"]), FakeCatalog(rows), req).selected is None
    d = route(conns(paid=True, openrouter=["paid"]), FakeCatalog(rows), req)
    assert d.selected["usd_per_mtok_output"] == "2"
    d = route(
        conns(paid=True, openrouter=["unk"]),
        FakeCatalog(rows),
        RouteRequest(mode=FIXED, pinned=("openrouter", "unk"), allow_paid=True),
    )
    assert d.rejected[0]["reason"] == "price_unknown"
    d = route(
        conns(paid=True, openrouter=["paid"]),
        FakeCatalog(rows),
        RouteRequest(
            mode=FIXED,
            pinned=("openrouter", "paid"),
            allow_paid=True,
            max_usd_per_mtok_output=Decimal("1"),
        ),
    )
    assert d.rejected[0]["reason"] == "over_price_ceiling"


def test_fixed_mode_requires_pin_and_reports_unknown_provider():
    import pytest

    with pytest.raises(ValueError):
        route(conns(), FakeCatalog({}), RouteRequest(mode=FIXED))
    d = route(conns(), FakeCatalog({}), RouteRequest(mode=FIXED, pinned=("nope", "m")))
    assert d.rejected[0]["reason"] == "unknown_provider"


# --- auto-route / free providers -------------------------------------------------------------
def test_auto_free_never_selects_paid_even_with_every_paid_allowance():
    cat = FakeCatalog({"openrouter": {"rows": [row("paid", out="2"), row("free", out="0")]}})
    d = route(
        conns(paid=True, openrouter=["paid", "free"]),
        cat,
        RouteRequest(allow_paid=True, max_usd_per_mtok_output=Decimal("100")),
    )
    assert [r["model"] for r in d.ranked] == ["free"]
    assert d.rejected == [
        {"provider": "openrouter", "model": "paid", "reason": "not_provably_free"}
    ]


def test_auto_free_requires_proven_free_input_and_output_current_prices():
    rows = [
        row("out-only", out="0", inp="-"),
        row("stale", status="stale"),
        row("input-paid", out="0", inp="1"),
        row("ok"),
    ]
    d = route(
        conns(openrouter=[r["model"] for r in rows]),
        FakeCatalog({"openrouter": {"rows": rows}}),
        RouteRequest(),
    )
    assert [r["model"] for r in d.ranked] == ["ok"]
    assert {r["model"] for r in d.rejected} == {"out-only", "stale", "input-paid"}


def test_auto_free_only_uses_providers_daniel_approved():
    cat = FakeCatalog({"openrouter": {"rows": [row("a")]}, "groq": {"rows": [row("g")]}})
    c = conns(openrouter=["a"], groq=["g"])
    c["groq"] = c["groq"].with_models(["g"], auto_route_approved=False)
    d = route(c, cat, RouteRequest())
    assert d.selected["provider"] == "openrouter"
    assert {"provider": "groq", "model": "g", "reason": "auto_route_not_approved"} in d.rejected
    assert all(call[0] != "groq" for call in cat.calls)


def test_auto_free_pauses_instead_of_spending_when_nothing_is_free():
    cat = FakeCatalog({"openrouter": {"rows": [row("paid", out="1")]}})
    d = route(conns(paid=True, openrouter=["paid"]), cat, RouteRequest(allow_paid=True))
    assert d.selected is None and d.pause_reason == "no_free_provider"


# --- failover ---------------------------------------------------------------------------------
def setup_two():
    cat = FakeCatalog({"openrouter": {"rows": [row("a")]}, "groq": {"rows": [row("g")]}})
    return ModelRouter(conns(openrouter=["a"], groq=["g"]), cat)


def fail(router, req, current, kind, execution):
    return run(next_route(router, req, current, Failure(kind, execution)))


def test_switches_to_other_free_provider_and_tells_where_and_why():
    for kind in ("provider_unavailable", "free_limit_reached"):
        out = fail(setup_two(), RouteRequest(), ("openrouter", "a"), kind, "not_started")
        assert out.action == "switched" and out.target["provider"] == "groq"
        assert out.target["credential_ref"] == "4allpass:groq"
        assert out.notice["from"] == {"provider": "openrouter", "model": "a"}
        assert out.notice["to"] == {"provider": "groq", "model": "g"}
        assert out.notice["reason"] == kind and "groq" in out.notice["text"]


def test_pauses_when_no_free_provider_is_left_and_never_picks_paid():
    cat = FakeCatalog({"openrouter": {"rows": [row("a")]}, "groq": {"rows": [row("g", out="3")]}})
    r = ModelRouter(conns(paid=True, openrouter=["a"], groq=["g"]), cat)
    out = fail(
        r, RouteRequest(allow_paid=True), ("openrouter", "a"), "free_limit_reached", "not_started"
    )
    assert out.action == "paused" and out.reason == "no_free_provider" and out.target is None
    assert "pausiert" in out.notice["text"] and out.notice["to"] is None


def test_never_retries_blindly_after_something_executed_or_state_unknown():
    for execution, reason in (
        ("started", "attempt_may_have_executed"),
        ("unknown", "execution_state_unknown"),
    ):
        r = setup_two()
        out = fail(r, RouteRequest(), ("openrouter", "a"), "provider_unavailable", execution)
        assert (out.action, out.reason, out.target) == ("no_retry", reason, None)
        assert r.catalog.calls == []  # nothing was even looked up for a replacement


def test_fixed_mode_never_switches_on_failure():
    r = setup_two()
    out = fail(
        r,
        RouteRequest(mode=FIXED, pinned=("openrouter", "a")),
        ("openrouter", "a"),
        "provider_unavailable",
        "not_started",
    )
    assert (out.action, out.reason) == ("stay", "fixed_model") and r.catalog.calls == []


def test_other_errors_do_not_trigger_a_switch():
    out = fail(setup_two(), RouteRequest(), ("openrouter", "a"), "invalid_request", "not_started")
    assert (out.action, out.reason) == ("stay", "not_a_provider_failure")


def test_failed_provider_is_excluded_on_repeated_failover():
    r = setup_two()
    req = RouteRequest(exclude=("groq",))
    out = fail(r, req, ("openrouter", "a"), "provider_unavailable", "not_started")
    assert out.action == "paused"
    assert AUTO_FREE == req.mode


def test_both_price_components_required_and_all_tiers_count():
    for value in (None, "2", "NaN", "-1", "Infinity"):
        item = row("wrong")
        if value is None:
            item["prices"].pop(0)
        else:
            item["prices"].append(dict(item["prices"][0], amount=value))
        result = route(
            conns(groq=["wrong"]),
            FakeCatalog({"groq": {"rows": [item]}}),
            RouteRequest(mode=FIXED, pinned=("groq", "wrong")),
        )
        assert result.selected is None
        assert result.rejected[0]["reason"] == (
            "paid_not_allowed" if value == "2" else "price_unknown"
        )


def test_paid_input_zero_output_never_ranked_free():
    for tier in (False, True):
        item = row("priced", inp="0" if tier else "2", out="0")
        if tier:
            item["prices"].append(dict(item["prices"][0], amount="2"))
        catalog = FakeCatalog({"groq": {"rows": [item]}})
        for provider_paid in (False, True):
            connectors = conns(groq=["priced"], paid=provider_paid)
            for request_paid in (False, True):
                fixed = RouteRequest(mode=FIXED, pinned=("groq", "priced"), allow_paid=request_paid)
                decision = route(connectors, catalog, fixed)
                if provider_paid and request_paid:
                    assert decision.selected["free"] is False
                    assert decision.selected["usd_per_mtok_input"] == "2"
                    assert decision.selected["usd_per_mtok_output"] == "0"
                else:
                    assert decision.selected is None
                    assert decision.rejected[0]["reason"] == "paid_not_allowed"
                auto = route(connectors, catalog, RouteRequest(allow_paid=request_paid))
                assert auto.ranked == [] and auto.pause_reason == "no_free_provider"
                assert auto.rejected[0]["reason"] == "not_provably_free"


def test_conflicting_model_rows_do_not_hide_paid_input():
    rows = [row("same", inp="2", out="0"), row("same")]
    catalog = FakeCatalog({"groq": {"rows": rows}})
    for req in (RouteRequest(), RouteRequest(mode=FIXED, pinned=("groq", "same"))):
        decision = route(conns(groq=["same"]), catalog, req)
        assert not decision.ranked
        assert decision.rejected[0]["reason"] == "ambiguous_model"


def test_unverified_or_contradictory_evidence_excludes_free():
    from copy import deepcopy

    router = ModelRouter(conns(openrouter=["a"]), FakeCatalog({"openrouter": {"rows": [row("a")]}}))
    base = run(router.catalog.read_provider("openrouter", ["a"]))
    for change in (
        {"catalog_revision": None},
        {"provider": "groq"},
        {"status": "stale"},
        {"sync": {"synced": True}},
        {"unknown_model_ids": ["a"]},
    ):
        assert router.preview_catalog(RouteRequest(), base | change).selected is None
    changed = deepcopy(base)
    changed["models"][0]["provider"] = "groq"
    assert router.preview_catalog(RouteRequest(), changed).selected is None
    prices = base["models"][0]["prices"]
    prices.append(dict(prices[0], component="cache_read", amount="0.01"))
    assert router.preview_catalog(RouteRequest(), base).selected is None
