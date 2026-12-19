"""Eingebaute Logic-Plug-ins und Plug-in-Presets (.pst/.aupreset), nur Lesen.

Erste Ausbaustufe: nur die in Logic Pro eingebauten Plug-ins. Grundlage ist der
Werks-Presetordner im Programmpaket (``Logic Pro.app/Contents/Resources/Plug-In Settings``)
mit Apples ``CSParameterOrder.plist`` (Parameter-ID + Name). Gleiche Quelle wie
``scripts/logic_inventory.py`` bzw. ``Plugin-Inventar.json`` (Felder ``name``, ``source``,
``parameters``, ``presets`` bleiben kompatibel).

Drittanbieter-Audio-Units werden nur mit ``include_third_party=True`` gelesen (Standard: aus).

Stabile Plug-in-ID (gemeinsam mit ``plugin_controls``): ``"logic:" + name.lower()`` mit
Leerzeichen -> ``-``, z. B. ``logic:compressor``, ``logic:sampler``, ``logic:arpeggiator``.

Bedienoberfläche (Einheiten, Bereiche, Auswahlwerte) liefert ``plugin_controls`` – hier
nicht geraten. Dieses Modul nennt nur, was in den Dateien steht.
"""

from __future__ import annotations

import functools
import glob
import os
import plistlib
import re
import struct
from typing import Any

LOGIC_APP = "/Applications/Logic Pro.app"
APP_PLUGIN_SETTINGS = "Contents/Resources/Plug-In Settings"

# Bekannte Rollen eingebauter Plug-ins (aus Apples Logic-Handbuch, Kapitelstruktur
# "Instrumente" / "MIDI-Plug-ins"). Alles andere mit Parameterliste gilt als Audioeffekt
# nur, wenn es nicht in diesen Listen steht und ausdrücklich so markiert ist.
LOGIC_INSTRUMENTS = {
    "Alchemy",
    "Drum Kit Designer",
    "Drum Machine Designer",
    "Drum Synth",
    "EFM1",
    "ES E",
    "ES M",
    "ES P",
    "ES1",
    "ES2",
    "EVOC 20 PolySynth",
    "EXS24",
    "Klopfgeist",
    "Quick Sampler",
    "Retro Synth",
    "Sample Alchemy",
    "Sampler",
    "Sculpture",
    "Studio Bass",
    "Studio Horns",
    "Studio Piano",
    "Studio Strings",
    "Ultrabeat",
    "Vintage B3",
    "Vintage Clav",
    "Vintage Electric Piano",
    "Vintage Mellotron",
    "Tonewheel Organ",
    "External Instrument",
}
LOGIC_MIDI_FX = {
    "Arpeggiator",
    "Chord Trigger",
    "Modifier",
    "Modulator",
    "Note Repeater",
    "Randomizer",
    "Scripter",
    "Transposer",
    "Velocity Processor",
}
# Ordner im Programmpaket, die GarageBand-Instrumentvorlagen statt eines Plug-ins sind
GARAGEBAND_PRESET_FOLDERS = {
    "Analog Basic",
    "Analog Mono",
    "Analog Pad",
    "Analog Swirl",
    "Analog Sync",
    "Bass",
    "Church Organ",
    "Digital Basic",
    "Digital Mono",
    "Digital Stepper",
    "Drum Kits",
    "Electric Clav",
    "Electric Piano",
    "Guitar",
    "Horns",
    "Hybrid Basic",
    "Hybrid Morph",
    "Piano",
    "Sound Effects",
    "Strings",
    "Tuned Percussion",
    "Voice",
    "Woodwind",
    "Scripted Instruments",
}
# Presetordner von Drittanbietern in Apples Library-Ordnern (erste Ausbaustufe: nicht erfasst)
THIRD_PARTY_PRESET_FOLDERS = {"Melodyne"}
LIBRARY_PLUGIN_SETTINGS = (
    "/Library/Application Support/Logic/Plug-In Settings",
    os.path.expanduser("~/Music/Logic Pro Library.bundle/Plug-In Settings"),
)


