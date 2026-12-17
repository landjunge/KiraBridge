"""Bedienkatalog der eingebauten Logic-Pro-12.2-Plug-ins (nur Fakten, keine Klangwahl).

Daten: ``data/plugins/index.json`` und je Plug-in ``<slug>.json``, erzeugt von
``scripts/logicgen_build_plugin_controls.py`` aus den installierten
App-Ressourcen plus ``curated.json`` (Kategorien, Handbuch-URLs, eigene
Kurzbeschreibungen).

Statusmodell je Bedienelement (siehe docs/logicgen/PLUGINS.md):

* ``documented`` – im Apple-Handbuch beschrieben (URL), ``nicht abgeglichen``
  heißt: Handbuch vorhanden, Regler nicht einzeln zugeordnet.
* ``installed`` – in den App-Ressourcen belegt (CSParameterOrder, QuickHelp, .pst).
* ``kirabridge`` – ``readable``/``settable``/``confirmable`` mit ``ja``, ``nein``
  oder ``unbekannt – live zu prüfen``. ``ja`` nur mit Live-Beleg.
* ``status`` – ``ok`` (benannt und belegt), ``unverified`` (Name/Bedeutung
  unsicher), ``missing`` (dokumentiert, aber ohne Parameter-ID), ``display``
  (reine Anzeige).

Alle Funktionen liefern JSON-serialisierbare ``dict``-Werte; Fehler kommen als
``{"error": ...}``. Antworten bleiben unter ~20 KB (seitenweise).
"""

from __future__ import annotations

import functools
import json
import math
import plistlib
import re
import threading
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent / "data" / "plugins"
APP = Path("/Applications/Logic Pro.app")
UNKNOWN = "unbekannt – live zu prüfen"
KINDS = ("instrument", "midi_fx", "audio_fx")
MAX_BYTES = 20_000
HARD_BASIS = ("dokumentiert", "logisch")  # Bereichsverletzung = Fehler
_LOCK = threading.Lock()
_CACHE: dict[str, Any] = {}


# --------------------------------------------------------------------------
# Laden
# --------------------------------------------------------------------------


def _load(name: str) -> Any:
    with _LOCK:
        if name not in _CACHE:
            _CACHE[name] = json.loads((DATA_DIR / name).read_text(encoding="utf-8"))
        return _CACHE[name]


def _index() -> dict:
    return _load("index.json")


def documented_plugin_names() -> set[str]:
    """Names recognized by the format reader without a running Logic installation."""
    return {entry["name_en"] for entry in _index()["plugins"]}


def reload() -> None:
    """Cache leeren (nach Neuerzeugung der Daten)."""
    with _LOCK:
        _CACHE.clear()
    _help_table.cache_clear()


def _fold(text: Any) -> str:
    return re.sub(r"[^a-z0-9äöüß]+", "", str(text).casefold())


def resolve_plugin_id(plugin: str) -> str | None:
    """``logic:compressor``, ``Logic:Compressor``, ``Compressor`` oder DE-Name → plugin_id."""
    if not isinstance(plugin, str) or not plugin.strip():
        return None
    rows = _index()["plugins"]
    text = plugin.strip()
    if ":" in text:
        vendor, _, rest = text.partition(":")
        if vendor.strip().casefold() != "logic":
            return None
        text = rest
    want = _fold(text)
    for row in rows:
        if want in (
            _fold(row["plugin_id"].split(":", 1)[1]),
            _fold(row["name_en"]),
            _fold(row["name_de"]),
        ):
            return row["plugin_id"]
    return None


def _plugin(plugin_id: str) -> dict | None:
    pid = resolve_plugin_id(plugin_id)
    if pid is None:
        return None
    row = next(r for r in _index()["plugins"] if r["plugin_id"] == pid)
    return _load(row["file"])


def _full_control(plugin: dict, ctrl: dict) -> dict:
    out = dict(plugin.get("control_defaults", {}))
    out.update(ctrl)
    return out


