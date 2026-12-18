"""Parser für Logic-Sampler/EXS24-Instrumente (.exs), nur Lesen.

Format (binäre Blockfolge, Offsets nach ConvertWithMoss ``EXS24Block``/``EXS24Zone``/
``EXS24Group``/``EXS24Sample``, LGPL-Referenz, hier unabhängig in Python umgesetzt):

Blockkopf, 84 Bytes:
  0   uint8   0 = Big-Endian, sonst Little-Endian
  1-2 uint8   Version (1, 0)
  3   uint8   Typ in den unteren 4 Bits (0 Instrument, 1 Zone, 2 Group, 3 Sample,
              4 Params, 5 getaggte Floats, 0x0A/0x0B eingebettete bplist); 0x40/0x80 Flags
  4   uint32  Länge des Inhalts (bei Flag 0x80 nur die unteren 15 Bit gültig)
  8   uint32  Index
  12  uint32  Flags
  16  4 Bytes Magic "TBOS"/"JBOS" (LE) bzw. "SOBT"/"SOBJ" (BE)
  20  64 Bytes Name (ASCII, nullterminiert)

Zone-Inhalt: opts, rootNote, fine, pan, volAdj, volScale, keyLow, keyHigh, -, velLow, velHigh, -,
sampleStart, sampleEnd, loopStart, loopEnd, loopXfade (je uint32), loopTune, loopOpts, loopDir,
42 Bytes, flex/tail/coarse, -, output, 5 Bytes, groupIndex (uint32), sampleIndex (uint32).

Sample-Inhalt: waveStart, length, rate, bits, channels, channels2, 4 Bytes, type[4], size,
compressed, 40 Bytes, filePath[256], fileName[256].
"""

from __future__ import annotations

import os
import plistlib
import re
import struct
from typing import Any

TYPE_NAMES = {
    0x00: "instrument",
    0x01: "zone",
    0x02: "group",
    0x03: "sample",
    0x04: "params",
    0x05: "tagged_floats",
    0x07: "unknown7",
    0x08: "unknown8",
    0x0A: "bplist_layout",
    0x0B: "bplist_files",
}
_LE_MAGIC = (b"TBOS", b"JBOS")
_BE_MAGIC = (b"SOBT", b"SOBJ")

_ARTICULATION_WORDS = (
    "legato",
    "staccato",
    "staccatissimo",
    "spiccato",
    "pizzicato",
    "pizz",
    "tremolo",
    "trill",
    "sustain",
    "sus",
    "marcato",
    "portato",
    "tenuto",
    "cresc",
    "crescendo",
    "dim",
    "swell",
    "fall",
    "rip",
    "flutter",
    "mute",
    "muted",
    "harmonic",
    "release",
    "rel",
    "keyclick",
    "noise",
    "roll",
    "hit",
    "single",
)
_DYN = ("ppp", "pp", "p", "mp", "mf", "f", "ff", "fff", "sfz")


class ExsError(ValueError):
    pass


def _cstr(b: bytes) -> str:
    b = b.split(b"\x00", 1)[0]
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        return b.decode("mac_roman", errors="replace")


def _u32(b: bytes, off: int, be: bool) -> int:
    return struct.unpack_from(">I" if be else "<I", b, off)[0]


def _s8(v: int) -> int:
    return v - 256 if v > 127 else v


def iter_blocks(data: bytes):
    pos = 0
    n = len(data)
    while pos + 84 <= n:
        be = data[pos] == 0
        type_flags = data[pos + 3]
        btype = type_flags & 0x0F
        size = _u32(data, pos + 4, be)
        if type_flags & 0x80:
            size &= 0x7FFF
        index = _u32(data, pos + 8, be)
        magic = data[pos + 16 : pos + 20]
        if magic not in (_BE_MAGIC if be else _LE_MAGIC):
            raise ExsError(f"Unbekanntes Magic {magic!r} an Offset {pos}")
        name = _cstr(data[pos + 20 : pos + 84])
        content = data[pos + 84 : pos + 84 + size]
        if len(content) < size:
            raise ExsError(f"Block an Offset {pos} abgeschnitten ({len(content)}/{size} Bytes)")
        yield {
            "offset": pos,
            "be": be,
            "type": btype,
            "index": index,
            "name": name,
            "content": content,
        }
        pos += 84 + size


