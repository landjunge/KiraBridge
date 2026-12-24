"""What this host can do with stored cards: installed apps, adapter code and action status."""

import hashlib
import importlib
import importlib.util
import platform
import plistlib
import subprocess
import sys
from pathlib import Path

from kirabridge import paths

from . import library, schema, status

ARCH = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}
ADAPTERS = "kirabridge_app_adapters"
# Same files and formula as App Atlas: a receipt is bound to the adapter code it was verified with.
ADAPTER_FILES = (
    "core.py",
    "sdef.py",
    "transport.py",
    "adapters/apple_events.py",
    "adapters/apple_driver.js",
)


def store() -> Path:
    return paths.data_dir() / "appcards"


def host_platform() -> str:
    return {"darwin": "macos", "win32": "windows"}.get(sys.platform, "linux")


def _adapter_root() -> Path | None:
    """The installed library, else a copy the user placed under <data>/appcards/adapters."""
    spec = importlib.util.find_spec(ADAPTERS)
    if spec is None:
        local = store() / "adapters"
        if not (local / ADAPTERS / "__init__.py").is_file():
            return None
        sys.path.append(str(local))
        importlib.invalidate_caches()
        spec = importlib.util.find_spec(ADAPTERS)
    return Path(spec.origin).parent if spec and spec.origin else None


def adapter_fingerprint() -> str | None:
    """None when KiraBridge App Adapters is absent; Apple event receipts then cannot match."""
    root = _adapter_root()
    if root is None:
        return None
    try:
        return schema.digest(
            {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in ADAPTER_FILES}
        )
    except OSError:
        return None


def adapter_modules():
    """(library, Apple events module), or None when it is not installed."""
    if _adapter_root() is None:
        return None
    return (
        importlib.import_module(ADAPTERS),
        importlib.import_module(f"{ADAPTERS}.adapters.apple_events"),
    )


def language() -> str | None:
    try:
        prefs = Path.home() / "Library/Preferences/.GlobalPreferences.plist"
        return plistlib.loads(prefs.read_bytes())["AppleLanguages"][0].split("-")[0]
    except (OSError, KeyError, IndexError, ValueError):
        return None


def installed(app_id: str) -> dict | None:
    """Bundle, version and build of an installed macOS app, read without launching it."""
    if sys.platform != "darwin":
        return None
    # app_id passed schema.ident, so it cannot break out of the query string.
    found = subprocess.run(
        ["/usr/bin/mdfind", f"kMDItemCFBundleIdentifier == '{app_id}'"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    ).stdout.splitlines()
    # The system copy wins over stray duplicates of the same bundle.
    for bundle in sorted(found, key=lambda p: (not p.startswith("/System/"), len(p), p)):
        try:
            info = plistlib.loads((Path(bundle) / "Contents/Info.plist").read_bytes())
            return {
                "bundle": bundle,
                "version": info["CFBundleShortVersionString"],
                "build": info["CFBundleVersion"],
            }
        except (OSError, KeyError, ValueError):
            continue
    return None


def ranked(item: dict) -> tuple[dict | None, dict[str, list]]:
    """(installed app, routes per action best first). Empty routes: status cannot be told."""
    card = item["card"]
    app = installed(card["app"]["id"]) if card["platform"] == "macos" else None
    lang = language()
    if not app or not lang:
        return app, {}
    host = {
        "platform": host_platform(),
        "arch": ARCH.get(platform.machine().lower()),
        "locale": lang,
        "app_id": card["app"]["id"],
        "adapter": adapter_fingerprint(),
        "version": app["version"],
        "build": app["build"],
    }
    return app, {
        action["id"]: status.rank(card, action, item["receipts"], host)
        for action in card["actions"]
    }


def find(card_id: str) -> dict:
    for item in library.cards(store(), host_platform()):
        if "card" in item and item["card"]["id"] == card_id:
            return item
    raise schema.CardError("card not installed")


def catalog() -> dict:
    """Everything the console shows. Status is computed now, never stored."""
    cards = []
    for item in library.cards(store(), host_platform()):
        if "error" in item:
            cards.append({"error": item["error"]})
            continue
        card = item["card"]
        app, routes = ranked(item)
        cards.append(
            {
                "id": card["id"],
                "version": card["version"],
                "app": card["app"]["name"],
                "app_version": app and f"{app['version']} ({app['build']})",
                "actions": [
                    {
                        "id": a["id"],
                        "title": a["title"],
                        "effect": a.get("effect", "read"),
                        "params": a["params"],
                        "status": routes[a["id"]][0]["status"] if routes else "unknown",
                    }
                    for a in card["actions"]
                ],
            }
        )
    return {"cards": cards, "adapters": adapter_fingerprint() is not None}