def _resolve_control(plugin: dict, name: Any) -> tuple[dict | None, list[str]]:
    """Schlüssel, EN/DE-Name, CS-Name, ``param:<n>`` oder Zahl → Bedienelement."""
    controls = plugin["controls"]
    if isinstance(name, bool):
        return None, []
    if isinstance(name, int) or (
        isinstance(name, str) and re.fullmatch(r"(param:)?\d+", name.strip())
    ):
        number = int(str(name).strip().removeprefix("param:"))
        hits = [c for c in controls if c.get("param_id") == number]
        return (hits[0] if hits else None), []
    if not isinstance(name, str):
        return None, []
    want = _fold(name)
    hits = [c for c in controls if _fold(c["key"]) == want]
    if len(hits) == 1:
        return hits[0], []
    hits = [
        c
        for c in controls
        if any(c.get(f) and _fold(c[f]) == want for f in ("name_en", "name_de", "cs_name"))
    ]
    if len(hits) == 1:
        return hits[0], []
    if len(hits) > 1:  # mehrdeutig, z. B. "Gain" beim Compressor
        return None, [c["key"] for c in hits]
    # Präfix ohne Einheitensuffix, z. B. "threshold" → "threshold_db"
    hits = [c for c in controls if _fold(c["key"]).startswith(want) and want]
    if len(hits) == 1:
        return hits[0], []
    return None, [c["key"] for c in hits][:8]


def _summary(ctrl: dict, plugin: dict) -> dict:
    full = _full_control(plugin, ctrl)
    row = {
        "key": full["key"],
        "param_id": full.get("param_id"),
        "name_en": full.get("name_en"),
        "type": full.get("type"),
        "status": full.get("status"),
    }
    for field in ("name_de", "unit"):
        if full.get(field) and full.get(field) != row.get("name_en"):
            row[field] = full[field]
    if full.get("choices"):
        row["choices"] = [o["label"] for o in full["choices"].get("options", [])]
    if full.get("default") is not None:
        row["default"] = full["default"].get("value")
    kb = full.get("kirabridge", {})
    row["kirabridge"] = "".join(
        "j" if kb.get(k) == "ja" else "n" if kb.get(k) == "nein" else "?"
        for k in ("readable", "settable", "confirmable")
    )
    return row


def _fits(payload: dict) -> bool:
    return len(json.dumps(payload, ensure_ascii=False)) <= MAX_BYTES


# --------------------------------------------------------------------------
# Öffentliche API
# --------------------------------------------------------------------------


