"""`appcard.run`: one card action through the normal KiraBridge task, grant and root checks.

The card status is reported with the result. It does not decide whether the action runs:
the caller's KiraBridge permissions do.
"""

import asyncio
import inspect
import json
import os
import plistlib
import secrets
import stat
import subprocess
import tempfile
import time
import unicodedata
from pathlib import Path
from xml.parsers.expat import ExpatError

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    model_validator,
)

from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.filesystem_manager import PathScope

from . import finder, library, logic_session, note_move, optimal, runtime, schema
from .status import PROVEN

TIMEOUT = 20
# Finder objects are files and folders. Anything but a path would escape the root check.
PATH_APPS = ("com.apple.finder",)
TYPES = {"integer": int, "boolean": bool}


class AppCardRunInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    card_id: str | None = Field(default=None, min_length=1, max_length=128)
    action_id: str | None = Field(default=None, min_length=1, max_length=128)
    expected_package_sha256: StrictStr | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{64}$",
        description="With explicit card_id and action_id, require this exact package.",
    )
    app: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="Instead of card_id and action_id: app name or bundle id, with intent",
    )
    intent: str | None = Field(default=None, min_length=1, max_length=200)
    params: dict[str, StrictBool | StrictInt | StrictStr] = Field(
        default_factory=dict, max_length=16
    )

    @model_validator(mode="after")
    def one_way_to_name_the_action(self):
        given = (self.card_id, self.action_id, self.app, self.intent)
        if tuple(v is not None for v in given) not in (
            (True, True, False, False),
            (False, False, True, True),
        ):
            raise ValueError("Give card_id and action_id, or app and intent")
        if self.expected_package_sha256 is not None and self.card_id is None:
            raise ValueError("A package pin requires card_id and action_id")
        return self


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


def allowed_path(value: str, scope: PathScope) -> bool:
    try:
        check_path(value, scope)
    except (BridgeError, OSError):
        return False
    return True


def check_param_values(action: dict, values: dict, optional: list | tuple = ()) -> None:
    """Validate names and literal values before resolving any paths or bound objects."""
    expected = set(action["params"])
    given = set(values) | set(optional)
    if given != expected:
        raise BridgeError(
            "invalid_arguments",
            f"Parameters required: {', '.join(sorted(set(action['params']) - set(optional)))}"
            + (f"; optional: {', '.join(sorted(optional))}" if optional else ""),
        )
    for name, spec in action["params"].items():
        if name not in values:
            continue
        value, kind = values[name], TYPES.get(spec["type"], str)
        if type(value) is not kind or (spec["type"] == "choice" and value not in spec["choices"]):
            raise BridgeError("invalid_arguments", f"{name}: expected {spec['type']}")
        if spec["type"] == "integer" and not (
            spec.get("min", value) <= value <= spec.get("max", value)
        ):
            raise BridgeError("invalid_arguments", f"{name}: outside the allowed range")


def check_params(
    card: dict, action: dict, values: dict, scope: PathScope, optional: list | tuple = ()
) -> None:
    check_param_values(action, values, optional)
    tool = any(r["kind"] == "cli" for r in action["routes"])
    for name, spec in action["params"].items():
        if name not in values:
            continue
        value = values[name]
        if spec["type"] in ("input_file", "output_file"):
            check_path(value, scope)
        elif spec["type"] == "app_object":
            if value.startswith("/") or card["app"]["id"] in PATH_APPS:
                check_path(value, scope)
        elif tool and isinstance(value, str):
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


