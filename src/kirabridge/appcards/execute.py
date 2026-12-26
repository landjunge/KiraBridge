"""`appcard.run`: one card action through the normal KiraBridge task, grant and root checks.

The card status is reported with the result. It does not decide whether the action runs:
the caller's KiraBridge permissions do.
"""

import asyncio
import inspect
import os
import stat
import tempfile
import time
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr

from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.filesystem_manager import PathScope

from . import runtime, schema

TIMEOUT = 20
# Finder objects are files and folders. Anything but a path would escape the root check.
PATH_APPS = ("com.apple.finder",)
TYPES = {"integer": int, "boolean": bool}
RUNNABLE = ("apple_event", "cli", "adapter")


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


def check_logic_project(project: str, scope: PathScope) -> None:
    """The reader opens fixed files inside the project; none may lead out of the roots."""
    for name in ("MetaData.plist", "ProjectData"):
        for found in Path(project).glob(f"Alternatives/*/{name}"):
            check_path(str(found), scope)


def may_probe(value: str, scope: PathScope) -> bool:
    """Whether this caller may learn that `value` exists or not.

    Outside the roots the text alone decides, so nothing there is touched. Behind a symlink,
    on a drive that is not attached or under an unreadable folder, absence proves nothing.
    """
    try:
        root, relative = scope.split(value)
        path = root / relative
        if path.parts[1:2] == ("Volumes",) and len(path.parts) > 2:
            os.lstat(Path(*path.parts[:3]))
        with scope.directory(str(root)):
            pass
        if not relative.parts:
            return True
        try:
            with scope.directory(str(path.parent)) as folder:
                found = os.stat(path.name, dir_fd=folder, follow_symlinks=False)
        except FileNotFoundError:
            return True
        except BridgeError as exc:
            # A folder that is gone inside an open root: the file really is missing.
            return exc.code == "not_found"
        return not stat.S_ISLNK(found.st_mode)
    except (BridgeError, OSError):
        return False


def missing_files(reader, project: str, scope: PathScope) -> dict:
    """The reader's own judgement, asked only about the paths the caller may probe.

    Filtering the answer would not do: the number of checked paths already tells which
    exist. Everything held back is reported as unresolved, never as missing.
    """
    data = dict(reader.metadata(project))
    held = []
    for name, paths in data.items():
        # The reader never judges the unused files; they must not show up as unresolved.
        unused = name == getattr(reader, "NOT_USED", "UnusedAudioFiles")
        if unused or not (name.endswith("Files") and isinstance(paths, list)):
            continue
        kept = []
        for path in paths:
            absolute = isinstance(path, str) and os.path.isabs(path) and "\0" not in path
            (held if absolute and not may_probe(path, scope) else kept).append(path)
        data[name] = kept
    found = reader.missing_files(data, project)
    return {**found, "unresolved": [*found["unresolved"], *held]}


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
        # The status of the route that will run, which need not be the best ranked one.
        "status": next(
            (r["status"] for r in routes.get(action["id"], []) if r["route"] == chosen), "unknown"
        ),
        "version": card["version"],
        "route_id": chosen,
        "targets": {
            name: args.params[name]
            for name, spec in action["params"].items()
            if spec["type"] in ("input_file", "output_file", "app_object")
        },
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
    if route["kind"] == "adapter":
        plan["values"] = dict(args.params)
        why, module, helper = runtime.adapter_runner(route["adapter"])
        if why is not None:
            raise BridgeError("adapter_unavailable", f"{route['adapter']} is not available: {why}")
        plan = {**plan, "card": card, "route": route}
        if route["adapter"] == "macos.logic":
            check_logic_project(plan["values"]["project"], scope)
            return {**plan, "reader": module, "scope": scope}
        if route["adapter"] == "macos.logic.live":
            # The one operation that takes a file path stays inside the caller's roots.
            if route["operation"] == "open_project":
                check_logic_project(plan["values"]["path"], scope)
            return {**plan, "live": module}
        return {**plan, "photokit": module, "helper": helper}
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
    return {
        **plan,
        "card": card,
        "shared": shared,
        "adapter": adapter,
        "steps": [("launch", {}), step],
    }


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


def run_logic(plan: dict) -> dict:
    """Read one value from a Logic project's files through the Atlas reader."""
    reader = plan["reader"]
    try:
        if plan["route"]["operation"] == "missing_files":
            value = missing_files(reader, plan["values"]["project"], plan["scope"])
            return {"success": True, "value": value}
        reply = reader.run(plan["route"], plan["values"])
    except (reader.Blocked, KeyError, OSError) as exc:
        return {"success": False, "error": str(exc).split(":")[0], "outcome": "rejected"}
    if not reply["accepted"]:
        # Only the code: the detail may name files of the project.
        error = str(reply.get("error")).split(":")[0]
        return {"success": False, "error": error, "outcome": "rejected"}
    return {"success": True, "value": reply.get("value")}


