"""Demonstrate the AI verification loop without a console or hardware.

A fake patch says channels 1..3 live on universe 1, slots 1..3.  The script
captures a baseline, sends a new look over unicast sACN (loopback only, so no
fixture on the network can see it), captures again and checks that exactly the
expected addresses changed.
"""

from __future__ import annotations

import socket
import time

from eos_dmx.monitor import DmxMonitor
from eos_dmx.patch import PatchEntry, PatchTable
from eos_dmx.sender import SacnSender

PATCH = PatchTable(
    [
        PatchEntry(
            channel=1,
            part=1,
            label="Front L",
            fixture_type="Generic_Dimmer",
            address=1,
            end_address=1,
            intensity_address=1,
        ),
        PatchEntry(
            channel=2,
            part=1,
            label="Front R",
            fixture_type="Generic_Dimmer",
            address=2,
            end_address=2,
            intensity_address=2,
        ),
        PatchEntry(
            channel=3,
            part=1,
            label="Back",
            fixture_type="Generic_Dimmer",
            address=3,
            end_address=3,
            intensity_address=3,
        ),
    ]
)


def free_port() -> int:
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def main() -> int:
    port = free_port()
    monitor = DmxMonitor(
        universes=[],
        artnet_enabled=False,
        sacn_unicast_port=port,
    )
    monitor.open()
    if monitor.errors:
        print("monitor errors:", monitor.errors)
        return 1

    # 1. Baseline: what does the output look like before the command?
    monitor.poll(0.2)
    baseline = monitor.snapshot()

    # 2. Execute the intended look (here: direct sACN, in production: OSC).
    sender = SacnSender(target="127.0.0.1", port=port, source_name="example")
    try:
        sender.send_values(1, {1: 204, 2: 128})
    finally:
        sender.close()

    # 3. Capture the result.
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        if monitor.poll(0.1):
            break
    after = monitor.snapshot()
    monitor.stop()

    before_slots = baseline.get("sacn", {}).get(1, {}).get("slots", [])
    after_slots = after.get("sacn", {}).get(1, {}).get("slots", [])
    changed = {
        index + 1: value
        for index, value in enumerate(after_slots)
        if (before_slots[index] if index < len(before_slots) else 0) != value
    }

    print(f"changed addresses on universe 1: {changed}")
    for offset, value in sorted(changed.items()):
        owner = PATCH.address_owner(1, offset)
        if owner is None:
            print(f"  {offset:03d} = {value}  (unpatched)")
        else:
            entry, slot = owner
            print(
                f"  {offset:03d} = {value}  Chan {entry.channel} {entry.label} "
                f"[{entry.fixture_type}] slot {slot + 1}"
            )

    expected = {1, 2}
    ok = set(changed) == expected
    print("within expected footprint:", ok)
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
