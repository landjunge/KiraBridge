"""`appcard.run`: one card action through the normal KiraBridge task, grant and root checks.

The card status is reported with the result. It does not decide whether the action runs:
the caller's KiraBridge permissions do.
"""

import asyncio

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr

from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.filesystem_manager import PathScope

from . import runtime, schema

TIMEOUT = 20
# Finder objects are files and folders. Anything but a path would escape the root check.
PATH_APPS = ("com.apple.finder",)
TYPES = {"integer": int, "boolean": bool}


class AppCardRunInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    card_id: str = Field(min_length=1, max_length=128)
    action_id: str = Field(min_length=1, max_length=128)
    params: dict[str, StrictBool | StrictInt | StrictStr] = Field(
        default_factory=dict, max_length=16
    )


def check_params(card: dict, action: dict, values: dict, scope: PathScope) -> None:
    if set(values) != set(action["params"]):
        raise BridgeError(
            "invalid_arguments", f"Parameters required: {', '.join(sorted(action['params']))}"
        )
    for name, spec in action["params"].items():
        value, kind = values[name], TYPES.get(spec["type"], str)
        if type(value) is not kind or (spec["type"] == "choice" and value not in spec["choices"]):
            raise BridgeError("invalid_arguments", f"{name}: expected {spec['type']}")
        if spec["type"] not in ("app_object", "input_file", "output_file"):
            continue
        if value.startswith("/") or spec["type"] != "app_object" or card["app"]["id"] in PATH_APPS:
            # Refuses relative paths and anything outside the caller's roots, without symlinks.
            root, relative = scope.split(value)
            with scope.directory(str((root / relative).parent if relative.parts else root)):
                pass


def prepare(args: AppCardRunInput, scope: PathScope) -> dict:
    """Resolve card, app, route and adapter. Nothing is sent to the app here."""
    try:
        item = runtime.find(args.card_id)
        card = item["card"]
        action = next((a for a in card["actions"] if a["id"] == args.action_id), None)
        if action is None:
            raise BridgeError("not_found", "Card has no such action")
        check_params(card, action, args.params, scope)
        app, routes = runtime.ranked(item)
    except schema.CardError as exc:
        raise BridgeError("not_found", str(exc)) from None
    if app is None:
        raise BridgeError("app_unavailable", "The card's app is not installed on this computer")
    modules = runtime.adapter_modules()
    if modules is None:
        raise BridgeError("adapter_unavailable", "KiraBridge App Adapters is not installed")
    kinds = {r["id"]: r["kind"] for r in action["routes"]}
    order = [r["route"] for r in routes.get(action["id"], [])] or list(kinds)
    chosen = next((i for i in order if kinds[i] == "apple_event"), None)
    if chosen is None:
        raise BridgeError("unsupported_route", "No route of this action has a reviewed runner")
    shared, apple_events = modules
    try:
        adapter = apple_events.AppleEventsAdapter.for_app(app["bundle"])
    except shared.AdapterError as exc:
        raise BridgeError("adapter_unavailable", exc.code) from None
    status = next((r["status"] for r in routes.get(action["id"], [])), "unknown")
    route = next(r for r in action["routes"] if r["id"] == chosen)
    return {
        "shared": shared,
        "adapter": adapter,
        "status": status,
        "version": card["version"],
        "steps": [("launch", {}), apple_events.from_atlas_route(route, args.params)],
    }


def dispatch(plan: dict) -> dict:
    """Each step once, granting exactly the permission that step needs."""
    shared, adapter = plan["shared"], plan["adapter"]
    for operation, params in plan["steps"]:
        wanted = adapter.operations.get(operation)
        if wanted is None:
            return {"success": False, "error": "unknown_operation"}
        reply = shared.invoke(
            adapter,
            operation,
            params,
            timeout=TIMEOUT,
            grants={shared.permission(adapter, wanted)},
        )
        if reply.status == "unknown":
            raise UncertainExecution("appcard_outcome_unknown", "Check the app; do not repeat")
        if reply.status != "ok":
            # Adapter detail may quote document content, so only its code leaves here.
            return {"success": False, "error": reply.error, "outcome": reply.status}
    return {"success": True, "value": (reply.data or {}).get("value")}


async def execute_appcard(args, scope, running):
    plan = await asyncio.to_thread(prepare, args, scope)
    await running(
        {
            "evidence_type": "appcard_apple_event",
            "card": args.card_id,
            "action": args.action_id,
            "automatic_retry": False,
        }
    )
    result = await asyncio.to_thread(dispatch, plan)
    return {**result, "card_status": plan["status"], "card_version": plan["version"]}