def prepare(args: AppCardRunInput, scope: PathScope, *, batch: bool = False) -> dict:
    """Resolve card, app, route and executing code. Nothing is run here."""
    card_id, action_id = args.card_id, args.action_id
    if card_id is None and not batch:
        args = args.model_copy(update={"params": optimal.spelled(args.app, args.params)})
        card_id, action_id = optimal.identify(args.app, args.intent, args.params)
    try:
        if batch:
            # runtime.find syncs configured sources, which can import new packages.
            platform = runtime.host_platform()
            item = library.card(runtime.store(), platform, card_id)
            if item is None or item["card"]["platform"] != platform:
                raise BridgeError("not_found", "Card is not installed for this platform")
        else:
            item = runtime.find(card_id)
        if args.expected_package_sha256 is not None and (
            item.get("sha256") != args.expected_package_sha256
        ):
            raise BridgeError("card_changed", "Card package changed. Read the card again.")
        card = item["card"]
        action = next((a for a in card["actions"] if a["id"] == action_id), None)
        if action is None:
            raise BridgeError("not_found", "Card has no such action")
        if action["routes"][0].get("adapter") in runtime.SCRIPTED:
            args = args.model_copy(update={"params": optimal.placed(action, args.params)})
        pathway = runtime.atlas_pathway()
        # Only the selected action can run. Keep all its routes and receipts,
        # and the full validated card for translation and execution.
        app, routes = runtime.ranked({**item, "card": {**card, "actions": [action]}})
        chosen, route = runtime.run_route(action, routes)
        # A replaced package must never turn a Finder getter into a write.
        if card_id == "macos.com.apple.finder" and action_id.startswith(
            ("get.file.", "get.folder.")
        ):
            if not (
                card["app"]["id"] == "com.apple.finder"
                and action["effect"] == "read"
                and action["params"].get("object", {}).get("type") == "app_object"
                and route.get("kind") == "apple_event"
                and route.get("command") == "get"
            ):
                raise BridgeError("unsupported_route", "Expected a read-only Finder property")
        # Which targets may be left out depends on the route that will run.
        optional = optimal.may_omit(pathway, action, route)
        if card["app"]["id"] in PATH_APPS:
            # A file is never a default; a bare name is looked up inside the caller's folders.
            optional = []
            if not batch:
                params = finder.by_name(
                    action, args.params, scope, lambda p: allowed_path(p, scope)
                )
                args = args.model_copy(update={"params": params})
        if batch:
            # Never infer one step's target from an app default or another step.
            for name, spec in action["params"].items():
                if spec["type"] == "app_object":
                    value = args.params.get(name)
                    if not isinstance(value, str) or not value.strip():
                        raise BridgeError("invalid_arguments", f"{name}: explicit target required")
        check_params(card, action, args.params, scope, optional)
    except schema.CardError as exc:
        raise BridgeError("not_found", str(exc)) from None
    if app is None:
        raise BridgeError("app_unavailable", "The card's app is not installed on this computer")
    if chosen is None:
        raise BridgeError("unsupported_route", "No route of this action has a reviewed runner")
    plan = {
        "card_id": card_id,
        "package_sha256": item.get("sha256"),
        "app_revision": [card["app"]["id"], app.get("version"), app.get("build")],
        "action_id": action_id,
        "action": action,
        "open": [name for name in optional if name not in args.params],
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
            if spec["type"] in ("input_file", "output_file", "app_object") and name in args.params
        },
    }
    if route["kind"] == "cli":
        modules = runtime.atlas_modules()
        if modules is None:
            raise BridgeError("runner_unavailable", "KiraBridge App Atlas runner is not installed")
        if not runtime.companion_available(modules[0], route["tool"]):
            raise BridgeError("runner_unavailable", f"Missing App Atlas helper: {route['tool']}")
        values = {k: str(v).lower() if type(v) is bool else str(v) for k, v in args.params.items()}
        return {
            **plan,
            "runner": modules[0],
            "scope": scope,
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
        if route["adapter"] in runtime.SCRIPTED:
            return {**plan, "script": module, "app_name": runtime.SCRIPTED[route["adapter"]][1]}
        if route["adapter"] in runtime.LOGIC_OPEN:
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

        def translate(selected, values):
            try:
                runner.check_values(card, selected, values)
                return translator.translate(card["app"]["id"], selected, values)
            except (KeyError, ValueError, shared.AdapterError, translator.Blocked):
                raise BridgeError(
                    "unsupported_route", "The tested Atlas translator rejected this action"
                ) from None
    else:
        legacy = apple_events.from_atlas_route
        extra = (
            {"bundle_id": card["app"]["id"]}
            if "bundle_id" in inspect.signature(legacy).parameters
            else {}
        )

        def translate(selected, values):
            try:
                return legacy(selected, values, **extra)
            except (KeyError, ValueError, shared.AdapterError):
                raise BridgeError(
                    "unsupported_route", "The installed adapters cannot translate this action"
                ) from None

    return {
        **plan,
        "card": card,
        "shared": shared,
        "adapter": adapter,
        "route": route,
        "pathway": pathway,
        "timeout": TIMEOUT,
        "values": dict(args.params),
        "translate": translate,
        "check": lambda values: check_params(card, action, values, scope),
        "scope": scope,
        "finder_allowed": lambda path: allowed_path(path, scope),
        # With a target still open there is nothing to translate before the app was asked.
        "steps": [] if plan["open"] else [("launch", {}), translate(route, args.params)],
    }


def _spotlight_report(plan: dict, folder: Path) -> dict:
    """Only publish a Spotlight answer that matches the actual file."""
    route, values = plan["route"], plan["values"]
    report = folder / "metadata"
    target = Path(values["target"])
    if target.exists() or target.is_symlink():
        return {"success": False, "error": "target already exists", "outcome": "rejected"}
    reply = plan["runner"].run(plan["card"], route, {**values, "target": str(report)}, folder)
    if not reply["accepted"]:
        return {"success": False, "error": "spotlight_lookup_failed", "outcome": "failed"}
    try:
        source = Path(values["source"])
        info = source.stat(follow_symlinks=False)
        expected = source.name if route["args"][2] == "kMDItemFSName" else str(info.st_size)
        answer = report.read_bytes().decode("utf-8")
        if not stat.S_ISREG(info.st_mode) or unicodedata.normalize(
            "NFC", answer
        ) != unicodedata.normalize("NFC", expected):
            return {
                "success": False,
                "error": "spotlight_metadata_unconfirmed",
                "outcome": "failed",
            }
    except (OSError, UnicodeError):
        return {"success": False, "error": "spotlight_metadata_unavailable", "outcome": "failed"}
    try:
        with target.open("xb") as handle:
            handle.write(answer.encode("utf-8"))
    except FileExistsError:
        return {"success": False, "error": "target already exists", "outcome": "rejected"}
    except OSError:
        raise UncertainExecution("appcard_outcome_unknown", "Check the output file") from None
    return {"success": True, "value": reply.get("value")}


def _sips_dimension(plan: dict, folder: Path) -> dict:
    """sips can exit zero with a placeholder instead of a pixel count."""
    route, values = plan["route"], plan["values"]
    report = folder / "dimension"
    target = values["target"]
    conflict = {"success": False, "error": "target already exists", "outcome": "rejected"}
    invalid = {"success": False, "error": "image_dimension_unavailable", "outcome": "failed"}
    with plan["scope"].parent(target) as (parent, name):
        try:
            os.stat(name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            return conflict
        reply = plan["runner"].run(plan["card"], route, {**values, "target": str(report)}, folder)
        if not reply["accepted"]:
            return invalid
        try:
            data = report.read_bytes()
        except OSError:
            return invalid
        lines = data.splitlines()
        field = route["args"][1].encode() + b":"
        if len(lines) != 2 or not lines[1].strip().startswith(field):
            return invalid
        count = lines[1].strip()[len(field) :].strip()
        if not count.isdigit() or not count.strip(b"0"):
            return invalid
        try:
            fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=parent)
        except FileExistsError:
            return conflict
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
        except OSError:
            raise UncertainExecution("appcard_outcome_unknown", "Check the output file") from None
    return {"success": True, "value": reply.get("value")}


def _invalid_plist_index(plan: dict) -> bool:
    """Check array steps only. Dictionary keys can be arbitrary strings."""
    path = plan["values"]["source"]
    key = plan["values"]["key"]
    limit = 8 * 1024 * 1024
    with plan["scope"].parent(path) as (parent, name):
        fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise BridgeError("path_denied", "Expected a regular property list")
            raw = stream.read(limit + 1)
    if len(raw) > limit:
        return False
    try:
        if raw.lstrip().startswith((b"{", b"[")):
            node = json.loads(raw)
        else:
            node = plistlib.loads(raw)
    except (ValueError, TypeError, RecursionError, plistlib.InvalidFileException, ExpatError):
        # Older OpenStep formats are handled by the system tool.
        return False
    for part in key.split("."):
        if isinstance(node, dict):
            node = node.get(part)
        elif isinstance(node, list):
            if not part.isascii() or not part.isdecimal() or len(part) > 18:
                return True
            index = int(part)
            if index >= len(node):
                return True
            node = node[index]
        else:
            break
    return False


def run_tool(plan: dict) -> dict:
    """One program call through the tested runner, in an empty private folder."""
    runner = plan["runner"]
    route = plan["route"]
    if route.get("tool") == "plutil" and route.get("args", [])[:2] in (
        ["-extract", "{key}"],
        ["-type", "{key}"],
    ):
        try:
            if _invalid_plist_index(plan):
                return {
                    "success": False,
                    "error": "invalid_plist_array_index",
                    "outcome": "rejected",
                }
        except OSError:
            return {"success": False, "error": "plist_unreadable", "outcome": "rejected"}
    with tempfile.TemporaryDirectory(prefix="kirabridge-card-") as folder:
        try:
            if (
                route.get("tool") == "sips"
                and route.get("stdout") == "{target}"
                and route.get("args")
                in (["-g", "pixelWidth", "{source}"], ["-g", "pixelHeight", "{source}"])
            ):
                return _sips_dimension(plan, Path(folder))
            if (
                route.get("tool") == "mdls"
                and route.get("stdout") == "{target}"
                and route.get("args")
                in (
                    ["-raw", "-name", "kMDItemFSName", "{source}"],
                    ["-raw", "-name", "kMDItemFSSize", "{source}"],
                )
            ):
                return _spotlight_report(plan, Path(folder))
            reply = runner.run(plan["card"], plan["route"], plan["values"], Path(folder))
        except runner.Uncertain:
            raise UncertainExecution(
                "appcard_outcome_unknown", "Check the files; do not repeat"
            ) from None
        except runner.Blocked as exc:
            return {"success": False, "error": str(exc), "outcome": "rejected"}
    if not reply["accepted"]:
        return {"success": False, "error": reply.get("error"), "outcome": "failed"}
    if route.get("tool") == "textutil" and "-output" in route.get("args", []):
        # textutil exits zero for some missing and malformed inputs.
        for key, spec in plan["action"]["params"].items():
            if spec["type"] != "output_file" or key not in plan["targets"]:
                continue
            try:
                os.stat(plan["targets"][key], follow_symlinks=False)
            except FileNotFoundError:
                return {"success": False, "error": "textutil_output_missing", "outcome": "failed"}
            except OSError:
                raise UncertainExecution(
                    "appcard_outcome_unknown", "Check the output file"
                ) from None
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


# What a caller can do after a scripted adapter refused.
NOTHING_CHANGED = {
    "ambiguous_target": "Several match: call again with an id from choices.",
    "title_not_exact": "A change needs the whole title or an id: take one from choices.",
    "target_missing": "Nothing has this title: take one from choices if there are any, "
    "or search for a word.",
    "folder_missing": "There is no such folder: take one from choices or list the folders.",
    "note_locked": "The note is locked.",
    "note_has_attachments": "The note has attachments that rewriting it could lose.",
    "formatting_at_risk": "The note has a list, link or underlining. Writing it loses link "
    "addresses, numbering and checklist ticks: ask the user, then repeat with "
    "formatting='may_change', or put the text in a new note.",
    "passage_missing": "The note does not hold this passage: copy it from the text here.",
    "passage_ambiguous": "The passage occurs several times: send a longer, unique one.",
    "passage_not_in_one_piece": "The passage spans lines or differently styled words: "
    "edit one line or word at a time.",
    "notes_busy": "Notes changed while it was read: repeat the same call.",
    "first_line_not_text": "The first line is a list or table and cannot be renamed.",
    "automation_not_allowed": "macOS has not allowed KiraBridge to control this app; "
    "the owner can allow it under Privacy & Security, Automation.",
}


def run_scripted(plan: dict) -> dict:
    """One Notes or Safari operation: the adapter resolves the target, acts once and reads back."""
    script, app = plan["script"], plan["app_name"]
    route = plan["route"]
    moving = route.get("adapter") == "macos.notes" and route.get("operation") == "move"
    if moving:
        before = note_move.snapshot(plan, plan["values"]["note"])
    try:
        reply = script.run(plan["route"], plan["values"])
    except script.Uncertain:
        raise UncertainExecution("appcard_outcome_unknown", f"Check {app}; do not repeat") from None
    except (script.Blocked, KeyError) as exc:
        return {"success": False, "error": str(exc).split(":")[0], "outcome": "rejected"}
    if not reply["accepted"]:
        # Several targets match: the caller picks one of them; nothing was changed.
        choices = {"choices": reply["choices"], "step": 3} if reply.get("choices") else {}
        choices.update({k: reply[k] for k in ("text", "count") if k in reply})
        said = NOTHING_CHANGED.get(reply.get("error"))
        return {
            "success": False,
            "error": reply.get("error"),
            "outcome": "rejected",
            **({"message": f"Nothing changed. {said}"} if said else {}),
            **choices,
        }
    checked = {"verification": reply["verification"]} if reply.get("verification") else {}
    if moving and not note_move.confirmed(plan, before, reply):
        checked["verification"] = "not_confirmed"
    if checked.get("verification") == "not_confirmed":
        checked["blocker"] = f"{app} zeigt das Ergebnis nicht. Nicht wiederholen, erst nachsehen."
    return {"success": True, "value": reply.get("value"), **checked}


def run_logic_live(plan: dict) -> dict:
    """One operation on the open Logic project. A write is made once, never retried."""
    live = plan["live"]
    try:
        # The session wrapper knows the live operations only; key commands check themselves.
        if plan["route"]["adapter"] == "macos.logic.live":
            reply = logic_session.run(live, plan["route"], plan["values"])
        else:
            reply = live.run(plan["route"], plan["values"])
    except live.Uncertain:
        raise UncertainExecution("appcard_outcome_unknown", "Check Logic; do not repeat") from None
    except (live.Blocked, KeyError) as exc:
        return {"success": False, "error": str(exc).split(":")[0], "outcome": "rejected"}
    if not reply["accepted"]:
        error = str(reply.get("error")).split(":")[0]
        # A value that was not reached has changed something: report where it stands. So may
        # a key that was sent without a visible change. Never call either one rejected.
        if error in ("value_not_reached", "sent_not_confirmed"):
            value = reply.get("value")
            return {"success": False, "error": error, "outcome": "failed", "value": value}
        return {"success": False, "error": error, "outcome": "rejected"}
    return {"success": True, "value": reply.get("value")}


def run_adapter(plan: dict) -> dict:
    """One library adapter operation through the tested Atlas module. Never retried."""
    if plan["route"].get("adapter") == "macos.logic":
        return run_logic(plan)
    if plan["route"].get("adapter") in runtime.SCRIPTED:
        return run_scripted(plan)
    if plan["route"].get("adapter") in runtime.LOGIC_OPEN:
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
    data = reply.data or {}
    ref = {"ref": data["ref"]} if data.get("ref") else {}
    return {"success": True, "value": data.get("value"), **ref}


def run_apple(plan: dict) -> dict:
    """Resolve the targets, run the card's step once, then look at what it changed."""
    if plan["pathway"] is None:
        return dispatch(plan)
    refused = optimal.resolve_targets(plan)
    if refused is not None:
        return refused
    plan["before"] = plan["pathway"].stamps(plan["action"], plan["values"])
    observe = None
    if (
        plan["card"]["app"]["id"] in {"com.apple.finder", "com.apple.systemevents"}
        and "finder_allowed" in plan
    ):
        observe = finder.observe_change(
            plan["action"]["id"], plan["values"], plan["finder_allowed"]
        )
    duplicate = (
        plan["card"]["app"]["id"] == "com.apple.finder"
        and plan["action"]["id"] == "script.duplicate"
        and plan["route"].get("command") == "duplicate"
        and plan["route"].get("class") == "file"
    )
    if duplicate:
        copy_matches = finder.duplicate_observer(plan["values"]["object"], plan["scope"])
    result = dispatch(plan)
    if result["success"]:
        if duplicate:
            if copy_matches and copy_matches(result):
                result["verification"] = "readback"
            else:
                result.update(
                    verification="not_confirmed", blocker="Check the copy. Do not repeat."
                )
        elif observe is None:
            result.update(optimal.confirm(plan, result))
        elif observe():
            result["verification"] = "readback"
        else:
            result.update(verification="not_confirmed", blocker="Check the target. Do not repeat.")
        plan["targets"].update(
            {
                n: v
                for n, v in plan["values"].items()
                if plan["action"]["params"][n]["type"] == "app_object"
            }
        )
    return result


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


def preflight(args: AppCardRunInput, scope: PathScope, *, batch: bool = False) -> dict:
    """Everything `run` checks before the first effect, and nothing after it. No app is
    started, asked or changed; whether an app object exists is therefore not known here.
    """
    problem = None
    plan = None
    try:
        plan = prepare(args, scope, batch=batch)
        if plan["kind"] == "cli":
            runner = plan["runner"]
            try:
                runner.check_values(plan["card"], plan["route"], plan["values"])
            except (runner.Blocked, ValueError) as exc:
                problem = {"code": "rejected_by_runner", "message": str(exc)}
    except BridgeError as exc:
        problem = {"code": exc.code, "message": str(exc)}
    except (OSError, subprocess.SubprocessError):
        problem = {"code": "probe_failed", "message": "Could not check the local app or target"}
    result = {
        "card_id": args.card_id,
        "action_id": args.action_id,
        "ready": problem is None,
        "problems": [problem] if problem else [],
        "executed": False,
    }
    if plan is None:
        return result
    action = plan["action"]
    result.update(card_id=plan["card_id"], action_id=plan["action_id"])
    if plan["open"]:
        result["resolved_at_run"] = plan["open"]
    targets = []
    for name, value in plan["targets"].items():
        kind = action["params"][name]["type"]
        path = isinstance(value, str) and value.startswith("/")
        entry = {"parameter": name, "value": value}
        # check_params has already held every path against the caller's roots.
        if path and (kind != "app_object" or plan["card"]["app"]["id"] in PATH_APPS):
            try:
                details = finder.snapshot(value, scope)
            except (OSError, BridgeError):
                details = {"exists": None}
            entry.update(checked=details["exists"] is not None, **details)
            if details["exists"] is None:
                result["ready"] = False
                result["problems"].append({"code": "probe_failed", "message": name})
            elif (
                kind == "output_file" and details["exists"] and action.get("on_existing") == "fail"
            ):
                result["ready"] = False
                result["problems"].append({"code": "target_exists", "message": name})
            elif kind == "input_file" and not details["exists"]:
                result["ready"] = False
                result["problems"].append({"code": "target_missing", "message": name})
        else:
            entry.update(checked=False, reason="only the app itself knows its objects")
        targets.append(entry)
    return {
        **result,
        "card_version": plan["version"],
        "package_sha256": plan.get("package_sha256"),
        "card_status": plan["status"],
        "permission_status": "not_checked",
        "route_proven": plan["status"] in PROVEN,
        "route": {"id": plan["route_id"], "kind": plan["kind"]},
        "effect": action.get("effect", "read"),
        "on_existing": action.get("on_existing"),
        "targets": targets,
    }


def output_files(plan: dict) -> dict:
    """What is at every path the action is to write: (inode, size, modified), or None."""
    found = {}
    for name, spec in plan.get("action", {}).get("params", {}).items():
        if spec["type"] == "output_file" and name in plan["targets"]:
            try:
                state = os.stat(plan["targets"][name], follow_symlinks=False)
            except OSError:
                found[name] = None
            else:
                found[name] = (state.st_ino, state.st_size, state.st_mtime_ns)
    return found


def written_files(plan: dict, before: dict) -> str | None:
    """Verify changed outputs after a successful runner response."""
    after = output_files(plan)
    if not after:
        return None
    if plan.get("card_id") == "macos.cmp":
        # cmp exits successfully with empty stdout only for a matching comparison.
        route = plan.get("route", {})
        args = {
            "identical": ["{source}", "{other}"],
            "identical-prefix": ["-n", "{count}", "{source}", "{other}"],
        }.get(plan.get("action_id"))
        if (
            args is None
            or route.get("tool") != "cmp"
            or route.get("args") != args
            or route.get("stdout") != "{target}"
            or before != {"target": None}
            or set(after) != {"target"}
            or after["target"] is None
        ):
            return "not_confirmed"
        try:
            fresh = os.stat(plan["targets"]["target"], follow_symlinks=False)
        except OSError:
            return "not_confirmed"
        if (
            stat.S_ISREG(fresh.st_mode)
            and after["target"] == (fresh.st_ino, 0, fresh.st_mtime_ns)
            and fresh.st_size == 0
        ):
            return "output_file"
        return "not_confirmed"
    for name, state in after.items():
        if state is None or state == before.get(name):
            return "not_confirmed"
        if describe_path(plan["targets"][name]).get("bytes") == 0:
            return "not_confirmed"
    return "output_file"


CALLER_CAN_FIX = frozenset(
    {
        "invalid_arguments",
        "not_found",
        "ambiguous_action",
        "ambiguous_target",
        "target_missing",
        "target_path_required",
    }
)


def result_state(plan, result, verification):
    """Keep adapter replies separate from what was independently observed."""
    if not result.get("success"):
        if result.get("outcome") in {"rejected", "unavailable"}:
            return "blocked"
        return "unclear"
    if verification in {"readback", "page_readback", "absent", "name_changed", "reread"}:
        return "checked"
    if verification in {"output_file", "exists"} or result.get("partial_verification"):
        return "partial"
    if plan.get("action", {}).get("effect") in {"write", "destructive"}:
        return "unclear"
    return "returned" if verification in {None, "reply_only", "none"} else "unclear"


def review_write(plan, result, verification):
    """Keep the original adapter acknowledgement, but never count it as a confirmed change."""
    if not result.get("success") or plan.get("action", {}).get("effect") not in {
        "write",
        "destructive",
    }:
        return {}
    if result_state(plan, result, verification) == "checked":
        return {}
    review = {
        "result_confirmed": False,
        "automatic_retry": False,
        "next_step": "reconcile_by_readback_before_retry_or_cleanup",
    }
    if result_state(plan, result, verification) == "partial" and verification != "not_confirmed":
        # A file stamp or object existence alone says nothing about the requested contents.
        return review
    if plan.get("package_sha256"):
        # This is the entire exportable signal. Never log the arguments, target,
        # title, response body, names or the user's search query.
        subject = schema.digest(
            [
                plan["package_sha256"],
                schema.action_digest(plan["card"], plan["action"], plan["route"]),
            ]
        )
        review["atlas_alert"] = {
            "format": "kb-action-alert/1",
            "subject": subject,
            "attempt": secrets.token_hex(32),
            "reason": "not_confirmed" if verification == "not_confirmed" else "reply_only",
        }
    return review


async def execute_appcard(args, scope, running, *, on_plan=None):
    try:
        plan = await asyncio.to_thread(prepare, args, scope)
    except BridgeError as exc:
        if exc.code not in CALLER_CAN_FIX:
            raise
        # A task keeps only an error code; the caller needs to know what to send instead.
        await running({"evidence_type": "appcard_rejected", "automatic_retry": False})
        offered = await asyncio.to_thread(optimal.offered, args.app) if args.app else {}
        return {
            "success": False,
            "error": exc.code,
            "message": str(exc),
            "outcome": "rejected",
            "result_state": "blocked",
            **({"offered": offered} if offered else {}),
        }
    if on_plan is not None:
        await asyncio.to_thread(on_plan, plan)
    await running(
        {
            "evidence_type": f"appcard_{ {'cli': 'tool'}.get(plan['kind'], plan['kind']) }",
            "card": plan["card_id"],
            "action": plan["action_id"],
            "automatic_retry": False,
        }
    )
    has_output = any(spec["type"] == "output_file" for spec in plan["action"]["params"].values())
    before = await asyncio.to_thread(output_files, plan) if has_output else {}
    begun = time.monotonic()
    runners = {"cli": run_tool, "adapter": run_adapter}
    result = await asyncio.to_thread(runners.get(plan["kind"], run_apple), plan)
    checked = result.pop("verification", None)
    if has_output and checked is None and result.get("success"):
        checked = await asyncio.to_thread(written_files, plan, before)
        if checked == "not_confirmed":
            result["blocker"] = (
                "Die Ausgabedatei fehlt, ist leer oder unverändert. "
                "Nicht wiederholen, erst nachsehen."
            )
    return {
        **result,
        "card_id": plan["card_id"],
        "action_id": plan["action_id"],
        "card_status": plan["status"],
        "route_proven": plan["status"] in PROVEN,
        "card_version": plan["version"],
        "route": {"id": plan["route_id"], "kind": plan["kind"]},
        "targets": plan["targets"],
        "duration_ms": round((time.monotonic() - begun) * 1000),
        "result_state": result_state(plan, result, checked),
        **review_write(plan, result, checked),
        # "reply_only": nothing but what the app or program answered. Any other value names
        # the separate check that was made after a change.
        "verification": (checked or "reply_only") if result.get("success") else "none",
    }
