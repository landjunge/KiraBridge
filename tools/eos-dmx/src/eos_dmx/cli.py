"""Command line interface: patch, monitor, send, capture, diff."""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Sequence

from . import __version__
from .monitor import DmxChange, DmxMonitor
from .patch import PatchEntry, PatchTable, read_patch, split_absolute
from .sender import ArtNetSender, SacnSender

DEFAULT_UNIVERSES = (1,)


def parse_universes(text: str) -> list[int]:
    universes: list[int] = []
    for chunk in text.replace(" ", "").split(","):
        if not chunk:
            continue
        if "-" in chunk:
            start, end = chunk.split("-", 1)
            universes.extend(range(int(start), int(end) + 1))
        else:
            universes.append(int(chunk))
    if not universes:
        raise argparse.ArgumentTypeError("no universe given")
    return sorted(set(universes))


def parse_values(text: str) -> dict[int, int]:
    values: dict[int, int] = {}
    for chunk in text.replace(" ", "").split(","):
        if not chunk:
            continue
        if "=" not in chunk:
            raise argparse.ArgumentTypeError(f"expected offset=value, got {chunk!r}")
        offset, value = chunk.split("=", 1)
        values[int(offset)] = int(value)
    return values


def load_table(path: str | None) -> PatchTable | None:
    if not path:
        return None
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    entries = []
    for item in data.get("entries", data if isinstance(data, list) else []):
        entries.append(
            PatchEntry(
                channel=int(item["channel"]),
                part=int(item.get("part", 1)),
                uid=str(item.get("uid", "")),
                label=str(item.get("label", "")),
                manufacturer=str(item.get("manufacturer", "")),
                fixture_type=str(item.get("fixture_type", item.get("type", ""))),
                address=int(item.get("address", 0)),
                intensity_address=int(item.get("intensity_address", 0)),
                level=int(item.get("level", 0)),
                gel=str(item.get("gel", "")),
                texts=tuple(item.get("texts", ())),
                part_count=int(item.get("part_count", 1)),
                end_address=int(item.get("end_address", item.get("address", 0))),
            )
        )
    return PatchTable(entries)


def describe_address(table: PatchTable | None, universe: int, offset: int) -> str:
    if table is None:
        return ""
    owner = table.address_owner(universe, offset)
    if owner is None:
        return "  (unpatched)"
    entry, slot = owner
    label = entry.label or f"Chan {entry.channel}"
    return f"  Chan {entry.channel} {label} [{entry.fixture_type}] slot {slot + 1}"


def change_line(change: DmxChange, table: PatchTable | None) -> str:
    stamp = time.strftime("%H:%M:%S")
    parts = []
    for offset in sorted(change.changed)[:12]:
        suffix = describe_address(table, change.universe, offset)
        parts.append(f"{offset:03d}={change.changed[offset]}{suffix}")
    if len(change.changed) > 12:
        parts.append(f"... +{len(change.changed) - 12} more")
    return (
        f"{stamp} [{change.protocol}] U{change.universe} "
        f"({len(change.changed)} changed) " + " | ".join(parts)
    )


def command_patch(args: argparse.Namespace) -> int:
    table = read_patch(
        args.host,
        args.port,
        user=args.user or None,
        timeout=args.timeout,
        expected_show=args.expected_show or None,
    )
    if not table.complete:
        print(
            f"warning: patch incomplete, {table.missing_count} channel(s) missing",
            file=sys.stderr,
        )
    if args.json:
        print(
            json.dumps(
                {
                    "show": None,
                    "count": len(table.by_channel()),
                    "complete": table.complete,
                    "entries": [
                        {
                            "channel": entry.channel,
                            "part": entry.part,
                            "uid": entry.uid,
                            "label": entry.label,
                            "manufacturer": entry.manufacturer,
                            "fixture_type": entry.fixture_type,
                            "address": entry.address,
                            "universe": split_absolute(entry.address)[0]
                            if entry.address
                            else None,
                            "offset": split_absolute(entry.address)[1]
                            if entry.address
                            else None,
                            "intensity_address": entry.intensity_address,
                            "level": entry.level,
                            "gel": entry.gel,
                            "texts": list(entry.texts),
                            "part_count": entry.part_count,
                            "end_address": entry.end_address,
                        }
                        for entry in table
                    ],
                },
                indent=2,
            )
        )
        return 0
    if not len(table):
        print("No patched channels in this show.")
        return 0
    print(
        f"{'Chan':>5} {'Part':>4}  {'Label':<20} {'Type':<28} "
        f"{'Address':>8} {'U/O':>9} {'Level':>6}"
    )
    for entry in table:
        universe, offset = split_absolute(entry.address) if entry.address else (0, 0)
        print(
            f"{entry.channel:>5} {entry.part:>4}  {entry.label[:20]:<20} "
            f"{entry.fixture_type[:28]:<28} {entry.address:>8} {universe}/{offset:03d} "
            f"{entry.level:>5}%"
        )
    return 0


