"""Static UI references only. The current window and its controls must be read again."""

import re

from . import windows_catalog

# These goals already have versioned native controls in app_controls.profiles.
_PROFILE = {
    ("com.apple.TextEdit", "get.document.text"): "textedit",
    ("com.apple.TextEdit", "set.document.text"): "textedit",
    ("com.apple.QuickTimePlayerX", "get.document.duration"): "quicktime",
    ("com.apple.mail", "get.outgoing_message.subject"): "mail",
    ("com.apple.mail", "set.outgoing_message.subject"): "mail",
}
_SYMBOL = re.compile(r"[A-Za-z0-9_.-]{1,128}")


def for_action(card, action, entry):
    """Match only the same app/build and action. Never forward a rectangle or screen text."""
    result = []
    app_id = card["app"]["id"]
    if native := windows_catalog.surface(card, action):
        result.append(native)
    if card.get("platform") == "macos":
        from kirabridge.app_controls.profiles import CATALOG

        name = _PROFILE.get((app_id, action["id"]))
        if app_id == "com.apple.Music" and action["id"].startswith(("get.eq-", "set.eq-")):
            name = "music"
        if name:
            profile = CATALOG[name][0]
            if card["compat"]["builds"] == [{"version": profile.version, "build": profile.build}]:
                result.append(
                    {
                        "kind": "profile",
                        "state": profile.goal,
                        "id": name,
                        "profile_revision": profile.revision,
                    }
                )
    for layer in card.get("layers", []):
        if layer["id"] != action.get("layer"):
            continue
        result.append({"kind": "layer", "state": layer["id"]})
    for binding in (
        (entry.get("surfaces") or [])[:8] if isinstance(entry.get("surfaces"), list) else ()
    ):
        if not isinstance(binding, dict) or binding.get("app_id") != app_id:
            continue
        if not all(
            isinstance(binding.get(k), str) and _SYMBOL.fullmatch(binding[k])
            for k in ("id", "state", "anchor")
        ):
            continue
        sha, version = binding.get("sha256"), binding.get("version")
        if not (
            isinstance(sha, str)
            and re.fullmatch("[a-f0-9]{64}", sha)
            and type(version) is int
            and version > 0
        ):
            continue
        if action.get("layer") and not any(
            x["id"] == action["layer"] and x.get("layout") == binding["id"] for x in card["layers"]
        ):
            continue
        result.append(
            {
                "kind": "kb-surface/1",
                "id": binding["id"],
                "version": version,
                "state": binding["state"],
                "anchors": [binding["anchor"]],
                "sha256": sha,
                "requires_release": binding.get("effect") != "bedienen",
            }
        )
    return [{**r, "live": False} for r in result]
