"""Eingabeformat ``kira.logicgen.plan`` v1: Validierung und Normalisierung.

Nur Standardbibliothek. Der Validator trifft keine Klangentscheidungen: Eine
unbekannte ``catalog_id`` ist ein harter Fehler; Vorschläge aus der Katalogsuche
werden nur als Information gemeldet und nie eingesetzt.

Zeiten werden intern in Ticks mit ``PPQ`` (960 pro Viertel) ab Projektbeginn
geführt. Die Taktart ist im v1-Format für das ganze Projekt konstant.
"""

from __future__ import annotations

import json
import math
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PLAN_SCHEMA = "kira.logicgen.plan"
PLAN_SCHEMA_VERSION = 1
PPQ = 960
PATH_ID_PREFIX = "path:"
SCHEMA_FILE = Path(__file__).with_name("schemas") / "plan-v1.schema.json"

# Bekannte Parameter je Effekt mit Plausibilitätsbereich (nur Warnungen) und
# Einheit. Ob der Writer einen Parameter wirklich in den Plug-in-Zustand
# übertragen kann, entscheidet allein der Writer (siehe preview.param_mapping).
KNOWN_EFFECT_PARAMS: dict[str, dict[str, dict[str, Any]]] = {
    "Logic:Compressor": {
        "threshold_db": {"unit": "dB", "range": [-60.0, 0.0]},
        "ratio": {"unit": ":1", "range": [1.0, 30.0]},
        "attack_ms": {"unit": "ms", "range": [0.0, 200.0]},
        "release_ms": {"unit": "ms", "range": [5.0, 5000.0]},
        "makeup_db": {"unit": "dB", "range": [-30.0, 30.0]},
        "knee": {"unit": "", "range": [0.0, 1.0]},
        "auto_gain": {"unit": "", "choices": ["off", "0dB", "-12dB", False, True]},
        "mix_pct": {"unit": "%", "range": [0.0, 100.0]},
        "circuit_type": {
            "unit": "",
            "choices": [
                "Platinum Digital",
                "Studio VCA",
                "Studio FET",
                "Classic VCA",
                "Vintage VCA",
                "Vintage FET",
                "Vintage Opto",
            ],
        },
    },
}

_NOTE_RE = re.compile(r"^\s*([A-Ga-g])\s*(#{1,2}|b{1,2}|♯|♭)?\s*(-?\d+)\s*$")
_PITCH_CLASS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_POS_RE = re.compile(r"^\s*(\d+)\.(\d+)(?:\.(\d+))?\s*$")
_FRACTION_RE = re.compile(r"^\s*(\d+)\s*/\s*(\d+)\s*(\.)?\s*$")
_EFFECT_RE = re.compile(r"^[A-Za-z0-9 _+-]+:[^:]+$")


class PlanFormatError(ValueError):
    """Ein einzelner Wert ist ungültig; ``path`` ist der JSON-Pfad."""

    def __init__(self, path: str, message: str):
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message


@dataclass
class Issue:
    level: str  # "error" | "warning" | "info"
    path: str
    message: str
    code: str = ""

    def as_dict(self) -> dict[str, str]:
        return {"level": self.level, "path": self.path, "code": self.code, "message": self.message}


@dataclass
class ValidationResult:
    issues: list[Issue] = field(default_factory=list)
    normalized: dict[str, Any] | None = None

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "error"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "errors": [i.as_dict() for i in self.errors],
            "warnings": [i.as_dict() for i in self.warnings],
            "infos": [i.as_dict() for i in self.issues if i.level == "info"],
            "normalized": self.normalized,
        }


# ---------------------------------------------------------------------------
# Einzelwerte
# ---------------------------------------------------------------------------


def parse_pitch(value: Any, *, note_names: str = "scientific", path: str = "$") -> int:
    """MIDI-Zahl (0–127) oder Notenname.

    ``note_names="scientific"``: C4 = 60 (Standard). ``"logic"``: C3 = 60, wie
    Logic Pro die Tonhöhen in der Voreinstellung anzeigt.
    """
    if isinstance(value, bool):
        raise PlanFormatError(path, "Tonhöhe muss Zahl oder Notenname sein")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str):
        match = _NOTE_RE.match(value)
        if not match:
            raise PlanFormatError(
                path, f"unbekannter Notenname {value!r} (Beispiel: 'C4', 'F#3', 'Bb2')"
            )
        letter, accidental, octave = match.groups()
        number = _PITCH_CLASS[letter.upper()]
        if accidental:
            sign = 1 if accidental[0] in "#♯" else -1
            number += sign * (1 if accidental in ("♯", "♭") else len(accidental))
        base = 1 if note_names == "scientific" else 2
        number += (int(octave) + base) * 12
    else:
        raise PlanFormatError(path, "Tonhöhe muss Zahl oder Notenname sein")
    if not 0 <= number <= 127:
        raise PlanFormatError(path, f"Tonhöhe {value!r} = {number} liegt außerhalb 0–127")
    return number


