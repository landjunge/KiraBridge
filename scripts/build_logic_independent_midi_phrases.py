#!/usr/bin/env python3
"""Write optional MIDI stimuli, separate from the 32-track Logic fixture."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from kirabridge.logicgen.smf import PPQ, build_smf, compare_with_plan, read_smf

# Relative quarter-note beats, not absolute positions in a Logic project.
PHRASES = {
    "01-bankgrenzen": {
        "T08": [(0, 48, 0.5, 65)],
        "T09": [(1, 52, 0.5, 65)],
        "T16": [(2, 55, 0.5, 65)],
        "T17": [(3, 59, 0.5, 65)],
        "T24": [(4, 60, 0.5, 65)],
        "T25": [(5, 64, 0.5, 65)],
        "T32": [(6, 67, 0.5, 65)],
    },
    "02-gruppe-t10-t11": {
        "T10": [(0, 50, 0.5, 64), (2, 50, 0.5, 64), (4, 50, 2, 64)],
        "T11": [(1, 57, 0.5, 64), (3, 57, 0.5, 64), (4, 57, 2, 64)],
        "T12": [(6, 62, 0.5, 64)],
    },
    "03-attack-und-filterschritt": {
        "T01": [(0, 48, 0.25, 45), (1, 48, 0.25, 95), (2, 55, 2, 72)],
        "T03": [(0, 60, 0.25, 45), (1, 60, 0.25, 95), (2, 60, 2, 72)],
        "T06": [(0, 64, 0.25, 45), (1, 64, 0.25, 95), (2, 64, 2, 72)],
    },
    "04-delay-hall-und-pause": {
        "T04": [(0, 60, 0.25, 68), (4, 64, 0.25, 68)],
        "T05": [(0, 55, 1, 60), (4, 59, 1, 60)],
        # A late quiet marker-note preserves a real gap for the effect tails.
        "T07": [(7, 48, 0.25, 40)],
    },
}


def make_song(name: str, parts: dict) -> dict:
    tracks = []
    for channel, (label, events) in enumerate(parts.items(), 1):
        notes = [
            {
                "tick": round(beat * PPQ),
                "length": round(duration * PPQ),
                "pitch": pitch,
                "velocity": velocity,
            }
            for beat, pitch, duration, velocity in events
        ]
        tracks.append({"name": label, "midi_channel": channel, "notes": notes})
    return {
        "project": {"name": name, "tempo_bpm": 100, "time_signature": (4, 4)},
        "ppq": PPQ,
        "tracks": tracks,
        "tempo_changes": [{"tick": 0, "bpm": 100}],
        "markers": [],
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out-dir", required=True, type=Path, help="existing test asset directory")
    args = p.parse_args()
    outputs = {}
    for name, parts in PHRASES.items():
        song = make_song(name, parts)
        output = args.out_dir / f"{name}.mid"
        data = build_smf(song)
        errors = compare_with_plan(song, read_smf(data))
        if errors:
            p.error(f"{name}: {errors}")
        outputs[output] = data
    if any(path.exists() for path in outputs):
        p.error("one or more MIDI files already exist; nothing overwritten")
    for output, data in outputs.items():
        with output.open("xb") as stream:
            stream.write(data)
    print(
        json.dumps(
            {path.name: len(read_smf(data)["tracks"]) for path, data in outputs.items()},
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
