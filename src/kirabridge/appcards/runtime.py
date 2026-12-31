"""What this host can do with stored cards: installed apps, executing code and action status.

Apple events run through KiraBridge App Adapters, system tools through the runner of KiraBridge
App Atlas. Both are used as installed, else from a copy the user placed in the data folder, so
the code a receipt names is the code that runs.
"""

import hashlib
import importlib
import importlib.util
import os
import platform
import plistlib
import subprocess
import sys
import time
from functools import lru_cache
from pathlib import Path

from kirabridge import paths

from . import library, schema, status

ARCH = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}
ADAPTERS = "kirabridge_app_adapters"
ATLAS = "appatlas"
SYSTEM_VERSION = Path("/System/Library/CoreServices/SystemVersion.plist")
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


def _package_root(name: str, folder: str) -> Path | None:
    """The installed package, else a copy the user placed under <data>/appcards/<folder>."""
    spec = importlib.util.find_spec(name)
    if spec is None:
        local = store() / folder
        if not (local / name / "__init__.py").is_file():
            return None
        sys.path.append(str(local))
        importlib.invalidate_caches()
        spec = importlib.util.find_spec(name)
    return Path(spec.origin).parent if spec and spec.origin else None


def _adapter_root() -> Path | None:
    return _package_root(ADAPTERS, "adapters")


def atlas_modules():
    """(runner, its fingerprint module) of App Atlas, or None when it is not installed."""
    if _package_root(ATLAS, "atlas") is None:
        return None
    # The runner imports the adapter library lazily; make a local copy of it findable.
    _adapter_root()
    try:
        return (
            importlib.import_module(f"{ATLAS}.runners"),
            importlib.import_module(f"{ATLAS}.execpath"),
        )
    except ImportError:
        return None


def atlas_apple_translation():
    """Only the installed Atlas implementation, never code from card archives."""
    if atlas_modules() is None:
        return None
    try:
        return importlib.import_module(f"{ATLAS}.jxa")
    except ImportError:
        return None


RUNNABLE = ("apple_event", "cli", "adapter")


def run_route(action: dict, routes: dict) -> tuple[str | None, dict]:
    """(id of the route that would run, that route). Without a runnable one the id is None.

    ``routes`` is what ``ranked`` returned: best status first, so a proven route is taken
    whenever a runnable one exists.
    """
    kinds = {r["id"]: r["kind"] for r in action["routes"]}
    order = [r["route"] for r in routes.get(action["id"], [])] or list(kinds)
    chosen = next((i for i in order if kinds[i] in RUNNABLE), None)
    return chosen, next(r for r in action["routes"] if r["id"] == (chosen or order[0]))


def atlas_pathway():
    """App Atlas' rules for resolving a target and confirming a change, or None."""
    if atlas_modules() is None:
        return None
    try:
        return importlib.import_module(f"{ATLAS}.pathway")
    except ImportError:
        return None


@lru_cache(maxsize=4)
def _helper_state(installer, helper: Path, _window: int) -> str:
    """The signature check starts codesign; a listing asks once every few seconds."""
    return installer.helper_state(helper)


