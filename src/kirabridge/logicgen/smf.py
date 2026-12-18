"""Standard-MIDI-File (Typ 1) schreiben und lesen.

Zwischenformat und Beleg für Noten, Anschlagstärken, Tempo, Taktart und Marker;
außerdem Notfall-Importweg. Es werden absichtlich KEINE Program Changes
geschrieben: Der Klang kommt ausschließlich aus dem Katalog, nie aus General MIDI.
"""

from __future__ import annotations

import os
import struct
from pathlib import Path
from typing import Any

PPQ = 960


class SMFError(ValueError):
    pass


def _vlq(value: int) -> bytes:
    if value < 0:
        raise SMFError("negative Delta-Zeit")
    out = [value & 0x7F]
    value >>= 7
    while value:
        out.append(0x80 | (value & 0x7F))
        value >>= 7
    return bytes(reversed(out))


def _meta(kind: int, data: bytes) -> bytes:
    return bytes([0xFF, kind]) + _vlq(len(data)) + data


def _chunk(events: list[tuple[int, int, bytes]]) -> bytes:
    """events: (tick, order, bytes); order sortiert gleichzeitige Ereignisse."""
    events = sorted(events, key=lambda e: (e[0], e[1]))
    body = bytearray()
    last = 0
    for tick, _order, data in events:
        body += _vlq(tick - last) + data
        last = tick
    body += _vlq(0) + _meta(0x2F, b"")
    return b"MTrk" + struct.pack(">I", len(body)) + bytes(body)


def _time_signature_bytes(numerator: int, denominator: int) -> bytes:
    power = denominator.bit_length() - 1
    if 1 << power != denominator:
        raise SMFError(f"Nenner {denominator} ist keine Zweierpotenz")
    return bytes([numerator, power, 24, 8])


def build_smf(song: dict[str, Any]) -> bytes:
    """Erzeugt SMF-Bytes aus einem normalisierten Plan (siehe ``plan.validate_plan``).

    Spur 0 = Dirigentenspur (Projektname, Tempo, Taktart, Marker); danach eine
    Spur pro Plan-Spur mit Track-Name und Noten.
    """
    ppq = int(song.get("ppq", PPQ))
    project = song["project"]
    conductor: list[tuple[int, int, bytes]] = [
        (0, 0, _meta(0x03, project["name"].encode("utf-8"))),
        (0, 1, _meta(0x58, _time_signature_bytes(*project["time_signature"]))),
    ]
    tempos = song.get("tempo_changes") or [{"tick": 0, "bpm": project["tempo_bpm"]}]
    for change in tempos:
        mpqn = round(60_000_000 / change["bpm"])
        conductor.append((change["tick"], 2, _meta(0x51, mpqn.to_bytes(3, "big"))))
    for marker in song.get("markers", []):
        conductor.append((marker["tick"], 3, _meta(0x06, marker["name"].encode("utf-8"))))
    chunks = [_chunk(conductor)]
    for track in song["tracks"]:
        channel = int(track.get("midi_channel", 1)) - 1
        events: list[tuple[int, int, bytes]] = [
            (0, 0, _meta(0x03, track["name"].encode("utf-8"))),
        ]
        for note in track["notes"]:
            pitch, velocity = int(note["pitch"]), int(note["velocity"])
            # Note-Off vor Note-On am selben Tick (order 1 < 2).
            events.append((note["tick"], 2, bytes([0x90 | channel, pitch, velocity])))
            events.append((note["tick"] + note["length"], 1, bytes([0x80 | channel, pitch, 64])))
        chunks.append(_chunk(events))
    header = b"MThd" + struct.pack(">IHHH", 6, 1, len(chunks), ppq)
    return header + b"".join(chunks)


def write_smf(song: dict[str, Any], path: str | os.PathLike[str]) -> Path:
    """Schreibt eine neue Datei; eine vorhandene Datei wird nie überschrieben."""
    target = Path(path)
    data = build_smf(song)
    with open(target, "xb") as handle:
        handle.write(data)
    return target


def _read_vlq(data: bytes, pos: int) -> tuple[int, int]:
    value = 0
    for _ in range(4):
        if pos >= len(data):
            raise SMFError("abgeschnittene Längenangabe")
        byte = data[pos]
        pos += 1
        value = (value << 7) | (byte & 0x7F)
        if not byte & 0x80:
            return value, pos
    raise SMFError("Längenangabe zu lang")