def pitch_name(number: int, *, note_names: str = "scientific") -> str:
    names = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
    base = 1 if note_names == "scientific" else 2
    return f"{names[number % 12]}{number // 12 - base}"


def beat_ticks(time_signature: list[int]) -> int:
    """Ticks pro Schlag (Nenner der Taktart)."""
    return PPQ * 4 // int(time_signature[1])


def bar_ticks(time_signature: list[int]) -> int:
    return beat_ticks(time_signature) * int(time_signature[0])


def bar_beat_to_ticks(bar: Any, beat: Any, time_signature: list[int], path: str) -> int:
    """Absoluter Tick für Takt/Schlag (beide 1-basiert, Schlag darf Bruchteil haben)."""
    if isinstance(bar, bool) or not isinstance(bar, int) or bar < 1:
        raise PlanFormatError(path, "Takt muss ganze Zahl ≥ 1 sein")
    beat = 1 if beat is None else beat
    if isinstance(beat, bool) or not isinstance(beat, (int, float)) or beat < 1:
        raise PlanFormatError(path, "Schlag muss Zahl ≥ 1 sein")
    if beat >= int(time_signature[0]) + 1:
        raise PlanFormatError(
            path, f"Schlag {beat} passt nicht in Taktart {time_signature[0]}/{time_signature[1]}"
        )
    return (bar - 1) * bar_ticks(time_signature) + round((beat - 1) * beat_ticks(time_signature))


def parse_position(value: Any, time_signature: list[int], path: str) -> int:
    """Notenbeginn relativ zum Regionsbeginn in Ticks.

    * String ``"Takt.Schlag"`` oder ``"Takt.Schlag.Tick"`` – 1-basiert wie in Logic,
      Tick 0–(Ticks pro Schlag − 1), PPQ 960. ``"1.1"`` = Regionsbeginn.
    * Zahl = Viertelnoten ab Regionsbeginn (``0`` = Regionsbeginn).
    """
    if isinstance(value, bool):
        raise PlanFormatError(path, "Position muss Zahl oder 'Takt.Schlag.Tick' sein")
    if isinstance(value, (int, float)):
        if value < 0 or not math.isfinite(value):
            raise PlanFormatError(path, "Position darf nicht negativ sein")
        return round(value * PPQ)
    if isinstance(value, str):
        match = _POS_RE.match(value)
        if not match:
            raise PlanFormatError(
                path, f"Position {value!r} ist nicht 'Takt.Schlag' oder 'Takt.Schlag.Tick'"
            )
        bar, beat, tick = int(match[1]), int(match[2]), int(match[3] or 0)
        per_beat = beat_ticks(time_signature)
        if bar < 1 or beat < 1 or beat > int(time_signature[0]):
            raise PlanFormatError(path, f"Position {value!r}: Takt/Schlag außerhalb der Taktart")
        if tick >= per_beat:
            raise PlanFormatError(path, f"Position {value!r}: Tick muss < {per_beat} sein")
        return (bar - 1) * bar_ticks(time_signature) + (beat - 1) * per_beat + tick
    raise PlanFormatError(path, "Position muss Zahl oder 'Takt.Schlag.Tick' sein")


def parse_length(value: Any, path: str) -> int:
    """Notenlänge in Ticks: Zahl = Viertelnoten, ``"1/8"`` = Achtel, ``"1/4."`` punktiert."""
    if isinstance(value, bool):
        raise PlanFormatError(path, "Länge muss Zahl oder Bruch wie '1/8' sein")
    if isinstance(value, (int, float)):
        ticks = round(value * PPQ)
    elif isinstance(value, str) and (match := _FRACTION_RE.match(value)):
        num, den = int(match[1]), int(match[2])
        if den == 0:
            raise PlanFormatError(path, "Nenner 0")
        ticks = round(PPQ * 4 * num / den * (1.5 if match[3] else 1))
    else:
        raise PlanFormatError(path, "Länge muss Zahl (Viertel) oder Bruch wie '1/8' sein")
    if ticks <= 0:
        raise PlanFormatError(path, "Länge muss größer als 0 sein")
    return ticks


# ---------------------------------------------------------------------------
# Katalog-Anbindung (gegen Vertrag, ohne harte Abhängigkeit)
# ---------------------------------------------------------------------------


