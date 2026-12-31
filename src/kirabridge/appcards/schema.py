"""Strict validation of `kb-appcard/1` and `/2` manifests. Cards are data, never code."""

import hashlib
import json
import re

from . import windows_catalog
from .flags import APP_COMMANDS, FLAGS, REQUIRED

FORMAT = "kb-appcard/1"
PLATFORMS = ("macos", "windows", "linux")
ARCHS = ("x86_64", "arm64")
# Route kinds and the only fields each may carry. No script, shell or path-to-program field.
ROUTES = {
    "cli": {"tool", "args"},
    "apple_event": {"command", "class"},
    "shortcut": {"name"},
    "hotkey": {"keys"},
    "menu": {"path"},
    "accessibility": {"role", "identifier", "action"},
    "midi": {"message", "channel", "number"},
    "visual": {"anchor", "action"},
    "adapter": {"adapter", "operation", "params"},
}
# Library adapter operations a card may name: (effect, required, optional parameters).
# Anything else is rejected; asking for a permission is never a card action.
ADAPTER_OPS = {
    # Notes by name; App Atlas reads every change back. Appending rewrites the whole note.
    "macos.notes": {
        "folders": ("read", (), ()),
        "list": ("read", (), ()),
        "find": ("read", ("query",), ()),
        "read": ("read", ("note",), ()),
        "create": ("write", ("text",), ()),
        "create_folder": ("write", ("name",), ()),
        "rename_folder": ("destructive", ("folder", "name"), ()),
        "delete_empty_folder": ("destructive", ("folder", "name"), ()),
        "list_folder": ("read", ("folder",), ()),
        "attachments": ("read", ("note",), ()),
        "accounts": ("read", (), ()),
        "create_in": ("write", ("folder", "text"), ()),
        "append": ("destructive", ("note", "text"), ("formatting",)),
        "edit": ("destructive", ("note", "old", "new"), ("formatting",)),
        "replace": ("destructive", ("note", "text"), ()),
        "rename": ("destructive", ("note", "title"), ("formatting",)),
        "move": ("write", ("note", "folder"), ()),
        "delete": ("destructive", ("note",), ()),
    },
    # Safari tabs; App Atlas reads every change back.
    "macos.safari": {
        "tabs": ("read", (), ()),
        "find": ("read", ("query",), ()),
        "read": ("read", ("tab",), ()),
        "open": ("write", ("url",), ()),
        "navigate": ("write", ("tab", "url"), ()),
        "select": ("write", ("tab",), ()),
        "close": ("destructive", ("tab",), ()),
    },
    "macos.photos": {
        "status": ("read", (), ()),
        "album_assets": ("read", ("album",), ("limit",)),
        "asset": ("read", ("id",), ("hashes",)),
        "export": ("write", ("id", "path", "version"), ()),
        "album_create": ("write", ("name",), ()),
        "album_add": ("write", ("album", "ids"), ()),
        "import": ("write", ("files",), ("album",)),
        "set_favorite": ("write", ("id", "favorite"), ()),
        "edit": ("write", ("id", "image"), ()),
        "revert": ("destructive", ("id",), ()),
        "delete_assets": ("destructive", ("ids",), ()),
        "delete_album": ("destructive", ("album",), ()),
    },
    # App Atlas reads the files of a project folder. Logic Pro is neither started nor asked.
    "macos.logic": {
        operation: ("read", ("project",), ())
        for operation in (
            "tempo",
            "key",
            "time_signature",
            "track_count",
            "sample_rate",
            "missing_files",
            "track_list",
        )
    },
    # The open Logic project through Accessibility; App Atlas reads back every write.
    "macos.logic.live": {
        "tracks": ("read", ("project",), ()),
        "mixer": ("read", ("project",), ()),
        "transport": ("read", ("project",), ()),
        "parameters": ("read", ("window", "plugin"), ()),
        "set_parameter": ("write", ("window", "plugin", "parameter", "raw"), ()),
        "set_strip": ("write", ("project", "strip", "name", "control", "value"), ()),
        "set_bypass": ("write", ("project", "strip", "name", "slot", "plugin", "bypassed"), ()),
        "insert_effect": ("write", ("project", "strip", "name", "path"), ()),
        "remove_effect": ("destructive", ("project", "strip", "name", "slot", "plugin"), ()),
        "regions": ("read", ("project",), ()),
        "split_region": ("write", ("project", "track", "name", "region", "start", "bar"), ()),
        "move_region": ("write", ("project", "track", "name", "region", "start", "bar"), ()),
        "delete_region": ("destructive", ("project", "track", "name", "region", "start"), ()),
        "markers": ("read", ("project",), ()),
        "create_marker": ("write", ("project", "bar"), ()),
        "delete_marker": ("destructive", ("project", "bar"), ()),
        "set_playhead": ("write", ("project", "bar", "beat"), ()),
        "set_cycle": ("write", ("project", "on"), ()),
        "set_playback": ("write", ("project", "playing"), ()),
        "dialogs": ("read", (), ()),
        "answer_dialog": ("destructive", ("title", "button"), ()),
        "export_midi": ("write", ("project", "file_name"), ()),
        "export_track": ("write", ("project", "track", "name"), ()),
        "bounce_project": ("write", ("project", "file_name", "end_bar"), ()),
        "bounce_track": ("write", ("project", "track", "name", "new_name"), ()),
        "insert_effect_at": ("write", ("project", "strip", "name", "path", "position"), ()),
        "replace_effect": (
            "destructive",
            ("project", "strip", "name", "slot", "plugin", "path"),
            (),
        ),
        "move_effect": ("destructive", ("project", "strip", "name", "slot", "plugin", "to"), ()),
        "open_effect_window": ("write", ("project", "strip", "name", "slot", "plugin"), ()),
        "presets": ("read", ("window", "plugin"), ()),
        "load_preset": ("write", ("window", "plugin", "preset"), ()),
        "add_send": ("write", ("project", "strip", "name", "bus"), ()),
        "remove_send": ("destructive", ("project", "strip", "name", "slot", "bus"), ()),
        "set_send_level": ("write", ("project", "strip", "name", "slot", "bus", "level_db"), ()),
        "set_send_bypass": ("write", ("project", "strip", "name", "slot", "bus", "bypassed"), ()),
        "set_send_mode": ("write", ("project", "strip", "name", "slot", "bus", "mode"), ()),
        "set_output": ("write", ("project", "strip", "name", "output"), ()),
        "set_input": ("write", ("project", "strip", "name", "source"), ()),
        "open_window": ("write", ("project", "strip", "name"), ()),
        "save_project": ("write", ("project",), ()),
        "save_project_as": ("write", ("project", "new_name"), ()),
        "close_project": ("write", ("project",), ()),
        "open_project": ("write", ("path",), ()),
        "add_track": ("write", ("project",), ()),
        "rename_track": ("write", ("project", "track", "name", "new_name"), ()),
        "delete_track": ("destructive", ("project", "track", "name"), ()),
        "automation_points": ("read", ("project", "track", "name"), ()),
        "create_automation": ("write", ("project", "track", "name"), ()),
        "set_automation_value": (
            "write",
            ("project", "track", "name", "parameter", "position", "value"),
            (),
        ),
        "move_automation_point": (
            "write",
            ("project", "track", "name", "parameter", "position", "to"),
            (),
        ),
        "clear_automation": ("destructive", ("project", "track", "name"), ()),
    },
    # Logic's own key commands by name. App Atlas refuses commands that delete, record, replace,
    # undo or close unless they come through the destructive operation.
    "macos.logic.keys": {
        "search_commands": ("read", ("text",), ()),
        "run_command": ("write", ("project", "area", "command"), ()),
        "run_risky_command": ("destructive", ("project", "area", "command"), ()),
    },
}
# Optional fields per kind. Apple events are limited to these verbs; no script text anywhere.
# cli "stdout": output_file parameter that receives what the tool prints.
OPTIONAL = {"apple_event": {"property"}, "cli": {"stdout"}}
APPLE_EFFECTS = {
    "get": "read",
    "exists": "read",
    "set": "write",
    "make": "write",
    "duplicate": "write",
    "move": "write",
    "delete": "destructive",
    # Group membership, and files into or out of an app's library.
    "add": "write",
    "remove": "write",
    "import": "write",
    "export": "write",
}
TERM = re.compile(r"[a-zA-Z][a-zA-Z0-9 ]{0,60}")
PARAM_TYPES = ("input_file", "output_file", "text", "integer", "boolean", "choice", "app_object")
ID = re.compile(r"[a-z0-9](?:[a-z0-9_-]|\.(?!\.)){0,126}[a-z0-9]|[a-z0-9]", re.I)
PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


