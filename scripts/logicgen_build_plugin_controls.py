"""Erzeugt den Bedienkatalog der eingebauten Logic-Plug-ins neu.

Liest NUR (keine Änderung außerhalb des Ausgabeordners):

* ``<App>/Contents/Resources/Plug-In Settings/<Plug-in>/CSParameterOrder*.plist``
  (Parameter-ID + englischer Parametername) und die Werkspresets ``*.pst``
* ``/Library/Application Support/Logic/Plug-In Settings/<Plug-in>/`` (Presets)
* ``<App>/Contents/Resources/ControlsViewParameters.plist``
* ``<App>/Contents/Resources/{en,de}.lproj/QuickHelp.plist`` (nur Schlüssel und
  Titel, keine Hilfetexte; Schlüssel ``<Plug-in-Nr>_<Sub>_<Parameter-ID+1>``)
* ``<App>/Contents/Frameworks/MAContentTagging.framework/.../DefaultPluginMapping.plist``
  (interne Plug-in-Nummer ``EMAG|<Nr>|<Sub>``)

und verbindet das mit der kuratierten Datei ``curated.json`` (Kategorien,
Menüpfade, Handbuch-URLs und eigene Kurzbeschreibungen). Ausgabe:
``index.json`` und je Plug-in ``<slug>.json`` im Datenordner.

Aufruf::

    python scripts/logicgen_build_plugin_controls.py            # schreiben
    python scripts/logicgen_build_plugin_controls.py --check    # nur vergleichen
"""

from __future__ import annotations

import argparse
import json
import plistlib
import re
import struct
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "src/kirabridge/logicgen/data/plugins"
APP = Path("/Applications/Logic Pro.app")
LIBRARY = Path("/Library/Application Support/Logic/Plug-In Settings")
UNKNOWN = "unbekannt – live zu prüfen"
MAPPING_REL = (
    "Contents/Frameworks/MAContentTagging.framework/Versions/A/Resources/DefaultPluginMapping.plist"
)
CS_FILES = ("CSParameterOrder.plist", "CSParameterOrderGB.plist")
CS_LISTS = (
    "ControlSurfaceParameterOrder",
    "SmartControlsParameterOrder",
    "GBControlsViewParameterOrder",
)
PST_LIMIT = 400  # Presets je Ordner für die Wertestatistik


def slug(name: str) -> str:
    text = name.strip().lower().replace("&", "and")
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-")


def plugin_id(name: str) -> str:
    return "logic:" + slug(name)


def snake(text: str) -> str:
    text = text.replace("%", " pct ").replace("/", " ").replace("-", " ")
    text = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower()
    return re.sub(r"_+", "_", text) or "param"


# --------------------------------------------------------------------------
# Rohdaten lesen
# --------------------------------------------------------------------------


def read_plist(path: Path) -> dict:
    try:
        return plistlib.loads(path.read_bytes())
    except (OSError, plistlib.InvalidFileException, ValueError):
        return {}


def parse_cs_entry(entry: object) -> tuple[int, str, str | None] | None:
    """``"0 !Compressor Threshold$Threshold"`` → (0, "Compressor Threshold", "Threshold")."""
    if not isinstance(entry, str):
        return None
    match = re.fullmatch(r"\s*(-?\d+)\s+(.*)", entry)
    if not match or int(match.group(1)) < 0:
        return None
    raw = match.group(2).strip()
    label = None
    if "$" in raw:
        raw, label = raw.split("$", 1)
    raw = raw.lstrip("!").strip()
    raw = re.sub(r"\s+", " ", raw)
    return int(match.group(1)), raw, (label or None)