# Gespeicherte Kurz-/Altnamen in .cst-Dateien -> heutiger Plug-in-Name in Logic 12.
# EXS24 heißt seit Logic 10.5 "Sampler" (Apple-Handbuch: Sampler ersetzt EXS24).
PLUGIN_ALIASES = {
    "EXS24": "Sampler",
    "SpaceDsn": "Space Designer",
    "Space Dsn": "Space Designer",
}


def canonical_plugin_name(name: str) -> str:
    return PLUGIN_ALIASES.get(name.strip(), name.strip())


def plugin_id(name: str) -> str:
    """Stabile ID: ``logic:`` + Name klein, Leerzeichen -> ``-`` (nach Alias-Auflösung)."""
    return "logic:" + canonical_plugin_name(name).lower().replace(" ", "-")


def plugin_role(name: str) -> str:
    if name in LOGIC_INSTRUMENTS:
        return "instrument"
    if name in LOGIC_MIDI_FX:
        return "midi_fx"
    if name in GARAGEBAND_PRESET_FOLDERS:
        return "garageband_preset_folder"
    return "audio_fx"  # Rest der Logic-Plug-in-Ordner: Audioeffekte bzw. Utilities


def _param_order(folder: str) -> list[dict[str, Any]]:
    p = os.path.join(folder, "CSParameterOrder.plist")
    if not os.path.isfile(p):
        return []
    try:
        with open(p, "rb") as f:
            order = plistlib.load(f).get("ControlSurfaceParameterOrder", [])
    except (OSError, plistlib.InvalidFileException, AttributeError):
        return []
    out = []
    for s in order:
        if not isinstance(s, str):
            continue
        m = re.match(r"^(\d+)\s+(.*)$", s)
        if m:
            out.append({"id": int(m.group(1)), "name": m.group(2)})
        else:
            out.append({"id": None, "name": s})
    return out


def logic_version(app: str = LOGIC_APP) -> dict[str, Any]:
    try:
        with open(os.path.join(app, "Contents/Info.plist"), "rb") as f:
            info = plistlib.load(f)
        return {
            "version": info.get("CFBundleShortVersionString"),
            "build": info.get("CFBundleVersion"),
            "bundle_id": info.get("CFBundleIdentifier"),
        }
    except (OSError, plistlib.InvalidFileException):
        return {"version": None, "build": None, "bundle_id": None}


def logic_internal_plugins(app: str = LOGIC_APP) -> list[dict[str, Any]]:
    """Eingebaute Plug-ins aus dem Werks-Presetordner des Logic-Programmpakets (Kopie)."""
    import copy

    return copy.deepcopy(_logic_internal_plugins(app))


def clear_internal_plugin_cache() -> None:
    _logic_internal_plugins.cache_clear()


