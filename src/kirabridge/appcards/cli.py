"""`kirabridge appcards`: import packages and show what their evidence is worth on this host."""

import importlib.util
import platform
import plistlib
import subprocess
import sys
from pathlib import Path

from kirabridge import paths

from . import library, package, schema, status

ARCH = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}


def store() -> Path:
    return paths.data_dir() / "appcards"


def _platform() -> str:
    return {"darwin": "macos", "win32": "windows"}.get(sys.platform, "linux")


def _language() -> str | None:
    try:
        prefs = Path.home() / "Library/Preferences/.GlobalPreferences.plist"
        return plistlib.loads(prefs.read_bytes())["AppleLanguages"][0].split("-")[0]
    except (OSError, KeyError, IndexError, ValueError):
        return None


def _installed(app_id: str) -> dict | None:
    """Version and build of an installed macOS app, read without launching it."""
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
            return {"version": info["CFBundleShortVersionString"], "build": info["CFBundleVersion"]}
        except (OSError, KeyError, ValueError):
            continue
    return None


# Same files and formula as App Atlas: a receipt is bound to the adapter code it was verified with.
ADAPTER_FILES = (
    "core.py",
    "sdef.py",
    "transport.py",
    "adapters/apple_events.py",
    "adapters/apple_driver.js",
)


def _adapter_fingerprint() -> str | None:
    """None when KiraBridge App Adapters is absent; Apple event receipts then cannot match."""
    spec = importlib.util.find_spec("kirabridge_app_adapters")
    if not spec or not spec.origin:
        return None
    root = Path(spec.origin).parent
    try:
        return schema.digest(
            {name: schema.digest((root / name).read_bytes()) for name in ADAPTER_FILES}
        )
    except OSError:
        return None


def summary(item: dict) -> dict:
    """Status is computed here from receipts and host facts, never taken from the package."""
    card = item["card"]
    unproven = status.missing_evidence(card, item["receipts"])
    result = {
        "id": card["id"],
        "version": card["version"],
        "app": card["app"]["name"],
        "sha256": item["sha256"],
        "actions": len(card["actions"]),
        "with_native_receipt": len(card["actions"]) - len(unproven),
    }
    app = _installed(card["app"]["id"]) if card["platform"] == "macos" else None
    language = _language()
    if not app or not language:
        result["host"] = {"status": "unknown", "reason": "app or language not determined"}
        return result
    host = {
        "platform": _platform(),
        "arch": ARCH.get(platform.machine().lower()),
        "locale": language,
        "app_id": card["app"]["id"],
        "adapter": _adapter_fingerprint(),
        **app,
    }
    counts: dict[str, int] = {}
    for action in card["actions"]:
        best = status.rank(card, action, item["receipts"], host)[0]["status"]
        counts[best] = counts.get(best, 0) + 1
    result["host"] = {**app, "adapter": host["adapter"], "actions_by_status": counts}
    return result


def execute(args) -> dict:
    if args.action == "list":
        return {
            "cards": [
                c if "error" in c else summary(c) for c in library.cards(store(), _platform())
            ]
        }
    imported, failed = [], []
    for name in args.packages:
        try:
            path = Path(name)
            if path.stat().st_size > package.MAX_TOTAL:
                raise schema.CardError("package too large")
            item = library.add(store(), path.read_bytes())
            imported.append({**summary(item), "imported": item["imported"]})
        except (OSError, ValueError) as exc:
            failed.append({"package": name, "error": str(exc)})
    return {"cards": imported, "failed": failed}