def _zone(c: bytes, be: bool, name: str, index: int) -> dict[str, Any]:
    if len(c) < 36:
        raise ExsError(f"Zone {index} zu kurz")
    opts = c[0]
    z: dict[str, Any] = {
        "index": index,
        "name": name,
        "root_note": c[1],
        "fine_tune": _s8(c[2]),
        "pan": _s8(c[3]),
        "volume": _s8(c[4]),
        "key_low": c[6],
        "key_high": c[7],
        "vel_low": c[9],
        "vel_high": c[10],
        "velocity_range_on": bool(opts & 0x08),
        "oneshot": bool(opts & 0x01),
        "pitch": not bool(opts & 0x02),
        "reverse": bool(opts & 0x04),
        "sample_start": _u32(c, 12, be),
        "sample_end": _u32(c, 16, be),
        "loop_start": _u32(c, 20, be),
        "loop_end": _u32(c, 24, be),
        "loop_crossfade": _u32(c, 28, be),
        "loop_on": bool(c[33] & 1) if len(c) > 33 else False,
        "loop_direction": c[34] if len(c) > 34 else None,
        "coarse_tune": None,
        "group_index": None,
        "sample_index": None,
    }
    if len(c) >= 96:
        z["coarse_tune"] = _s8(c[80])
        z["group_index"] = _u32(c, 88, be)
        z["sample_index"] = _u32(c, 92, be)
    if not z["velocity_range_on"]:
        # Ohne aktivierten Velocity-Bereich spielt die Zone über alle Anschläge.
        z["vel_low"], z["vel_high"] = 0, 127
    return z


def _group(c: bytes, be: bool, name: str, index: int) -> dict[str, Any]:
    g: dict[str, Any] = {
        "index": index,
        "name": name,
        "volume": _s8(c[0]) if len(c) > 0 else None,
        "pan": _s8(c[1]) if len(c) > 1 else None,
        "polyphony": c[2] if len(c) > 2 else None,
        "mute": bool(c[3] & 16) if len(c) > 3 else None,
        "exclusive": c[4] if len(c) > 4 else None,
        "vel_low": c[5] if len(c) > 5 else None,
        "vel_high": c[6] if len(c) > 6 else None,
        "release_trigger": None,
        "enable_by": None,
        "enable_by_articulation": None,
        "enable_by_control": None,
        "enable_by_note": None,
    }
    if len(c) >= 74:
        g["release_trigger"] = c[73] > 0
    if len(c) >= 92:
        et = c[84]
        g["enable_by"] = {
            0: None,
            1: "note",
            2: "round_robin",
            3: "control",
            4: "bend",
            5: "midi_channel",
            6: "articulation",
            7: "tempo",
        }.get(et, f"type-{et}")
        if et == 6:
            g["enable_by_articulation"] = c[91]
        if et == 3:
            g["enable_by_control"] = {"cc": c[85], "low": c[86], "high": c[87]}
        if et == 1:
            g["enable_by_note"] = {"low": c[88], "high": c[89]}
    return g


def _sample(c: bytes, be: bool, name: str, index: int) -> dict[str, Any]:
    s: dict[str, Any] = {
        "index": index,
        "name": name,
        "length": _u32(c, 4, be) if len(c) >= 8 else None,
        "sample_rate": _u32(c, 8, be) if len(c) >= 12 else None,
        "bit_depth": _u32(c, 12, be) if len(c) >= 16 else None,
        "channels": _u32(c, 16, be) if len(c) >= 20 else None,
        "type": c[28:32].decode("latin-1").strip("\x00 ") if len(c) >= 32 else None,
        "compressed": (_u32(c, 36, be) > 0) if len(c) >= 40 else None,
        "file_path": _cstr(c[80:336]) if len(c) >= 336 else "",
        "file_name": _cstr(c[336:592]) if len(c) > 336 else name,
    }
    if not s["file_name"]:
        s["file_name"] = name
    return s


def articulation_from_text(text: str) -> str | None:
    """Artikulation aus einem Namen/Gruppennamen. Nur ein erkannter Begriff, sonst None."""
    words = re.split(r"[^a-z0-9]+", text.lower())
    for w in words:
        if w in _ARTICULATION_WORDS:
            return {
                "pizz": "pizzicato",
                "sus": "sustain",
                "rel": "release",
                "cresc": "crescendo",
                "muted": "mute",
            }.get(w, w)
    return None


