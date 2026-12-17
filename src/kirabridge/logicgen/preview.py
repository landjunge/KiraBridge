"""Vorschau auf einen Blick: Spur → Klang → Spielweise → Effekte → offene Abhängigkeiten."""

from __future__ import annotations

import importlib
from typing import Any

from .plan import ValidationResult, pitch_name

STATUS_KEYS = ("found", "resolved", "loaded_in_logic", "audible_verified")
STATUS_LABELS = {
    "found": "gefunden",
    "resolved": "aufgelöst",
    "loaded_in_logic": "in Logic geladen",
    "audible_verified": "hörbar geprüft",
}


def param_mapping(plugin: str) -> dict[str, Any] | None:
    """Vom Writer belegte Parameter-Zuordnung (Name → ID/Info) oder ``None``.

    Vertrag (optional): ``writer.known_effect_params(plugin) -> dict | None``.
    """
    try:
        writer = importlib.import_module("kirabridge.logicgen.writer")
    except ModuleNotFoundError:
        return None
    func = getattr(writer, "known_effect_params", None)
    if not callable(func):
        return None
    try:
        return func(plugin)
    except Exception:
        return None


def requested_items(normalized: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Was der Plan verlangt – Grundlage für den Abgleich requested/written."""
    if not normalized:
        return []
    items: list[dict[str, Any]] = [
        {
            "kind": "project",
            "name": normalized["project"]["name"],
            "tempo_bpm": normalized["project"]["tempo_bpm"],
            "time_signature": normalized["project"]["time_signature"],
        },
    ]
    items += [
        {"kind": "marker", "tick": m["tick"], "name": m["name"]} for m in normalized["markers"]
    ]
    items += [
        {"kind": "tempo", "tick": t["tick"], "bpm": t["bpm"]}
        for t in normalized["tempo_changes"][1:]
    ]
    for track in normalized["tracks"]:
        items.append(
            {
                "kind": "instrument",
                "track": track["id"],
                "catalog_id": track["instrument"]["catalog_id"],
            }
        )
        items.append({"kind": "notes", "track": track["id"], "count": len(track["notes"])})
        for fx in track["effects"]:
            items.append(
                {
                    "kind": "effect",
                    "track": track["id"],
                    "slot": fx["slot"],
                    "plugin": fx["plugin"],
                    "bypass": fx["bypass"],
                    "params": fx["params"],
                }
            )
        if track.get("mix"):
            items.append({"kind": "mix", "track": track["id"], **track["mix"]})
    return items


def build_preview(result: ValidationResult, catalog: Any = None) -> dict[str, Any]:
    normalized = result.normalized or {}
    issues_by_track: dict[int, list[dict[str, str]]] = {}
    global_issues = []
    for issue in result.issues:
        if issue.path.startswith("$.tracks["):
            idx = int(issue.path[len("$.tracks[") :].split("]", 1)[0])
            issues_by_track.setdefault(idx, []).append(issue.as_dict())
        else:
            global_issues.append(issue.as_dict())
    present = {t.get("plan_index", i) for i, t in enumerate(normalized.get("tracks", []))}
    for idx in sorted(set(issues_by_track) - present):
        global_issues.extend(issues_by_track[idx])
    project = normalized.get("project", {})
    note_names = project.get("note_names", "scientific")
    rows = []
    for index, track in enumerate(normalized.get("tracks", [])):
        entry = track.get("catalog_entry") or {}
        notes = track["notes"]
        velocities = [n["velocity"] for n in notes]
        pitches = [n["pitch"] for n in notes]
        open_items: list[str] = []
        status = entry.get("status") or {}
        if not entry:
            open_items.append("Katalogeintrag nicht aufgelöst")
        open_items.extend(f"Plan-Hinweis: {t}" for t in track.get("todo", []))
        for missing in entry.get("samples_missing", []) or []:
            open_items.append(f"Sample fehlt: {missing}")
        for missing in entry.get("missing", []) or []:
            open_items.append(f"fehlt: {missing}")
        if track.get("mix"):
            open_items.append("Pegel und Panorama stammen aus der Vorlage")
        effects = []
        for fx in track["effects"]:
            mapping = param_mapping(fx["plugin"])
            unmapped = [p for p in fx["params"] if mapping is None or p not in mapping]
            if unmapped:
                why = "Writer-Zuordnung unbekannt" if mapping is None else "nicht belegt"
                open_items.append(
                    f"Slot {fx['slot']} {fx['plugin']}: Parameter {why}: " + ", ".join(unmapped)
                )
            if fx["bypass"] or fx.get("preset_catalog_id"):
                open_items.append(
                    f"Slot {fx['slot']} {fx['plugin']}: Bypass/Preset nicht schreibbar"
                )
            effects.append(
                {
                    "slot": fx["slot"],
                    "plugin": fx["plugin"],
                    "bypass": fx["bypass"],
                    "preset_catalog_id": fx.get("preset_catalog_id"),
                    "params": fx["params"],
                    "unmapped_params": unmapped,
                }
            )
        for issue in issues_by_track.get(track.get("plan_index", index), []):
            if issue["level"] in ("error", "warning"):
                open_items.append(f"{issue['level']}: {issue['message']} ({issue['path']})")
        rows.append(
            {
                "track": track["id"],
                "name": track["name"],
                "role": track["role"],
                "sound": {
                    "catalog_id": track["instrument"]["catalog_id"],
                    "name": entry.get("name"),
                    "path": entry.get("path") or track["instrument"].get("path"),
                    "kind": entry.get("kind"),
                    "instrument": entry.get("instrument"),
                },
                "playing": {
                    "articulation": track.get("articulation") or entry.get("articulation"),
                    "key_range": entry.get("key_range"),
                    "note_count": len(notes),
                    "pitch_min": min(pitches) if pitches else None,
                    "pitch_max": max(pitches) if pitches else None,
                    "pitch_span": (
                        f"{pitch_name(min(pitches), note_names=note_names)}–"
                        f"{pitch_name(max(pitches), note_names=note_names)}"
                        if pitches
                        else None
                    ),
                    "velocity_min": min(velocities) if velocities else None,
                    "velocity_max": max(velocities) if velocities else None,
                    "midi_channel": track["midi_channel"],
                },
                "effects": effects,
                "mix": track.get("mix"),
                "status": {k: status.get(k) for k in STATUS_KEYS},
                "open": open_items,
            }
        )
    return {
        "ok": result.ok,
        "project": project,
        "markers": normalized.get("markers", []),
        "tempo_changes": normalized.get("tempo_changes", []),
        "tracks": rows,
        "errors": [i.as_dict() for i in result.errors],
        "warnings": [i.as_dict() for i in result.warnings],
        "global_issues": global_issues,
    }


def _fmt_value(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _status_text(status: dict[str, Any]) -> str:
    parts = []
    for key in STATUS_KEYS:
        value = status.get(key)
        mark = "ja" if value is True else "nein" if value is False else "?"
        parts.append(f"{STATUS_LABELS[key]}={mark}")
    return ", ".join(parts)


def render_text(view: dict[str, Any]) -> str:
    project = view.get("project") or {}
    lines = []
    if project:
        ts = project.get("time_signature", ["?", "?"])
        lines.append(
            f"Projekt: {project.get('name')} | {_fmt_value(project.get('tempo_bpm'))} BPM | "
            f"{ts[0]}/{ts[1]} | {project.get('length_bars')} Takte"
        )
    if view.get("markers"):
        lines.append(
            "Marker: "
            + ", ".join(f"{m['name']}@{m['bar']}.{_fmt_value(m['beat'])}" for m in view["markers"])
        )
    if len(view.get("tempo_changes", [])) > 1:
        lines.append(
            "Tempo: " + ", ".join(f"{t['bpm']}@{t['tick']}" for t in view["tempo_changes"])
        )
    lines.append("")
    for row in view.get("tracks", []):
        sound = row["sound"]
        play = row["playing"]
        lines.append(f"[{row['track']}] {row['name']}")
        lines.append(
            f"  Klang:     {sound['catalog_id']}"
            + (f"  ({sound['name']})" if sound.get("name") else "")
        )
        if sound.get("path"):
            lines.append(f"             {sound['path']}")
        kr = play.get("key_range")
        range_text = f"{kr[0]}–{kr[1]}" if kr else "unbekannt"
        lines.append(
            f"  Spielweise: {play.get('articulation') or '-'} | Bereich {range_text}"
            f" | {play['note_count']} Noten {play.get('pitch_span') or ''} | "
            f"Velocity {play.get('velocity_min')}–{play.get('velocity_max')}"
        )
        if row["effects"]:
            for fx in row["effects"]:
                params = ", ".join(f"{k}={_fmt_value(v)}" for k, v in fx["params"].items())
                lines.append(
                    f"  Effekt {fx['slot']}: {fx['plugin']}"
                    + (" [Bypass]" if fx["bypass"] else "")
                    + (f" ({params})" if params else "")
                )
        else:
            lines.append("  Effekte:   keine")
        if row.get("mix"):
            lines.append(
                "  Mix:       " + ", ".join(f"{k}={_fmt_value(v)}" for k, v in row["mix"].items())
            )
        lines.append(f"  Status:    {_status_text(row['status'])}")
        if row["open"]:
            lines.append("  Offen:")
            lines.extend(f"    - {item}" for item in row["open"])
        lines.append("")
    for issue in view.get("global_issues", []):
        if issue["level"] != "info":
            lines.append(f"{issue['level']}: {issue['path']}: {issue['message']}")
    lines.append(
        "Ergebnis: "
        + (
            "Plan gültig · Vorlage beim Erzeugen prüfen"
            if view.get("ok")
            else f"{len(view.get('errors', []))} Fehler – nicht generierbar"
        )
    )
    return "\n".join(lines)