class CardError(ValueError):
    pass


class UnsupportedCard(CardError):
    """The card asks for a function this KiraBridge does not have. A newer one may."""


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else canonical(value)).hexdigest()


FORMAT_2 = "kb-appcard/2"


def action_digest(card, action, route):
    """Binds a receipt to app, parameters and one route. Any change voids the receipt."""
    bound = {
        "app": card["app"]["id"],
        "platform": card["platform"],
        "action": action["id"],
        "params": action["params"],
        "route": route,
    }
    if card.get("format") == FORMAT_2:
        bound.update(capability=action["capability"], on_existing=action.get("on_existing"))
    return digest(bound)


def need(condition, message, error=CardError):
    if not condition:
        raise error(message)


def keys(obj, required, optional=(), where="card"):
    need(isinstance(obj, dict), f"{where}: object expected")
    missing = set(required) - set(obj)
    extra = set(obj) - set(required) - set(optional)
    need(not missing, f"{where}: missing {sorted(missing)}")
    need(not extra, f"{where}: unknown fields {sorted(extra)}")


def ident(value, where):
    need(isinstance(value, str) and ID.fullmatch(value), f"{where}: invalid identifier")
    return value


def text(value, where, limit=500):
    need(isinstance(value, str) and 0 < len(value) <= limit, f"{where}: text expected")
    need(all(c >= " " for c in value), f"{where}: control characters")
    return value


