"""Kommandozeile: ``python -m kirabridge.logicgen <befehl>``."""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

from . import api, knowledge
from . import plan as plan_mod

EXIT_OK = 0
EXIT_INVALID = 1
EXIT_MISSING_PRESET = 2
EXIT_UNAVAILABLE = 3


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _load(path: str) -> tuple[Any, str | None]:
    try:
        return plan_mod.load_plan(path), None
    except (OSError, ValueError) as exc:
        return None, f"Plan nicht lesbar: {exc}"


def _issue_lines(result: dict[str, Any]) -> list[str]:
    lines = [f"FEHLER  {i['path']}: {i['message']}" for i in result.get("errors", [])]
    lines += [f"WARNUNG {i['path']}: {i['message']}" for i in result.get("warnings", [])]
    return lines


def _exit_for(result: dict[str, Any]) -> int:
    if result.get("ok"):
        return EXIT_OK
    if any(i.get("code") == "missing_preset" for i in result.get("errors", [])):
        return EXIT_MISSING_PRESET
    return EXIT_INVALID


# ---------------------------------------------------------------------------
# Befehle
# ---------------------------------------------------------------------------


def cmd_scan(args: argparse.Namespace) -> int:
    result = api.catalog_scan(extra_roots=args.extra_root, full=args.full)
    _print_json(result)
    return EXIT_UNAVAILABLE if "error" in result else EXIT_OK


def cmd_search(args: argparse.Namespace) -> int:
    result = api.catalog_search(args.text, kind=args.kind, family=args.family, limit=args.limit)
    if "error" in result:
        print(result["error"], file=sys.stderr)
        return EXIT_UNAVAILABLE
    if args.json:
        _print_json(result)
        return EXIT_OK
    for hit in result["results"]:
        if isinstance(hit, dict):
            print(
                f"{hit.get('id')}\t{hit.get('kind', '')}\t{hit.get('name', '')}\t"
                f"{hit.get('family') or ''}\t{hit.get('path', '')}"
            )
        else:
            print(hit)
    if not result["results"]:
        print("keine Treffer")
    return EXIT_OK


def cmd_export_catalog(args: argparse.Namespace) -> int:
    result = api.catalog_export(args.out)
    _print_json(result)
    return EXIT_UNAVAILABLE if "error" in result else EXIT_OK


def cmd_samples(args: argparse.Namespace) -> int:
    result = api.catalog_samples(args.catalog_id)
    if "error" in result or args.json:
        _print_json(result)
        return EXIT_MISSING_PRESET if "error" in result else EXIT_OK
    print(f"{result['id']}  ({result.get('name')})\n{result.get('path')}")
    for ref in result.get("preset_refs") or []:
        print(f"  verweist auf: {ref}")
    print(
        f"Samples: {result['samples_total']} gesamt, {result['present']} vorhanden, "
        f"{result['missing_count']} fehlend"
    )
    for sample in result["samples"]:
        state = {True: "ok     ", False: "FEHLT  "}.get(sample.get("exists"), "?      ")
        print(f"  {state}{sample.get('path')}")
    for item in result.get("other_missing") or []:
        print(f"  FEHLT  {item}")
    return EXIT_OK if not result["missing_count"] else EXIT_MISSING_PRESET


def cmd_knowledge(args: argparse.Namespace) -> int:
    try:
        if args.index:
            result = knowledge.build_index(include_user=args.user)
        else:
            result = knowledge.lookup(
                args.query or "",
                args.card or "",
                limit=args.limit,
                include_user=args.user,
                full=args.full,
            )
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INVALID
    _print_json(result)
    return EXIT_OK


def cmd_schema(_args: argparse.Namespace) -> int:
    _print_json(api.plan_schema())
    return EXIT_OK


def cmd_validate(args: argparse.Namespace) -> int:
    data, problem = _load(args.plan)
    if problem:
        print(problem, file=sys.stderr)
        return EXIT_INVALID
    result = api.validate_plan(data, base_dir=str(Path(args.plan).resolve().parent))
    if "error" in result:
        print(result["error"], file=sys.stderr)
        return EXIT_INVALID
    if args.json:
        _print_json(result)
    else:
        print(f"Katalog: {result['catalog']}")
        for line in _issue_lines(result):
            print(line)
        print("gültig" if result["ok"] else f"ungültig: {len(result['errors'])} Fehler")
    return _exit_for(result)