def command_monitor(args: argparse.Namespace) -> int:
    table = load_table(args.map)

    def emit(change: DmxChange) -> None:
        if args.json:
            print(
                json.dumps(
                    {
                        "protocol": change.protocol,
                        "universe": change.universe,
                        "source": change.source,
                        "changed": change.changed,
                    }
                ),
                flush=True,
            )
        else:
            print(change_line(change, table), flush=True)

    monitor = DmxMonitor(
        args.universes,
        sacn_enabled=not args.no_sacn,
        artnet_enabled=not args.no_artnet,
        interface=args.interface,
        sacn_unicast_port=args.sacn_unicast_port,
        on_change=emit,
    )
    monitor.open()
    for error in monitor.errors:
        print(f"warning: {error}", file=sys.stderr)
    started = time.time()
    try:
        monitor.run(args.duration)
    except KeyboardInterrupt:
        pass
    finally:
        monitor.stop()
    if args.duration and not args.json:
        elapsed = time.time() - started
        print(f"--- after {elapsed:.1f}s: {len(monitor.states)} universe states")
    return 0


def command_send(args: argparse.Namespace) -> int:
    values = args.values
    if not args.allow_live and not args.target.startswith("127."):
        print(
            "refusing to send to a non-loopback target without --allow-live",
            file=sys.stderr,
        )
        return 2
    if args.protocol == "sacn":
        sender = SacnSender(
            target=args.target,
            port=args.port or 5568,
            source_name=args.source_name,
            priority=args.priority,
            interface=args.interface,
        )
    else:
        sender = ArtNetSender(target=args.target, port=args.port or 6454)
    sent = 0
    packet = b""
    try:
        for _ in range(args.repeat):
            packet = sender.send_values(args.universe, values)
            sent += 1
            if args.interval:
                time.sleep(args.interval)
    finally:
        sender.close()
    print(
        f"sent {sent} x {len(packet)} bytes {args.protocol} universe {args.universe} "
        f"to {args.target}:{args.port or (5568 if args.protocol == 'sacn' else 6454)}"
    )
    return 0


def _snapshot_json(monitor: DmxMonitor) -> dict:
    return {
        "captured_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "universes": monitor.snapshot(),
    }


def command_capture(args: argparse.Namespace) -> int:
    monitor = DmxMonitor(
        args.universes,
        sacn_enabled=not args.no_sacn,
        artnet_enabled=not args.no_artnet,
        interface=args.interface,
        sacn_unicast_port=args.sacn_unicast_port,
    )
    monitor.open()
    for error in monitor.errors:
        print(f"warning: {error}", file=sys.stderr)
    try:
        monitor.run(args.duration)
    finally:
        monitor.stop()
    data = _snapshot_json(monitor)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
        print(f"wrote {len(monitor.states)} universe states to {args.out}")
    else:
        print(json.dumps(data, indent=2, sort_keys=True))
    return 0


def _flatten(snapshot: dict) -> dict[tuple[str, int], list[int]]:
    flat: dict[tuple[str, int], list[int]] = {}
    universes = snapshot.get("universes", snapshot)
    for protocol, items in universes.items():
        if protocol not in ("sacn", "artnet"):
            continue
        for universe, state in items.items():
            slots = state.get("slots", []) if isinstance(state, dict) else []
            flat[(protocol, int(universe))] = list(slots)
    return flat