def strings(value, where, allowed=None):
    need(isinstance(value, list) and value, f"{where}: non-empty list expected")
    for item in value:
        text(item, where)
        need(allowed is None or item in allowed, f"{where}: unsupported value {item!r}")
    return value


def unique(items, where):
    ids = [ident(i.get("id") if isinstance(i, dict) else None, where) for i in items]
    need(len(ids) == len(set(ids)), f"{where}: duplicate id")
    return set(ids)


def validate(card):
    keys(
        card,
        ("format", "id", "version", "platform", "app", "compat", "layers", "actions", "origin"),
    )
    need(card["format"] in (FORMAT, FORMAT_2), "unsupported format", UnsupportedCard)
    ident(card["id"], "id")
    need(type(card["version"]) is int and card["version"] >= 1, "version: integer >= 1")
    need(card["platform"] in PLATFORMS, "platform: unsupported")
    keys(card["app"], ("id", "name"), where="app")
    # Only the listed macOS card and bundle pairs may contain spaces in the bundle ID.
    spaced = {
        "macos.com.wavesaudio.cr8-sampler": "com.WavesAudio.CR8 Sampler",
        "macos.com.wavesaudio.electric-grand-80": "com.WavesAudio.Electric Grand 80",
        "macos.com.wavesaudio.grand-rhapsody": "com.WavesAudio.Grand Rhapsody",
        "macos.com.wavesaudio.gtr-3.5": "com.WavesAudio.GTR 3.5",
        "macos.com.wavesaudio.gtrsolo-3.5": "com.WavesAudio.GTRSolo 3.5",
        "macos.com.wavesaudio.prs-archon": "com.WavesAudio.PRS Archon",
        "macos.com.wavesaudio.prs-dallas": "com.WavesAudio.PRS Dallas",
        "macos.com.wavesaudio.prs-v9": "com.WavesAudio.PRS V9",
        "macos.com.wavesaudio.studioverse-instruments": "com.WavesAudio.StudioVerse Instruments",
        "macos.com.wavesaudio.flow-motion": "com.WavesAudio.Flow Motion",
    }
    if (
        card["platform"] != "macos"
        or card["id"] not in spaced
        or card["app"]["id"] != spaced[card["id"]]
    ):
        ident(card["app"]["id"], "app.id")
    text(card["app"]["name"], "app.name")

    compat = card["compat"]
    keys(compat, ("builds", "archs", "locales"), where="compat")
    need(isinstance(compat["builds"], list) and compat["builds"], "compat.builds: required")
    for build in compat["builds"]:
        keys(build, ("version", "build"), where="compat.builds")
        text(build["version"], "version")
        text(build["build"], "build")
    strings(compat["archs"], "compat.archs", ARCHS)
    strings(compat["locales"], "compat.locales")

    need(isinstance(card["layers"], list), "layers: list expected")
    layers = unique(card["layers"], "layers")
    for layer in card["layers"]:
        keys(layer, ("id", "window"), ("layout",), "layer")
        text(layer["window"], "layer.window")

    keys(card["origin"], ("author", "sources"), where="origin")
    text(card["origin"]["author"], "origin.author")
    strings(card["origin"]["sources"], "origin.sources")

    need(isinstance(card["actions"], list) and card["actions"], "actions: required")
    unique(card["actions"], "actions")
    for action in card["actions"]:
        validate_action(action, layers, card["format"] == FORMAT_2, card=card)
    return card