def read_smf(source: bytes | str | os.PathLike[str]) -> dict[str, Any]:
    """Liest SMF Typ 0/1 in eine einfache, vergleichbare Struktur."""
    data = source if isinstance(source, (bytes, bytearray)) else Path(source).read_bytes()
    if data[:4] != b"MThd":
        raise SMFError("keine Standard-MIDI-Datei (MThd fehlt)")
    length, fmt, ntracks, division = struct.unpack(">IHHH", data[4:14])
    if division & 0x8000:
        raise SMFError("SMPTE-Zeitbasis wird nicht unterstützt")
    pos = 8 + length
    result: dict[str, Any] = {
        "format": fmt,
        "ppq": division,
        "name": None,
        "tempos": [],
        "time_signatures": [],
        "markers": [],
        "tracks": [],
        "program_changes": [],
    }
    for index in range(ntracks):
        if data[pos : pos + 4] != b"MTrk":
            raise SMFError(f"Spur {index}: MTrk fehlt")
        (size,) = struct.unpack(">I", data[pos + 4 : pos + 8])
        body = data[pos + 8 : pos + 8 + size]
        if len(body) != size:
            raise SMFError(f"Spur {index}: abgeschnitten")
        pos += 8 + size
        track = {"name": "", "notes": []}
        open_notes: dict[tuple[int, int], list[tuple[int, int]]] = {}
        tick = 0
        i = 0
        status = 0
        while i < len(body):
            delta, i = _read_vlq(body, i)
            tick += delta
            byte = body[i]
            if byte == 0xFF:
                kind = body[i + 1]
                mlen, i = _read_vlq(body, i + 2)
                payload = body[i : i + mlen]
                i += mlen
                if kind == 0x03:
                    text = payload.decode("utf-8", "replace")
                    if index == 0 and fmt == 1:
                        result["name"] = text
                    else:
                        track["name"] = text
                elif kind == 0x51:
                    result["tempos"].append(
                        {"tick": tick, "bpm": round(60_000_000 / int.from_bytes(payload, "big"), 3)}
                    )
                elif kind == 0x58:
                    result["time_signatures"].append(
                        {"tick": tick, "numerator": payload[0], "denominator": 1 << payload[1]}
                    )
                elif kind == 0x06:
                    result["markers"].append(
                        {"tick": tick, "name": payload.decode("utf-8", "replace")}
                    )
                elif kind == 0x2F:
                    break
                continue
            if byte in (0xF0, 0xF7):
                slen, i = _read_vlq(body, i + 1)
                i += slen
                continue
            if byte & 0x80:
                status = byte
                i += 1
            elif not status:
                raise SMFError(f"Spur {index}: Running Status ohne Status")
            kind, channel = status & 0xF0, (status & 0x0F) + 1
            nbytes = 1 if kind in (0xC0, 0xD0) else 2
            args = body[i : i + nbytes]
            i += nbytes
            if kind == 0xC0:
                result["program_changes"].append({"track": index, "tick": tick, "program": args[0]})
            if kind == 0x90 and args[1] > 0:
                open_notes.setdefault((channel, args[0]), []).append((tick, args[1]))
            elif kind == 0x80 or (kind == 0x90 and args[1] == 0):
                stack = open_notes.get((channel, args[0]))
                if stack:
                    start, velocity = stack.pop(0)
                    track["notes"].append(
                        {
                            "tick": start,
                            "length": tick - start,
                            "pitch": args[0],
                            "velocity": velocity,
                            "channel": channel,
                        }
                    )
        track["notes"].sort(key=lambda n: (n["tick"], n["pitch"]))
        result["tracks"].append(track)
    if fmt == 1 and result["tracks"] and not result["tracks"][0]["notes"]:
        result["conductor"] = result["tracks"].pop(0)
    return result


def compare_with_plan(song: dict[str, Any], smf_data: dict[str, Any]) -> list[str]:
    """Rücklese-Vergleich: leere Liste = Noten, Velocities, Tempo und Marker identisch."""
    problems: list[str] = []
    scale = smf_data["ppq"] / int(song.get("ppq", PPQ))
    expect_tempos = [(round(t["tick"] * scale), round(t["bpm"], 3)) for t in song["tempo_changes"]]
    got_tempos = [(t["tick"], t["bpm"]) for t in smf_data["tempos"]]
    if [(t, round(b)) for t, b in expect_tempos] != [(t, round(b)) for t, b in got_tempos]:
        problems.append(f"Tempo: erwartet {expect_tempos}, gelesen {got_tempos}")
    expect_markers = [(round(m["tick"] * scale), m["name"]) for m in song["markers"]]
    got_markers = [(m["tick"], m["name"]) for m in smf_data["markers"]]
    if expect_markers != got_markers:
        problems.append(f"Marker: erwartet {expect_markers}, gelesen {got_markers}")
    if smf_data["program_changes"]:
        problems.append("Program Changes vorhanden (nicht erlaubt)")
    if len(song["tracks"]) != len(smf_data["tracks"]):
        problems.append(f"Spuranzahl {len(song['tracks'])} ≠ {len(smf_data['tracks'])}")
    for expected, got in zip(song["tracks"], smf_data["tracks"], strict=False):
        exp = [
            (round(n["tick"] * scale), round(n["length"] * scale), n["pitch"], n["velocity"])
            for n in sorted(expected["notes"], key=lambda n: (n["tick"], n["pitch"]))
        ]
        rd = [(n["tick"], n["length"], n["pitch"], n["velocity"]) for n in got["notes"]]
        if expected["name"] != got["name"]:
            problems.append(f"Spurname {expected['name']!r} ≠ {got['name']!r}")
        if exp != rd:
            problems.append(f"Spur {expected['name']!r}: Noten weichen ab")
    return problems