def run_logic_live(plan: dict) -> dict:
    """One operation on the open Logic project. A write is made once, never retried."""
    live = plan["live"]
    try:
        reply = live.run(plan["route"], plan["values"])
    except live.Uncertain:
        raise UncertainExecution("appcard_outcome_unknown", "Check Logic; do not repeat") from None
    except (live.Blocked, KeyError) as exc:
        return {"success": False, "error": str(exc).split(":")[0], "outcome": "rejected"}
    if not reply["accepted"]:
        error = str(reply.get("error")).split(":")[0]
        # A value that was not reached has changed something: report where it stands.
        if error == "value_not_reached":
            value = reply.get("value")
            return {"success": False, "error": error, "outcome": "failed", "value": value}
        return {"success": False, "error": error, "outcome": "rejected"}
    return {"success": True, "value": reply.get("value")}


def run_adapter(plan: dict) -> dict:
    """One library adapter operation through the tested Atlas module. Never retried."""
    if plan["route"].get("adapter") == "macos.logic":
        return run_logic(plan)
    if plan["route"].get("adapter") == "macos.logic.live":
        return run_logic_live(plan)
    photokit = plan["photokit"]
    try:
        reply = photokit.run(plan["route"], plan["values"], helper=plan["helper"])
    except photokit.Uncertain:
        # Includes a declined or unanswered system dialog: no other way is tried.
        raise UncertainExecution("appcard_outcome_unknown", "Check Photos; do not repeat") from None
    except photokit.Blocked as exc:
        # Only the code: the detail may quote library content.
        return {"success": False, "error": str(exc).split(":")[0], "outcome": "unavailable"}
    if not reply["accepted"]:
        error = str(reply.get("error")).split(":")[0]
        return {"success": False, "error": error, "outcome": "rejected"}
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


def describe_path(value: str) -> dict:
    try:
        found = os.stat(value, follow_symlinks=False)
    except FileNotFoundError:
        return {"exists": False}
    except OSError:
        return {"exists": None}
    folder = stat.S_ISDIR(found.st_mode)
    return {
        "exists": True,
        "kind": "directory" if folder else "file",
        **({} if folder else {"bytes": found.st_size}),
    }


def preflight(args: AppCardRunInput, scope: PathScope) -> dict:
    """Everything `run` checks before the first effect, and nothing after it. No app is
    started, asked or changed; whether an app object exists is therefore not known here.
    """
    problem = None
    plan = None
    try:
        plan = prepare(args, scope)
        if plan["kind"] == "cli":
            runner = plan["runner"]
            try:
                runner.check_values(plan["card"], plan["route"], plan["values"])
            except (runner.Blocked, ValueError) as exc:
                problem = {"code": "rejected_by_runner", "message": str(exc)}
    except BridgeError as exc:
        problem = {"code": exc.code, "message": str(exc)}
    result = {
        "card_id": args.card_id,
        "action_id": args.action_id,
        "ready": problem is None,
        "problems": [problem] if problem else [],
        "executed": False,
    }
    if plan is None:
        return result
    action = next(
        a for a in runtime.find(args.card_id)["card"]["actions"] if a["id"] == args.action_id
    )
    targets = []
    for name, value in plan["targets"].items():
        kind = action["params"][name]["type"]
        path = isinstance(value, str) and value.startswith("/")
        entry = {"parameter": name, "value": value}
        # check_params has already held every path against the caller's roots.
        if path and (kind != "app_object" or plan["card"]["app"]["id"] in PATH_APPS):
            entry.update(checked=True, **describe_path(value))
        else:
            entry.update(checked=False, reason="only the app itself knows its objects")
        targets.append(entry)
    return {
        **result,
        "card_version": plan["version"],
        "card_status": plan["status"],
        "route": {"id": plan["route_id"], "kind": plan["kind"]},
        "effect": action.get("effect", "read"),
        "on_existing": action.get("on_existing"),
        "targets": targets,
    }


async def execute_appcard(args, scope, running):
    plan = await asyncio.to_thread(prepare, args, scope)
    await running(
        {
            "evidence_type": f"appcard_{ {'cli': 'tool'}.get(plan['kind'], plan['kind']) }",
            "card": args.card_id,
            "action": args.action_id,
            "automatic_retry": False,
        }
    )
    begun = time.monotonic()
    runners = {"cli": run_tool, "adapter": run_adapter}
    result = await asyncio.to_thread(runners.get(plan["kind"], dispatch), plan)
    return {
        **result,
        "card_id": args.card_id,
        "action_id": args.action_id,
        "card_status": plan["status"],
        "card_version": plan["version"],
        "route": {"id": plan["route_id"], "kind": plan["kind"]},
        "targets": plan["targets"],
        "duration_ms": round((time.monotonic() - begun) * 1000),
        # Success is what the app or program answered. No result on disk or in the app
        # was checked afterwards.
        "verification": "reply_only" if result.get("success") else "none",
    }
