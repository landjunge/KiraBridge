"""Local command over the existing authenticated daemon. No new server or permissions."""

import argparse
import asyncio
import json
from pathlib import Path

from kirabridge.bridge_core.config import load_config
from kirabridge.bridge_core.models import BridgeError
from kirabridge.local_runtime import default_config, peer
from kirabridge.mcp_gateway.client import MCPClientPool

from .goals import verify
from .media import wav_duration
from .profiles import CATALOG, MAIL, MUSIC, QUICKTIME, SHORTCUTS, TEXTEDIT
from .resolver import Resolver, Unresolved, named


async def run(options):
    profile = options.profile
    context = {}
    if profile in (MAIL, MUSIC):
        from .isolated import inspect_fixture

        return await inspect_fixture(profile, getattr(options, "locale", None))
    if profile == SHORTCUTS:
        from .shortcuts import run_qr

        return await run_qr(options)
    if profile == QUICKTIME:
        context.update(title=options.fixture.name, expected=wav_duration(options.fixture))
    if profile == TEXTEDIT:
        with options.fixture.open("rb") as stream:
            data = stream.read(262145)
        if len(data) > 262144:
            raise Unresolved("fixture_too_large")
        context.update(title=options.fixture.name, expected=data.decode("utf-8"))

    async with MCPClientPool(call_timeout=20) as pool:
        await pool.connect(peer(load_config(str(default_config())), "local"))

        async def call(tool, args):
            reply = await pool.call("daemon", tool, args)
            value = reply.structuredContent or {}
            if reply.isError or value.get("error"):
                raise Unresolved((value.get("error") or {}).get("code", "unavailable"))
            return value

        ax = Resolver(call)
        await ax.bind(profile)
        try:
            if options.navigate:
                windows = list(named(await ax.children(), "AXWindow", profile.windows))
                if not windows:
                    await ax.press_audio()
            # A fresh observation may replace a transient failed read, never a press.
            for attempt in range(2):
                try:
                    return await verify(ax, **context)
                except Unresolved as exc:
                    transient = {"macos_tree_changed", "macos_accessibility_unavailable"}
                    if ax.action_id:
                        transient.add("not_found")
                    if attempt or str(exc) not in transient:
                        raise
                    await asyncio.sleep(0.35)
        finally:
            options.action_id = ax.action_id


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.set_defaults(navigate=False, action_id=None)
    commands = parser.add_subparsers(required=True, dest="app")
    catalog = commands.add_parser("catalog")
    catalog.add_argument(
        "--installed", action="store_true", help="Local Apple inventory and dated evidence"
    )
    probe = commands.add_parser(
        "probe", help="Check one new Apple profile without launching the app"
    )
    probe.add_argument("bundle", help="Exact bundle identifier from catalog --installed")
    commands.add_parser("mail", help="Isolated generated EML and simulated header only")
    music = commands.add_parser("music", help="Generated WAV and installed menu resources only")
    music.add_argument(
        "--locale", default="de", help="Exact installed menu locale, e.g. fr or en_GB"
    )
    quicktime = commands.add_parser("quicktime")
    quicktime.add_argument("fixture", type=Path, help="Already open PCM WAV fixture")
    shortcuts = commands.add_parser("shortcuts")
    shortcuts.add_argument("--run", action="store_true", help="Run the unique QR shortcut once")
    logic = commands.add_parser("logic")
    logic.add_argument("--language", required=True, choices=["de", "en"])
    logic.add_argument("--navigate", action="store_true", help="Allow one Audio menu press")
    shortcuts.add_argument(
        "--allow-once", action="store_true", help="Allow one verified barcode output"
    )
    textedit = commands.add_parser("textedit")
    textedit.add_argument("fixture", type=Path, help="Already open UTF-8 test document")
    args = parser.parse_args()
    if args.app == "probe" or (args.app == "catalog" and args.installed):
        from .apple_catalog import inspect_one, overview

        if args.app == "catalog":
            print(json.dumps(overview(), ensure_ascii=False))
            return 0
        try:
            result = inspect_one(args.bundle)
        except Unresolved as exc:
            print(json.dumps({"status": str(exc)}))
            return 1
        print(json.dumps(result, ensure_ascii=False))
        return int(any(action["status"] == "blocked" for action in result["actions"]))
    if args.app == "catalog":
        print(
            json.dumps(
                {
                    key: {
                        "bundle": items[0].bundle,
                        "goal": items[0].goal,
                        "reference_version": items[0].version,
                        "reference_build": items[0].build,
                        "revision": items[0].revision,
                    }
                    for key, items in CATALOG.items()
                }
            )
        )
        return 0
    args.profile = next(
        p for p in CATALOG[args.app] if p.language == getattr(args, "language", p.language)
    )
    try:
        result = asyncio.run(run(args))
    except Unresolved as exc:
        result = {"status": str(exc)}
    except BridgeError as exc:
        result = {"status": exc.code}
    except (OSError, UnicodeError, KeyError, ValueError, TimeoutError):
        result = {"status": "incomplete"}
    if args.action_id:
        result.update(navigation_task=args.action_id, automatic_retry=False)
    print(json.dumps(result, sort_keys=True))
    return (
        0
        if result["status"] in {"verified", "identified", "adapter_checked", "resources_checked"}
        else 1
    )


if __name__ == "__main__":
    raise SystemExit(main())