def _catalog_lookup(catalog: Any, catalog_id: str) -> dict[str, Any] | None:
    if catalog is None:
        return None
    if catalog_id.startswith(PATH_ID_PREFIX):
        resolver = getattr(catalog, "resolve_path", None)
        if callable(resolver):
            entry = resolver(catalog_id[len(PATH_ID_PREFIX) :])
            if entry:
                return entry
    return catalog.get(catalog_id)


def _suggestions(catalog: Any, catalog_id: str, limit: int = 5) -> list[str]:
    if catalog is None or not hasattr(catalog, "search"):
        return []
    stem = catalog_id
    if stem.startswith(PATH_ID_PREFIX):
        stem = Path(stem[len(PATH_ID_PREFIX) :]).stem
    stem = re.split(r"[:/]", stem)[-1]
    words = [w for w in re.findall(r"[A-Za-z0-9]+", stem) if len(w) > 1]
    queries = [" ".join(words)] + sorted(set(words), key=len, reverse=True)
    hits: list[Any] = []
    for query in queries:
        if not query:
            continue
        try:
            hits = catalog.search(query, limit=limit) or []
        except Exception:  # Vorschläge sind reine Information
            return []
        if hits:
            break
    out = []
    for hit in hits:
        hid = hit.get("id") if isinstance(hit, dict) else getattr(hit, "id", None)
        name = hit.get("name") if isinstance(hit, dict) else getattr(hit, "name", None)
        if hid:
            out.append(f"{hid} ({name})" if name else str(hid))
    return out


def missing_preset_message(catalog_id: str, suggestions: list[str]) -> str:
    text = f"Preset fehlt: {catalog_id}"
    if suggestions:
        text += "; ähnliche Treffer: " + ", ".join(suggestions) + " (nicht übernommen)"
    else:
        text += "; keine ähnlichen Treffer"
    return text


# ---------------------------------------------------------------------------
# Validierung
# ---------------------------------------------------------------------------


def load_plan(path: str | os.PathLike[str]) -> dict[str, Any]:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def plan_schema() -> dict[str, Any]:
    with open(SCHEMA_FILE, encoding="utf-8") as handle:
        return json.load(handle)