def dynamic_from_text(text: str) -> str | None:
    for w in re.split(r"[^a-z]+", text.lower()):
        if w in _DYN:
            return w
    return None


def parse_exs_bytes(data: bytes) -> dict[str, Any]:
    if len(data) < 84:
        raise ExsError("Datei kürzer als ein Blockkopf")
    out: dict[str, Any] = {
        "byte_order": None,
        "instrument_name": None,
        "zones": [],
        "groups": [],
        "samples": [],
        "block_counts": {},
        "embedded_plists": [],
        "warnings": [],
    }
    zones: list[dict[str, Any]] = []
    groups: list[dict[str, Any]] = []
    samples: list[dict[str, Any]] = []
    try:
        for blk in iter_blocks(data):
            t = blk["type"]
            tname = TYPE_NAMES.get(t, f"type-{t}")
            out["block_counts"][tname] = out["block_counts"].get(tname, 0) + 1
            if out["byte_order"] is None:
                out["byte_order"] = "big" if blk["be"] else "little"
            c, be = blk["content"], blk["be"]
            if t == 0x00:
                out["instrument_name"] = blk["name"]
            elif t == 0x01:
                zones.append(_zone(c, be, blk["name"], len(zones)))
            elif t == 0x02:
                groups.append(_group(c, be, blk["name"], len(groups)))
            elif t == 0x03:
                samples.append(_sample(c, be, blk["name"], len(samples)))
            elif t in (0x0A, 0x0B):
                i = c.find(b"bplist00")
                if i >= 0:
                    try:
                        pl = plistlib.loads(c[i:])
                        out["embedded_plists"].append(
                            {
                                "type": tname,
                                "keys": sorted(map(str, pl))[:50] if isinstance(pl, dict) else None,
                            }
                        )
                    except Exception as exc:  # noqa: BLE001 - nur Diagnose
                        out["warnings"].append(f"bplist in Block {tname} nicht lesbar: {exc}")
    except ExsError as exc:
        out["warnings"].append(str(exc))
        if not zones and not samples:
            raise
    out["zones"], out["groups"], out["samples"] = zones, groups, samples
    _annotate(out)
    return out


def _annotate(info: dict[str, Any]) -> None:
    zones, groups, samples = info["zones"], info["groups"], info["samples"]
    for z in zones:
        gi, si = z["group_index"], z["sample_index"]
        if gi is not None and gi >= len(groups):
            z["group_index_invalid"] = True
        if si is None or si >= len(samples):
            info["warnings"].append(
                f"Zone {z['index']} ({z['name']}) zeigt auf fehlendes Sample {si}"
            )
            z["sample_index_invalid"] = True
    for z in zones:
        lo, hi = z["vel_low"], z["vel_high"]
        gi = z["group_index"]
        if isinstance(gi, int) and gi < len(groups):
            g = groups[gi]
            if g.get("vel_low") is not None and g.get("vel_high") is not None:
                lo, hi = max(lo, g["vel_low"]), min(hi, g["vel_high"])
            z["group_name"] = g["name"]
        z["effective_velocity"] = [lo, hi]
    per_sample: dict[int, list[int]] = {}
    for z in zones:
        if isinstance(z["sample_index"], int) and z["sample_index"] < len(samples):
            per_sample.setdefault(z["sample_index"], []).append(z["index"])
    for s in samples:
        zl = per_sample.get(s["index"], [])
        s["zones"] = zl
        s["consolidated"] = (
            "_consolidated" in s["file_name"].lower()
            or len(zl) > 1
            and _distinct_offsets(zones, zl)
        )
        if s["consolidated"]:
            s["zone_offsets"] = [
                {"zone": zi, "start": zones[zi]["sample_start"], "end": zones[zi]["sample_end"]}
                for zi in zl
            ]
    if zones:
        lo = min(z["key_low"] for z in zones)
        hi = max(z["key_high"] for z in zones)
        info["key_range"] = [lo, hi]
        info["velocity_layers"] = sorted({tuple(z["effective_velocity"]) for z in zones})
    else:
        info["key_range"] = None
        info["velocity_layers"] = []
    arts = set()
    for g in groups:
        a = articulation_from_text(g["name"])
        g["articulation"] = a
        if a:
            arts.add(a)
        g["dynamic"] = dynamic_from_text(g["name"])
    info["articulations"] = sorted(arts)
    info["articulation_switching"] = any(g.get("enable_by") == "articulation" for g in groups)
    # Drum-Zuordnung: viele Zonen mit genau einer Taste und unterschiedlichen Samples
    single = [z for z in zones if z["key_low"] == z["key_high"]]
    info["drum_map"] = None
    if (
        zones
        and len(single) >= max(4, int(0.8 * len(zones)))
        and len({z["root_note"] for z in zones}) > 1
    ):
        dm: dict[int, list[str]] = {}
        for z in single:
            si = z["sample_index"]
            nm = (
                samples[si]["file_name"] if isinstance(si, int) and si < len(samples) else z["name"]
            )
            dm.setdefault(z["key_low"], [])
            if nm not in dm[z["key_low"]]:
                dm[z["key_low"]].append(nm)
        info["drum_map"] = {str(k): v for k, v in sorted(dm.items())}