def validate_param(spec, where, second):
    extra = ("choices", "kind", "min", "max", "unit") if second else ("choices",)
    keys(spec, ("type",), extra, where)
    need(spec["type"] in PARAM_TYPES, f"{where}: type")
    if spec["type"] == "choice":
        strings(spec.get("choices"), f"{where}.choices")
    if not second:
        return
    is_file = spec["type"] in ("input_file", "output_file")
    need(
        ("kind" in spec) == is_file and spec.get("kind", "file") in ("file", "directory"),
        f"{where}: files need a kind of file or directory",
    )
    bounds = [spec[k] for k in ("min", "max") if k in spec]
    need(spec["type"] == "integer" or not (bounds or "unit" in spec), f"{where}: integers only")
    need(all(type(b) is int for b in bounds) and bounds == sorted(bounds), f"{where}: bounds")
    if "unit" in spec:
        text(spec["unit"], f"{where}.unit", 20)


def validate_adapter_route(action, route, where):
    for field in ("adapter", "operation"):
        text(route[field], f"{where}.{field}")
    operations = ADAPTER_OPS.get(route["adapter"], {})
    need(
        route["operation"] in operations,
        f"{where}: adapter operation is not allowed",
        UnsupportedCard,
    )
    effect, required, optional = operations[route["operation"]]
    need(action.get("effect") == effect, f"{where}: effect for {route['operation']}")
    keys(route["params"], required, optional, f"{where}.params")
    # Every value comes from a parameter: a card names no file, asset or album of its own.
    for name, value in route["params"].items():
        items = value if isinstance(value, list) else [value]
        need(bool(items), f"{where}: {name} is empty")
        for item in items:
            found = PLACEHOLDER.fullmatch(item) if isinstance(item, str) else None
            need(
                found and found[1] in action["params"],
                f"{where}: {name} must be a parameter placeholder",
            )


