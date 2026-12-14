"""Read-only, principal-scoped model details before an agent task is constructed."""

from kirabridge.bridge_core.models import BridgeError
from kirabridge.model_router import FIXED, OPENROUTER, ModelRouter, RouteRequest
from kirabridge.openrouter_models import OPENROUTER_FREE_MODELS, OPENROUTER_TOOL_MODELS


def auto_connector(config, tools=False):
    """Only locally configured, reviewed candidates can enter an automatic route."""
    allowed = OPENROUTER_FREE_MODELS
    if tools:
        allowed = allowed & OPENROUTER_TOOL_MODELS
    models = dict.fromkeys([config.model, *config.openrouter_fallback_models])
    return OPENROUTER.with_models(
        [m for m in models if m in allowed], auto_route_approved=config.openrouter_auto_free
    )


async def preview(bridge, principal, provider, offset=0, model=None):
    scope = bridge.security.principal(principal, "agent.inspect")
    if (
        provider not in ("openrouter", "groq")
        or type(offset) is not int
        or not 0 <= offset <= 10000
        or (model is not None and (offset or not model.strip() or len(model) > 256))
    ):
        raise BridgeError("invalid_catalog_page", "Expected a provider and page or exact model")
    reader = bridge.agents.tollgate_model_catalog
    catalog = (
        await reader.read_provider(provider, [model])
        if model is not None
        else await reader.read_page(provider, offset)
    )
    choices = {}
    approved = {}
    if provider == "openrouter":
        for agent in bridge.agents.inventory(scope.agents)["agents"]:
            if agent["kind"] != "openrouter_api" or not agent["adapter_available"]:
                continue
            name = agent["id"]
            config = bridge.config.agents[name]
            for item in agent["selectable_models"]:
                choices.setdefault(item["id"], []).append(name)
            connector = auto_connector(config)
            if connector.auto_route_approved:
                for key in connector.candidate_models:
                    approved.setdefault(key, []).append(name)
    elif provider == "groq":
        for agent in bridge.agents.inventory(scope.agents)["agents"]:
            if agent["kind"] == "groq_api" and agent["adapter_available"]:
                choices.setdefault(agent["configured_model"], []).append(agent["id"])
    rows = catalog["models"]
    keys = [m["model"] for m in rows if m["model"] in approved]
    connector = OPENROUTER.with_models(keys, auto_route_approved=bool(keys))
    decision = ModelRouter({"openrouter": connector}, reader).preview_catalog(
        RouteRequest(), catalog
    )
    rejected = {m["model"]: m["reason"] for m in decision.rejected}
    for row in rows:
        key = row["model"]
        row["local_agents"] = choices.get(key, [])
        row["auto_free_agents"] = approved.get(key, [])
        row["free_route_exclusion"] = (
            rejected.get(key)
            if key in approved
            else "auto_route_not_approved"
            if key in choices
            else "no_local_route"
        )
    return {
        "schema": "kirabridge.model-preview.v1",
        "catalog": catalog,
        "pinned": {"provider": provider, "model": model} if model is not None else None,
        "mode": FIXED if model is not None else "catalog",
        "free_candidates": [] if model is not None else decision.ranked,
        "credential_status": "unverified",
        "provider_availability": "unverified",
        "task_authorization": "not_requested",
        "execution_started": False,
    }
