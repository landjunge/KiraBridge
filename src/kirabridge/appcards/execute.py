"""`appcard.run`: one card action through the normal KiraBridge task, grant and root checks.

The card status is reported with the result. It does not decide whether the action runs:
the caller's KiraBridge permissions do.
"""

import asyncio
import inspect
import os
import stat
import tempfile
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr

from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.filesystem_manager import PathScope

from . import runtime, schema

TIMEOUT = 20
# Finder objects are files and folders. Anything but a path would escape the root check.
PATH_APPS = ("com.apple.finder",)
TYPES = {"integer": int, "boolean": bool}
RUNNABLE = ("apple_event", "cli")


class AppCardRunInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    card_id: str = Field(min_length=1, max_length=128)
    action_id: str = Field(min_length=1, max_length=128)
    params: dict[str, StrictBool | StrictInt | StrictStr] = Field(
        default_factory=dict, max_length=16
    )


def check_path(value: str, scope: PathScope) -> None:
    """Refuse relative paths, anything outside the caller's roots and any symlink on the way."""
    root, relative = scope.split(value)
    if not relative.parts:
        with scope.directory(str(root)):
            return
    with scope.directory(str((root / relative).parent)) as folder:
        try:
            found = os.stat(relative.name, dir_fd=folder, follow_symlinks=False)
        except FileNotFoundError:
            return
        if stat.S_ISLNK(found.st_mode):
            raise BridgeError("path_denied", "Symlinks are not followed")


def check_params(card: dict, action: dict, values: dict, scope: PathScope) -> None:
    if set(values) != set(action["params"]):
        raise BridgeError(
            "invalid_arguments", f"Parameters required: {', '.join(sorted(action['params']))}"
        )
    tool = any(r["kind"] == "cli" for r in action["routes"])
    for name, spec in action["params"].items():
        value, kind = values[name], TYPES.get(spec["type"], str)
        if type(value) is not kind or (spec["type"] == "choice" and value not in spec["choices"]):
            raise BridgeError("invalid_arguments", f"{name}: expected {spec['type']}")
        if spec["type"] == "integer" and not (
            spec.get("min", value) <= value <= spec.get("max", value)
        ):
            raise BridgeError("invalid_arguments", f"{name}: outside the allowed range")
        if spec["type"] in ("input_file", "output_file"):
            check_path(value, scope)
        elif spec["type"] == "app_object":
            if value.startswith("/") or card["app"]["id"] in PATH_APPS:
                check_path(value, scope)
        elif tool and kind is str:
            # A tool may open any argument as a file, whatever the card calls it.
            if ".." in Path(value).parts:
                raise BridgeError("path_denied", f"{name}: '..' is not allowed here")
            if value.startswith(("/", "~")):
                check_path(value, scope)


def prepare(args: AppCardRunInput, scope: PathScope) -> dict:
    """Resolve card, app, route and executing code. Nothing is run here."""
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
    kinds = {r["id"]: r["kind"] for r in action["routes"]}
    order = [r["route"] for r in routes.get(action["id"], [])] or list(kinds)
    chosen = next((i for i in order if kinds[i] in RUNNABLE), None)
    if chosen is None:
        raise BridgeError("unsupported_route", "No route of this action has a reviewed runner")
    route = next(r for r in action["routes"] if r["id"] == chosen)
    plan = {
        "kind": route["kind"],
        "status": next((r["status"] for r in routes.get(action["id"], [])), "unknown"),
        "version": card["version"],
    }
    if route["kind"] == "cli":
        modules = runtime.atlas_modules()
        if modules is None:
            raise BridgeError("runner_unavailable", "KiraBridge App Atlas runner is not installed")
        values = {k: str(v).lower() if type(v) is bool else str(v) for k, v in args.params.items()}
        return {
            **plan,
            "runner": modules[0],
            "card": card,
            "route": route,
            "values": values,
        }
    modules = runtime.adapter_modules()
    if modules is None:
        raise BridgeError("adapter_unavailable", "KiraBridge App Adapters is not installed")
    shared, apple_events = modules
    try:
        adapter = apple_events.AppleEventsAdapter.for_app(app["bundle"])
    except shared.AdapterError as exc:
        raise BridgeError("adapter_unavailable", exc.code) from None
    translator = runtime.atlas_apple_translation()
    atlas = runtime.atlas_modules() if translator is not None else None
    if card["format"] == schema.FORMAT_2 and (translator is None or atlas is None):
        raise BridgeError("runner_unavailable", "The tested App Atlas translator is not installed")
    if translator is not None and atlas is not None:
        # The installed Atlas owns the app-specific translation for both card
        # formats. Old packages without Atlas retain their original v1 adapter.
        runner = atlas[0]
        if adapter.bundle_id != card["app"]["id"]:
            raise BridgeError("app_unavailable", "Installed application's identity does not match")
        # AppAtlas' app robot supplies typed values (unlike the CLI text runner).
        # In particular False and 1 must not become the strings "False" and "1".
        values = args.params
        try:
            runner.check_values(card, route, values)
            step = translator.translate(card["app"]["id"], route, values)
        except (KeyError, ValueError, shared.AdapterError, translator.Blocked):
            raise BridgeError(
                "unsupported_route", "The tested Atlas translator rejected this action"
            ) from None
    else:
        translate = apple_events.from_atlas_route
        extra = (
            {"bundle_id": card["app"]["id"]}
            if "bundle_id" in inspect.signature(translate).parameters
            else {}
        )
        try:
            step = translate(route, args.params, **extra)
        except (KeyError, ValueError, shared.AdapterError):
            raise BridgeError(
                "unsupported_route", "The installed adapters cannot translate this action"
            ) from None
    return {**plan, "shared": shared, "adapter": adapter, "steps": [("launch", {}), step]}


def run_tool(plan: dict) -> dict:
    """One program call through the tested runner, in an empty private folder."""
    runner = plan["runner"]
    with tempfile.TemporaryDirectory(prefix="kirabridge-card-") as folder:
        try:
            reply = runner.run(plan["card"], plan["route"], plan["values"], Path(folder))
        except runner.Uncertain:
            raise UncertainExecution(
                "appcard_outcome_unknown", "Check the files; do not repeat"
            ) from None
        except runner.Blocked as exc:
            return {"success": False, "error": str(exc), "outcome": "rejected"}
    if not reply["accepted"]:
        return {"success": False, "error": reply.get("error"), "outcome": "failed"}
    return {"success": True, "value": reply.get("value")}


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
    tool = plan["kind"] == "cli"
    await running(
        {
            "evidence_type": "appcard_tool" if tool else "appcard_apple_event",
            "card": args.card_id,
            "action": args.action_id,
            "automatic_retry": False,
        }
    )
    result = await asyncio.to_thread(run_tool if tool else dispatch, plan)
    return {**result, "card_status": plan["status"], "card_version": plan["version"]}