def pst_floats(data: bytes) -> tuple[str, int, int, list[float]] | None:
    """Kopf + Werteliste. Liefert (Byte-Reihenfolge, Plug-in-Nr, Versionsfeld, floats).

    Belegt (Compressor ``#default.pst``): ab Offset 0x18 float32, Index 0 ist ein
    Kopfwert, Parameter-ID k liegt bei Index k+1 (Offset 0x1C + 4·k).
    """
    if len(data) < 0x1C:
        return None
    if data[12:20] == b"GAMETSPP":
        order = "<"
    elif data[12:20] == b"EMAGPPST":
        order = ">"
    else:
        return None
    number = struct.unpack_from(order + "I", data, 0x14)[0]
    version = struct.unpack_from(order + "I", data, 4)[0]
    count = (len(data) - 0x18) // 4
    values = list(struct.unpack_from(f"{order}{count}f", data, 0x18))
    return ("LE" if order == "<" else "BE"), number, version, values


def collect_cs(folder: Path) -> tuple[dict[int, dict], list[str]]:
    params: dict[int, dict] = {}
    files: list[str] = []
    for name in CS_FILES:
        path = folder / name
        if not path.exists():
            continue
        files.append(name)
        plist = read_plist(path)
        for list_name in CS_LISTS:
            for entry in plist.get(list_name, []) or []:
                parsed = parse_cs_entry(entry)
                if not parsed:
                    continue
                pid, pname, label = parsed
                row = params.setdefault(pid, {"name": pname, "lists": [], "label": None})
                tag = f"{name}:{list_name}"
                if tag not in row["lists"]:
                    row["lists"].append(tag)
                if label and not row["label"]:
                    row["label"] = label
    return params, files


def collect_psts(folders: list[Path]) -> dict:
    stats: dict[int, list[float]] = defaultdict(list)
    headers: Counter = Counter()
    default = None
    files = 0
    seen: set[str] = set()
    for folder in folders:
        if not folder.is_dir():
            continue
        for path in sorted(folder.rglob("*.pst"))[:PST_LIMIT]:
            rel = str(path.relative_to(folder))
            if rel in seen:  # gleiche Werkspresets in App und /Library nur einmal zählen
                continue
            seen.add(rel)
            try:
                parsed = pst_floats(path.read_bytes())
            except OSError:
                continue
            if not parsed:
                continue
            order, number, version, values = parsed
            files += 1
            headers[(order, number, version)] += 1
            for index, value in enumerate(values[1:]):
                if value == value and abs(value) < 1e12:  # NaN/Unsinn verwerfen
                    stats[index].append(value)
            if path.name == "#default.pst" and default is None:
                default = {"file": str(path), "values": values[1:], "order": order}
    return {"stats": stats, "headers": headers, "default": default, "files": files}


def quickhelp(app: Path) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for lang in ("en", "de"):
        plist = read_plist(app / f"Contents/Resources/{lang}.lproj/QuickHelp.plist")
        for key, value in plist.items():
            if not isinstance(value, dict):
                continue
            loc = value.get("_LOCALIZABLE_", value)
            title = loc.get("Title") if isinstance(loc, dict) else None
            if isinstance(title, str) and re.match(r"^\d+_\d+_", key):
                out.setdefault(key, {})[lang] = title
    return out


def mapping(app: Path) -> dict[tuple[int, int], str]:
    rows = {}
    for key, value in read_plist(app / MAPPING_REL).items():
        parts = str(key).split("|")
        if len(parts) == 3 and parts[0] == "EMAG" and parts[1].isdigit() and parts[2].isdigit():
            rows[(int(parts[1]), int(parts[2]))] = str(value).strip()
    return rows


def app_version(app: Path) -> str:
    info = read_plist(app / "Contents/Info.plist")
    return f"{info.get('CFBundleShortVersionString', '?')} ({info.get('CFBundleVersion', '?')})"


# --------------------------------------------------------------------------
# Zusammenführen
# --------------------------------------------------------------------------

CONTROL_WORDS = re.compile(
    r"\s*(knob and field|knobs and fields|knob|field|fields|button|buttons|switch|slider|"
    r"sliders|pop-up menu|menu|checkbox|value slider|and)\s*$",
    re.I,
)