def command_diff(args: argparse.Namespace) -> int:
    with open(args.before, encoding="utf-8") as handle:
        before = _flatten(json.load(handle))
    with open(args.after, encoding="utf-8") as handle:
        after = _flatten(json.load(handle))
    table = load_table(args.map)
    keys = sorted(set(before) | set(after))
    any_change = False
    for key in keys:
        protocol, universe = key
        old = before.get(key, [])
        new = after.get(key, [])
        length = max(len(old), len(new))
        changes = []
        for index in range(length):
            old_value = old[index] if index < len(old) else 0
            new_value = new[index] if index < len(new) else 0
            if old_value != new_value:
                changes.append((index + 1, old_value, new_value))
        if not changes:
            continue
        any_change = True
        print(f"[{protocol}] U{universe}: {len(changes)} changed")
        for offset, old_value, new_value in changes[:40]:
            print(
                f"  {offset:03d}: {old_value:>3} -> {new_value:>3}"
                f"{describe_address(table, universe, offset)}"
            )
        if len(changes) > 40:
            print(f"  ... +{len(changes) - 40} more")
    if not any_change:
        print("no changes")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="eos-dmx",
        description="Eos DMX toolkit: read patch, monitor sACN/Art-Net, verify output.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    patch = sub.add_parser("patch", help="read the patch table from a running Eos")
    patch.add_argument("--host", default="127.0.0.1")
    patch.add_argument("--port", type=int, default=3037)
    patch.add_argument(
        "--user",
        type=int,
        default=90,
        help="dedicated Eos user for this connection (0 = use the console user)",
    )
    patch.add_argument("--timeout", type=float, default=5.0)
    patch.add_argument(
        "--expected-show",
        default="",
        help="reject the read if the connected show name differs",
    )
    patch.add_argument("--json", action="store_true")
    patch.set_defaults(func=command_patch)

    monitor = sub.add_parser(
        "monitor", help="listen for sACN/Art-Net and print changes"
    )
    monitor.add_argument(
        "--universes", type=parse_universes, default=list(DEFAULT_UNIVERSES)
    )
    monitor.add_argument("--interface", default="0.0.0.0")
    monitor.add_argument("--no-sacn", action="store_true")
    monitor.add_argument("--no-artnet", action="store_true")
    monitor.add_argument(
        "--sacn-unicast-port",
        type=int,
        help="listen for unicast sACN on this port instead of joining multicast groups",
    )
    monitor.add_argument("--duration", type=float)
    monitor.add_argument("--map", help="patch JSON from 'eos-dmx patch --json'")
    monitor.add_argument("--json", action="store_true")
    monitor.set_defaults(func=command_monitor)

    send = sub.add_parser("send", help="send one or more DMX values")
    send.add_argument("--protocol", choices=("sacn", "artnet"), default="sacn")
    send.add_argument("--universe", type=int, required=True)
    send.add_argument("--values", type=parse_values, required=True)
    send.add_argument("--target", default="127.0.0.1")
    send.add_argument("--port", type=int)
    send.add_argument("--interface", default="0.0.0.0")
    send.add_argument("--source-name", default="eos-dmx")
    send.add_argument("--priority", type=int, default=100)
    send.add_argument("--repeat", type=int, default=1)
    send.add_argument("--interval", type=float, default=0.0)
    send.add_argument("--allow-live", action="store_true")
    send.set_defaults(func=command_send)

    capture = sub.add_parser("capture", help="snapshot all universes for a duration")
    capture.add_argument(
        "--universes", type=parse_universes, default=list(DEFAULT_UNIVERSES)
    )
    capture.add_argument("--interface", default="0.0.0.0")
    capture.add_argument("--no-sacn", action="store_true")
    capture.add_argument("--no-artnet", action="store_true")
    capture.add_argument("--sacn-unicast-port", type=int)
    capture.add_argument("--duration", type=float, default=2.0)
    capture.add_argument("--out")
    capture.set_defaults(func=command_capture)

    diff = sub.add_parser("diff", help="compare two captures")
    diff.add_argument("before")
    diff.add_argument("after")
    diff.add_argument("--map")
    diff.set_defaults(func=command_diff)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