@functools.lru_cache(maxsize=4)
def _logic_internal_plugins(app: str) -> list[dict[str, Any]]:
    root = os.path.join(app, APP_PLUGIN_SETTINGS)
    ver = logic_version(app)
    rows: dict[str, dict[str, Any]] = {}
    sources = [(root, True)] + [(d, False) for d in LIBRARY_PLUGIN_SETTINGS]
    for base, in_app in sources:
        if not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base)):
            folder = os.path.join(base, name)
            if not os.path.isdir(folder) or name in THIRD_PARTY_PRESET_FOLDERS:
                continue
            params = _param_order(folder)
            n_presets = sum(
                1
                for _ in glob.iglob(
                    os.path.join(glob.escape(folder), "**", "*.pst"), recursive=True
                )
            )
            row = rows.get(name)
            if row is None:
                role = plugin_role(name)
                row = rows[name] = {
                    "id": plugin_id(name),
                    "plugin_id": plugin_id(name),
                    "kind": "plugin",
                    "name": name,
                    "role": role,
                    "role_basis": "feste Liste (Logic-Handbuch: Instrumente/MIDI-Plug-ins)"
                    if name in LOGIC_INSTRUMENTS | LOGIC_MIDI_FX | GARAGEBAND_PRESET_FOLDERS
                    else "Rest: Audioeffekt/Utility (nicht als Instrument/MIDI-FX gelistet)",
                    "manufacturer": "Apple",
                    "source": "Logic intern",
                    "inventory_source": "Logic preset folder",
                    "logic_version": ver.get("version"),
                    "factory_folder": folder,
                    "preset_folders": [],
                    "parameters": params,
                    "parameter_source": "CSParameterOrder.plist" if params else None,
                    "presets": 0,
                    "installed": True,
                    "usable_in_logic": (
                        "unbekannt (GarageBand-Instrumentvorlage)"
                        if role == "garageband_preset_folder"
                        else "ja (Werks-Presetordner im Logic-Programmpaket)"
                        if in_app
                        else "unbekannt (nur Presetordner der Library belegt)"
                    ),
                }
            elif not row["parameters"] and params:
                row["parameters"], row["parameter_source"] = params, "CSParameterOrder.plist"
            row["preset_folders"].append(folder)
            row["presets"] += n_presets
    return [rows[k] for k in sorted(rows)]


# --------------------------------------------------------------------------------------
# .pst (Logic-Plug-in-Preset)
# --------------------------------------------------------------------------------------


