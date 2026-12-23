#!/usr/bin/env python3
"""Build a no-device, deterministic MIDI seed for the 32-track Logic proof template."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from kirabridge.logicgen.smf import PPQ, build_smf, compare_with_plan, read_smf

MATRIX = Path(__file__).with_name("fixtures") / "logic_independent_matrix.json"


def seed() -> dict:
    fixture = json.loads(MATRIX.read_text(encoding="utf-8"))["fixture"]
    count = fixture["minimum_tracks"]
    if count != 32:
        raise ValueError("the independent Logic fixture requires exactly 32 channels")
    # Keep one known tempo and an audible probe at each automation window. Short
    # notes span all lanes without automation, controller messages or a preset change.
    return {
        "project": {"name": fixture["name"], "tempo_bpm": 100, "time_signature": (4, 4)},
        "ppq": PPQ,
        "tempo_changes": [{"tick": 0, "bpm": 100}],
        "tracks": [
            {
                "name": f"T{number:02}",
                "midi_channel": 1 + (number - 1) % 16,
                "notes": [
                    {
                        "tick": PPQ * beat,
                        "length": PPQ // 2,
                        "pitch": 47 + number,
                        "velocity": 45 + number % 12,
                    }
                    for beat in range(0, 81, 4)
                ],
            }
            for number in range(1, count + 1)
        ],
        "markers": [
            {"tick": 0, "name": "Baseline - no automation"},
            {"tick": 4 * PPQ, "name": "Volume Touch A window"},
            {"tick": 12 * PPQ, "name": "Volume Touch B window"},
            {"tick": 20 * PPQ, "name": "Plugin automation windows"},
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="new .mid file, never overwritten")
    args = parser.parse_args(argv)
    if args.out.suffix.casefold() != ".mid":
        parser.error("--out must be a new .mid file")
    song = seed()
    data = build_smf(song)
    errors = compare_with_plan(song, read_smf(data))
    if errors:
        parser.exit(2, f"MIDI round-trip mismatch: {errors}\n")
    try:
        with args.out.open("xb") as stream:
            stream.write(data)
    except OSError as exc:
        parser.exit(2, f"{exc}\n")
    print(
        json.dumps(
            {
                "tracks": len(song["tracks"]),
                "output": str(args.out),
                "sha256": hashlib.sha256(data).hexdigest(),
                "native_logic_template": False,
                "logic_opened": False,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
