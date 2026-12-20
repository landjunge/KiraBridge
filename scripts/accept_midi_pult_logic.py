#!/usr/bin/env python3
"""Logic Pro acceptance for the virtual MCU pult: what Logic *reports*, not what was sent.

Run it with the interpreter of the build under test, with a Logic test copy open that has
one Mackie Control and three Mackie Control XT control surfaces set up on the ports this
script publishes. It publishes the blocks, waits until Logic has completed the handshake
with each block, moves faders across the blocks and reads back the value Logic reported.

Exit code 0 only if every block was confirmed by Logic and every moved fader was reported
back with the same value. `sent` alone never counts. Use only a disposable copy because
these moves change mixer values in Logic. The Touch-mode recording check
(step 3 of the acceptance) is done separately in Logic.
"""

from __future__ import annotations

import argparse
import json
import sys
import time

from kirabridge.coremidi import MidiSystem
from kirabridge.midi_mcu_bank import MAX_BLOCKS
from kirabridge.midi_runtime import MidiRuntime

# One fader at each block edge, the last strip of every block, and the master.
DEFAULT_FADERS = (0, 7, 8, 15, 16, 23, 24, 31, 32)


def wait_for(predicate, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def run(args: argparse.Namespace) -> dict:
    runtime = MidiRuntime(lambda: MidiSystem())
    runtime.start()
    result: dict = {"name": args.name, "blocks": args.blocks, "checks": {}}
    try:
        status = runtime.mcu_start(args.name, args.blocks)
        ports = [block["name"] for block in status["blocks"]]
        result["ports"] = ports
        print("Published ports (select these as input and output in Logic):")
        for port in ports:
            print(f"  - {port}")
        print(f"Waiting up to {args.wait:.0f}s for Logic to connect to every block ...")
        wait_for(
            lambda: all(b["handshake"] == "confirmed" for b in runtime.mcu_status()["blocks"]),
            args.wait,
        )
        blocks = runtime.mcu_status()["blocks"]
        result["checks"]["handshake"] = {
            b["name"]: {"state": b["handshake"], "host_messages": b["counters"]["received"]}
            for b in blocks
        }
        confirmed = [b["handshake"] == "confirmed" for b in blocks]
        result["checks"]["blocks_confirmed_by_logic"] = all(confirmed)
        if not all(confirmed):
            print(
                "NOT CONFIRMED by Logic:",
                [b["name"] for b in blocks if b["handshake"] != "confirmed"],
            )

        faders = [f for f in args.faders if f == 32 or f < runtime.bank.fader_count]
        rows = []
        for index, fader in enumerate(faders):
            position = round(0.15 + 0.7 * index / max(1, len(faders) - 1), 3)
            runtime.mcu_act("fader", fader=fader, position=position)
            wait_for(
                lambda f=fader: (
                    runtime.mcu_status()["faders"][f]["state"]
                    in {"reported_same", "reported_different"}
                ),
                args.report_wait,
            )
            row = runtime.mcu_status()["faders"][fader]
            rows.append(
                {"fader": fader, "sent": position, **{k: row[k] for k in ("reported", "state")}}
            )
        result["checks"]["faders"] = rows
        result["checks"]["all_faders_reported_same"] = all(
            r["state"] == "reported_same" for r in rows
        )
        print(f"{'fader':>5} {'sent':>6} {'reported':>9}  state")
        for r in rows:
            print(f"{r['fader']:>5} {r['sent']:>6} {str(r['reported']):>9}  {r['state']}")
    finally:
        runtime.stop()
    result["passed"] = bool(
        result["checks"].get("blocks_confirmed_by_logic")
        and result["checks"].get("all_faders_reported_same")
    )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--name", default="KiraBridge MCU")
    parser.add_argument("--blocks", type=int, default=MAX_BLOCKS, choices=range(1, MAX_BLOCKS + 1))
    parser.add_argument("--wait", type=float, default=120.0, help="seconds to wait for Logic")
    parser.add_argument("--report-wait", type=float, default=3.0, help="seconds per fader")
    parser.add_argument("--faders", type=int, nargs="+", default=list(DEFAULT_FADERS))
    parser.add_argument("--report", help="write the JSON result to this new file")
    args = parser.parse_args()
    result = run(args)
    print("RESULT:", "PASSED" if result["passed"] else "NOT PASSED")
    if args.report:
        with open(args.report, "x", encoding="utf-8") as handle:
            json.dump(result, handle, indent=2)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
