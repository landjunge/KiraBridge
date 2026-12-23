"""Generate a deterministic four-part Standard MIDI File in memory."""

from __future__ import annotations

import base64
import hashlib
import random
import struct

_PPQ = 480
_BAR = 4 * _PPQ
_PITCH = dict(C=0, D=2, E=4, F=5, G=7, A=9, B=11, H=11)
_NAMES = "C C# D D# E F F# G G# A A# B".split()


def _vlq(number: int) -> bytes:
    if not 0 <= number < 1 << 28:
        raise ValueError("Invalid MIDI event delta")
    data = [number & 127]
    while number >= 128:
        number >>= 7
        data.append((number & 127) | 128)
    return bytes(reversed(data))


def _meta(kind: int, payload: bytes) -> bytes:
    return bytes([255, kind]) + _vlq(len(payload)) + payload


class _Part:
    def __init__(self, title: str, channel: int):
        self.events = [(0, 0, _meta(3, title.encode("ascii")))]
        self.channel = channel

    def note(self, start: int, length: int, pitch: int, velocity: int):
        self.events.append((start, 3, bytes([144 + self.channel, pitch, velocity])))
        self.events.append((start + length, 2, bytes([128 + self.channel, pitch, 0])))

    def chunk(self, end: int) -> bytes:
        stream = bytearray()
        last = 0
        for tick, _, event in sorted(self.events):
            stream.extend(_vlq(tick - last))
            stream.extend(event)
            last = tick
        stream.extend(_vlq(end - last) + _meta(47, b""))
        return b"MTrk" + struct.pack(">I", len(stream)) + stream


def _tonic(key: str) -> int:
    note = key.strip().replace("♯", "#").replace("♭", "b")
    if len(note) not in (1, 2) or note[0].upper() not in _PITCH or note[1:] not in ("", "#", "b"):
        raise ValueError("Expected a tonic such as C, F# or Bb")
    return (_PITCH[note[0].upper()] + {"": 0, "#": 1, "b": -1}[note[1:]]) % 12