def list_plugins(
    kind: str | None = None, query: str = "", offset: int = 0, limit: int = 50
) -> dict[str, Any]:
    """Plug-ins filtern/suchen. ``query`` durchsucht Namen, Kategorie, Menüpfad und Reglernamen."""
    if kind is not None and kind not in KINDS:
        return {"error": f"kind muss eines von {list(KINDS)} sein"}
    if not isinstance(offset, int) or offset < 0 or not isinstance(limit, int) or limit < 1:
        return {"error": "offset ≥ 0 und limit ≥ 1 erwartet"}
    limit = min(limit, 100)
    want = _fold(query or "")
    rows = []
    for row in _index()["plugins"]:
        if kind and row["kind"] != kind:
            continue
        hit = {
            k: row[k]
            for k in (
                "plugin_id",
                "name_en",
                "name_de",
                "kind",
                "category_en",
                "menu_path_en",
                "standalone",
                "legacy",
                "depth",
                "controls",
                "controls_ok",
                "presets_factory",
            )
        }
        if want:
            haystack = _fold(
                " ".join(
                    str(row.get(k) or "")
                    for k in ("plugin_id", "name_en", "name_de", "category_en", "menu_path_en")
                )
            )
            if want not in haystack:
                plugin = _load(row["file"])
                matched = [
                    c["key"]
                    for c in plugin["controls"]
                    if want
                    in _fold(" ".join(str(c.get(k) or "") for k in ("key", "name_en", "name_de")))
                ]
                if not matched:
                    continue
                hit["matched_controls"] = matched[:5]
        rows.append(hit)
    page = rows[offset : offset + limit]
    result = {
        "total": len(rows),
        "offset": offset,
        "limit": limit,
        "next_offset": offset + limit if offset + limit < len(rows) else None,
        "logic_version": _index()["meta"]["logic_version"],
        "plugins": page,
    }
    while not _fits(result) and len(result["plugins"]) > 1:
        result["plugins"] = result["plugins"][: len(result["plugins"]) // 2]
        result["next_offset"] = offset + len(result["plugins"])
    return result


def get_plugin(plugin_id: str, offset: int = 0, limit: int = 60) -> dict[str, Any]:
    """Kopfdaten und eine Seite Bedienelemente (Kurzform; Details mit ``get_control``)."""
    plugin = _plugin(plugin_id)
    if plugin is None:
        return {"error": f"Plug-in {plugin_id!r} unbekannt", "hint": "list_plugins(query=...)"}
    if not isinstance(offset, int) or offset < 0 or not isinstance(limit, int) or limit < 1:
        return {"error": "offset ≥ 0 und limit ≥ 1 erwartet"}
    head = {k: v for k, v in plugin.items() if k not in ("controls", "control_defaults")}
    controls = plugin["controls"]
    status_counts: dict[str, int] = {}
    for c in controls:
        status_counts[c.get("status", "?")] = status_counts.get(c.get("status", "?"), 0) + 1
    page = [_summary(c, plugin) for c in controls[offset : offset + min(limit, 200)]]
    result = {
        **head,
        "control_defaults": plugin.get("control_defaults"),
        "controls_total": len(controls),
        "controls_status": status_counts,
        "offset": offset,
        "next_offset": offset + len(page) if offset + len(page) < len(controls) else None,
        "kirabridge_legend": "Reihenfolge lesen/setzen/bestätigen: j=ja, n=nein, ?=" + UNKNOWN,
        "controls": page,
    }
    while not _fits(result) and len(result["controls"]) > 1:
        result["controls"] = result["controls"][: len(result["controls"]) // 2]
        result["next_offset"] = offset + len(result["controls"])
    return result


@functools.lru_cache(maxsize=1)
def _help_table() -> dict[str, dict[str, str]]:
    table: dict[str, dict[str, str]] = {}
    for lang in ("de", "en"):
        path = APP / f"Contents/Resources/{lang}.lproj/QuickHelp.plist"
        try:
            data = plistlib.loads(path.read_bytes())
        except (OSError, plistlib.InvalidFileException, ValueError):
            continue
        for key, value in data.items():
            loc = value.get("_LOCALIZABLE_", value) if isinstance(value, dict) else {}
            if isinstance(loc, dict) and isinstance(loc.get("Text"), str):
                table.setdefault(key, {})[lang] = loc["Text"]
    return table


def get_control(plugin_id: str, control: Any, include_help: bool = True) -> dict[str, Any]:
    """Volle Angaben zu einem Bedienelement.

    ``include_help`` liest den Apple-QuickHelp-Text zur Laufzeit aus der
    installierten App (wird nicht im Repository gespeichert).
    """
    plugin = _plugin(plugin_id)
    if plugin is None:
        return {"error": f"Plug-in {plugin_id!r} unbekannt"}
    ctrl, candidates = _resolve_control(plugin, control)
    if ctrl is None:
        return {
            "error": f"Bedienelement {control!r} in {plugin['plugin_id']} unbekannt",
            "candidates": candidates,
        }
    full = _full_control(plugin, ctrl)
    full["plugin_id"] = plugin["plugin_id"]
    if plugin.get("value_encoding"):
        full["value_encoding"] = plugin["value_encoding"]
    if include_help and full.get("quickhelp"):
        text = _help_table().get(full["quickhelp"]["key"])
        if text:
            full["installed_help"] = {
                "source": "Logic Pro.app QuickHelp.plist (lokal gelesen, Apple-Text)",
                **text,
            }
    return full


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _check_value(ctrl: dict, value: Any, path: str, errors: list, warnings: list) -> Any:
    unit = ctrl.get("unit")
    if isinstance(value, dict):
        given_unit = value.get("unit")
        if given_unit is not None and unit is not None and _fold(given_unit) != _fold(unit):
            errors.append(
                {"path": path, "message": f"Einheit {given_unit!r} passt nicht, erwartet {unit!r}"}
            )
            return None
        value = value.get("value")
    choices = ctrl.get("choices")
    kind = ctrl.get("type")
    if choices:
        options = choices.get("options", [])
        coded = choices.get("code_status", "")
        if isinstance(value, str):
            match = [o for o in options if _fold(o["label"]) == _fold(value)]
            if not match:
                errors.append(
                    {
                        "path": path,
                        "message": f"{value!r} ist kein Auswahlwert",
                        "allowed": [o["label"] for o in options],
                    }
                )
                return None
            code = match[0]["value"]
            if code is None:
                warnings.append(
                    {
                        "path": path,
                        "message": "Interner Code für diesen Auswahlwert unbelegt – " + UNKNOWN,
                    }
                )
            elif (
                "belegt" not in coded
                or "angenommen" in coded
                or "abgeleitet" in coded
                or UNKNOWN in coded
            ):
                warnings.append({"path": path, "message": f"Code {code} für {value!r}: {coded}"})
            return code if code is not None else value
        number = _number(value)
        if isinstance(value, bool):
            number = float(value)
        if number is None:
            errors.append({"path": path, "message": "Auswahlwert (Text) oder Code (Zahl) erwartet"})
            return None
        codes = [o["value"] for o in options if o["value"] is not None]
        if codes and number not in codes:
            errors.append({"path": path, "message": f"Code {value!r} unbekannt", "allowed": codes})
            return None
        if not codes:
            warnings.append(
                {"path": path, "message": "Codes der Auswahlwerte unbelegt – " + UNKNOWN}
            )
        return value
    if kind in ("switch", "button") and isinstance(value, bool):
        return int(value)
    number = _number(value)
    if number is None:
        errors.append({"path": path, "message": "Zahl erwartet"})
        return None
    rng = ctrl.get("range") or {}
    lo, hi, basis = rng.get("min"), rng.get("max"), rng.get("basis", "")
    if (lo is not None and number < lo) or (hi is not None and number > hi):
        entry = {"path": path, "message": f"{number} außerhalb [{lo}, {hi}] ({basis})"}
        if basis.startswith(HARD_BASIS) or "sinnlos" in basis:
            errors.append(entry)
            return None
        warnings.append(entry)
    obs = ctrl.get("observed")
    if obs and not (obs["min"] <= number <= obs["max"]) and obs.get("presets", 0) >= 5:
        warnings.append(
            {
                "path": path,
                "message": f"{number} außerhalb der Werkspreset-Werte "
                f"[{obs['min']}, {obs['max']}] – zulässig, aber unbelegt",
            }
        )
    if kind == "unknown" or ctrl.get("type") is None:
        warnings.append({"path": path, "message": "Reglertyp unbelegt"})
    return value


def validate_settings(plugin_id: str, params: dict) -> dict[str, Any]:
    """Prüft Einstellungen gegen den Katalog.

    Fehler: unbekanntes Plug-in/Bedienelement, nicht setzbare Elemente
    (``missing``/``display``), falscher Typ, unbekannter Auswahlwert, falsche
    Einheit, Verletzung dokumentierter oder logisch zwingender Grenzen.
    Warnungen: unbelegte Codes, Werte außerhalb der Werkspresets, unbenannte
    Parameter und der noch fehlende Live-Beleg für Setzen/Bestätigen.
    ``normalized`` liefert je Eintrag Parameter-ID und Wert (Codes statt Labels).
    """
    plugin = _plugin(plugin_id)
    if plugin is None:
        return {
            "ok": False,
            "errors": [{"path": "plugin", "message": f"Plug-in {plugin_id!r} unbekannt"}],
            "warnings": [],
        }
    if not isinstance(params, dict):
        return {
            "ok": False,
            "errors": [{"path": "params", "message": "Objekt erwartet"}],
            "warnings": [],
        }
    errors: list[dict] = []
    warnings: list[dict] = []
    normalized: dict[str, dict] = {}
    unconfirmed = []
    for name, value in params.items():
        path = f"params.{name}"
        ctrl, candidates = _resolve_control(plugin, name)
        if ctrl is None:
            entry = {"path": path, "message": f"Bedienelement {name!r} unbekannt"}
            if candidates:
                entry["candidates"] = candidates
            errors.append(entry)
            continue
        full = _full_control(plugin, ctrl)
        status = full.get("status")
        if status in ("missing", "display") or full.get("param_id") is None:
            errors.append(
                {
                    "path": path,
                    "message": f"{full['key']} ist nicht über einen Parameter setzbar ({status})",
                }
            )
            continue
        if full["key"] in normalized:
            errors.append({"path": path, "message": f"{full['key']} doppelt angegeben"})
            continue
        if status == "unverified":
            warnings.append(
                {
                    "path": path,
                    "message": f"{full['key']}: Bedeutung unbelegt "
                    f"({full.get('note', 'unbenannt')})",
                }
            )
        checked = _check_value(full, value, path, errors, warnings)
        if checked is None:
            continue
        normalized[full["key"]] = {"param_id": full["param_id"], "value": checked}
        if full.get("kirabridge", {}).get("settable") != "ja":
            unconfirmed.append(full["key"])
    if unconfirmed:
        warnings.append(
            {
                "path": "params",
                "message": "Setzen/Rücklesen durch KiraBridge für diese Regler "
                "noch nicht live belegt",
                "controls": unconfirmed,
            }
        )
    return {
        "ok": not errors,
        "plugin_id": plugin["plugin_id"],
        "errors": errors,
        "warnings": warnings,
        "normalized": normalized,
    }