def read_pst(path: str, parameters: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Liest ein Logic-.pst.

    Beobachteter Aufbau (Werks-Presets Logic 12.2): uint32 Gesamtlänge, uint32 1,
    uint32 Anzahl Floats, 8 Bytes Tag ``GAMETSPP``, uint32 Plug-in-Code, danach
    Float32-Werte (LE), bei manchen Plug-ins (z. B. Arpeggiator) zusätzlich Binärdaten.

    Zuordnung Parameter-ID -> Wert: ``float[id + 1]`` ist eine Beobachtung (Compressor
    #default: Threshold -20, Ratio 2,1, Attack 15, Release 51), keine Apple-Dokumentation.
    Deshalb steht bei jedem Wert ``mapping: "beobachtet"``.
    """
    out: dict[str, Any] = {"path": path, "readable": False, "error": None}
    try:
        with open(path, "rb") as f:
            data = f.read(1024 * 1024)
    except OSError as exc:
        out["error"] = str(exc)
        return out
    if len(data) < 24:
        out["error"] = "Datei zu kurz für einen .pst-Kopf"
        return out
    total, version, count = struct.unpack_from("<III", data, 0)
    tag = data[12:20]
    out.update(
        {
            "declared_length": total,
            "version": version,
            "float_count": count,
            "tag": tag.decode("latin-1"),
            "plugin_code": struct.unpack_from("<I", data, 20)[0],
        }
    )
    if tag != b"GAMETSPP":
        out["error"] = f"Unbekannter Tag {tag!r}; Inhalt nicht ausgewertet"
        return out
    n = min(count, (len(data) - 24) // 4)
    floats = list(struct.unpack_from(f"<{n}f", data, 24))
    out["readable"] = True
    out["values_raw"] = [round(v, 6) for v in floats]
    out["extra_bytes"] = max(0, len(data) - 24 - 4 * n)
    if parameters:
        params = []
        for p in parameters:
            pid = p.get("id")
            val = floats[pid + 1] if isinstance(pid, int) and pid + 1 < len(floats) else None
            params.append(
                {
                    "id": pid,
                    "name": p.get("name"),
                    "value": None if val is None else round(val, 6),
                    "unit": None,
                    "range": None,
                    "choices": None,
                    "mapping": "beobachtet: float[id+1]" if val is not None else "nicht im Preset",
                }
            )
        out["parameters"] = params
    return out


def read_aupreset(path: str) -> dict[str, Any]:
    """.aupreset (Property List). Binäre Zustandsdaten werden nicht interpretiert."""
    out: dict[str, Any] = {"path": path, "readable": False, "error": None}
    try:
        with open(path, "rb") as f:
            pl = plistlib.load(f)
    except (OSError, plistlib.InvalidFileException, ValueError) as exc:
        out["error"] = f"Property List nicht lesbar: {exc}"
        return out

    def fourcc(v):
        if isinstance(v, int):
            try:
                return struct.pack(">I", v & 0xFFFFFFFF).decode("latin-1")
            except struct.error:
                return str(v)
        return v

    out.update(
        {
            "readable": True,
            "name": pl.get("name"),
            "au_type": fourcc(pl.get("type")),
            "au_subtype": fourcc(pl.get("subtype")),
            "manufacturer": fourcc(pl.get("manufacturer")),
            "version": pl.get("version"),
            "keys": sorted(str(k) for k in pl),
            "opaque_state": [k for k in ("data", "jucePluginState", "vstdata") if k in pl],
            "parameters": None,
            "note": "Zustandsdaten sind binär/herstellerspezifisch und werden nicht geraten.",
        }
    )
    return out


# --------------------------------------------------------------------------------------
# Drittanbieter (Standard aus) und Logic-AU-Prüfprotokoll
# --------------------------------------------------------------------------------------


def third_party_components(enabled: bool = False) -> list[dict[str, Any]]:
    """Installierte Audio-Unit-Bundles. Standard: nicht gelesen (spätere Ausbaustufe)."""
    if not enabled:
        return []
    rows = []
    for base in (
        "/Library/Audio/Plug-Ins/Components",
        os.path.expanduser("~/Library/Audio/Plug-Ins/Components"),
    ):
        for bundle in sorted(glob.glob(os.path.join(glob.escape(base), "*.component"))):
            try:
                with open(os.path.join(bundle, "Contents/Info.plist"), "rb") as f:
                    info = plistlib.load(f)
            except (OSError, plistlib.InvalidFileException):
                info = {}
            for comp in info.get("AudioComponents", []) or []:
                if not isinstance(comp, dict):
                    continue
                full = str(comp.get("name", ""))
                mfr_name, _, short = full.partition(": ")
                rows.append(
                    {
                        "id": "au:{}/{}/{}".format(
                            comp.get("type"), comp.get("subtype"), comp.get("manufacturer")
                        ),
                        "kind": "plugin",
                        "name": short or full,
                        "manufacturer": mfr_name if short else None,
                        "au_type": comp.get("type"),
                        "au_subtype": comp.get("subtype"),
                        "au_manufacturer": comp.get("manufacturer"),
                        "version": info.get("CFBundleShortVersionString"),
                        "bundle": bundle,
                        "source": "Component bundle",
                        "installed": True,
                        "usable_in_logic": "unbekannt",
                        "note": "Installiert belegt weder Klangbibliothek noch Lizenz.",
                    }
                )
    return rows


def logic_au_scan_status() -> dict[str, Any]:
    """Letztes Logic-AU-Prüfprotokoll (~/Library/Caches/AudioUnitCache/Logs/AUScan*.plist)."""
    logs = sorted(
        glob.glob(os.path.expanduser("~/Library/Caches/AudioUnitCache/Logs/AUScan*.plist")),
        key=os.path.getmtime,
    )
    if not logs:
        return {"log": None, "status": {}}
    try:
        with open(logs[-1], "rb") as f:
            pl = plistlib.load(f)
    except (OSError, plistlib.InvalidFileException):
        return {"log": logs[-1], "status": {}, "error": "Protokoll nicht lesbar"}
    status: dict[str, str] = {}
    for key, lines in pl.items():
        if not key.startswith("validator") or not isinstance(lines, list):
            continue
        for line in lines:
            m = re.match(
                r"^\[[^\]]+\]\s+(.+?)\s+no need to start validator because of status (\w+)",
                str(line),
            )
            if m:
                status[m.group(1)] = m.group(2)
    return {"log": logs[-1], "status": status}