def _distinct_offsets(zones, zl) -> bool:
    return len({(zones[i]["sample_start"], zones[i]["sample_end"]) for i in zl}) > 1


def parse_exs(path: str) -> dict[str, Any]:
    with open(path, "rb") as f:
        data = f.read(64 * 1024 * 1024)
    info = parse_exs_bytes(data)
    info["path"] = path
    return info


def sample_refs(info: dict[str, Any]) -> list[dict[str, Any]]:
    """Kompakte Liste der referenzierten Sample-Dateien eines geparsten EXS."""
    refs = []
    for s in info["samples"]:
        expected = (
            os.path.join(s["file_path"], s["file_name"]) if s["file_path"] else s["file_name"]
        )
        refs.append(
            {
                "sample_index": s["index"],
                "file_name": s["file_name"],
                "stored_dir": s["file_path"],
                "expected_path": expected,
                "zones": s.get("zones", []),
                "consolidated": bool(s.get("consolidated")),
            }
        )
    return refs


# --------------------------------------------------------------------------------------
# Kompakte Speicherung im Index (abgeleitete Felder werden beim Laden neu berechnet)
# --------------------------------------------------------------------------------------

ZONE_COLS = (
    "root_note",
    "fine_tune",
    "coarse_tune",
    "pan",
    "volume",
    "key_low",
    "key_high",
    "vel_low",
    "vel_high",
    "velocity_range_on",
    "oneshot",
    "pitch",
    "reverse",
    "loop_on",
    "loop_direction",
    "loop_start",
    "loop_end",
    "loop_crossfade",
    "sample_start",
    "sample_end",
    "group_index",
    "sample_index",
)
_GROUP_KEEP = (
    "name",
    "volume",
    "pan",
    "polyphony",
    "mute",
    "exclusive",
    "vel_low",
    "vel_high",
    "release_trigger",
    "enable_by",
    "enable_by_articulation",
    "enable_by_control",
    "enable_by_note",
)
_SAMPLE_KEEP = (
    "name",
    "length",
    "sample_rate",
    "bit_depth",
    "channels",
    "type",
    "compressed",
    "file_path",
    "file_name",
)


def pack_info(info: dict[str, Any]) -> dict[str, Any]:
    return {
        "packed": 1,
        "byte_order": info.get("byte_order"),
        "instrument_name": info.get("instrument_name"),
        "block_counts": info.get("block_counts"),
        "embedded_plists": info.get("embedded_plists"),
        "warnings": info.get("warnings"),
        "zone_cols": list(ZONE_COLS),
        "zones": [[z.get(c) for c in ZONE_COLS] for z in info.get("zones", [])],
        "groups": [{k: g.get(k) for k in _GROUP_KEEP} for g in info.get("groups", [])],
        "samples": [{k: s.get(k) for k in _SAMPLE_KEEP} for s in info.get("samples", [])],
    }


def unpack_info(packed: dict[str, Any]) -> dict[str, Any]:
    if not packed.get("packed"):
        return packed
    cols = packed["zone_cols"]
    info = {
        k: packed.get(k)
        for k in ("byte_order", "instrument_name", "block_counts", "embedded_plists")
    }
    info["warnings"] = list(packed.get("warnings") or [])
    info["zones"] = [
        dict(zip(cols, row, strict=False), index=i, name=None)
        for i, row in enumerate(packed["zones"])
    ]
    info["groups"] = [dict(g, index=i) for i, g in enumerate(packed["groups"])]
    info["samples"] = [dict(s, index=i) for i, s in enumerate(packed["samples"])]
    _annotate(info)
    return info