def photos() -> tuple[str | None, object, Path | None]:
    """(why not, Atlas photokit module, helper app) for the PhotoKit route.

    Read only, as the installer contract of the adapter library defines it: the helper is
    not started and the Photos permission is neither asked for nor checked.
    """
    if atlas_modules() is None:
        return "tool_runner_missing", None, None
    try:
        runner = importlib.import_module(f"{ATLAS}.photokit")
    except ImportError:
        return "photos_runner_missing", None, None
    if _adapter_root() is None:
        return "adapter_library_missing", None, None
    try:
        installer = importlib.import_module(f"{ADAPTERS}.photos_install")
    except ImportError:
        return "adapter_library_outdated", None, None
    if sys.platform != "darwin" or installer.macos_major() < installer.MIN_MACOS:
        return "macos_too_old", None, None
    helper = installer.DEFAULT_DIR / installer.APP_NAME
    state = _helper_state(installer, helper, int(time.monotonic() // 5))
    if state != "current":
        return f"helper_{state}", None, None
    return None, runner, helper


def logic_reader():
    """App Atlas' reader of Logic project files, or None when this Atlas has none."""
    if atlas_modules() is None:
        return None
    try:
        return importlib.import_module(f"{ATLAS}.logic")
    except ImportError:
        return None


# Adapters that find the target, act once and read back in one call: (module, app).
SCRIPTED = {"macos.notes": ("notes_adapter", "Notes"), "macos.safari": ("safari_adapter", "Safari")}


def scripted(name: str):
    """App Atlas' module of one scripted adapter, or None when this Atlas has none."""
    if atlas_modules() is None:
        return None
    try:
        return importlib.import_module(f"{ATLAS}.{SCRIPTED[name][0]}")
    except ImportError:
        return None


# Adapters that drive the open Logic project: name -> App Atlas module.
LOGIC_OPEN = {"macos.logic.live": "logic_adapter", "macos.logic.keys": "logic_keys"}


def logic_open(name: str):
    """App Atlas' adapter for the open Logic project, or None when this Atlas has none."""
    if atlas_modules() is None:
        return None
    try:
        return importlib.import_module(f"{ATLAS}.{LOGIC_OPEN[name]}")
    except ImportError:
        return None


def adapter_runner(name: str) -> tuple[str | None, object, Path | None]:
    """(why not, module that runs the route, helper app) of one library adapter."""
    if name == "macos.photos":
        return photos()
    if name == "macos.logic":
        if atlas_modules() is None:
            return "tool_runner_missing", None, None
        reader = logic_reader()
        return (None, reader, None) if reader else ("logic_runner_missing", None, None)
    if name in SCRIPTED:
        if atlas_modules() is None:
            return "tool_runner_missing", None, None
        module = scripted(name)
        return (None, module, None) if module else ("adapter_runner_missing", None, None)
    if name in LOGIC_OPEN:
        if atlas_modules() is None:
            return "tool_runner_missing", None, None
        live = logic_open(name)
        return (None, live, None) if live else ("logic_runner_missing", None, None)
    return "adapter_unknown", None, None


def adapter_route_fingerprints() -> dict:
    """Installed code of the library adapters that `adapter` routes name."""
    found = {}
    if atlas_modules() is None:
        return found
    if _adapter_root() is not None:
        try:
            photokit = importlib.import_module(f"{ATLAS}.photokit")
            found["macos.photos"] = photokit.fingerprint()
        except (ImportError, OSError, ValueError, KeyError):
            pass
    reader = logic_reader()
    if reader is not None:
        try:
            found["macos.logic"] = reader.fingerprint()
        except OSError:
            pass
    for name in SCRIPTED:
        module = scripted(name)
        if module is not None:
            try:
                found[name] = module.fingerprint()
            except OSError:
                pass
    for name in LOGIC_OPEN:
        live = logic_open(name)
        if live is not None:
            try:
                found[name] = live.fingerprint()
            except OSError:
                pass
    return found


def apple_path_fingerprint(app_id: str) -> str | None:
    modules = atlas_modules()
    if modules is None or atlas_apple_translation() is None:
        return None
    try:
        return modules[1].fingerprint("apple_event", app_id)
    except (OSError, ImportError, ValueError, KeyError):
        return None


def runner_fingerprint(tool: str | None = None) -> str | None:
    """Identifies the code that would run a system tool. An Atlas without per-tool
    fingerprints returns the same value for every tool."""
    modules = atlas_modules()
    if modules is None:
        return None
    try:
        return modules[1].fingerprint("cli", tool)
    except OSError:
        return None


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


def execution_fingerprint(bundle: str) -> str | None:
    """The `/2` value: the library's own fingerprint of the adapter that serves this app."""
    modules = adapter_modules()
    if modules is None:
        return None
    try:
        code = importlib.import_module(f"{ADAPTERS}.fingerprint")
        adapter = modules[1].AppleEventsAdapter.for_app(bundle)
        return code.execution_fingerprint(adapter)["fingerprint"]
    except (ImportError, OSError, ValueError, KeyError, modules[0].AdapterError):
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


_bundles: dict[str, str] = {}
_SYSTEM_APPS = {
    "com.apple.ActivityMonitor": "/System/Applications/Utilities/Activity Monitor.app",
    "com.apple.AddressBook": "/System/Applications/Contacts.app",
    "com.apple.CertificateAssistant": "/System/Library/CoreServices/Certificate Assistant.app",
    "com.apple.ColorSyncUtility": "/System/Applications/Utilities/ColorSync Utility.app",
    "com.apple.Dictionary": "/System/Applications/Dictionary.app",
    "com.apple.DirectoryUtility": "/System/Library/CoreServices/Applications/Directory Utility.app",
    "com.apple.FontBook": "/System/Applications/Font Book.app",
    "com.apple.Music": "/System/Applications/Music.app",
    "com.apple.Notes": "/System/Applications/Notes.app",
    "com.apple.Photos": "/System/Applications/Photos.app",
    "com.apple.Preview": "/System/Applications/Preview.app",
    "com.apple.QuickTimePlayerX": "/System/Applications/QuickTime Player.app",
    "com.apple.Spotlight": "/System/Library/CoreServices/Spotlight.app",
    "com.apple.SystemProfiler": "/System/Applications/Utilities/System Information.app",
    "com.apple.TV": "/System/Applications/TV.app",
    "com.apple.Terminal": "/System/Applications/Utilities/Terminal.app",
    "com.apple.TextEdit": "/System/Applications/TextEdit.app",
    "com.apple.archiveutility": "/System/Library/CoreServices/Applications/Archive Utility.app",
    "com.apple.audio.AudioMIDISetup": "/System/Applications/Utilities/Audio MIDI Setup.app",
    "com.apple.finder": "/System/Library/CoreServices/Finder.app",
    "com.apple.iCal": "/System/Applications/Calendar.app",
    "com.apple.imageevents": "/System/Library/CoreServices/Image Events.app",
    "com.apple.installer": "/System/Library/CoreServices/Installer.app",
    "com.apple.mail": "/System/Applications/Mail.app",
    "com.apple.printcenter": "/System/Applications/Utilities/Print Center.app",
    "com.apple.reminders": "/System/Applications/Reminders.app",
    "com.apple.shortcuts": "/System/Applications/Shortcuts.app",
    "com.apple.systemevents": "/System/Library/CoreServices/System Events.app",
    "com.apple.systempreferences": "/System/Applications/System Settings.app",
    "com.apple.wifi.diagnostics": (
        "/System/Library/CoreServices/Applications/Wireless Diagnostics.app"
    ),
}


def _read_bundle(bundle: str, app_id: str) -> dict | None:
    """None when the folder is gone, damaged or now holds another app."""
    try:
        info = plistlib.loads((Path(bundle) / "Contents/Info.plist").read_bytes())
        if info.get("CFBundleIdentifier") != app_id:
            return None
        if app_id == "com.image-line.flstudio" and "CFBundleShortVersionString" not in info:
            info["CFBundleShortVersionString"] = info["CFBundleVersion"]
        return {
            "bundle": bundle,
            "version": info["CFBundleShortVersionString"],
            "build": info["CFBundleVersion"],
        }
    except (OSError, KeyError, ValueError):
        return None


def installed(app_id: str) -> dict | None:
    """Bundle, version and build of an installed macOS app, read without launching it.

    Asking Spotlight costs a process per call, so the bundle found once is read again
    directly. Version and build always come from the file, so an update shows at once.
    """
    if sys.platform != "darwin":
        return None
    known = _bundles.get(app_id)
    if known and (found := _read_bundle(known, app_id)):
        return found
    # Spotlight can stall even for built-in apps. Validate the system copy first.
    system = _SYSTEM_APPS.get(app_id)
    if system and (found := _read_bundle(system, app_id)):
        _bundles[app_id] = system
        return found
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
        if app := _read_bundle(bundle, app_id):
            _bundles[app_id] = bundle
            return app
    return None


def companion_available(runner, tool: str) -> bool:
    """An older Atlas may not have shipped the app helper, or lost its executable bit."""
    if tool not in schema.APP_COMMANDS:
        return True
    program = runner.TOOLS.get("macos", {}).get(tool)
    return bool(program and Path(program).is_file() and os.access(program, os.X_OK))


def tool_card(card: dict) -> bool:
    """A card for system tools: it has no app bundle and belongs to the macOS build."""
    return all(
        r["kind"] == "cli" and r["tool"] not in schema.APP_COMMANDS
        for a in card["actions"]
        for r in a["routes"]
    )


def system() -> dict | None:
    if sys.platform != "darwin":
        return None
    try:
        info = plistlib.loads(SYSTEM_VERSION.read_bytes())
        return {"version": info["ProductVersion"], "build": info["ProductBuildVersion"]}
    except (OSError, KeyError, ValueError):
        return None


def ranked(item: dict) -> tuple[dict | None, dict[str, list]]:
    """(installed app or system, routes per action best first). No routes: status unknown."""
    card = item["card"]
    app = None
    if card["platform"] == "macos":
        app = system() if tool_card(card) else installed(card["app"]["id"])
    lang = language()
    if not app or not lang:
        return app, {}
    second = card["format"] == schema.FORMAT_2
    uses_apple_events = any(
        r["kind"] == "apple_event" for a in card["actions"] for r in a["routes"]
    )
    if "bundle" not in app or not uses_apple_events:
        adapter = None
    elif second:
        adapter = (adapter_fingerprint(), execution_fingerprint(app["bundle"]))
    else:
        adapter = adapter_fingerprint()
    host = {
        "platform": host_platform(),
        "arch": ARCH.get(platform.machine().lower()),
        "locale": lang,
        "app_id": card["app"]["id"],
        "adapter": adapter,
        "adapters": {},
        "path": {
            "cli": {
                tool: runner_fingerprint(tool)
                for tool in {
                    r["tool"] for a in card["actions"] for r in a["routes"] if r["kind"] == "cli"
                }
            },
            "apple_event": apple_path_fingerprint(card["app"]["id"])
            if second and "bundle" in app and uses_apple_events
            else None,
        },
        "version": app["version"],
        "build": app["build"],
    }
    if any(r["kind"] == "adapter" for a in card["actions"] for r in a["routes"]):
        host["adapters"] = adapter_route_fingerprints()
        modules = atlas_modules()
        # Each adapter has its own code path; only those installed here are named.
        if modules is not None:
            paths_by_adapter = {}
            for name in host["adapters"]:
                try:
                    paths_by_adapter[name] = (
                        modules[1].fingerprint("adapter")
                        if name == "macos.photos"
                        else modules[1].fingerprint("adapter", name)
                    )
                except (OSError, ImportError, ValueError, KeyError):
                    continue
            host["path"]["adapter"] = paths_by_adapter
    # Avoid hashing every unrelated receipt for every action and route.
    # Preserve package order for last-run metrics. rank still verifies each candidate.
    by_digest = {}
    for position, receipt in enumerate(item["receipts"]):
        if isinstance(receipt, dict) and isinstance(receipt.get("digest"), str):
            by_digest.setdefault(receipt["digest"], []).append((position, receipt))
    ranked_routes = {}
    for action in card["actions"]:
        digests = {schema.action_digest(card, action, r) for r in action["routes"]}
        candidates = sorted(pair for digest in digests for pair in by_digest.get(digest, ()))
        ranked_routes[action["id"]] = status.rank(card, action, [r for _, r in candidates], host)
    return app, ranked_routes


def find(card_id: str) -> dict:
    """One card, without unpacking the others. Sources are only read again after a change."""
    from . import search  # search builds on this module

    with search._lock:
        search.sync(store())
    item = library.card(store(), host_platform(), card_id)
    if item is None:
        raise schema.CardError("card not installed")
    return item


def catalog() -> dict:
    """Everything the console shows. Status is computed now, never stored."""
    root, platform = store(), host_platform()
    problems = library.sync(root) + library.bundle_conflicts(root, platform)
    cards = []
    for item in library.cards(root, platform):
        if "error" in item:
            cards.append({"error": item["error"]})
            continue
        card = item["card"]
        app, routes = ranked(item)
        cards.append(
            {
                "id": card["id"],
                "version": card["version"],
                "format": card["format"],
                "app": card["app"]["name"],
                "app_version": app and f"{app['version']} ({app['build']})",
                "tool": tool_card(card),
                "actions": [
                    {
                        "id": a["id"],
                        "title": a["title"],
                        "effect": a.get("effect", "read"),
                        "capability": a.get("capability"),
                        "intents": a.get("intents", {}),
                        "on_existing": a.get("on_existing"),
                        "params": a["params"],
                        "kinds": sorted({r["kind"] for r in a["routes"]}),
                        "status": routes[a["id"]][0]["status"] if routes else "unknown",
                    }
                    for a in card["actions"]
                ],
            }
        )
    return {
        "cards": cards,
        "adapters": adapter_fingerprint() is not None,
        "runner": runner_fingerprint() is not None,
        "problems": problems,
    }