def control_type_from_title(title: str | None) -> str | None:
    if not title:
        return None
    t = title.lower()
    for word, kind in (
        ("pop-up menu", "menu"),
        ("menu", "menu"),
        ("knob", "knob"),
        ("slider", "slider"),
        ("checkbox", "switch"),
        ("switch", "switch"),
        ("button", "button"),
        ("field", "field"),
    ):
        if word in t:
            return kind
    return None


def name_from_title(title: str) -> str:
    name = title
    for _ in range(4):
        name = CONTROL_WORDS.sub("", name)
    return name.strip() or title


def observed(values: list[float]) -> dict | None:
    if not values:
        return None
    distinct = sorted(set(round(v, 4) for v in values))
    row = {
        "min": round(min(values), 4),
        "max": round(max(values), 4),
        "presets": len(values),
    }
    if len(distinct) <= 8:
        row["distinct"] = distinct
    return row


def build_plugin(name: str, cur: dict, ctx: dict) -> dict:
    app = ctx["app"]
    res_folder = app / "Contents/Resources/Plug-In Settings" / cur.get("folder", name)
    lib_folder = ctx["library"] / cur.get("folder", name)
    pid = cur.get("plugin_id") or plugin_id(name)
    cs, cs_files = collect_cs(res_folder) if res_folder.is_dir() else ({}, [])
    lib_cs_files: list[str] = []
    if not cs and lib_folder.is_dir():
        cs, lib_cs_files = collect_cs(lib_folder)
    psts = collect_psts([res_folder, lib_folder])
    header = psts["headers"].most_common(1)[0][0] if psts["headers"] else None
    emag = cur.get("emag") or (header[1] if header else None)
    sub = cur.get("emag_sub", 0)
    if emag is None:  # ohne Presets: Nummer über den Namen in DefaultPluginMapping suchen
        want = name.casefold()
        hits = [k for k, v in ctx["mapping"].items() if v.split("  ")[0].strip().casefold() == want]
        if len(hits) == 1:
            emag, sub = hits[0]
    if header and not cur.get("emag_sub"):
        candidate = header[2] >> 24
        if (emag, candidate) in ctx["mapping"]:
            sub = candidate

    evidence_folder = None
    if res_folder.is_dir():
        evidence_folder = f"Logic Pro.app/Contents/Resources/Plug-In Settings/{res_folder.name}"
    elif lib_folder.is_dir():
        evidence_folder = f"/Library/Application Support/Logic/Plug-In Settings/{lib_folder.name}"

    qh_prefixes = []
    if emag is not None:
        qh_prefixes = [f"{emag}_{sub}_"]  # Varianten (Pedale, Echo …) haben eigene Schlüssel
    qh_params: dict[int, dict] = {}
    for key, titles in ctx["quickhelp"].items():
        for prefix in qh_prefixes:
            if key.startswith(prefix):
                rest = key[len(prefix) :].split("_")
                if rest[0].isdigit():
                    index = int(rest[0]) - 1  # QuickHelp zählt ab 1 (= Parameter-ID + 1)
                    row = qh_params.setdefault(index, {"keys": [], "titles": titles})
                    row["keys"].append(key)
                break

    control_defaults = {
        "documented": {"status": "nicht abgeglichen"} if cur.get("manual") else {"status": "nein"},
        "kirabridge": {"readable": UNKNOWN, "settable": UNKNOWN, "confirmable": UNKNOWN},
    }
    curated_controls = {str(k): v for k, v in (cur.get("controls") or {}).items()}
    ids = set(cs) | set(qh_params)
    ids |= {int(k) for k, v in curated_controls.items() if k.lstrip("-").isdigit()}
    controls = []
    used_keys: set[str] = set()
    default = psts["default"]
    for param in sorted(ids):
        c_cur = curated_controls.get(str(param), {})
        cs_row = cs.get(param)
        qh = qh_params.get(param)
        name_en = c_cur.get("name_en") or (cs_row or {}).get("name")
        name_source = "CSParameterOrder" if cs_row else None
        if not name_en and qh:
            name_en = name_from_title(qh["titles"].get("en", ""))
            name_source = "QuickHelp-Titel"
        if not name_en:
            name_en = f"Parameter {param}"
            name_source = None
        key = c_cur.get("key") or snake(name_en)
        if key in used_keys:
            key = f"{key}_{param}"
        used_keys.add(key)
        installed_ev = []
        if cs_row:
            lists = ",".join(
                dict.fromkeys(
                    ("GB:" if x.startswith("CSParameterOrderGB") else "")
                    + x.split(":")[1].replace("ParameterOrder", "")
                    for x in cs_row["lists"]
                )
            )
            installed_ev.append(f"{cs_row['lists'][0].split(':')[0]}[{lists}]")
        if qh:
            installed_ev.append("QuickHelp:" + ",".join(sorted(qh["keys"])[:4]))
        obs = observed(psts["stats"].get(param, []))
        if obs:
            installed_ev.append(f"pst:{obs['presets']}")
        default_value = None
        if default and param < len(default["values"]) and abs(default["values"][param]) < 1e9:
            default_value = round(default["values"][param], 4)
        ctrl = {
            "key": key,
            "param_id": param,
            "name_en": name_en,
            "name_de": c_cur.get("name_de", name_en if name_source else None),
            "name_source": c_cur.get("name_source", name_source),
            "cs_name": cs_row["name"] if cs_row and cs_row["name"] != name_en else None,
            "type": c_cur.get("type")
            or control_type_from_title((qh or {}).get("titles", {}).get("en"))
            or "unknown",
            "unit": c_cur.get("unit"),
            "function_de": c_cur.get("function_de"),
            "choices": c_cur.get("choices"),
            "range": c_cur.get("range"),
            "default": c_cur.get(
                "default",
                {"value": default_value, "source": "#default.pst"}
                if default_value is not None
                else None,
            ),
            "observed": obs,
            "dependencies": c_cur.get("dependencies"),
            "smart_control_label": (cs_row or {}).get("label"),
            "quickhelp": {
                "key": sorted(qh["keys"])[0],
                "title_en": qh["titles"].get("en"),
                "title_de": qh["titles"].get("de"),
            }
            if qh
            else None,
            "documented": c_cur.get("documented")
            or ({"status": "nein"} if not cur.get("manual") else {"status": "nicht abgeglichen"}),
            "installed": {"status": "ja" if installed_ev else "nein", "evidence": installed_ev},
            "kirabridge": c_cur.get(
                "kirabridge", {"readable": UNKNOWN, "settable": UNKNOWN, "confirmable": UNKNOWN}
            ),
            "status": c_cur.get("status") or ("ok" if cs_row else "unverified"),
        }
        if c_cur.get("note"):
            ctrl["note"] = c_cur["note"]
        controls.append(compact(ctrl, control_defaults))

    # Kuratierte Bedienelemente ohne Parameter-ID (Anzeigen, Kopfzeilen-Menüs, fehlende Regler)
    for key, c_cur in curated_controls.items():
        if key.lstrip("-").isdigit():
            continue
        if key in used_keys:
            raise ValueError(f"{name}: kuratierter Schlüssel {key!r} doppelt")
        used_keys.add(key)
        ctrl = {
            "key": key,
            "param_id": None,
            "name_en": c_cur.get("name_en", key),
            "name_de": c_cur.get("name_de"),
            "type": c_cur.get("type", "unknown"),
            "unit": c_cur.get("unit"),
            "function_de": c_cur.get("function_de"),
            "choices": c_cur.get("choices"),
            "range": c_cur.get("range"),
            "dependencies": c_cur.get("dependencies"),
            "documented": c_cur.get("documented", {"status": UNKNOWN}),
            "installed": c_cur.get("installed", {"status": "nein", "evidence": []}),
            "kirabridge": c_cur.get(
                "kirabridge", {"readable": UNKNOWN, "settable": UNKNOWN, "confirmable": UNKNOWN}
            ),
            "status": c_cur.get("status", "missing"),
        }
        if c_cur.get("note"):
            ctrl["note"] = c_cur["note"]
        controls.append(compact(ctrl, control_defaults))

    presets = psts["files"]
    encoding = None
    if header:
        encoding = {
            "pst_header": f"'GAMETSPP' little-endian bzw. 'EMAGPPST' big-endian; hier {header[0]}",
            "value_layout": "float32 ab Offset 0x18; Parameter-ID k bei Offset 0x1C + 4·k",
            "value_kind": "physikalisch (dB, ms, Hz, %, Menü-/Schalterindex), nicht 0–1-"
            "normalisiert – belegt an Compressor und Channel EQ; je Plug-in live zu prüfen",
            "evidence": psts["default"]["file"].split("Contents/")[-1] if psts["default"] else None,
        }
    elif presets == 0 and (res_folder.is_dir() or lib_folder.is_dir()):
        encoding = {"value_kind": UNKNOWN, "note": "keine lesbaren Werkspresets (.pst) gefunden"}

    sources_installed = []
    if evidence_folder:
        sources_installed.append(evidence_folder + ("/" + cs_files[0] if cs_files else ""))
    if lib_folder.is_dir():
        sources_installed.append(
            f"/Library/Application Support/Logic/Plug-In Settings/{lib_folder.name}"
        )
    if emag is not None and (emag, sub) in ctx["mapping"]:
        label = ctx["mapping"][(emag, sub)]
        sources_installed.append(
            f"DefaultPluginMapping.plist: EMAG|{emag:04d}|{sub:04d} = '{label}'"
        )
    plugin = {
        "plugin_id": pid,
        "name_en": name,
        "name_de": cur.get("name_de", name),
        "kind": cur["kind"],
        "category_en": cur.get("category_en"),
        "category_de": cur.get("category_de"),
        "menu_path_en": cur.get("menu_path_en"),
        "menu_path_de": cur.get("menu_path_de"),
        "menu_status": cur.get("menu_status", UNKNOWN),
        "formats": cur.get("formats", {"values": None, "status": UNKNOWN}),
        "standalone": cur.get("standalone", True),
        "legacy": cur.get("legacy", False),
        "logic_number": {"emag": emag, "sub": sub} if emag is not None else None,
        "presets_factory": presets,
        "depth": cur.get("depth", "breit"),
        "documented": {
            "status": "ja" if cur.get("manual") else "nein",
            "urls": cur.get("manual", []),
        },
        "installed": {
            "status": "ja" if sources_installed else "nein",
            "evidence": sources_installed,
        },
        "value_encoding": encoding,
        "notes": cur.get("notes"),
        "control_defaults": control_defaults,
        "controls": controls,
    }
    return {k: v for k, v in plugin.items() if v is not None}


