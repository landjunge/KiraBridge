"""Reine Fassade für KiraBridge (MCP) und CLI.

Alle Funktionen geben JSON-serialisierbare ``dict``-Werte zurück; Fehler kommen
als ``{"error": "..."}`` statt als Ausnahme. Die Fassade trifft keine
Klangentscheidungen: Vorschläge bei fehlender ID sind reine Information.
Blockierende Arbeit (Katalog, Dateien) läuft synchron; ein async-Aufrufer nutzt
``asyncio.to_thread``.
"""

from __future__ import annotations

import dataclasses
import importlib
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from kirabridge.bridge_core.models import BridgeError

from . import plan as plan_mod
from . import preview as preview_mod
from . import smf as smf_mod

_CATALOG: Any = None
_CATALOG_LOCK = threading.Lock()
_REFRESH_LOCK = threading.Lock()
_REFRESH_THREAD: threading.Thread | None = None
_REFRESH_FAILED_AT = float("-inf")


class ModuleUnavailable(RuntimeError):
    pass


def _module(name: str) -> Any:
    try:
        return importlib.import_module(f"kirabridge.logicgen.{name}")
    except ModuleNotFoundError as exc:
        if exc.name and exc.name.endswith(f"logicgen.{name}"):
            raise ModuleUnavailable(
                f"noch nicht verfügbar (Modul kirabridge.logicgen.{name} fehlt)"
            ) from exc
        raise


