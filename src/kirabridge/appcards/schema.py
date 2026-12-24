"""Strict validation of `kb-appcard/1` manifests. Cards are data, never code."""

import hashlib
import json
import re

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
}
# Optional fields per kind. Apple events are limited to these verbs; no script text anywhere.
OPTIONAL = {"apple_event": {"property"}}
APPLE_EFFECTS = {
    "get": "read",
    "exists": "read",
    "set": "write",
    "make": "write",
    "duplicate": "write",
    "move": "write",
    "delete": "destructive",
}
TERM = re.compile(r"[a-zA-Z][a-zA-Z ]{0,60}")
PARAM_TYPES = ("input_file", "output_file", "text", "integer", "boolean", "choice", "app_object")
ID = re.compile(r"[a-z0-9](?:[a-z0-9_-]|\.(?!\.)){0,126}[a-z0-9]|[a-z0-9]", re.I)
PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


class CardError(ValueError):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else canonical(value)).hexdigest()


def action_digest(card, action, route):
    """Binds a receipt to app, parameters and one route. Any change voids the receipt."""
    return digest(
        {
            "app": card["app"]["id"],
            "platform": card["platform"],
            "action": action["id"],
            "params": action["params"],
            "route": route,
        }
    )


def need(condition, message):
    if not condition:
        raise CardError(message)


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
    need(card["format"] == FORMAT, "unsupported format")
    ident(card["id"], "id")
    need(type(card["version"]) is int and card["version"] >= 1, "version: integer >= 1")
    need(card["platform"] in PLATFORMS, "platform: unsupported")
    keys(card["app"], ("id", "name"), where="app")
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
        validate_action(action, layers)
    return card


def validate_action(action, layers):
    where = f"action {action.get('id')}"
    keys(action, ("id", "title", "params", "routes"), ("layer", "effect"), where)
    text(action["title"], where)
    need(action.get("effect", "read") in ("read", "write", "destructive"), f"{where}: effect")
    need("layer" not in action or action["layer"] in layers, f"{where}: unknown layer")
    need(isinstance(action["params"], dict), f"{where}: params")
    for name, spec in action["params"].items():
        need(re.fullmatch(r"[a-z_]+", name), f"{where}: param name {name!r}")
        keys(spec, ("type",), ("choices",), f"{where}.{name}")
        need(spec["type"] in PARAM_TYPES, f"{where}.{name}: type")
        if spec["type"] == "choice":
            strings(spec.get("choices"), f"{where}.{name}.choices")
    need(isinstance(action["routes"], list) and action["routes"], f"{where}: routes required")
    unique(action["routes"], f"{where}.routes")
    for route in action["routes"]:
        kind = route.get("kind")
        need(isinstance(kind, str) and kind in ROUTES, f"{where}: unknown route kind {kind!r}")
        keys(route, {"id", "kind"} | ROUTES[kind], OPTIONAL.get(kind, ()), f"{where}.{route['id']}")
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