def cmd_preview(args: argparse.Namespace) -> int:
    data, problem = _load(args.plan)
    if problem:
        print(problem, file=sys.stderr)
        return EXIT_INVALID
    view = api.preview_plan(data, base_dir=str(Path(args.plan).resolve().parent))
    if "error" in view:
        print(view["error"], file=sys.stderr)
        return EXIT_INVALID
    if args.json:
        view = dict(view)
        view.pop("text", None)
        _print_json(view)
    else:
        print(f"Katalog: {view['catalog']}")
        print(view["text"])
    return _exit_for(view)


def cmd_generate(args: argparse.Namespace) -> int:
    data, problem = _load(args.plan)
    if problem:
        print(problem, file=sys.stderr)
        return EXIT_INVALID
    report = api.generate(
        data,
        args.out,
        seed=args.seed,
        dry_run=args.dry_run,
        base_dir=str(Path(args.plan).resolve().parent),
        smf_out=args.smf,
    )
    if args.report:
        target = Path(args.report)
        if target.exists():
            print(f"Bericht-Ziel existiert bereits: {target}", file=sys.stderr)
        else:
            with open(target, "x", encoding="utf-8") as handle:
                json.dump(report, handle, ensure_ascii=False, indent=2)
    if args.json:
        _print_json(report)
    else:
        if report.get("preview_text"):
            print(report["preview_text"])
            print()
        for line in _issue_lines(report):
            print(line)
        if report.get("ok"):
            if args.dry_run:
                print(f"Trockenlauf ok – {args.out} würde neu erzeugt (nichts geschrieben).")
            else:
                print(f"Geschrieben: {report['out']}")
                print(
                    f"  geschrieben: {len(report['written'])}, aus Vorlage: "
                    f"{len(report['from_template'])}, abgelehnt: {len(report['rejected'])}"
                )
            print(f"  in Logic geladen: {report['loaded_in_logic']}")
            print(f"  hörbar: {report['audible']}")
        else:
            print(f"ABBRUCH: {report.get('error')}", file=sys.stderr)
    if report.get("ok"):
        return EXIT_OK
    err = report.get("error", "")
    if err.startswith("Fehlende Presets") or any(
        i.get("code") == "missing_preset" for i in report.get("errors", [])
    ):
        return EXIT_MISSING_PRESET
    if "noch nicht verfügbar" in err:
        return EXIT_UNAVAILABLE
    return EXIT_INVALID


# ---------------------------------------------------------------------------
# Orchester-Zuordnung → Plan-Rumpf
# ---------------------------------------------------------------------------


def role_slug(text: str) -> str:
    text = (
        text.replace("ä", "ae")
        .replace("ö", "oe")
        .replace("ü", "ue")
        .replace("Ä", "ae")
        .replace("Ö", "oe")
        .replace("Ü", "ue")
        .replace("ß", "ss")
    )
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:64]


def _number(value: Any) -> float | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def orchestra_map_to_plan(
    mapping: dict[str, Any], *, tempo_bpm: float = 90, time_signature: tuple[int, int] = (4, 4)
) -> dict[str, Any]:
    """Setzt ``kira.logic.orchestra-patch-map`` v1 in einen Plan-Rumpf um.

    Es wird nichts ergänzt, was die Vorlage nicht sagt: Ohne Dateipfad bleibt
    ``catalog_id`` leer (Validierung meldet dann „Preset fehlt“), Noten bleiben leer.
    """
    if mapping.get("schema") != "kira.logic.orchestra-patch-map":
        raise ValueError("keine kira.logic.orchestra-patch-map-Datei")
    tracks = []
    for item in mapping.get("tracks", []):
        file_path = item.get("file")
        mix = item.get("mix") or {}
        comp = str(mix.get("compressor", ""))
        effects = []
        todo = []
        if comp and not comp.lower().startswith("aus"):
            params: dict[str, Any] = {}
            for src, dst in (
                ("ratio_start", "ratio"),
                ("attack_ms_start", "attack_ms"),
                ("release_ms_start", "release_ms"),
            ):
                if _number(mix.get(src)) is not None:
                    params[dst] = mix[src]
            if str(mix.get("auto_gain", "")).lower().startswith("aus"):
                params["auto_gain"] = "off"
            if "threshold" in mix:
                todo.append(f"Kompressor-Threshold offen: {mix['threshold']}")
            effects.append({"slot": 1, "plugin": "Logic:Compressor", "params": params})
        if not file_path:
            todo.append(
                "Preset-Pfad offen: in der Vorlage kein Dateipfad – exakte Katalog-ID nötig"
            )
        track = {
            "id": role_slug(item.get("role") or f"track-{item.get('track')}"),
            "name": item.get("role") or f"Spur {item.get('track')}",
            "role": item.get("role"),
            "instrument": {
                "catalog_id": f"{plan_mod.PATH_ID_PREFIX}{file_path}" if file_path else None,
                "expect_name": item.get("preset"),
            },
            "midi": {"channel": min(16, int(item.get("track", 1))), "regions": []},
            "effects": effects,
            "x_source": {
                "track": item.get("track"),
                "instrument": item.get("instrument"),
                "status": item.get("status"),
                "notes": item.get("notes"),
                "mix": mix,
            },
        }
        if todo:
            track["x_todo"] = todo
        tracks.append(track)
    return {
        "schema": plan_mod.PLAN_SCHEMA,
        "schema_version": plan_mod.PLAN_SCHEMA_VERSION,
        "source": {
            "orchestra_map": mapping.get("name"),
            "project_format": mapping.get("project_format"),
        },
        "project": {
            "name": mapping.get("name", "Orchester"),
            "tempo_bpm": tempo_bpm,
            "time_signature": list(time_signature),
        },
        "markers": [],
        "tracks": tracks,
    }