def build(app: Path, library: Path, curated_path: Path) -> dict[str, dict]:
    curated = json.loads(curated_path.read_text(encoding="utf-8"))
    ctx = {
        "app": app,
        "library": library,
        "quickhelp": quickhelp(app),
        "mapping": mapping(app),
    }
    plugins = {}
    for name, cur in curated["plugins"].items():
        row = build_plugin(name, cur, ctx)
        plugins[row["plugin_id"]] = row
    # Ordner, die in curated.json fehlen, als Warnung melden (Vollständigkeit)
    known = {cur.get("folder", n) for n, cur in curated["plugins"].items()}
    skipped = sorted(
        p.name
        for p in (app / "Contents/Resources/Plug-In Settings").iterdir()
        if p.is_dir() and p.name not in known and p.name not in curated.get("ignore_folders", {})
    )
    meta = {
        "schema": "logicgen-plugin-controls-v1",
        "logic_version": app_version(app),
        "generator": "scripts/logicgen_build_plugin_controls.py",
        "status_values": ["ja", "nein", UNKNOWN],
        "unlisted_folders": skipped,
        "categories": curated.get("categories", {}),
    }
    return {"meta": meta, "plugins": plugins}


def compact(ctrl: dict, defaults: dict) -> dict:
    """Leere Felder und Felder gleich ``control_defaults`` weglassen (Laufzeit ergänzt sie)."""
    return {
        k: v
        for k, v in ctrl.items()
        if (v is not None or k == "param_id") and not (k in defaults and defaults[k] == v)
    }