def _sections(bars: int) -> list[dict]:
    sections = []
    for start in range(0, bars, 8):
        name = ["A", "B", "A2", "Bridge"][start // 8 % 4]
        if bars >= 24 and bars - start <= 8:
            name = "Finale"
        sections.append({"name": name, "start_bar": start + 1, "bars": min(bars - start, 8)})
    return sections


def compose(key: str, mode: str, bpm: int, bars: int, seed: int) -> dict:
    """Return SMF type 1, 4/4. B means B natural. Section indices start at one."""
    if not isinstance(key, str) or not isinstance(mode, str):
        raise ValueError("Expected text for tonic and mode")
    tonic = _tonic(key)
    mode = {"dur": "major", "moll": "minor"}.get(mode.strip().lower(), mode.strip().lower())
    if mode not in ("major", "minor"):
        raise ValueError("Expected major or minor")
    if type(bpm) is not int or not 30 <= bpm <= 300:
        raise ValueError("Expected 30 to 300 BPM")
    if type(bars) is not int or not 1 <= bars <= 128:
        raise ValueError("Expected 1 to 128 bars")
    if type(seed) is not int or not -(1 << 63) <= seed < 1 << 63:
        raise ValueError("Expected signed 64-bit seed")

    rng = random.Random(seed)
    minor = mode == "minor"
    scale = (0, 2, 3, 5, 7, 8, 10) if minor else (0, 2, 4, 5, 7, 9, 11)
    progressions = (
        [(0, 5, 2, 6), (0, 3, 5, 4), (5, 6, 0, 2), (3, 0, 6, 4)]
        if minor
        else [(0, 5, 3, 4), (0, 3, 1, 4), (5, 3, 0, 4), (1, 5, 3, 4)]
    )

    def degree(index):
        return tonic + scale[index % 7] + 12 * (index // 7)

    conductor = _Part("Tempo", 0)
    conductor.events.extend(
        [
            (0, 1, _meta(81, round(60_000_000 / bpm).to_bytes(3, "big"))),
            (0, 1, _meta(88, bytes([4, 2, 24, 8]))),
        ]
    )
    relative_major = (tonic + 3 * minor) % 12
    fifths = (0, -5, 2, -3, 4, -1, 6, 1, -4, 3, -2, 5)[relative_major]
    conductor.events.append((0, 1, _meta(89, struct.pack("bb", fifths, int(minor)))))
    tracks = {"Melody": 1, "Chords": 2, "Bass": 3, "Drums": 10}
    melody, chords, bass, drums = parts = [
        _Part(name, channel - 1) for name, channel in tracks.items()
    ]
    sections = _sections(bars)
    harmony = []
    motif = [rng.choice([0, 2, 4]), 1, rng.choice([2, 4]), 3, 2, rng.choice([-1, 1])]
    home = rng.randrange(2)
    last_pitch = 72
    for section in sections:
        name = section["name"]
        start = section["start_bar"] - 1
        conductor.events.append((start * _BAR, 1, _meta(6, name.encode("ascii"))))
        energetic = name in ("B", "Finale")
        pattern = progressions[{"B": 2, "Bridge": 3}.get(name, home)]
        for i in range(section["bars"]):
            bar = start + i
            tick = bar * _BAR
            final = bar == bars - 1
            root = 0 if final else 4 if bar == bars - 2 and bars > 2 else pattern[i % 4]
            triad = [degree(root + interval) for interval in (0, 2, 4)]
            quality = {(4, 7): "", (3, 7): "m", (3, 6): "dim"}
            suffix = quality[triad[1] - triad[0], triad[2] - triad[0]]
            harmony.append(_NAMES[triad[0] % 12] + suffix)
            for tone in triad:
                pitch = 52 + (tone - 52) % 12
                for beat in [0, 2] if energetic and not final else [0]:
                    length = 870 if energetic and not final else 1810
                    chords.note(tick + beat * _PPQ, length, pitch, rng.randint(55, 69))
            low = 34 + (triad[0] - 34) % 12
            bass.note(tick, 1750 if final else 660, low, rng.randint(86, 96))
            if not final:
                bass.note(tick + 960, 450, low + triad[2] - triad[0], rng.randint(76, 86))
                if energetic or i % 2:
                    bass.note(tick + 1560, 260, low + 12, 72)
            offsets = [0, 240, 720, 960, 1320, 1680] if energetic else [0, 480, 720, 1200, 1440]
            if final:
                offsets = [0]
            for j, offset in enumerate(offsets):
                step = motif[j] if j % 2 == 0 else motif[j] + rng.choice([-1, 0, 1])
                tone = degree(root + (0 if final else step))
                center = 75 if energetic else 69
                pitches = range(60 + tone % 12, 85, 12)
                last_pitch = min(pitches, key=lambda p: abs(p - last_pitch) + abs(p - center))
                stop = offsets[j + 1] if j + 1 < len(offsets) else _BAR
                melody.note(tick + offset, stop - offset - 36, last_pitch, rng.randint(75, 96))
            drums.note(tick, 110, 36, 104)
            if final:
                drums.note(tick, 720, 49, 88)
                continue
            for offset in [480, 960, 1440] if energetic else [rng.choice([840, 960])]:
                drums.note(tick + offset, 95, 36, 92)
            for offset in [480, 1440]:
                drums.note(tick + offset, 100, 38, rng.randint(85, 97))
            for step in range(8):
                hat = 46 if step == 7 and i % 2 else 42
                drums.note(tick + step * 240, 90, hat, rng.randint(47, 57) + 13 * (step % 2))
            if i % 4 == 3:
                for step, drum in enumerate([47, 45, 43]):
                    drums.note(tick + 1560 + 120 * step, 95, drum, 78 + 5 * step)

    midi = struct.pack(">4sIHHH", b"MThd", 6, 1, len(parts) + 1, _PPQ)
    midi += b"".join(part.chunk(bars * _BAR) for part in [conductor, *parts])
    return {
        "key": key.strip(),
        "mode": mode,
        "bpm": bpm,
        "bars": bars,
        "seed": seed,
        "sections": sections,
        "chords": harmony,
        "tracks": tracks,
        "ppq": _PPQ,
        "format": 1,
        "size_bytes": len(midi),
        "sha256": hashlib.sha256(midi).hexdigest(),
        "midi_base64": base64.b64encode(midi).decode("ascii"),
        "suggested_mix": {
            name: {"gain_db": db, "pan": pan}
            for name, db, pan in [
                ("Melody", -8, 0),
                ("Chords", -13, -12),
                ("Bass", -9, 0),
                ("Drums", -10, 0),
            ]
        },
    }