def cmd_orchestra_map(args: argparse.Namespace) -> int:
    try:
        with open(args.source, encoding="utf-8") as handle:
            mapping = json.load(handle)
        result = orchestra_map_to_plan(mapping, tempo_bpm=args.tempo)
    except (OSError, ValueError) as exc:
        print(f"Konvertierung fehlgeschlagen: {exc}", file=sys.stderr)
        return EXIT_INVALID
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        try:
            with open(args.out, "x", encoding="utf-8") as handle:
                handle.write(text + "\n")
        except FileExistsError:
            print(f"Ziel existiert bereits, wird nicht überschrieben: {args.out}", file=sys.stderr)
            return EXIT_INVALID
        print(f"Plan-Rumpf geschrieben: {args.out} ({len(result['tracks'])} Spuren)")
    else:
        print(text)
    return EXIT_OK


# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m kirabridge.logicgen",
        description="Logic-Pro-Projektgenerator: Katalog, Plan, Vorschau, Erzeugung.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("scan", help="Katalog bauen/aktualisieren (nur Änderungen)")
    p.add_argument("--extra-root", action="append", default=[], help="zusätzlicher Ordner")
    p.add_argument("--full", action="store_true", help="vollständig neu einlesen")
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("search", help="Katalog durchsuchen")
    p.add_argument("text")
    p.add_argument("--kind")
    p.add_argument("--family")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("export-catalog", help="Katalog als JSON exportieren (ohne Samples)")
    p.add_argument("out")
    p.set_defaults(func=cmd_export_catalog)

    p = sub.add_parser("samples", help="referenzierte Sample-Dateien eines Eintrags")
    p.add_argument("catalog_id")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_samples)

    p = sub.add_parser("knowledge", help="Logic-Skill, Klangkarten und Markdown-Suchindex")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--query", help="Klangziel oder Stichwörter suchen")
    mode.add_argument("--card", help="Karte über ihre stabile ID lesen")
    mode.add_argument("--index", action="store_true", help="JSON aus Markdown ableiten")
    mode.add_argument(
        "--full", action="store_true", help="vollständigen Skill und Katalogübersicht ausgeben"
    )
    p.add_argument("--user", action="store_true", help="lokale Nutzerkarten einbeziehen")
    p.add_argument("--limit", type=int, default=8)
    p.set_defaults(func=cmd_knowledge)

    p = sub.add_parser("schema", help="JSON-Schema des Planformats ausgeben")
    p.set_defaults(func=cmd_schema)

    for name, func, helptext in (
        ("validate", cmd_validate, "Plan prüfen"),
        ("preview", cmd_preview, "Vorschau auf einen Blick"),
    ):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("plan")
        p.add_argument("--json", action="store_true")
        p.set_defaults(func=func)

    p = sub.add_parser("generate", help="neue .logicx in einem Durchlauf erzeugen")
    p.add_argument("plan")
    p.add_argument("--out", required=True, help="neuer Zielpfad (.logicx, darf nicht existieren)")
    p.add_argument("--seed", help="Vorlage (.logicx, wird nur gelesen)")
    p.add_argument("--dry-run", action="store_true", help="nur prüfen, nichts schreiben")
    p.add_argument("--smf", help="zusätzlich Beleg-MIDI-Datei schreiben (neu)")
    p.add_argument("--report", help="Bericht als JSON speichern (neu)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_generate)

    p = sub.add_parser("orchestra-map", help="Kira-Orchester-Instrumente.json → Plan-Rumpf")
    p.add_argument("source")
    p.add_argument("--out", help="Zieldatei (neu); sonst Ausgabe auf stdout")
    p.add_argument("--tempo", type=float, default=90)
    p.set_defaults(func=cmd_orchestra_map)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
