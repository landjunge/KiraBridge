"""Leser für Logic-Kanalzug-Einstellungen (.cst) und Patch-Kanalzüge (#Root.cst).

Zwei belegte Formate (siehe docs/logicgen/FORMAT.md):

* **Record-Format** (Library-.cst, z. B. ``French Horn Section Legato.cst`` von 2011):
  ``u32 Kopfgröße (0x9c)``, ``u32 0x43``, Kennung ``34 12 34 12``; Kanalzugname
  " Instrument 1" bei 0x3c; ab Kopfgröße folgen Records ``u32 Größe, u16 Art,
  u16 Index, …, u16 Version 0x1234 @0x0a``. Art 5 = Patch-Info (Name @0x10,
  Kategorie @0x50), Art 1 = Plug-in (Index 0 = Instrument, 1.. = Audio-Effekt),
  Art 0xffff = Ende.
* **Chunk-Format** (``*.patch/#Root.cst`` ab Logic 11/12): dieselben Chunks wie in
  ProjectData ohne Dateikopf (OCuA, dann UCuA je Slot; Slot 2 = Instrument,
  3.. = Effekte, 10 = Patch-Info, 11..14 bplists). Der Plug-in-Zustandsblob ist
  byte-gleich mit dem UCuA-Blob im Projekt (belegt mit Toy Celesta: Sampler- und
  Compressor-Blob identisch, nur Record-Kopf und angehängte UUID unterscheiden sich).

Vertrag mit Team Katalog: ``read_channel_strip(path) -> dict`` mit ``name``,
``slots`` und ``referenced_files``. Unbelegte Felder sind ``None`` – nie geraten.
"""

from __future__ import annotations

import re
import struct
from pathlib import Path
from typing import Any

from . import projectdata as pd

RECORD_MAGIC = b"\x34\x12\x34\x12"
KIND_PLUGIN = 1
KIND_PATCH_INFO = 5
KIND_END = 0xFFFF

_FILE_RE = re.compile(
    rb"[\x20-\x7e]{1,200}?\.(?:exs|pst|aupreset|SDIR|sdir|caf|wav|aif|aiff|patch|cst)"
)
_PATH_RE = re.compile(rb"/(?:[\x20-\x7e]{1,300}?)\.(?:SDIR|sdir|exs|caf|wav|aif|aiff|pst)")

#: Blob-Kennungen nach dem 12-Byte-Blobkopf (u32 Größe, u32 Version, u32 Anzahl).
_BLOB_MAGICS = (b"GAMETSPP", b"MELCPMAS", b"MELCTSPP")