class _Validator:
    def __init__(
        self,
        catalog: Any,
        base_dir: Path | None,
        check_files: bool,
        midi_reader: Callable[[str], bytes] | None,
    ):
        self.catalog = catalog
        self.base_dir = base_dir
        self.check_files = check_files
        self.midi_reader = midi_reader
        self.issues: list[Issue] = []

    def err(self, path: str, message: str, code: str = "invalid") -> None:
        self.issues.append(Issue("error", path, message, code))

    def warn(self, path: str, message: str, code: str = "warning") -> None:
        self.issues.append(Issue("warning", path, message, code))

    def info(self, path: str, message: str, code: str = "info") -> None:
        self.issues.append(Issue("info", path, message, code))

    # -- helpers ------------------------------------------------------------
    def obj(
        self,
        value: Any,
        path: str,
        required: tuple[str, ...] = (),
        allowed: tuple[str, ...] | None = None,
    ) -> dict[str, Any] | None:
        if not isinstance(value, dict):
            self.err(path, "Objekt erwartet", "type")
            return None
        for key in required:
            if key not in value:
                self.err(f"{path}.{key}", "Pflichtfeld fehlt", "required")
        if allowed is not None:
            for key in value:
                if key not in allowed and not key.startswith("x_") and key != "comment":
                    self.err(
                        f"{path}.{key}",
                        "unbekanntes Feld (eigene Felder mit 'x_' beginnen)",
                        "unknown_field",
                    )
        return value

    def number(
        self,
        value: Any,
        path: str,
        lo: float | None = None,
        hi: float | None = None,
        integer: bool = False,
    ) -> float | None:
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or (isinstance(value, float) and not math.isfinite(value))
        ):
            self.err(path, "Zahl erwartet", "type")
            return None
        if integer and not isinstance(value, int):
            self.err(path, "ganze Zahl erwartet", "type")
            return None
        if (lo is not None and value < lo) or (hi is not None and value > hi):
            self.err(path, f"Wert {value} außerhalb {lo}–{hi}", "range")
            return None
        return value

    def text(self, value: Any, path: str) -> str | None:
        if not isinstance(value, str) or not value.strip():
            self.err(path, "nichtleerer Text erwartet", "type")
            return None
        return value

    # -- sections -----------------------------------------------------------
    def run(self, data: Any) -> dict[str, Any] | None:
        root = self.obj(
            data,
            "$",
            ("schema", "schema_version", "project", "tracks"),
            ("schema", "schema_version", "project", "markers", "tempo_changes", "tracks", "source"),
        )
        if root is None:
            return None
        if root.get("schema") != PLAN_SCHEMA:
            self.err("$.schema", f"muss {PLAN_SCHEMA!r} sein", "schema")
        if root.get("schema_version") != PLAN_SCHEMA_VERSION:
            self.err("$.schema_version", f"muss {PLAN_SCHEMA_VERSION} sein", "schema")
        project = self.project(root.get("project"))
        if project is None:
            return None
        ts = project["time_signature"]
        markers = self.markers(root.get("markers", []), ts)
        tempos = self.tempo_changes(root.get("tempo_changes", []), ts, project["tempo_bpm"])
        tracks = self.tracks(root.get("tracks"), project)
        end_tick = max([t["end_tick"] for t in tracks] + [m["tick"] for m in markers] + [0])
        length_bars = project.get("length_bars")
        computed_bars = max(1, -(-end_tick // bar_ticks(ts)))
        if length_bars is None:
            project["length_bars"] = computed_bars
        elif length_bars < computed_bars:
            self.warn(
                "$.project.length_bars",
                f"Projektlänge {length_bars} Takte kürzer als Inhalt ({computed_bars} Takte)",
            )
        return {
            "schema": PLAN_SCHEMA,
            "schema_version": PLAN_SCHEMA_VERSION,
            "ppq": PPQ,
            "project": project,
            "markers": markers,
            "tempo_changes": tempos,
            "tracks": tracks,
        }

    def project(self, value: Any) -> dict[str, Any] | None:
        path = "$.project"
        proj = self.obj(
            value,
            path,
            ("name", "tempo_bpm", "time_signature"),
            (
                "name",
                "tempo_bpm",
                "time_signature",
                "key",
                "sample_rate",
                "length_bars",
                "note_names",
            ),
        )
        if proj is None:
            return None
        name = self.text(proj.get("name"), f"{path}.name")
        tempo = self.number(proj.get("tempo_bpm"), f"{path}.tempo_bpm", 5, 990)
        ts = proj.get("time_signature")
        if not (
            isinstance(ts, list)
            and len(ts) == 2
            and all(isinstance(x, int) and not isinstance(x, bool) for x in ts)
            and 1 <= ts[0] <= 32
            and ts[1] in (1, 2, 4, 8, 16, 32)
        ):
            self.err(f"{path}.time_signature", "erwartet [Zähler, Nenner], z. B. [4, 4]", "type")
            ts = None
        note_names = proj.get("note_names", "scientific")
        if note_names not in ("scientific", "logic"):
            self.err(f"{path}.note_names", "'scientific' (C4=60) oder 'logic' (C3=60)")
            note_names = "scientific"
        sample_rate = proj.get("sample_rate")
        if sample_rate is not None and sample_rate not in (
            44100,
            48000,
            88200,
            96000,
            176400,
            192000,
        ):
            self.err(
                f"{path}.sample_rate", "Samplerate 44100/48000/88200/96000/176400/192000 erwartet"
            )
        length_bars = proj.get("length_bars")
        if length_bars is not None:
            length_bars = self.number(length_bars, f"{path}.length_bars", 1, 9999, integer=True)
        key = proj.get("key")
        if key is not None:
            self.text(key, f"{path}.key")
        if name is None or tempo is None or ts is None:
            return None
        out = {
            "name": name,
            "tempo_bpm": float(tempo),
            "time_signature": list(ts),
            "note_names": note_names,
        }
        if key is not None:
            out["key"] = key
        if sample_rate is not None:
            out["sample_rate"] = sample_rate
        out["length_bars"] = length_bars
        return out

    def markers(self, value: Any, ts: list[int]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if not isinstance(value, list):
            self.err("$.markers", "Liste erwartet", "type")
            return out
        for i, item in enumerate(value):
            path = f"$.markers[{i}]"
            marker = self.obj(item, path, ("bar", "name"), ("bar", "beat", "name"))
            if marker is None:
                continue
            name = self.text(marker.get("name"), f"{path}.name")
            try:
                tick = bar_beat_to_ticks(marker.get("bar"), marker.get("beat"), ts, path)
            except PlanFormatError as exc:
                self.err(exc.path, exc.message)
                continue
            if name:
                out.append(
                    {
                        "tick": tick,
                        "bar": marker["bar"],
                        "beat": marker.get("beat", 1),
                        "name": name,
                    }
                )
        out.sort(key=lambda m: m["tick"])
        return out

    def tempo_changes(self, value: Any, ts: list[int], base: float) -> list[dict[str, Any]]:
        out = [{"tick": 0, "bpm": base}]
        if not isinstance(value, list):
            self.err("$.tempo_changes", "Liste erwartet", "type")
            return out
        for i, item in enumerate(value):
            path = f"$.tempo_changes[{i}]"
            change = self.obj(item, path, ("bar", "bpm"), ("bar", "beat", "bpm"))
            if change is None:
                continue
            bpm = self.number(change.get("bpm"), f"{path}.bpm", 5, 990)
            try:
                tick = bar_beat_to_ticks(change.get("bar"), change.get("beat"), ts, path)
            except PlanFormatError as exc:
                self.err(exc.path, exc.message)
                continue
            if bpm is None:
                continue
            if tick == 0:
                out[0]["bpm"] = float(bpm)
                self.warn(path, "Tempowechsel auf Takt 1 ersetzt project.tempo_bpm")
            else:
                out.append({"tick": tick, "bpm": float(bpm)})
        out.sort(key=lambda t: t["tick"])
        return out

    def tracks(self, value: Any, project: dict[str, Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if not isinstance(value, list) or not value:
            self.err("$.tracks", "nichtleere Liste erwartet", "type")
            return out
        seen: set[str] = set()
        channels_used: dict[int, str] = {}
        for i, item in enumerate(value):
            track = self.track(item, f"$.tracks[{i}]", project)
            if track is None:
                continue
            if track["id"] in seen:
                self.err(f"$.tracks[{i}].id", f"Spur-ID {track['id']!r} doppelt", "duplicate")
            seen.add(track["id"])
            ch = track["midi_channel"]
            if ch in channels_used:
                self.info(
                    f"$.tracks[{i}].midi.channel",
                    f"MIDI-Kanal {ch} auch von Spur {channels_used[ch]!r} genutzt "
                    "(im Projekt unkritisch, nur im SMF-Notfallimport relevant)",
                )
            channels_used.setdefault(ch, track["id"])
            track["plan_index"] = i
            out.append(track)
        return out

    def track(self, value: Any, path: str, project: dict[str, Any]) -> dict[str, Any] | None:
        track = self.obj(
            value,
            path,
            ("id", "name", "instrument"),
            (
                "id",
                "name",
                "role",
                "instrument",
                "articulation",
                "midi",
                "midi_file",
                "effects",
                "mix",
            ),
        )
        if track is None:
            return None
        tid = track.get("id")
        if not (isinstance(tid, str) and re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,63}", tid)):
            self.err(
                f"{path}.id",
                "stabile Rollen-ID erwartet: a–z, 0–9, '_', '-', '.' (z. B. 'horn')",
                "type",
            )
            tid = None
        name = self.text(track.get("name"), f"{path}.name")
        role = track.get("role")
        if role is not None:
            self.text(role, f"{path}.role")
        articulation = track.get("articulation")
        if articulation is not None:
            self.text(articulation, f"{path}.articulation")
        instrument, entry = self.instrument(track.get("instrument"), f"{path}.instrument")
        if "midi" in track and "midi_file" in track:
            self.err(path, "entweder 'midi' oder 'midi_file', nicht beides", "conflict")
        if "midi_file" in track:
            channel, notes = self.midi_file(track["midi_file"], f"{path}.midi_file")
        else:
            channel, notes = self.midi(track.get("midi", {"regions": []}), f"{path}.midi", project)
        if not notes:
            self.warn(path, "Spur enthält keine Noten", "no_notes")
        key_range = (entry or {}).get("key_range")
        if (
            isinstance(key_range, (list, tuple))
            and len(key_range) == 2
            and all(isinstance(x, int) for x in key_range)
        ):
            lo, hi = key_range
            for note in notes:
                if not lo <= note["pitch"] <= hi:
                    nn = project["note_names"]
                    self.warn(
                        note["source_path"],
                        f"Tonhöhe {note['pitch']} ({pitch_name(note['pitch'], note_names=nn)}) "
                        f"außerhalb des Spielbereichs {lo}–{hi} von {instrument.get('catalog_id')}",
                        "out_of_range",
                    )
        effects = self.effects(track.get("effects", []), f"{path}.effects")
        mix = self.mix(track.get("mix"), f"{path}.mix")
        if tid is None or name is None or instrument is None:
            return None
        end_tick = max((n["tick"] + n["length"] for n in notes), default=0)
        result = {
            "id": tid,
            "name": name,
            "role": role or tid,
            "instrument": instrument,
            "articulation": articulation,
            "midi_channel": channel,
            "notes": notes,
            "end_tick": end_tick,
            "effects": effects,
            "mix": mix,
        }
        todo = track.get("x_todo")
        if isinstance(todo, list) and todo:
            result["todo"] = [str(t) for t in todo]
        if entry is not None:
            result["catalog_entry"] = _entry_summary(entry)
        return result

    def instrument(self, value: Any, path: str) -> tuple[dict[str, Any] | None, dict | None]:
        inst = self.obj(value, path, ("catalog_id",), ("catalog_id", "expect_name"))
        if inst is None:
            return None, None
        cid = inst.get("catalog_id")
        if not isinstance(cid, str) or not cid.strip():
            self.err(
                f"{path}.catalog_id",
                "exakte Katalog-ID fehlt (keine automatische Auswahl, kein GM-Ersatz)",
                "missing_preset",
            )
            return None, None
        out = {"catalog_id": cid}
        if "expect_name" in inst:
            out["expect_name"] = inst["expect_name"]
        entry = None
        if cid.startswith(PATH_ID_PREFIX):
            file_path = cid[len(PATH_ID_PREFIX) :]
            out["path"] = file_path
            if not os.path.isabs(file_path):
                self.err(f"{path}.catalog_id", "path:-ID braucht einen absoluten Pfad", "type")
                return None, None
            if self.check_files and not os.path.exists(file_path):
                self.err(
                    f"{path}.catalog_id",
                    missing_preset_message(cid, _suggestions(self.catalog, cid))
                    + " (Datei nicht vorhanden)",
                    "missing_preset",
                )
                return out, None
        if self.catalog is not None:
            entry = _catalog_lookup(self.catalog, cid)
            if entry is None:
                self.err(
                    f"{path}.catalog_id",
                    missing_preset_message(cid, _suggestions(self.catalog, cid)),
                    "missing_preset",
                )
                return out, None
            if entry.get("kind") in {
                "stock",
                "sound_pack",
                "apple_loop",
                "midi_file",
                "pattern",
                "project_template",
                "au_component",
            }:
                self.err(
                    f"{path}.catalog_id",
                    "Nur Katalog-Metadaten; für eine Spur ist eine Instrument-/Preset-ID nötig",
                    "not_an_instrument_preset",
                )
                return out, None
            for key, msg in (("missing", "unvollständig"),):
                missing = entry.get(key) or []
                if missing:
                    self.warn(
                        f"{path}.catalog_id",
                        f"Katalogeintrag {msg}: {len(missing)} fehlende Abhängigkeit(en): "
                        + "; ".join(str(m) for m in missing[:5]),
                        "incomplete_preset",
                    )
        else:
            self.info(
                f"{path}.catalog_id",
                "Katalog nicht geladen: ID nur formal geprüft",
                "catalog_unavailable",
            )
        expect = inst.get("expect_name")
        if expect is not None and entry is not None and entry.get("name") not in (None, expect):
            self.err(
                f"{path}.expect_name",
                f"Katalogeintrag heißt {entry.get('name')!r}, erwartet {expect!r}",
                "name_mismatch",
            )
        if expect is not None and entry is None and "path" in out:
            if Path(out["path"]).stem != expect:
                self.warn(
                    f"{path}.expect_name",
                    f"Dateiname {Path(out['path']).stem!r} ≠ erwartet {expect!r}",
                    "name_mismatch",
                )
        return out, entry

    def midi(self, value: Any, path: str, project: dict[str, Any]) -> tuple[int, list[dict]]:
        midi = self.obj(value, path, ("regions",), ("channel", "regions"))
        notes: list[dict[str, Any]] = []
        if midi is None:
            return 1, notes
        channel = midi.get("channel", 1)
        if self.number(channel, f"{path}.channel", 1, 16, integer=True) is None:
            channel = 1
        regions = midi.get("regions")
        if not isinstance(regions, list):
            self.err(f"{path}.regions", "Liste erwartet", "type")
            return channel, notes
        ts = project["time_signature"]
        for r, region_value in enumerate(regions):
            rpath = f"{path}.regions[{r}]"
            region = self.obj(
                region_value,
                rpath,
                ("start_bar", "notes"),
                ("start_bar", "length_bars", "name", "notes"),
            )
            if region is None:
                continue
            start_bar = region.get("start_bar")
            if self.number(start_bar, f"{rpath}.start_bar", 1, 9999, integer=True) is None:
                continue
            origin = (start_bar - 1) * bar_ticks(ts)
            length_bars = region.get("length_bars")
            region_end = None
            if (
                length_bars is not None
                and self.number(length_bars, f"{rpath}.length_bars", 1, 9999, integer=True)
                is not None
            ):
                region_end = origin + length_bars * bar_ticks(ts)
            raw_notes = region.get("notes")
            if not isinstance(raw_notes, list):
                self.err(f"{rpath}.notes", "Liste erwartet", "type")
                continue
            for n, note_value in enumerate(raw_notes):
                npath = f"{rpath}.notes[{n}]"
                note = self.obj(
                    note_value,
                    npath,
                    ("pitch", "start", "length", "velocity"),
                    ("pitch", "start", "length", "velocity", "release_velocity"),
                )
                if note is None:
                    continue
                try:
                    pitch = parse_pitch(
                        note.get("pitch"), note_names=project["note_names"], path=f"{npath}.pitch"
                    )
                    tick = origin + parse_position(note.get("start"), ts, f"{npath}.start")
                    length = parse_length(note.get("length"), f"{npath}.length")
                except PlanFormatError as exc:
                    self.err(exc.path, exc.message)
                    continue
                velocity = self.number(
                    note.get("velocity"), f"{npath}.velocity", 1, 127, integer=True
                )
                if velocity is None:
                    continue
                if region_end is not None and tick >= region_end:
                    self.err(f"{npath}.start", "Note beginnt nach Regionsende", "range")
                    continue
                notes.append(
                    {
                        "tick": tick,
                        "length": length,
                        "pitch": pitch,
                        "velocity": velocity,
                        "region": r,
                        "source_path": npath,
                    }
                )
        notes.sort(key=lambda x: (x["tick"], x["pitch"]))
        return channel, notes

    def midi_file(self, value: Any, path: str) -> tuple[int, list[dict]]:
        ref = self.obj(value, path, ("path",), ("path", "track", "channel"))
        if ref is None:
            return 1, []
        raw = ref.get("path")
        if not isinstance(raw, str):
            self.err(f"{path}.path", "Pfad erwartet", "type")
            return 1, []
        file_path = Path(raw)
        if not file_path.is_absolute() and self.base_dir is not None:
            file_path = self.base_dir / file_path
        if self.midi_reader is None and not file_path.is_file():
            self.err(f"{path}.path", f"MIDI-Datei nicht gefunden: {file_path}", "missing_file")
            return 1, []
        from . import smf  # lokal, vermeidet Zyklus

        try:
            source = self.midi_reader(raw) if self.midi_reader is not None else file_path
            song = smf.read_smf(source)
        except FileNotFoundError:
            self.err(f"{path}.path", f"MIDI-Datei nicht gefunden: {file_path}", "missing_file")
            return 1, []
        except smf.SMFError as exc:
            self.err(f"{path}.path", f"MIDI-Datei nicht lesbar: {exc}", "unreadable")
            return 1, []
        selector = ref.get("track")
        candidates = [t for t in song["tracks"] if t["notes"]]
        chosen = None
        if selector is None and len(candidates) == 1:
            chosen = candidates[0]
        elif isinstance(selector, int) and not isinstance(selector, bool):
            if 0 <= selector < len(song["tracks"]):
                chosen = song["tracks"][selector]
        elif isinstance(selector, str):
            chosen = next((t for t in song["tracks"] if t["name"] == selector), None)
        if chosen is None:
            self.err(
                f"{path}.track",
                "Spur in MIDI-Datei nicht eindeutig; vorhanden: "
                + ", ".join(
                    f"{i}:{t['name']!r}({len(t['notes'])} Noten)"
                    for i, t in enumerate(song["tracks"])
                ),
                "ambiguous",
            )
            return 1, []
        scale = PPQ / song["ppq"]
        notes = [
            {
                "tick": round(n["tick"] * scale),
                "length": max(1, round(n["length"] * scale)),
                "pitch": n["pitch"],
                "velocity": n["velocity"],
                "region": 0,
                "source_path": f"{path}#{n['tick']}",
            }
            for n in chosen["notes"]
            if n["velocity"] > 0
        ]
        channel = ref.get("channel") or (chosen["notes"][0]["channel"] if chosen["notes"] else 1)
        return channel, notes

    def effects(self, value: Any, path: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if not isinstance(value, list):
            self.err(path, "Liste erwartet", "type")
            return out
        slots: set[int] = set()
        for i, item in enumerate(value):
            epath = f"{path}[{i}]"
            effect = self.obj(
                item,
                epath,
                ("slot", "plugin"),
                ("slot", "plugin", "preset_catalog_id", "bypass", "params"),
            )
            if effect is None:
                continue
            slot = self.number(effect.get("slot"), f"{epath}.slot", 1, 15, integer=True)
            if slot is not None and slot in slots:
                self.err(f"{epath}.slot", f"Slot {slot} doppelt belegt", "duplicate")
            if slot is not None:
                slots.add(slot)
            plugin = effect.get("plugin")
            if not (isinstance(plugin, str) and _EFFECT_RE.match(plugin)):
                self.err(
                    f"{epath}.plugin",
                    "erwartet 'Hersteller:Name', z. B. 'Logic:Compressor'",
                    "type",
                )
                plugin = None
            bypass = effect.get("bypass", False)
            if not isinstance(bypass, bool):
                self.err(f"{epath}.bypass", "true/false erwartet", "type")
            preset_id = effect.get("preset_catalog_id")
            if preset_id is not None:
                if not isinstance(preset_id, str) or not preset_id:
                    self.err(f"{epath}.preset_catalog_id", "Text erwartet", "type")
                elif self.catalog is not None and _catalog_lookup(self.catalog, preset_id) is None:
                    self.err(
                        f"{epath}.preset_catalog_id",
                        missing_preset_message(preset_id, _suggestions(self.catalog, preset_id)),
                        "missing_preset",
                    )
                elif (
                    preset_id.startswith(PATH_ID_PREFIX)
                    and self.check_files
                    and not os.path.exists(preset_id[len(PATH_ID_PREFIX) :])
                ):
                    self.err(
                        f"{epath}.preset_catalog_id",
                        missing_preset_message(preset_id, []) + " (Datei nicht vorhanden)",
                        "missing_preset",
                    )
            params = effect.get("params", {})
            norm_params: dict[str, Any] = {}
            if not isinstance(params, dict):
                self.err(f"{epath}.params", "Objekt {Name: Wert} erwartet", "type")
                params = {}
            known = KNOWN_EFFECT_PARAMS.get(plugin or "", {})
            for pname, pvalue in params.items():
                ppath = f"{epath}.params.{pname}"
                if isinstance(pvalue, (dict, list)) or pvalue is None:
                    self.err(ppath, "Zahl, Text oder true/false erwartet", "type")
                    continue
                spec = known.get(pname)
                if known and spec is None:
                    self.warn(ppath, f"Parameter {pname!r} für {plugin} unbekannt", "unknown_param")
                if (
                    spec
                    and "range" in spec
                    and isinstance(pvalue, (int, float))
                    and not isinstance(pvalue, bool)
                ):
                    lo, hi = spec["range"]
                    if not lo <= pvalue <= hi:
                        self.warn(
                            ppath,
                            f"Wert {pvalue} außerhalb des üblichen Bereichs {lo}–{hi}",
                            "param_range",
                        )
                if spec and "choices" in spec and pvalue not in spec["choices"]:
                    self.warn(ppath, f"Wert {pvalue!r} nicht in {spec['choices']}", "param_choice")
                norm_params[pname] = pvalue
            if slot is None or plugin is None:
                continue
            entry = {
                "slot": slot,
                "plugin": plugin,
                "bypass": bypass is True,
                "params": norm_params,
            }
            if preset_id:
                entry["preset_catalog_id"] = preset_id
            out.append(entry)
        out.sort(key=lambda e: e["slot"])
        return out

    def mix(self, value: Any, path: str) -> dict[str, Any] | None:
        if value is None:
            return None
        mix = self.obj(value, path, (), ("volume_db", "pan"))
        if mix is None:
            return None
        out = {}
        if "volume_db" in mix:
            v = self.number(mix["volume_db"], f"{path}.volume_db", -96, 6)
            if v is not None:
                out["volume_db"] = v
        if "pan" in mix:
            p = self.number(mix["pan"], f"{path}.pan", -64, 63, integer=True)
            if p is not None:
                out["pan"] = p
        return out


def _entry_summary(entry: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "id",
        "kind",
        "name",
        "path",
        "family",
        "articulation",
        "key_range",
        "instrument",
        "status",
        "missing",
    )
    summary = {k: entry.get(k) for k in keys if k in entry}
    samples = entry.get("samples")
    if isinstance(samples, list):
        summary["samples_total"] = len(samples)
        summary["samples_missing"] = [
            s.get("path") for s in samples if isinstance(s, dict) and s.get("exists") is False
        ]
    return summary


def validate_plan(
    data: Any,
    catalog: Any = None,
    *,
    base_dir: str | os.PathLike | None = None,
    check_files: bool = True,
    midi_reader: Callable[[str], bytes] | None = None,
) -> ValidationResult:
    """Prüft einen Plan und liefert Fehler/Warnungen (mit JSON-Pfad) plus Normalform.

    ``check_files``: path:-IDs auf dem Dateisystem prüfen (nur lesen).
    """
    validator = _Validator(catalog, Path(base_dir) if base_dir else None, check_files, midi_reader)
    normalized = validator.run(data)
    # Normalform auch bei Fehlern liefern, damit die Vorschau offene Punkte zeigen
    # kann; der Generator verlangt ``result.ok``.
    return ValidationResult(validator.issues, normalized)