def validate_action(action, layers, second=False, *, card=None):
    where = f"action {action.get('id')}"
    required = ("id", "title", "params", "routes") + (("capability", "effect") if second else ())
    keys(
        action,
        required,
        ("layer", "effect") + (("intents", "on_existing") if second else ()),
        where,
    )
    text(action["title"], where)
    need(action.get("effect", "read") in ("read", "write", "destructive"), f"{where}: effect")
    need("layer" not in action or action["layer"] in layers, f"{where}: unknown layer")
    need(isinstance(action["params"], dict), f"{where}: params")
    for name, spec in action["params"].items():
        need(re.fullmatch(r"[a-z_]+", name), f"{where}: param name {name!r}")
        validate_param(spec, f"{where}.{name}", second)
    if second:
        ident(action["capability"], f"{where}.capability")
        writes = any(s["type"] == "output_file" for s in action["params"].values())
        need(
            ("on_existing" in action) == writes
            and action.get("on_existing", "fail") in ("fail", "replace"),
            f"{where}: actions with an output need on_existing fail or replace",
        )
        if "intents" in action:
            keys(action["intents"], (), ("de", "en"), f"{where}.intents")
            for language, phrases in action["intents"].items():
                strings(phrases, f"{where}.intents.{language}")
    need(isinstance(action["routes"], list) and action["routes"], f"{where}: routes required")
    unique(action["routes"], f"{where}.routes")
    # These four adapter profiles are discoverable only. Keep the executable
    # adapter allowlist separate and require the complete reviewed route.
    if card is not None and card["id"] in windows_catalog.CARD_IDS:
        need(windows_catalog.matches(card, action), f"{where}: unknown Windows card contract")
        return
    for route in action["routes"]:
        kind = route.get("kind")
        need(
            isinstance(kind, str) and kind in ROUTES,
            f"{where}: unknown route kind {kind!r}",
            UnsupportedCard,
        )
        keys(route, {"id", "kind"} | ROUTES[kind], OPTIONAL.get(kind, ()), f"{where}.{route['id']}")
        if kind == "adapter":
            validate_adapter_route(action, route, where)
            continue
        for field in set(route) - {"id", "kind"}:
            value = route[field]
            for item in value if isinstance(value, list) else [value]:
                if type(item) is int:
                    continue
                text(item, f"{where}.{field}")
                for name in PLACEHOLDER.findall(item):
                    need(name in action["params"], f"{where}: unknown placeholder {name}")
        if kind == "apple_event":
            command = route["command"]
            need(command in APPLE_EFFECTS, f"{where}: command")
            for field in ("class", "property"):
                value = route.get(field)
                need(
                    value is None or (isinstance(value, str) and TERM.fullmatch(value)),
                    f"{where}: {field}",
                )
            # Neither the declared effect nor the name may hide what the verb does.
            need(action.get("effect") == APPLE_EFFECTS[command], f"{where}: effect for {command}")
            verb = action["id"].split(".")[0]
            need(
                verb == "script" and action["id"].split(".")[1:2] == [command] or verb == command,
                f"{where}: id must name the command {command}",
            )
        if kind == "cli":
            ident(route["tool"], f"{where}.tool")
            strings(route["args"], f"{where}.args")
            for arg in route["args"]:
                # Paths come only from parameters. A card must not name a place of its own,
                # nor extend a given path to somewhere else.
                literal = PLACEHOLDER.sub("", arg)
                need(
                    not any(mark in literal for mark in ("/", "\\", "..", "~")),
                    f"{where}: literal path in argument {arg!r}",
                )
            tool = route["tool"]
            if tool in {"linux-copy", "linux-cat"}:
                # The two fixed Atlas file-copy candidates have different output transports.
                stream = tool == "linux-cat"
                need(
                    card is not None
                    and card["platform"] == "linux"
                    and card["app"]["id"] == tool
                    and second
                    and action["capability"] == "file.copy"
                    and action["effect"] == "write"
                    and action.get("on_existing") == "fail"
                    and action["params"]
                    == {
                        "source": {"type": "input_file", "kind": "file"},
                        "target": {"type": "output_file", "kind": "file"},
                    }
                    and route["args"] == (["{source}"] if stream else ["{source}", "{target}"])
                    and (route.get("stdout") == "{target}" if stream else "stdout" not in route),
                    f"{where}: require an exact Linux copy to a new file",
                )
            if tool in APP_COMMANDS:
                args = route["args"]
                need(
                    any(args == pattern.split() for pattern in APP_COMMANDS[tool]),
                    f"{where}: unreviewed app command for {tool}",
                )
                need(
                    second
                    and action["effect"] == "write"
                    and action.get("on_existing") == "fail"
                    and action["params"].get("target", {}).get("type") == "output_file"
                    and route.get("stdout") == (None if "{target}" in args else "{target}"),
                    f"{where}: app command requires a fresh output file",
                )
                for name in ("source", "first", "second"):
                    if "{" + name + "}" in args:
                        need(
                            action["params"][name]["type"] == "input_file",
                            f"{where}: expected file input",
                        )
            if tool in FLAGS:
                for arg in route["args"]:
                    need(
                        not arg.startswith("-") or arg in FLAGS[tool],
                        f"{where}: {tool} switch {arg!r} is not reviewed",
                    )
                when, switch = REQUIRED.get(tool, (set(), None))
                if switch and (when is None or when & set(route["args"])):
                    need(switch in route["args"], f"{where}: {tool} requires {switch}")
            if "stdout" in route:
                found = PLACEHOLDER.fullmatch(str(route["stdout"]))
                need(
                    found and action["params"][found[1]]["type"] == "output_file",
                    f"{where}: stdout must be an output_file placeholder",
                )