def to_jsonable(value: Any) -> Any:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return to_jsonable(dataclasses.asdict(value))
    if isinstance(value, dict):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [to_jsonable(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    for attr in ("as_dict", "to_dict"):
        method = getattr(value, attr, None)
        if callable(method):
            return to_jsonable(method())
    if hasattr(value, "__dict__"):
        return to_jsonable({k: v for k, v in vars(value).items() if not k.startswith("_")})
    return str(value)


# ---------------------------------------------------------------------------
# Katalog
# ---------------------------------------------------------------------------


def get_catalog(
    *, refresh: bool = False, extra_roots: list[str] | None = None, full: bool = False
) -> Any:
    """Lädt den Katalog über das Katalogmodul (Vertrag: ``build_catalog``)."""
    global _CATALOG
    with _CATALOG_LOCK:
        if _CATALOG is not None and not refresh and not extra_roots and not full:
            needs_refresh = getattr(_CATALOG, "needs_refresh", None)
            if not callable(needs_refresh) or not needs_refresh():
                return _CATALOG
        module = _module("catalog")
        loader = getattr(module, "load_catalog", None)
        if callable(loader) and not refresh and not extra_roots and not full:
            catalog = loader()
        else:
            kwargs: dict[str, Any] = {}
            if extra_roots:
                kwargs["extra_roots"] = [str(p) for p in extra_roots]
            if full:
                kwargs["full"] = True
            catalog = module.build_catalog(**kwargs)
        _CATALOG = catalog
        return catalog


def set_catalog(catalog: Any) -> None:
    """Für Tests und eingebettete Aufrufer: festen Katalog setzen (``None`` = zurücksetzen)."""
    global _CATALOG
    _CATALOG = catalog


def _catalog_or_none() -> tuple[Any, str | None]:
    try:
        return get_catalog(), None
    except ModuleUnavailable as exc:
        return None, f"Katalog {exc}"
    except Exception as exc:  # Katalogfehler melden, nicht verschlucken
        return None, f"Katalog konnte nicht geladen werden: {exc}"


def catalog_scan(extra_roots: list[str] | None = None, full: bool = False) -> dict[str, Any]:
    try:
        catalog = get_catalog(refresh=True, extra_roots=extra_roots, full=full)
    except ModuleUnavailable as exc:
        return {"error": f"Katalog {exc}"}
    except Exception as exc:
        return {"error": f"Scan fehlgeschlagen: {exc}"}
    summary = getattr(catalog, "summary", None)
    return {"ok": True, "summary": to_jsonable(summary() if callable(summary) else summary)}


def _refresh_worker() -> None:
    global _REFRESH_FAILED_AT
    catalog, _problem = _catalog_or_none()
    if catalog is None:
        _REFRESH_FAILED_AT = time.monotonic()


def _request_refresh() -> tuple[Any, str]:
    """Never make a remote request wait for the full initial filesystem walk."""
    global _REFRESH_THREAD
    current = _CATALOG
    needs_refresh = getattr(current, "needs_refresh", None)
    if current is not None and (not callable(needs_refresh) or not needs_refresh()):
        return current, "ready"
    with _REFRESH_LOCK:
        if _REFRESH_THREAD is not None and _REFRESH_THREAD.is_alive():
            return current, "indexing"
        if time.monotonic() - _REFRESH_FAILED_AT < 30:
            return current, "failed"
        _REFRESH_THREAD = threading.Thread(
            target=_refresh_worker, name="logic-library-refresh", daemon=True
        )
        _REFRESH_THREAD.start()
        return current, "indexing"


def _live_status(state: str) -> tuple[dict[str, Any], dict[str, Any]]:
    catalog = _module("catalog")
    logic = catalog.plugins_mod.logic_version()
    factory = catalog._factory_profile(logic.get("version"))
    status = {
        "logic": logic,
        "factory": {k: v for k, v in factory.items() if k != "entries"},
        "last_scan": None,
        "refresh_interval_seconds": catalog.REFRESH_INTERVAL,
        "state": state,
        "stale": True,
    }
    return status, factory


def _remote_catalog():
    catalog, state = _request_refresh()
    if catalog is None:
        sync, factory = _live_status(state)
    else:
        sync = catalog.sync_status(restricted=True)
        if state == "ready":
            factory = catalog.factory
        else:
            live, factory = _live_status(state)
            sync.update(logic=live["logic"], factory=live["factory"], stale=True)
        sync["state"] = state
    return catalog, sync, factory


def _preview_packs():
    catalog = _module("catalog")
    return catalog.packs.fast_packs(catalog.LIBRARY_BUNDLE, catalog.plugins_mod.LOGIC_APP)


def catalog_search(
    query: str,
    kind: str | None = None,
    family: str | None = None,
    limit: int = 20,
    *,
    visible: Callable[[str], bool] | None = None,
    nonblocking: bool = False,
) -> dict[str, Any]:
    if nonblocking:
        catalog, sync, factory = _remote_catalog()
        if kind == "stock":
            matches = _module("catalog").stock_entries(factory, query, family)
            return {
                "query": query,
                "kind": kind,
                "family": family,
                "results": matches[:limit],
                "sync": sync,
            }
        if catalog is None:
            results = (
                _preview_packs().search(query, family, limit, visible=visible)
                if kind == "sound_pack"
                else []
            )
            return {
                "query": query,
                "kind": kind,
                "family": family,
                "results": results,
                "sync": sync,
            }
    else:
        catalog, problem = _catalog_or_none()
        if catalog is None:
            return {"error": problem}
        sync = None
    try:
        kwargs = {"visible": visible} if visible else {}
        hits = catalog.search(query, kind=kind, family=family, limit=limit, **kwargs)
    except Exception as exc:
        return {
            "error": "Katalogsuche fehlgeschlagen"
            if visible is not None
            else f"Suche fehlgeschlagen: {exc}"
        }
    result = {"query": query, "kind": kind, "family": family, "results": to_jsonable(hits or [])}
    if sync is not None:
        result["sync"] = sync
    elif callable(status := getattr(catalog, "sync_status", None)):
        result["sync"] = status() if visible is None else status(restricted=True)
    return result


def catalog_status(*, restricted: bool = False, nonblocking: bool = False) -> dict[str, Any]:
    if nonblocking:
        return _remote_catalog()[1]
    catalog, problem = _catalog_or_none()
    return {"error": problem} if catalog is None else catalog.sync_status(restricted=restricted)


def catalog_get(
    catalog_id: str,
    *,
    visible: Callable[[str], bool] | None = None,
    nonblocking: bool = False,
    alternatives: bool = False,
    limit: int = 10,
) -> dict[str, Any]:
    sync = None
    if nonblocking:
        catalog, sync, factory = _remote_catalog()
        if catalog_id.startswith("stock:"):
            entry = next(
                (e for e in _module("catalog").stock_entries(factory) if e["id"] == catalog_id),
                None,
            )
            return (
                {"entry": entry, "sync": sync}
                if entry
                else {"error": "Katalog-ID nicht verfügbar", "sync": sync}
            )
        if catalog is None:
            if catalog_id.startswith("sound_pack:"):
                finder = _preview_packs()
                if pack := finder.entry(catalog_id, detailed=True, visible=visible):
                    result = {"entry": pack, "sync": sync}
                    if alternatives:
                        hits = finder.alternatives(pack, max(1, min(20, limit)), visible=visible)
                        result.update(
                            alternatives=hits,
                            applied=False,
                            match_evidence="same_apple_catalog_category" if hits else None,
                        )
                    return result
            return {"error": "Lokaler Katalog noch nicht verfügbar", "sync": sync}
    else:
        catalog, problem = _catalog_or_none()
        if catalog is None:
            return {"error": problem}
    entry = (
        catalog.sound_packs.entry(catalog_id, detailed=True, visible=visible)
        if catalog_id.startswith("sound_pack:")
        else plan_mod._catalog_lookup(catalog, catalog_id)
    )
    if entry is None:
        if visible is not None:
            return {"error": "Katalog-ID nicht verfügbar"}
        return {
            "error": plan_mod.missing_preset_message(
                catalog_id, plan_mod._suggestions(catalog, catalog_id)
            ),
            "suggestions": plan_mod._suggestions(catalog, catalog_id),
        }
    if visible is not None:
        if not catalog.visible(entry, visible):
            return {"error": "Katalog-ID nicht verfügbar"}
        entry = catalog.scrub_details(entry, visible)
    result = {"entry": to_jsonable(entry), **({"sync": sync} if sync else {})}
    if alternatives:
        result.update(catalog.alternatives(entry, max(1, min(20, limit)), visible))
    return result


def catalog_samples(
    catalog_id: str, *, visible: Callable[[str], bool] | None = None, nonblocking: bool = False
) -> dict[str, Any]:
    """Tatsächlich referenzierte Sample-Dateien inkl. fehlender."""
    got = catalog_get(catalog_id, visible=visible, nonblocking=nonblocking)
    if "error" in got:
        return got
    entry = got["entry"]
    samples = entry.get("samples") or []
    present = [s for s in samples if s.get("exists") is True]
    missing = [s for s in samples if s.get("exists") is False]
    unknown = [s for s in samples if s.get("exists") not in (True, False)]
    return {
        "id": entry.get("id", catalog_id),
        "name": entry.get("name"),
        "path": entry.get("path"),
        "preset_refs": entry.get("preset_refs", []),
        "samples_total": len(samples),
        "present": len(present),
        "missing_count": len(missing),
        "samples": samples,
        "missing": [s.get("path") for s in missing],
        "unknown": [s.get("path") for s in unknown],
        "other_missing": entry.get("missing", []),
    }


def catalog_export(out: str) -> dict[str, Any]:
    target = Path(out)
    if target.exists():
        return {"error": f"Ziel existiert bereits, wird nicht überschrieben: {target}"}
    catalog, problem = _catalog_or_none()
    if catalog is None:
        return {"error": problem}
    exporter = getattr(catalog, "export_json", None) or getattr(catalog, "export", None)
    try:
        if callable(exporter):
            exporter(target)
        else:
            import json

            with open(target, "x", encoding="utf-8") as handle:
                json.dump(
                    to_jsonable(getattr(catalog, "entries", catalog)),
                    handle,
                    ensure_ascii=False,
                    indent=2,
                )
    except Exception as exc:
        return {"error": f"Export fehlgeschlagen: {exc}"}
    return {"ok": True, "out": str(target)}


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------


def plan_schema() -> dict[str, Any]:
    try:
        return plan_mod.plan_schema()
    except OSError as exc:
        return {"error": f"Schema nicht lesbar: {exc}"}


def _validate(
    plan: Any, base_dir: str | None = None, *, midi_reader: Callable[[str], bytes] | None = None
) -> tuple[plan_mod.ValidationResult, Any, str | None]:
    catalog, problem = _catalog_or_none()
    result = plan_mod.validate_plan(
        plan, catalog, base_dir=base_dir, check_files=midi_reader is None, midi_reader=midi_reader
    )
    return result, catalog, problem


def validate_plan(plan: Any, base_dir: str | None = None) -> dict[str, Any]:
    try:
        result, _catalog, problem = _validate(plan, base_dir)
    except Exception as exc:
        return {"error": f"Validierung abgebrochen: {exc}"}
    out = result.as_dict()
    out.pop("normalized", None)
    out["catalog"] = "geladen" if problem is None else problem
    return out


def preview_plan(
    plan: Any, base_dir: str | None = None, *, midi_reader: Callable[[str], bytes] | None = None
) -> dict[str, Any]:
    try:
        result, catalog, problem = _validate(plan, base_dir, midi_reader=midi_reader)
        view = preview_mod.build_preview(result, catalog)
    except BridgeError:
        raise
    except Exception as exc:
        return {"error": f"Vorschau abgebrochen: {exc}"}
    view["catalog"] = "geladen" if problem is None else problem
    view["text"] = preview_mod.render_text(view)
    return view


def generate(
    plan: Any,
    out: str,
    seed: str | None = None,
    dry_run: bool = False,
    base_dir: str | None = None,
    smf_out: str | None = None,
    *,
    midi_reader: Callable[[str], bytes] | None = None,
) -> dict[str, Any]:
    """Ein Durchlauf: validieren → auflösen → Vorschau → Writer → Bericht.

    Bericht trennt ``requested`` (Plan) / ``written`` (in Datei geschrieben) /
    ``loaded_in_logic`` und ``audible`` (nur nach externer Bestätigung, hier nie).
    """
    target = Path(out)
    report: dict[str, Any] = {
        "out": str(target),
        "seed": seed,
        "dry_run": dry_run,
        "requested": [],
        "written": [],
        "from_template": [],
        "rejected": [],
        "loaded_in_logic": "unbestätigt – nur nach Rücklesen in Logic",
        "audible": "unbestätigt – nur nach Abhören",
        "ok": False,
    }
    if target.suffix != ".logicx":
        report["error"] = "Ziel muss auf .logicx enden"
        return report
    if target.exists():
        report["error"] = f"Ziel existiert bereits, wird nicht überschrieben: {target}"
        return report
    if seed is not None and not Path(seed).exists():
        report["error"] = f"Vorlage nicht gefunden: {seed}"
        return report
    if smf_out is not None and Path(smf_out).exists():
        report["error"] = f"SMF-Ziel existiert bereits: {smf_out}"
        return report
    try:
        result, catalog, problem = _validate(plan, base_dir, midi_reader=midi_reader)
        view = preview_mod.build_preview(result, catalog)
    except BridgeError:
        raise
    except Exception as exc:
        report["error"] = f"Validierung abgebrochen: {exc}"
        return report
    report["catalog"] = "geladen" if problem is None else problem
    report["preview"] = view
    report["preview_text"] = preview_mod.render_text(view)
    report["requested"] = preview_mod.requested_items(result.normalized)
    report["errors"] = [i.as_dict() for i in result.errors]
    report["warnings"] = [i.as_dict() for i in result.warnings]
    if not result.ok:
        missing = [i.message for i in result.errors if i.code == "missing_preset"]
        report["error"] = (
            ("Fehlende Presets: " + " | ".join(missing)) if missing else "Plan ungültig"
        )
        return report
    if catalog is None and not dry_run:
        report["error"] = f"{problem}; ohne Katalog keine aufgelösten Klänge – Abbruch"
        return report
    if dry_run:
        report["ok"] = True
        report["note"] = "Trockenlauf: nichts geschrieben"
        return report
    try:
        writer = _module("writer")
    except ModuleUnavailable as exc:
        report["error"] = f"Writer {exc}"
        return report
    payload = dict(result.normalized)
    payload["source_plan"] = plan
    try:
        written = writer.generate_project(
            payload, Path(seed) if seed else None, target, catalog=catalog, strict=True
        )
    except Exception as exc:
        report["error"] = f"Writer fehlgeschlagen: {type(exc).__name__}: {exc}"
        return report
    data = to_jsonable(written)
    if not isinstance(data, dict):
        data = {"raw": data}
    report["written"] = data.get("applied", [])
    report["from_template"] = data.get("from_template", [])
    report["rejected"] = data.get("rejected", [])
    report["writer_report"] = data
    report["ok"] = target.exists() and not report["rejected"]
    if report["rejected"]:
        report["error"] = f"{len(report['rejected'])} Anforderung(en) nicht geschrieben"
    elif not target.exists():
        report["error"] = "Writer meldete Erfolg, aber Zieldatei fehlt"
    elif smf_out:
        smf_mod.write_smf(result.normalized, smf_out)
        report["smf"] = smf_out
    return report


def generate_from_file(plan_path: str, out: str, **kwargs: Any) -> dict[str, Any]:
    try:
        data = plan_mod.load_plan(plan_path)
    except (OSError, ValueError) as exc:
        return {"error": f"Plan nicht lesbar: {exc}"}
    kwargs.setdefault("base_dir", os.path.dirname(os.path.abspath(plan_path)))
    return generate(data, out, **kwargs)