def dump_plugin(row: dict) -> str:
    """Kopf lesbar eingerückt, ein Bedienelement pro Zeile (kompakt, diff-freundlich)."""
    head = {k: v for k, v in row.items() if k != "controls"}
    text = json.dumps(head, ensure_ascii=False, indent=1)
    lines = ",\n".join(
        "  " + json.dumps(c, ensure_ascii=False, separators=(",", ":")) for c in row["controls"]
    )
    return text[:-2] + ',\n "controls": [\n' + lines + "\n ]\n}\n"


def render(result: dict) -> dict[str, str]:
    files = {}
    index = []
    for pid in sorted(result["plugins"]):
        row = result["plugins"][pid]
        controls = row["controls"]
        index.append(
            {
                "plugin_id": pid,
                "name_en": row["name_en"],
                "name_de": row["name_de"],
                "kind": row["kind"],
                "category_en": row.get("category_en"),
                "menu_path_en": row.get("menu_path_en"),
                "standalone": row["standalone"],
                "legacy": row["legacy"],
                "depth": row["depth"],
                "controls": len(controls),
                "controls_ok": sum(1 for c in controls if c["status"] == "ok"),
                "presets_factory": row["presets_factory"],
                "documented": row["documented"]["status"],
                "installed": row["installed"]["status"],
                "file": pid.split(":", 1)[1] + ".json",
            }
        )
        files[pid.split(":", 1)[1] + ".json"] = dump_plugin(row)
    files["index.json"] = (
        json.dumps({"meta": result["meta"], "plugins": index}, ensure_ascii=False, indent=1) + "\n"
    )
    return files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--app", type=Path, default=APP)
    parser.add_argument("--library", type=Path, default=LIBRARY)
    parser.add_argument("--out", type=Path, default=DATA)
    parser.add_argument("--curated", type=Path, default=DATA / "curated.json")
    parser.add_argument("--check", action="store_true", help="nur vergleichen, nichts schreiben")
    args = parser.parse_args(argv)
    if not (args.app / "Contents/Resources/Plug-In Settings").is_dir():
        print(f"Logic nicht gefunden: {args.app}", file=sys.stderr)
        return 2
    files = render(build(args.app, args.library, args.curated))
    differ = []
    for name, text in files.items():
        target = args.out / name
        old = target.read_text(encoding="utf-8") if target.exists() else None
        if old != text:
            differ.append(name)
            if not args.check:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8")
    stale = sorted(
        p.name for p in args.out.glob("*.json") if p.name not in files and p.name != "curated.json"
    )
    for name in stale:
        if not args.check:
            (args.out / name).unlink()
    index = json.loads(files["index.json"])
    kinds = Counter(p["kind"] for p in index["plugins"])
    total = sum(p["controls"] for p in index["plugins"])
    print(
        json.dumps(
            {
                "plugins": len(index["plugins"]),
                "by_kind": dict(kinds),
                "controls": total,
                "changed": len(differ),
                "stale": stale,
                "unlisted_folders": index["meta"]["unlisted_folders"],
                "check": args.check,
            },
            ensure_ascii=False,
        )
    )
    return 1 if args.check and (differ or stale) else 0


if __name__ == "__main__":
    raise SystemExit(main())
