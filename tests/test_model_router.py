import asyncio
from decimal import Decimal

from kirabridge.model_router import GROQ, OPENROUTER, ModelRouter, RouteRequest, default_connectors


def row(
    model,
    caps=("text",),
    out="0",
    ctx=8000,
    lifecycle="active",
    unit="USD per 1M tokens",
    status="current",
):
    prices = (
        []
        if out is None
        else [
            {
                "component": "output",
                "amount": out,
                "currency": "USD",
                "unit": unit,
                "status": status,
            }
        ]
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
            "models": d.get("rows", []),
            "unknown_model_ids": d.get("unknown", []),
            "catalog_revision": {"revision": 1},
        }


def run(router, req):
    return asyncio.run(router.route(req))


def conns(**kw):
    c = default_connectors(**kw)
    return c


def test_providers_are_separate_connectors_with_own_endpoint_and_credential():
    assert OPENROUTER.endpoint != GROQ.endpoint
    assert OPENROUTER.credential_ref != GROQ.credential_ref
    cat = FakeCatalog({"openrouter": {"rows": [row("a:free")]}, "groq": {"rows": [row("g1")]}})
    d = run(ModelRouter(conns(openrouter=["a:free"], groq=["g1"]), cat), RouteRequest())
    assert sorted(cat.calls) == [("groq", ("g1",)), ("openrouter", ("a:free",))]
    refs = {r["provider"]: r["credential_ref"] for r in d.ranked}
    assert refs == {"openrouter": "4allpass:openrouter", "groq": "4allpass:groq"}
    assert "key" not in str(d.ranked).lower().replace("credential_ref", "")


def test_free_ranked_before_paid_and_paid_needs_both_allowances():
    c = conns(openrouter=["paid", "free"])
    c["openrouter"] = c["openrouter"].with_models(["paid", "free"], allow_paid=True)
    cat = FakeCatalog({"openrouter": {"rows": [row("paid", out="2"), row("free", out="0")]}})
    d = run(ModelRouter(c, cat), RouteRequest(allow_paid=True))
    assert [r["model"] for r in d.ranked] == ["free", "paid"]
    d = run(ModelRouter(c, cat), RouteRequest(allow_paid=False))
    assert [r["model"] for r in d.ranked] == ["free"]
    assert d.rejected == [{"provider": "openrouter", "model": "paid", "reason": "paid_not_allowed"}]


def test_rejections_are_catalogue_facts_with_reasons():
    cat = FakeCatalog(
        {
            "groq": {
                "rows": [
                    row("old", lifecycle="retired"),
                    row("vision-less", caps=("audio",)),
                    row("tiny", ctx=100),
                    row("ok", ctx=50000),
                ],
                "unknown": ["mystery"],
            }
        }
    )
    d = run(
        ModelRouter(conns(groq=["old", "vision-less", "tiny", "ok", "mystery", "gone"]), cat),
        RouteRequest(min_context=1000),
    )
    assert d.selected["model"] == "ok"
    assert {r["model"]: r["reason"] for r in d.rejected} == {
        "old": "retired",
        "vision-less": "capability_missing",
        "tiny": "context_too_small",
        "mystery": "capabilities_unknown",
        "gone": "not_in_catalog",
    }


def test_price_unknown_and_ceiling_and_units():
    c = conns(groq=["unk", "dear", "cheap"])
    c["groq"] = c["groq"].with_models(["unk", "dear", "cheap"], allow_paid=True)
    cat = FakeCatalog(
        {
            "groq": {
                "rows": [
                    row("unk", out=None),
                    row("dear", out="9"),
                    row("cheap", out="0.0005", unit="USD per 1K tokens"),
                ]
            }
        }
    )
    d = run(
        ModelRouter(c, cat), RouteRequest(allow_paid=True, max_usd_per_mtok_output=Decimal("1"))
    )
    assert d.selected["model"] == "cheap" and d.selected["usd_per_mtok_output"] == "0.5000"
    assert {r["model"]: r["reason"] for r in d.rejected} == {
        "unk": "price_unknown",
        "dear": "over_price_ceiling",
    }


def test_stale_price_is_not_treated_as_free():
    c = conns(groq=["m"])
    c["groq"] = c["groq"].with_models(["m"], allow_paid=True)
    cat = FakeCatalog({"groq": {"rows": [row("m", out="0", status="stale")]}})
    d = run(ModelRouter(c, cat), RouteRequest(allow_paid=True))
    assert d.selected is None and d.rejected[0]["reason"] == "price_unknown"


def test_unavailable_catalogue_is_explicit_and_other_provider_still_routes():
    cat = FakeCatalog({"groq": {"rows": [row("g")]}})
    d = run(ModelRouter(conns(openrouter=["a"], groq=["g"]), cat), RouteRequest())
    assert d.sources["openrouter"]["status"] == "unavailable"
    assert d.sources["openrouter"]["reason"] == "catalog_unavailable"
    assert d.selected["model"] == "g"
    assert {"provider": "openrouter", "model": "a", "reason": "not_in_catalog"} in d.rejected


def test_provider_filter_and_empty_connectors_not_queried():
    cat = FakeCatalog({"groq": {"rows": [row("g")]}, "openrouter": {"rows": [row("a")]}})
    d = run(
        ModelRouter(conns(openrouter=["a"], groq=["g"]), cat), RouteRequest(providers=("groq",))
    )
    assert [r["provider"] for r in d.ranked] == ["groq"] and cat.calls == [("groq", ("g",))]