def _cstr(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("utf-8", "replace")


def _find_blob(rec: bytes) -> bytes:
    """Zustandsblob im Plug-in-Record.

    Format 0x1235: Blob bei 0xac (belegt: u32 Größe inkl. Feld, 8 druckbare
    Kennungsbytes bei +12). Format 0x1234: Lage variiert -> Suche nach Kennung.
    """
    span = pd.plugin_blob_span(rec) if struct.unpack_from("<H", rec, 10)[0] == 0x1235 else None
    if span:
        return rec[span[0] : span[0] + span[1]]
    for magic in _BLOB_MAGICS:
        i = rec.find(magic, 0x78)
        if i >= 12:
            size = struct.unpack_from("<I", rec, i - 12)[0]
            if 20 <= size <= len(rec) - (i - 12):
                return rec[i - 12 : i - 12 + size]
            return rec[i - 12 :]
    return b""


def _slot_kind(index: int, strip_is_instrument: bool) -> str:
    if index == 0:
        return "instrument" if strip_is_instrument else "audio_fx"
    if 1 <= index <= 13:
        return "audio_fx"
    if index == 14:
        return "midi_fx"  # vermutet: entspricht UCuA-Slot 0x10 (Scripter) minus 2
    return "unknown"


def _plugin_slot(rec: bytes, index: int, kind: str) -> dict[str, Any]:
    blob = _find_blob(rec)
    code_a = rec[0x84:0x88][::-1].decode("latin-1") if len(rec) >= 0x88 else None
    raw_b = rec[0x8C:0x90] if len(rec) >= 0x90 else b""
    code_b = (
        raw_b[::-1].decode("latin-1")
        if raw_b and all(32 <= x < 127 for x in raw_b)
        else (struct.unpack("<I", raw_b)[0] if len(raw_b) == 4 else None)
    )
    preset = _cstr(rec[0x0E:0x4C]) or None
    preset_refs = []
    if preset and preset != "#Custom#":
        preset_refs.append(preset)
    exs = pd.exs_reference(blob)
    if exs and exs not in preset_refs:
        preset_refs.append(exs)
    slot: dict[str, Any] = {
        "index": index,
        "kind": kind,
        "plugin_name": _cstr(rec[0x78:0x84]) or None,
        # Logic-interne Plug-ins haben im Record keine AU-Typ/Subtyp/Hersteller-Kennung.
        # code_a/code_b sind die rohen (rückwärts gespeicherten) Kennungen aus dem Record.
        "manufacturer": "Apple (Logic intern)" if code_a in ("EMAG", "CLEM") else None,
        "au_type": None,
        "au_subtype": None,
        "internal_codes": {"code_a": code_a, "code_b": code_b},
        "bypass": None,  # Bypass-Bit nicht belegt (Vergleichspaar fehlt)
        "preset_name": preset,
        "preset_refs": preset_refs,
        "state_blob_len": len(blob),
        "record_version": struct.unpack_from("<H", rec, 10)[0] if len(rec) > 12 else None,
    }
    if slot["plugin_name"] == "Compressor":
        params = pd.compressor_params(blob)
        if params:
            slot["parameters"] = [dict(v, key=k) for k, v in params.items()]
    return slot


def _referenced_files(raw: bytes) -> list[str]:
    seen: dict[str, None] = {}
    for m in _PATH_RE.finditer(raw):
        seen.setdefault(m.group(0).decode("utf-8", "replace"), None)
    for m in _FILE_RE.finditer(raw):
        text = m.group(0).decode("utf-8", "replace")
        for prefix in ("MELCPMAS1MAS", "MELCPMASLMNA"):
            if prefix in text:
                text = text.split(prefix, 1)[1]
        text = text.strip()
        if text and not any(text in k for k in seen):
            seen.setdefault(text, None)
    return list(seen)


def _read_record_format(raw: bytes, path: Path) -> dict[str, Any]:
    hdr = struct.unpack_from("<I", raw, 0)[0]
    strip_name = _cstr(raw[0x3C:0x5C]).strip() if len(raw) > 0x5C else None
    is_instrument = "/Instrument/" in str(path) or (strip_name or "").startswith("Instrument")
    slots: list[dict[str, Any]] = []
    patch: dict[str, Any] | None = None
    pos = hdr
    while pos + 12 <= len(raw):
        size, kind, index = struct.unpack_from("<IHH", raw, pos)
        if kind == KIND_END or size < 12:
            break
        rec = raw[pos : pos + size]
        if kind == KIND_PATCH_INFO:
            patch = {"name": _cstr(rec[0x10:0x50]), "category": _cstr(rec[0x50:0x90])}
        elif kind == KIND_PLUGIN:
            slots.append(_plugin_slot(rec, index, _slot_kind(index, is_instrument)))
        pos += size
    return {
        "format": "record-0x1234",
        "strip_name": strip_name,
        "patch_info": patch,
        "slots": slots,
    }


def _iter_raw_chunks(raw: bytes) -> list[pd.Chunk]:
    out, pos = [], 0
    while pos + pd.CHUNK_HEADER_SIZE <= len(raw):
        length = struct.unpack_from("<Q", raw, pos + 28)[0]
        end = pos + pd.CHUNK_HEADER_SIZE + length
        if end > len(raw):
            raise pd.ProjectDataError(f"Chunk bei {pos:#x} überläuft Datei")
        out.append(
            pd.Chunk(
                raw[pos : pos + pd.CHUNK_HEADER_SIZE], raw[pos + pd.CHUNK_HEADER_SIZE : end], pos
            )
        )
        pos = end
    if pos != len(raw):
        raise pd.ProjectDataError("Restbytes nach letztem Chunk")
    return out


#: Slot-Nummern im Patch-#Root.cst (Chunk-Format). Belegt mit Toy Celesta.patch.
PATCH_SLOT_INSTRUMENT = 2
PATCH_SLOT_INFO = 10


def _read_chunk_format(raw: bytes) -> dict[str, Any]:
    chunks = _iter_raw_chunks(raw)
    slots: list[dict[str, Any]] = []
    patch = None
    strip_name = None
    for c in chunks:
        if c.name == "AuCO" and strip_name is None and len(c.data) > 0x5C:
            strip_name = pd.channel_name(c) or None
        if c.name != "AuCU" or c.ref_a != 0:
            continue
        info = pd.parse_patch_info(c.data)
        if info:
            patch = info
            continue
        rec = pd.parse_plugin_record(c.data)
        if rec is None:
            continue
        idx = c.ref_b - PATCH_SLOT_INSTRUMENT
        kind = (
            "instrument"
            if c.ref_b == PATCH_SLOT_INSTRUMENT
            else ("audio_fx" if c.ref_b > PATCH_SLOT_INSTRUMENT else "unknown")
        )
        slot = _plugin_slot(c.data, idx, kind)
        slot["chunk_slot"] = c.ref_b
        slots.append(slot)
    return {
        "format": "chunk",
        "strip_name": strip_name,
        "patch_info": patch,
        "slots": slots,
        "chunks": [c.describe() for c in chunks],
    }


def read_channel_strip(path: str | Path) -> dict[str, Any]:
    """Liest .cst (Record- oder Chunk-Format) oder ein .patch-Bundle (#Root.cst)."""
    p = Path(path)
    if p.is_dir() and p.suffix == ".patch":
        p = p / "#Root.cst"
    raw = p.read_bytes()
    if raw[8:12] == RECORD_MAGIC:
        info = _read_record_format(raw, p)
    elif raw[:4] == b"OCuA":
        info = _read_chunk_format(raw)
    else:
        raise pd.ProjectDataError(f"Unbekanntes Kanalzugformat: {raw[:12].hex()}")
    patch = info.get("patch_info") or {}
    name = patch.get("name") or p.stem
    for suffix in (".cst", ".patch"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
    if name == "#Root":
        name = p.parent.stem
    instrument = next((s for s in info["slots"] if s["kind"] == "instrument"), None)
    return {
        "name": name,
        "path": str(p),
        "format": info["format"],
        "strip_name": info.get("strip_name"),
        "category": patch.get("category"),
        "slots": info["slots"],
        "instrument_plugin": instrument["plugin_name"] if instrument else None,
        "sampler_instrument": next(
            (r for r in (instrument or {}).get("preset_refs", []) if r.endswith(".exs")), None
        ),
        "referenced_files": _referenced_files(raw),
    }


def instrument_record(path: str | Path) -> bytes | None:
    """Roh-Record (UCuA-Daten) des Instruments aus einem Chunk-Format-Kanalzug."""
    p = Path(path)
    if p.is_dir():
        p = p / "#Root.cst"
    raw = p.read_bytes()
    if raw[:4] != b"OCuA":
        return None
    for c in _iter_raw_chunks(raw):
        if c.name == "AuCU" and c.ref_a == 0 and c.ref_b == PATCH_SLOT_INSTRUMENT:
            return c.data
    return None
