"""Katalog der lokalen Logic-Sound-Library und der eingebauten Logic-Plug-ins.

Öffentliche API (Vertrag mit "Plan"/``api.py``):

``build_catalog(roots=None, extra_roots=(), index_path=None, full=False) -> Catalog``
``load_catalog(index_path=None) -> Catalog`` (Index laden oder inkrementell scannen)
``Catalog.get(id)`` -> dict mit ``id, kind, name, path, locations, family, articulation,
    key_range, instrument, preset_refs, samples (mit exists), missing, status`` u. a.
``Catalog.search(query, kind=None, family=None, limit=20, offset=0)`` -> Liste kompakter dicts
    (JSON-serialisierbar, mit einzeiliger ``line``); ``Catalog.search_page`` liefert zusätzlich
    ``total``/``offset`` für seitenweise MCP-Antworten.
``Catalog.export_json(path)``, ``Catalog.resolve_path(path)``, ``Catalog.referenced_samples(id)``,
``Catalog.portable_assets(ids)``, ``Catalog.mark_verified(id, kind, evidence)``,
``Catalog.summary()``, ``Catalog.check_orchestra_map(path)``.

Der Katalog liefert nur Fakten aus den Dateien. Er wählt keine Klänge aus und bewertet nichts.
Status getrennt: ``found`` (Datei da), ``resolved`` (alle Verweise aufgelöst, Samples vorhanden),
``loaded_in_logic`` und ``audible_verified`` (nur per ``mark_verified`` mit Nachweis, nie
automatisch).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from functools import cached_property, lru_cache
from threading import RLock
from typing import Any, Iterable

from . import audioinfo, packs
from . import exs as exs_mod
from . import plugins as plugins_mod
from . import scan as scan_mod

SCHEMA = "kira.logicgen.catalog"
SCHEMA_VERSION = 1
HOME = os.path.expanduser("~")
LIBRARY_BUNDLE = os.path.join(HOME, "Music/Logic Pro Library.bundle")
ORCHESTRA_MAP = os.path.join(HOME, "Music/Kira-Orchester-Instrumente.json")

KIND_FOLDERS = (
    "Apple Loops",
    "Projects",
    "Step Sequencer Settings/Patterns",
    "Step Sequencer Settings/Templates",
    "Channel Strip Settings",
    "Patches",
    "Sampler Instruments",
    "Plug-In Settings",
    "EXS Factory Samples",
    "Alchemy Samples",
    "Ultrabeat Samples",
    "Impulse Responses",
    "Samples",
    "Application Support/Package Definitions",
)
KIND_ORDER = {
    "patch": 0,
    "cst": 1,
    "exs": 2,
    "acp": 3,
    "plugin": 3,
    "pst": 4,
    "aupreset": 5,
    "ir": 6,
    "sample": 7,
    "ultrabeat": 8,
    "package": 9,
}
EXPLICIT_KINDS = {"sample", "ir", "package", "ultrabeat", "apple_loop", "project_template"}
METADATA_KINDS = {"apple_loop", "midi_file", "pattern", "project_template", "au_component"}
REFRESH_INTERVAL = 300
VERIFY_KINDS = ("loaded_in_logic", "audible_verified")
LICENSE_NOTE = (
    "Apple-Inhalte (Logic Sound Library) dürfen nur mit Logics eigener Funktion "
    "'Ablage > Projektverwaltung > Zusammenführen/Konsolidieren' bzw. 'Sichern unter … mit "
    "Kopieren der Samples' in eine portable Projektkopie eingebettet werden; KiraBridge kopiert "
    "keine Library-Dateien selbst. Lizenz: Logic-Pro-Software-Lizenzvertrag (Apple-Content)."
)
_CONTENT_VAR = re.compile(r"\$\{CONTENT_[^:}]*:([^}]+)\}")
_NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def note_name(n: int | None) -> str | None:
    """MIDI-Note im Logic-Schema (60 = C3)."""
    if n is None:
        return None
    return f"{_NOTE_NAMES[n % 12]}{n // 12 - 2}"


@lru_cache(maxsize=16384)
def _slug(text: str) -> str:
    text = re.sub(r"^\d+\s+", "", text.strip())
    text = text.replace("&", " ").replace("+", " plus ").replace("#", "")
    text = re.sub(r"[^0-9A-Za-z]+", "-", text.lower()).strip("-")
    return text or "x"


def _split_rel(rel: str, root_id: str) -> tuple[str | None, list[str]]:
    """(Kind-Ordner, restliche Segmente) eines relativen Pfads."""
    if root_id == "logic_app_factory":
        return "Plug-In Settings", rel.split(os.sep)
    for kf in KIND_FOLDERS:
        if rel == kf or rel.startswith(kf + os.sep):
            return kf, rel[len(kf) + 1 :].split(os.sep)
    return None, rel.split(os.sep)


def _family(segments: list[str]) -> str | None:
    dirs = [re.sub(r"^\d+\s+", "", s) for s in segments[:-1]]
    return "/".join(dirs) or None


REF_KINDS = {
    ".exs": "exs",
    ".pst": "pst",
    ".aupreset": "aupreset",
    ".cst": "cst",
    ".patch": "patch",
    ".acp": "acp",
    ".sdir": "ir",
    ".wav": "sample",
    ".aif": "sample",
    ".aiff": "sample",
    ".caf": "sample",
    ".aaz": "sample",
}
# Logic-Kennungen vor Dateinamen in .cst-Binärdaten, z. B. "MELCPMAS1MAS" oder "ZCLEMSAMPSAM1"
_TAG_PREFIX = re.compile(r"^(?:.?(?:CLEM|MELC)(?:SAMP|PMAS)(?:SAM\d|\dMAS))")
_LEGACY_CONTENT = "/Library/Application Support/com.apple.musicapps.content/"


def clean_ref(ref: str) -> str:
    """Verweis-String bereinigen: Logic-Kennungspräfixe, ``Schlüssel = Wert``."""
    ref = (ref or "").strip()
    if " = " in ref and not ref.startswith("/"):
        ref = ref.split(" = ", 1)[1].strip()
    return _TAG_PREFIX.sub("", ref)


def map_legacy_content_path(path: str) -> list[str]:
    """Alter Apple-Content-Pfad -> heutige Orte (Library.bundle, Application Support/Logic)."""
    if not path.startswith(_LEGACY_CONTENT):
        return []
    rest = path[len(_LEGACY_CONTENT) :]
    out = [os.path.join(LIBRARY_BUNDLE, rest)]
    if rest.startswith("Samples/"):
        out.append(os.path.join("/Library/Application Support/Logic", rest[len("Samples/") :]))
    return out


def _norm_name(name: str) -> str:
    return re.sub(r"\s+", " ", name.lower().replace("_", " ")).strip()


def expand_content_vars(path: str) -> str:
    """``${CONTENT_iOS:Logic Pro Library.bundle}/x`` -> ``~/Music/Logic Pro Library.bundle/x``."""
    return _CONTENT_VAR.sub(lambda m: os.path.join(HOME, "Music", m.group(1)), path)


class Catalog:
    def __init__(
        self,
        con: sqlite3.Connection,
        roots: list[scan_mod.Root],
        scan_stats: dict | None = None,
        index_path: str | None = None,
    ):
        self.con = con
        self.index_path = index_path
        self.roots = roots
        self.root_by_id = {r.root_id: r for r in roots}
        self.scan_stats = scan_stats
        stats = scan_stats or {}
        self._unavailable = {
            path
            for k in ("missing_roots", "skipped_external", "skipped_symlink", "unreadable")
            for path in stats.get(k, [])
        }
        self.logic = plugins_mod.logic_version()
        self.factory = _factory_profile(self.logic.get("version"))
        row = con.execute("SELECT value FROM meta WHERE key='last_scan'").fetchone()
        self.last_scan = json.loads(row[0]).get("at") if row else None
        self.devs = scan_mod.internal_devices()
        self.entries: dict[str, dict[str, Any]] = {}
        self.by_path: dict[str, str] = {}
        self.samples_by_name: dict[str, list[dict[str, Any]]] = {}
        self.samples_by_stem: dict[str, list[dict[str, Any]]] = {}
        self.sample_by_path: dict[str, dict[str, Any]] = {}
        self.by_name: dict[str, dict[str, list[str]]] = {}
        self.by_norm: dict[str, dict[str, list[str]]] = {}
        self._linked: dict[str, dict[str, Any]] = {}
        self._exs_cache: dict[str, list[dict[str, Any]]] = {}
        self._direct: dict[str, dict[str, Any]] = {}
        self._lock = RLock()
        self._plugins: dict[str, dict[str, Any]] = {}
        self._plugins_by_name: dict[str, dict[str, Any]] = {}
        self._rows: dict[str, list[tuple]] = {}
        self._kind_by_path: dict[str, str] = {}
        self._loaded: set[str] = set()
        self._sample_lookup_ready = False
        rows = con.execute(
            "SELECT path, root, rel, size, kind, content_key,"
            " CASE WHEN kind NOT IN ('sample', 'ir') THEN info END FROM files"
        )
        for row in rows:
            self._rows.setdefault(row[4], []).append(row)
            self._kind_by_path[row[0]] = row[4]
        # Pages and repeated searches can reuse the textual ranking. Status and
        # dependency evidence are still evaluated when a hit is returned.
        self._ranked_search = lru_cache(maxsize=16)(self._matches)

    # ------------------------------------------------------------------ Aufbau
    def _prio(self, root_id: str) -> int:
        r = self.root_by_id.get(root_id)
        return r.priority if r else 99

    def _load_kinds(self, kinds: Iterable[str]) -> None:
        """Expand only the entry types this request uses from the scanned snapshot."""
        with self._lock:
            pending = (set(kinds) & (self._rows.keys() | {"plugin"})) - self._loaded
            for kind in sorted(pending):
                if kind == "plugin":
                    self._load_plugins()
                else:
                    self._load_entries(self._rows.get(kind, ()))
                self._loaded.add(kind)

    def _load_sample_lookup(self) -> None:
        with self._lock:
            if self._sample_lookup_ready:
                return
            for kind in ("sample", "ir"):
                for path, root, _rel, size, _, key, info in self._rows.get(kind, ()):
                    record = {
                        "path": path,
                        "root": root,
                        "size": size,
                        "kind": kind,
                        "key": key,
                        "info": info,
                    }
                    self.sample_by_path[path] = record
                    basename = os.path.basename(path).lower()
                    self.samples_by_name.setdefault(basename, []).append(record)
                    stem = os.path.splitext(basename)[0]
                    self.samples_by_stem.setdefault(stem, []).append(record)
            self._sample_lookup_ready = True

    def _sample_info(self, record: dict[str, Any]) -> dict[str, Any]:
        info = record.get("info")
        if info is None and (path := record.get("path")):
            with self._lock:
                row = self.con.execute("SELECT info FROM files WHERE path=?", (path,)).fetchone()
            info = row[0] if row else None
        if isinstance(info, (bytes, str)):
            info = scan_mod.decode_info(info)
        if info is not None:
            record["info"] = info
        return info or {}

    def _load_all_sample_info(self) -> None:
        self._load_sample_lookup()
        with self._lock:
            rows = self.con.execute("SELECT path, info FROM files WHERE kind IN ('sample', 'ir')")
            for path, info in rows:
                if (record := self.sample_by_path.get(path)) and record["info"] is None:
                    record["info"] = info

    def _load_entries(self, rows: Iterable[tuple]) -> None:
        groups: dict[tuple, list[tuple]] = {}
        for path, root, rel, size, kind, key, info in rows:
            gkey = (kind, key or f"u:{path}", os.path.basename(path).lower())
            groups.setdefault(gkey, []).append((path, root, rel, size, info))
        used_ids: dict[str, str] = {}
        for (kind, key, _bn), locs in sorted(
            groups.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2])
        ):
            locs.sort(key=lambda x: (self._prio(x[1]), x[0]))
            path, root, rel, size, info = locs[0]
            id_rel, id_root = rel, root
            if kind == "exs":
                # ID bevorzugt aus "Sampler Instruments" (Ort laut Logic und Orchestervorgabe)
                for _p, _r, _rel, _s, _i in locs:
                    if _split_rel(_rel, _r)[0] == "Sampler Instruments":
                        id_rel, id_root = _rel, _r
                        break
            kf, segs = _split_rel(rel, root)
            id_segs = segs if (id_rel, id_root) == (rel, root) else _split_rel(id_rel, id_root)[1]
            stem = os.path.splitext(segs[-1])[0]
            base_id = f"{kind}:" + "/".join(
                _slug(s) for s in id_segs[:-1] + [os.path.splitext(id_segs[-1])[0]]
            )
            eid = base_id
            if kind in METADATA_KINDS:
                # A slug can collapse different names; keep metadata IDs independent of order.
                unique = hashlib.sha256(os.fsencode(id_root + ":" + id_rel)).hexdigest()[:16]
                eid = f"{base_id}~{unique}"
            if eid in used_ids and used_ids[eid] != key:
                eid = f"{base_id}~{(key or '')[-6:]}"
            used_ids[eid] = key
            name = stem
            if kind == "au_component":
                meta = scan_mod.decode_info(info)
                comps = meta.get("components") or []
                if len(comps) == 1 and comps[0].get("name"):
                    name = comps[0]["name"]
            if kind == "patch":
                name = os.path.splitext(os.path.basename(path))[0]
            e = {
                "id": eid,
                "kind": kind,
                "name": name,
                "path": path,
                "root": root,
                "rel": rel,
                "size": size,
                "content_key": key,
                "family": _family(id_segs),
                "kind_folder": kf,
                "locations": [
                    {
                        "path": p,
                        "root": r,
                        "origin": (self.root_by_id[r].origin if r in self.root_by_id else r),
                    }
                    for p, r, _rel, _s, _i in locs
                ],
                "_info": info,
            }
            if kind == "pst":
                e["plugin_folder"] = segs[0] if len(segs) > 1 else None
                e["family"] = "/".join(segs[1:-1]) or None
            self.entries[eid] = e
            for p, *_ in locs:
                self.by_path[p] = eid
            self.by_name.setdefault(kind, {}).setdefault(os.path.basename(path).lower(), []).append(
                eid
            )
            self.by_norm.setdefault(kind, {}).setdefault(
                _norm_name(os.path.basename(path)), []
            ).append(eid)

    def _load_plugins(self) -> None:
        self._plugins = {p["id"]: p for p in plugins_mod.logic_internal_plugins()}
        self._plugins_by_name = {p["name"].lower(): p for p in self._plugins.values()}
        for p in self._plugins.values():
            self.entries[p["id"]] = dict(
                p,
                path=p.get("factory_folder"),
                family=p["role"],
                locations=[
                    {
                        "path": p.get("factory_folder"),
                        "root": "logic_app",
                        "origin": "Logic Pro.app",
                    }
                ],
            )

    def _info(self, e: dict[str, Any]) -> dict[str, Any]:
        raw = e.get("_info")
        if isinstance(raw, (str, bytes)):
            data = scan_mod.decode_info(raw)
            if e["kind"] == "exs" and isinstance(data, dict):
                data = exs_mod.unpack_info(data)
            e["_info"] = data
        return e.get("_info") or {}

    # ------------------------------------------------------------------ Auflösung
    def _path_id(self, path: str) -> str | None:
        kind = self._kind_by_path.get(path)
        if kind is None:
            return None
        self._load_kinds((kind,))
        return self.by_path.get(path)

    def resolve_path(self, path: str) -> dict[str, Any] | None:
        """Eintrag zu einem (auch Logic-Projekt-)Pfad oder None."""
        if not path:
            return None
        p = os.path.normpath(os.path.expanduser(expand_content_vars(str(path))))
        eid = self._path_id(p)
        if eid is None:
            # Logic-Library-Doppelung: /Library/Application Support/Logic <-> Library.bundle
            for a, b in (
                ("/Library/Application Support/Logic", LIBRARY_BUNDLE),
                (LIBRARY_BUNDLE, "/Library/Application Support/Logic"),
            ):
                if p.startswith(a + os.sep):
                    eid = self._path_id(b + p[len(a) :])
                    if eid:
                        break
        if eid is None and self._kind_by_path.get(p) in ("sample", "ir"):
            self._load_sample_lookup()
            return self._sample_entry(self.sample_by_path[p])
        return self.get(eid) if eid else None

    def _origin(self, root_id: str | None) -> str | None:
        if root_id == "stored_path":
            return "in der .exs gespeicherter Pfad (internes Laufwerk, außerhalb der Startquellen)"
        r = self.root_by_id.get(root_id or "")
        return r.origin if r else root_id

    def _internal(self, path: str) -> bool | None:
        if path.startswith("/Volumes/"):
            return False
        try:
            return os.stat(path).st_dev in self.devs
        except OSError:
            return None

    def _pick_sample(
        self, file_name: str, stored_dir: str
    ) -> tuple[dict | None, str | None, list[dict]]:
        self._load_sample_lookup()
        cands = self.samples_by_name.get(file_name.lower(), [])
        how = "name"
        if not cands:
            stem = os.path.splitext(file_name)[0].lower()
            cands = self.samples_by_stem.get(stem, [])
            how = "stem"
        if not cands:
            return None, None, []
        want = [s.lower() for s in stored_dir.strip("/").split("/") if s]

        def score(rec):
            have = [s.lower() for s in os.path.dirname(rec["path"]).split("/") if s]
            n = 0
            while n < min(len(want), len(have)) and want[-1 - n] == have[-1 - n]:
                n += 1
            return (-n, self._prio(rec["root"]), rec["path"])

        ranked = sorted(cands, key=score)
        best = ranked[0]
        if score(best)[0] < 0:
            how = f"{how}+ordner({-score(best)[0]})"
        alts = [r for r in ranked[1:] if r.get("key") != best.get("key")]
        return best, how, alts

    def _exs_samples(self, e: dict[str, Any]) -> list[dict[str, Any]]:
        if e["id"] in self._exs_cache:
            return self._exs_cache[e["id"]]
        self._load_sample_lookup()
        info = self._info(e)
        out = []
        zones = info.get("zones") or []
        for ref in exs_mod.sample_refs(info) if info.get("samples") is not None else []:
            stored = ref["expected_path"]
            rec = None
            how = None
            alts: list[dict] = []
            stored_exists = False
            if stored.startswith("/"):
                if stored.startswith("/Volumes/"):
                    how = "skipped_external"
                elif os.path.isfile(stored) and self._internal(stored):
                    stored_exists = True
                    rec = self.sample_by_path.get(stored)
                    if rec is None:
                        # Gespeicherter Pfad außerhalb der Startquellen (z. B. ältere GarageBand-
                        # Instrument-Library) – nur diese referenzierte Datei im Header lesen.
                        rec = self._direct.get(stored)
                        if rec is None:
                            rec = {
                                "path": stored,
                                "root": "stored_path",
                                "key": None,
                                "info": audioinfo.read_audio_info(stored),
                            }
                            self._direct[stored] = rec
                    how = "stored_path"
            if rec is None:
                rec, how2, alts = self._pick_sample(ref["file_name"], ref["stored_dir"])
                how = how2 if rec else (how or None)
            if how == "stored_path":
                _b, _h, alts = self._pick_sample(ref["file_name"], ref["stored_dir"])
                alts = ([_b] if _b else []) + alts
            zl = ref["zones"]
            ai = self._sample_info(rec or {})
            item = {
                "file_name": ref["file_name"],
                "expected_path": stored,
                "stored_path_exists": stored_exists,
                "path": rec["path"] if rec else None,
                "exists": bool(rec),
                "match": how,
                "zones": zl,
                "key_ranges": sorted(
                    {(zones[i]["key_low"], zones[i]["key_high"]) for i in zl if i < len(zones)}
                ),
                "root_notes": sorted({zones[i]["root_note"] for i in zl if i < len(zones)}),
                "consolidated": ref["consolidated"],
                "format": ai.get("format"),
                "readable": ai.get("readable"),
                "sample_rate": ai.get("sample_rate"),
                "channels": ai.get("channels"),
                "bit_depth": ai.get("bit_depth"),
                "duration_s": ai.get("duration_s"),
                "audio_error": ai.get("error"),
                "origin": self._origin(rec["root"]) if rec else None,
                "alternatives": [a["path"] for a in alts[:5]],
            }
            out.append(item)
        self._exs_cache[e["id"]] = out
        return out

    def _lookup_file(self, ref: str) -> tuple[dict | None, str | None, list[dict]]:
        """Sample/IR per Name, dann per Stamm (andere Endung) suchen."""
        self._load_sample_lookup()
        bn = os.path.basename(ref).lower()
        cands = self.samples_by_name.get(bn, [])
        how = "by_name"
        if not cands:
            cands = self.samples_by_stem.get(os.path.splitext(bn)[0], [])
            how = "by_stem (andere Endung)"
        if not cands:
            return None, None, []
        c = sorted(cands, key=lambda r: (self._prio(r["root"]), r["path"]))
        return c[0], how, c[1:6]

    def _resolve_ref(
        self, ref: str, own_name: str, plugin_hint: str | None = None, strength: str = "string"
    ) -> dict[str, Any] | None:
        ref = clean_ref(ref)
        if not ref:
            return None
        low = ref.lower()
        bn = os.path.basename(low)
        if bn == own_name.lower():
            return None  # Selbstverweis (Name des Kanalzugs/Patches)
        ext = os.path.splitext(bn)[1]
        kind = REF_KINDS.get(ext)
        res: dict[str, Any] = {
            "ref": ref,
            "kind": kind,
            "strength": strength,
            "id": None,
            "path": None,
            "exists": False,
            "candidates": [],
            "ambiguous": False,
            "status": None,
        }
        if low.startswith("alchemy/libraries/"):
            res.update(
                exists=None,
                status="alchemy_internal (Ressource im Alchemy-Plug-in, nicht in der Library)",
            )
            return res
        if kind and kind not in ("sample", "ir"):
            self._load_kinds((kind,))
        if ref.startswith("/"):
            mapped = map_legacy_content_path(ref)
            if ref.startswith("/Volumes/"):
                res["status"] = "skipped_external"
            else:
                for cand in [ref] + mapped:
                    if os.path.isfile(cand) and self._internal(cand):
                        res.update(
                            path=cand,
                            exists=True,
                            id=self._path_id(cand),
                            status="absolute_path" if cand == ref else "content_path_mapped",
                        )
                        return res
                res["status"] = "stored_path_missing"
        if kind in ("ir", "sample"):
            rec, how, others = self._lookup_file(ref)
            if rec:
                res.update(
                    path=rec["path"],
                    exists=True,
                    status=(res["status"] + "; " if res["status"] else "") + how,
                    candidates=[x["path"] for x in others],
                )
            else:
                res["status"] = res["status"] or "missing"
            return res
        if kind is None:
            res["status"] = res["status"] or "unknown_type"
            return res
        ids = self.by_name.get(kind, {}).get(bn) or []
        how = "by_name"
        if not ids:
            ids = self.by_norm.get(kind, {}).get(_norm_name(bn)) or []
            how = "by_name_normalized (Unterstrich = Leerzeichen)"
        if not ids:
            res["status"] = res["status"] or "missing"
            return res
        hint = plugins_mod.canonical_plugin_name(plugin_hint).lower() if plugin_hint else None

        def order(i):
            ent = self.entries[i]
            folder = (ent.get("plugin_folder") or "").lower()
            return (0 if hint and folder == hint else 1, self._prio(ent["root"]), ent["path"])

        ids = sorted(ids, key=order)
        if hint and kind == "pst":
            res["plugin_hint"] = plugin_hint
        distinct = {self.entries[i]["content_key"] for i in ids}
        res.update(
            id=ids[0],
            path=self.entries[ids[0]]["path"],
            exists=True,
            status=(res["status"] + "; " if res["status"] else "") + how,
            candidates=ids[:8],
            ambiguous=len(distinct) > 1,
        )
        return res

    def _link(self, e: dict[str, Any]) -> dict[str, Any]:
        if e["id"] in self._linked:
            return self._linked[e["id"]]
        kind = e["kind"]
        info = self._info(e) if kind != "plugin" else {}
        out: dict[str, Any] = {
            "instrument": None,
            "preset_refs": [],
            "effects": [],
            "samples": [],
            "missing": [],
            "unresolved_strings": [],
            "label_refs": [],
            "unreadable": [],
            "internal_refs": [],
            "key_range": None,
            "articulation": exs_mod.articulation_from_text(e["name"]),
            "details": {},
        }
        if kind == "exs":
            out["instrument"] = {
                "plugin_id": "logic:sampler",
                "plugin_name": "Sampler",
                "manufacturer": "Apple",
                "source": "Logic intern (.exs = Sampler-Instrument)",
            }
            if info.get("error"):
                out["missing"].append({"type": "exs", "reason": info["error"]})
            out["samples"] = self._exs_samples(e)
            out["key_range"] = info.get("key_range")
            arts = info.get("articulations") or []
            out["articulation"] = out["articulation"] or (arts[0] if len(arts) == 1 else None)
            out["details"] = {
                "instrument_name": info.get("instrument_name"),
                "zone_count": len(info.get("zones") or []),
                "group_count": len(info.get("groups") or []),
                "sample_count": len(info.get("samples") or []),
                "velocity_layers": info.get("velocity_layers"),
                "group_articulations": arts,
                "articulation_switching": info.get("articulation_switching"),
                "drum_map": info.get("drum_map"),
                "consolidated": any(s.get("consolidated") for s in info.get("samples") or []),
                "loops": sum(1 for z in info.get("zones") or [] if z.get("loop_on")),
                "warnings": info.get("warnings"),
            }
        elif kind in ("cst", "patch"):
            channels = (
                [info] if kind == "cst" else [c.get("cst") or {} for c in info.get("channels", [])]
            )
            if kind == "patch":
                out["details"] = {
                    "soundpacks": info.get("soundpacks"),
                    "content_types": info.get("content_types"),
                    "channels": [
                        {
                            "name": c.get("name"),
                            "root": c.get("root"),
                            "cst_file": c.get("cst_file"),
                            "category": c.get("category"),
                            "sends": c.get("sends"),
                        }
                        for c in info.get("channels", [])
                    ],
                    "errors": info.get("errors"),
                }
                for err in info.get("errors") or []:
                    out["missing"].append({"type": "cst", "reason": err})
            own = os.path.basename(e["path"])
            sources = set()
            for ci, cs in enumerate(channels):
                sources.add(cs.get("source"))
                slot_refs: list[tuple[str, str | None, int | None]] = []
                for slot in cs.get("slots") or []:
                    s = {
                        k: slot.get(k)
                        for k in (
                            "index",
                            "kind",
                            "plugin_name",
                            "manufacturer",
                            "au_type",
                            "au_subtype",
                            "bypass",
                            "preset_name",
                            "parameters",
                        )
                    }
                    s["channel"] = ci
                    pname = slot.get("plugin_name")
                    s["canonical_name"] = (
                        plugins_mod.canonical_plugin_name(pname) if pname else None
                    )
                    s["plugin_id"] = plugins_mod.plugin_id(pname) if pname else None
                    s["source"] = "cst-module"
                    for pr in slot.get("preset_refs") or []:
                        slot_refs.append((pr, pname, slot.get("index")))
                    if slot.get("kind") == "instrument" and out["instrument"] is None:
                        out["instrument"] = {
                            "plugin_id": s["plugin_id"],
                            "plugin_name": s["canonical_name"],
                            "stored_name": pname,
                            "manufacturer": "Apple",
                            "source": "cst-module",
                        }
                    else:
                        out["effects"].append(s)
                done = set()
                refs_all = [(r, h, i, "slot") for r, h, i in slot_refs] + [
                    (r, None, None, "string") for r in cs.get("referenced_files") or []
                ]
                for ref, hint, slot_index, strength in refs_all:
                    key = clean_ref(ref)
                    if key in done:
                        continue
                    done.add(key)
                    r = self._resolve_ref(ref, own, hint, strength)
                    if r is None:
                        continue
                    r["slot"] = slot_index
                    r["channel"] = ci
                    if r["exists"] is None:
                        out["internal_refs"].append(r["ref"])
                        continue
                    if not r["exists"] and r["kind"] in ("pst", "acp") and strength == "slot":
                        # Plug-in-Zustand steckt im Kanalzug; der Preset-Name ist nur Herkunft.
                        r["status"] = (
                            "nur Name: Zustand im Kanalzug eingebettet, .{} nicht vorhanden".format(
                                r["kind"]
                            )
                        )
                        out["label_refs"].append(r)
                        continue
                    if not r["exists"] and r["status"] == "unknown_type":
                        out["unresolved_strings"].append({"ref": r["ref"], "status": r["status"]})
                        continue
                    if not r["exists"]:
                        # Nur Slot-Verweise bzw. Instrument-Presets zählen als fehlend; übrige
                        # Strings aus dem Binärinhalt bleiben als unbelegte Hinweise sichtbar.
                        if strength == "slot" or (
                            cs.get("source") == "string-scan" and r["kind"] in ("exs", "acp")
                        ):
                            out["preset_refs"].append(r)
                            out["missing"].append(
                                {
                                    "type": r["kind"] or "ref",
                                    "name": r["ref"],
                                    "slot": slot_index,
                                    "channel": ci,
                                    "reason": r.get("status"),
                                }
                            )
                        else:
                            out["unresolved_strings"].append(
                                {"ref": r["ref"], "status": r.get("status")}
                            )
                        continue
                    out["preset_refs"].append(r)
                    if r["kind"] == "acp" and r["id"]:
                        al = self._link(self.entries[r["id"]])
                        out["samples"].extend(dict(s, acp_id=r["id"]) for s in al["samples"])
                        if out["instrument"] is None:
                            out["instrument"] = {
                                "plugin_id": "logic:alchemy",
                                "plugin_name": "Alchemy",
                                "manufacturer": "Apple",
                                "source": "abgeleitet aus .acp-Verweis",
                                "preset_id": r["id"],
                            }
                    elif r["kind"] == "exs" and r["id"]:
                        xe = self.entries[r["id"]]
                        xl = self._link(xe)
                        out["samples"].extend(dict(s, exs_id=xe["id"]) for s in xl["samples"])
                        out["key_range"] = out["key_range"] or xl["key_range"]
                        if (
                            out["instrument"] is not None
                            and out["instrument"].get("plugin_id") == "logic:sampler"
                        ):
                            out["instrument"].setdefault("preset_id", xe["id"])
                            out["instrument"].setdefault("preset_path", xe["path"])
                        if out["instrument"] is None:
                            out["instrument"] = {
                                "plugin_id": "logic:sampler",
                                "plugin_name": "Sampler",
                                "manufacturer": "Apple",
                                "source": "abgeleitet aus .exs-Verweis (string-scan)",
                                "preset_id": xe["id"],
                            }
                if cs.get("source") == "string-scan" and cs.get("plugins_mentioned"):
                    out["effects"].extend(
                        {
                            "plugin_name": n,
                            "plugin_id": plugins_mod.plugin_id(n),
                            "channel": ci,
                            "source": "string-scan (Reihenfolge/Bypass/Werte nicht belegt)",
                        }
                        for n in cs["plugins_mentioned"]
                        if n not in ("EXS24", "Sampler")
                    )
            out["details"]["parser"] = sorted(s for s in sources if s)
            if out["instrument"] is None and kind == "patch":
                pass
        elif kind == "acp":
            out["instrument"] = {
                "plugin_id": "logic:alchemy",
                "plugin_name": "Alchemy",
                "manufacturer": "Apple",
                "source": "Logic intern (.acp = Alchemy-Preset)",
            }
            out["details"] = {k: info.get(k) for k in ("preset_name", "version", "product")}
            for ref in info.get("file_refs") or []:
                r = self._resolve_ref(ref, os.path.basename(e["path"]), "Alchemy", "acp")
                if r is None:
                    continue
                if r["exists"] is None:
                    out["internal_refs"].append(r["ref"])
                    continue
                rec = self.sample_by_path.get(r["path"] or "") or {}
                ai = self._sample_info(rec)
                out["samples"].append(
                    {
                        "file_name": os.path.basename(r["ref"]),
                        "expected_path": r["ref"],
                        "path": r["path"],
                        "exists": bool(r["exists"]),
                        "match": r["status"],
                        "zones": [],
                        "key_ranges": [],
                        "root_notes": [],
                        "consolidated": False,
                        "format": ai.get("format"),
                        "readable": ai.get("readable"),
                        "sample_rate": ai.get("sample_rate"),
                        "channels": ai.get("channels"),
                        "bit_depth": ai.get("bit_depth"),
                        "duration_s": ai.get("duration_s"),
                        "audio_error": ai.get("error"),
                        "origin": self._origin(rec.get("root")) if rec else None,
                        "alternatives": r["candidates"],
                    }
                )
        elif kind == "pst":
            folder = e.get("plugin_folder")
            self._load_kinds(("plugin",))
            p = self._plugins_by_name.get((folder or "").lower())
            out["instrument"] = {
                "plugin_id": plugins_mod.plugin_id(folder) if folder else None,
                "plugin_name": folder,
                "manufacturer": "Apple" if p else None,
                "role": p["role"] if p else None,
                "source": "Ordner in Plug-In Settings",
            }
        elif kind == "plugin":
            out["instrument"] = {
                "plugin_id": e["id"],
                "plugin_name": e["name"],
                "manufacturer": "Apple",
                "role": e.get("role"),
                "source": "Logic intern",
            }
        for s in out["samples"]:
            if not s["exists"]:
                out["missing"].append(
                    {
                        "type": "sample",
                        "name": s["file_name"],
                        "expected_path": s["expected_path"],
                        "zones": s["zones"],
                        "exs_id": s.get("exs_id", e["id"]),
                        "reason": "Sample-Datei in den Startquellen nicht gefunden",
                    }
                )
            elif s.get("readable") is False:
                out["unreadable"].append(
                    {"name": s["file_name"], "path": s["path"], "reason": s.get("audio_error")}
                )
        self._linked[e["id"]] = out
        return out

    def _verified(self, eid: str) -> dict[str, Any]:
        st = {k: False for k in VERIFY_KINDS}
        try:
            with self._lock:
                evidence = self.con.execute(
                    "SELECT kind, evidence, at FROM verified WHERE id=?", (eid,)
                ).fetchall()
            for kind, ev, at in evidence:
                st[kind] = {"value": True, "evidence": json.loads(ev), "at": at}
        except sqlite3.Error:
            pass
        return st

    def _available_scope(self, path: str | None) -> bool:
        while path:
            if path in self._unavailable:
                return False
            parent = os.path.dirname(path)
            if path == parent:
                break
            path = parent
        return True

    def _status(self, e: dict[str, Any], link: dict[str, Any]) -> dict[str, Any]:
        scope_available = self._available_scope(e.get("path"))
        found = bool(scope_available and e.get("path") and os.path.exists(e["path"]))
        if e["kind"] in METADATA_KINDS:
            return {
                "found": found,
                "resolved": None,
                "source_available": scope_available,
                "installed": found if scope_available and e["kind"] == "au_component" else None,
                "loaded_in_logic": False,
                "audible_verified": False,
            }
        resolvable = e["kind"] in ("cst", "patch", "exs", "acp")
        resolved = found and not link["missing"] if resolvable else found
        if e["kind"] in ("cst", "patch") and not link["preset_refs"] and link["instrument"] is None:
            resolved = None  # nichts Auflösbares belegt (z. B. Studio-Instrument/Audio-Patch)
        st = {
            "found": found,
            "resolved": resolved if scope_available else None,
            "source_available": scope_available,
        }
        st.update(self._verified(e["id"]))
        return st

    # ------------------------------------------------------------------ öffentliche API
    def _sample_entry(self, rec: dict[str, Any]) -> dict[str, Any]:
        ai = self._sample_info(rec)
        return {
            "id": "file:" + rec["path"],
            "kind": rec["kind"],
            "name": os.path.basename(rec["path"]),
            "path": rec["path"],
            "locations": [{"path": rec["path"], "root": rec["root"]}],
            "family": None,
            "articulation": None,
            "key_range": None,
            "instrument": None,
            "preset_refs": [],
            "samples": [],
            "missing": []
            if ai.get("readable", True)
            else [{"type": "sample_unreadable", "reason": ai.get("error")}],
            "audio": ai,
            "status": {
                "found": os.path.exists(rec["path"]),
                "resolved": True,
                "loaded_in_logic": False,
                "audible_verified": False,
            },
        }

    def get(self, catalog_id: str) -> dict[str, Any] | None:
        if not catalog_id:
            return None
        if catalog_id.startswith("sound_pack:"):
            return self.sound_packs.entry(catalog_id, detailed=True)
        if catalog_id.startswith("stock:"):
            return next((e for e in self._stock() if e["id"] == catalog_id), None)
        if catalog_id.startswith("file:"):
            return self.resolve_path(catalog_id[5:])
        if catalog_id.startswith("/") or catalog_id.startswith("${") or catalog_id.startswith("~"):
            return self.resolve_path(catalog_id)
        self._load_kinds(
            ("plugin" if catalog_id.startswith("logic:") else catalog_id.split(":")[0],)
        )
        e = self.entries.get(catalog_id)
        if e is None:
            return None
        link = self._link(e)
        out = {k: v for k, v in e.items() if not k.startswith("_")}
        out.update({k: v for k, v in link.items()})
        out["plugin_id"] = (
            (link["instrument"] or {}).get("plugin_id") if link["instrument"] else None
        )
        out["range"] = self._range_text(link["key_range"])
        out["status"] = self._status(e, link)
        if e["kind"] in ("sample", "ir"):
            self._load_sample_lookup()
            record = self.sample_by_path.get(e["path"])
            out["audio"] = self._sample_info(record) if record is not None else None
        if e["kind"] in METADATA_KINDS:
            out["metadata"] = scan_mod.decode_info(e.get("_info"))
        if e["kind"] == "pst":
            plug = self._plugins_by_name.get((e.get("plugin_folder") or "").lower())
            out["pst"] = plugins_mod.read_pst(e["path"], (plug or {}).get("parameters"))
        if e["kind"] == "exs":
            info = self._info(e)
            out["zones"] = [
                {
                    k: z.get(k)
                    for k in (
                        "index",
                        "name",
                        "root_note",
                        "key_low",
                        "key_high",
                        "effective_velocity",
                        "loop_on",
                        "loop_start",
                        "loop_end",
                        "sample_start",
                        "sample_end",
                        "group_name",
                        "sample_index",
                        "fine_tune",
                        "coarse_tune",
                        "pan",
                        "volume",
                        "oneshot",
                    )
                }
                for z in info.get("zones") or []
            ]
            out["groups"] = info.get("groups")
        if e["kind"] == "plugin":
            out["status"] = {"found": True, "resolved": True, **self._verified(e["id"])}
        return out

    @staticmethod
    def _range_text(kr) -> str | None:
        if not kr:
            return None
        return f"{kr[0]}-{kr[1]} ({note_name(kr[0])}–{note_name(kr[1])})"

    def _compact(self, e: dict[str, Any], with_status: bool = True) -> dict[str, Any]:
        link = (
            self._link(e)
            if e["kind"] in ("cst", "patch", "exs", "pst", "plugin", "acp")
            else {
                "key_range": None,
                "articulation": exs_mod.articulation_from_text(e["name"]),
                "missing": [],
                "instrument": None,
            }
        )
        st = self._status(e, link) if with_status else None
        if e["kind"] == "plugin":
            st = {"found": True, "resolved": True, **self._verified(e["id"])}
        stxt = "-"
        if st:
            stxt = (
                "quelle-nicht-verfügbar"
                if not st.get("source_available", True)
                else "gefunden"
                if st["found"]
                else "fehlt"
            )
            if st["resolved"] is True:
                stxt += ",aufgelöst"
            elif st["resolved"] is False:
                stxt += f",offen({len(link['missing'])})"
            if st.get("loaded_in_logic"):
                stxt += ",in-Logic-geladen"
            if st.get("audible_verified"):
                stxt += ",hörbar-geprüft"
        rng = self._range_text(link.get("key_range"))
        art = link.get("articulation")
        inst = (link.get("instrument") or {}).get("plugin_id")
        line = " | ".join(
            str(x) if x else "-"
            for x in (e["id"], e["kind"], e["name"], e.get("family"), art, rng, stxt, e.get("path"))
        )
        return {
            "id": e["id"],
            "kind": e["kind"],
            "name": e["name"],
            "family": e.get("family"),
            "articulation": art,
            "range": rng,
            "plugin_id": inst,
            "status": st,
            "path": e.get("path"),
            "line": line,
            **(
                {"metadata": scan_mod.decode_info(e.get("_info"))}
                if e["kind"] in METADATA_KINDS
                else {}
            ),
        }

    @cached_property
    def sound_packs(self) -> packs.ApplePacks:
        root = self.root_by_id.get("library_bundle")
        # Never treat package plists from an extra/personal root as Apple offers.
        manifests = [
            scan_mod.decode_info(info)
            for path, root_id, rel, _size, _kind, _key, info in self._rows.get("package", [])
            if root_id == "library_bundle"
            and rel.startswith("Application Support/Package Definitions/")
            and self._available_scope(path)
        ]
        return packs.ApplePacks(
            manifests,
            root.base if root else None,
            plugins_mod.LOGIC_APP,
            packs.CACHE,
            indexed=self._kind_by_path,
        )

    def alternatives(self, target: dict, limit: int, visible=None) -> dict:
        if target["kind"] == "sound_pack":
            hits = self.sound_packs.alternatives(target, limit, visible=visible)
            match = "same_apple_catalog_category" if hits else None
        elif target.get("family") and target["kind"] in {
            "patch",
            "cst",
            "exs",
            "acp",
            "pst",
            "aupreset",
        }:
            hits = []
            for entry in self._ranked_search("", target["kind"], target["family"]):
                if entry["id"] == target["id"] or entry.get("family") != target["family"]:
                    continue
                if visible is not None and (not entry.get("path") or not visible(entry["path"])):
                    continue
                hit = self._compact(entry)
                if hit["status"]["found"] and hit["status"]["resolved"] is not False:
                    hits.append(hit)
                    if len(hits) >= limit:
                        break
            match = "same_local_kind_and_exact_family" if hits else None
        else:
            hits, match = [], None
        return {"alternatives": hits, "match_evidence": match, "applied": False}

    def _stock(self, query="", family=None) -> list[dict[str, Any]]:
        return stock_entries(self.factory, query, family)

    def needs_refresh(self) -> bool:
        return (
            not self.last_scan
            or time.time() - self.last_scan >= REFRESH_INTERVAL
            or self.logic != plugins_mod.logic_version()
        )

    def _private_path(self, path: str) -> bool:
        for root in self.roots:
            if root.root_id.startswith("extra_") or root.root_id in {
                "apple_loops_user",
                "user_midi_library",
                "au_user",
            }:
                if path == root.base or path.startswith(root.base.rstrip(os.sep) + os.sep):
                    return True
        return False

    def visible(self, entry: dict[str, Any], visible) -> bool:
        path = entry.get("path")
        if entry.get("kind") not in METADATA_KINDS and not (path and self._private_path(path)):
            return True
        return bool(path and visible(path))

    def scrub_details(self, obj, visible):
        """Suppress linked private paths even in a visible record's dependency data."""
        if isinstance(obj, dict):
            path = obj.get("path")
            if isinstance(path, str) and self._private_path(path) and not visible(path):
                return None
            return {
                k: clean
                for k, v in obj.items()
                if (clean := self.scrub_details(v, visible)) is not None or v is None
            }
        if isinstance(obj, list):
            return [clean for v in obj if (clean := self.scrub_details(v, visible)) is not None]
        if isinstance(obj, str) and self._private_path(obj) and not visible(obj):
            return None
        return obj

    def sync_status(self, *, restricted: bool = False) -> dict[str, Any]:
        stats = self.scan_stats or {}
        out = {
            "logic": self.logic,
            "factory": {k: v for k, v in self.factory.items() if k != "entries"},
            "last_scan": self.last_scan,
            "refresh_interval_seconds": REFRESH_INTERVAL,
            "counts": {kind: len(rows) for kind, rows in self._rows.items()},
            "unavailable_scope_count": sum(
                len(stats.get(k, []))
                for k in ("missing_roots", "skipped_external", "skipped_symlink", "unreadable")
            ),
            "scan_error_count": len(stats.get("errors", [])),
            "stale": not self.last_scan or time.time() - self.last_scan >= REFRESH_INTERVAL,
        }
        if restricted:
            # Counts/errors also describe private filesystem contents.
            for key in ("counts", "scan_error_count", "unavailable_scope_count"):
                out.pop(key)
        return out

    def _matches(self, query: str, kind: str | None, family: str | None) -> list[dict[str, Any]]:
        toks = [t for t in re.split(r"\s+", (query or "").casefold().strip()) if t]
        fam = (family or "").casefold()
        kinds = {kind} if kind else None
        self._load_kinds(kinds or (set(self._rows) - EXPLICIT_KINDS) | {"plugin"})
        with self._lock:
            entries = tuple(self.entries.values())
        hits = []
        q = " ".join(toks)
        for e in entries:
            if kinds is not None and e["kind"] not in kinds:
                continue
            if kinds is None and e["kind"] in EXPLICIT_KINDS:
                continue  # Samples nur auf ausdrückliche Anfrage (kind="sample"/"ir")
            if fam and fam not in (e.get("family") or "").casefold():
                continue
            hay = " ".join(
                str(x)
                for x in (
                    e["name"],
                    e.get("family"),
                    e["id"],
                    e["kind"],
                    e.get("plugin_folder"),
                    e.get("role"),
                )
            ).casefold()
            if all(t in hay for t in toks):
                nm = e["name"].casefold()
                rank = (
                    0
                    if nm == q
                    else 1
                    if nm.startswith(q)
                    else 2
                    if all(t in nm for t in toks)
                    else 3
                )
                hits.append((rank, KIND_ORDER.get(e["kind"], 9), nm, e["id"], e))
        hits.sort(key=lambda h: h[:4])
        return [h[4] for h in hits]

    def search(
        self,
        query: str = "",
        kind: str | None = None,
        family: str | None = None,
        limit: int = 20,
        offset: int = 0,
        *,
        visible=None,
    ) -> list[dict[str, Any]]:
        """Kompakte, JSON-serialisierbare Treffer. Reihenfolge rein textuell, keine Empfehlung."""
        if kind == "sound_pack":
            return self.sound_packs.search(
                query, family, max(0, limit), max(0, offset), visible=visible
            )
        if kind == "stock":
            return self._stock(query, family)[max(0, offset) : max(0, offset) + max(0, limit)]
        es = self._ranked_search(query, kind, family)
        if visible is not None:
            es = [e for e in es if self.visible(e, visible)]
        return [self._compact(e) for e in es[max(0, offset) : max(0, offset) + max(0, limit)]]

    def search_page(
        self,
        query: str = "",
        kind: str | None = None,
        family: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        if kind == "sound_pack":
            found = self.sound_packs.search(query, family, len(self.sound_packs.rows))
            return {
                "query": query,
                "kind": kind,
                "family": family,
                "total": len(found),
                "offset": offset,
                "limit": limit,
                "results": found[offset : offset + limit],
            }
        es = (
            self._stock(query, family)
            if kind == "stock"
            else self._ranked_search(query, kind, family)
        )
        limit = max(1, min(int(limit), 200))
        offset = max(0, int(offset))
        return {
            "query": query,
            "kind": kind,
            "family": family,
            "total": len(es),
            "offset": offset,
            "limit": limit,
            "results": [
                e if kind == "stock" else self._compact(e) for e in es[offset : offset + limit]
            ],
            "format": "ID | Typ | Name | Familie | Artikulation | Range | Status | Pfad",
            "note": "Fakten aus Dateien; Sortierung nur nach Textübereinstimmung.",
        }

    def referenced_samples(self, catalog_id: str) -> dict[str, Any]:
        e = self.get(catalog_id)
        if e is None:
            return {"id": catalog_id, "error": f"Katalog-ID unbekannt: {catalog_id}"}
        samples = e.get("samples") or []
        return {
            "id": e["id"],
            "name": e["name"],
            "path": e["path"],
            "samples_total": len(samples),
            "present": sum(1 for s in samples if s["exists"]),
            "missing": [
                {
                    "file_name": s["file_name"],
                    "expected_path": s["expected_path"],
                    "zones": s["zones"],
                }
                for s in samples
                if not s["exists"]
            ],
            "files": sorted({s["path"] for s in samples if s["exists"]}),
            "samples": samples,
        }

    def portable_assets(self, catalog_ids: Iterable[str]) -> dict[str, Any]:
        files: dict[str, int] = {}
        missing = []
        unknown = []
        for cid in catalog_ids:
            r = self.referenced_samples(cid)
            if "error" in r:
                unknown.append(cid)
                continue
            for p in r["files"]:
                try:
                    files[p] = os.path.getsize(p)
                except OSError:
                    missing.append({"id": cid, "path": p})
            missing.extend(dict(m, id=cid) for m in r["missing"])
        return {
            "files": [{"path": p, "size": s} for p, s in sorted(files.items())],
            "file_count": len(files),
            "total_bytes": sum(files.values()),
            "missing": missing,
            "unknown_ids": unknown,
            "copy": False,
            "license_note": LICENSE_NOTE,
        }

    def mark_verified(self, catalog_id: str, kind: str, evidence: Any) -> dict[str, Any]:
        """Setzt ``loaded_in_logic``/``audible_verified`` – nur mit externem Nachweis."""
        self._load_kinds(
            ("plugin" if catalog_id.startswith("logic:") else catalog_id.split(":")[0],)
        )
        if kind not in VERIFY_KINDS:
            raise ValueError(f"kind muss einer von {VERIFY_KINDS} sein")
        if not evidence:
            raise ValueError("Nachweis (evidence) ist Pflicht")
        if catalog_id not in self.entries and not catalog_id.startswith("file:"):
            raise KeyError(f"Katalog-ID unbekannt: {catalog_id}")
        at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        with self._lock:
            self.con.execute(
                "INSERT OR REPLACE INTO verified(id, kind, evidence, at) VALUES (?,?,?,?)",
                (catalog_id, kind, json.dumps(evidence, ensure_ascii=False, default=str), at),
            )
            self.con.commit()
        return {"id": catalog_id, "kind": kind, "at": at}

    def plugins(self, role: str | None = None) -> list[dict[str, Any]]:
        self._load_kinds(("plugin",))
        return [p for p in self._plugins.values() if role is None or p["role"] == role]

    def summary(self, deep: bool = False) -> dict[str, Any]:
        self._load_kinds(set(self._rows) | {"plugin"})
        self._load_sample_lookup()
        counts: dict[str, int] = {}
        dup_locations = 0
        for e in self.entries.values():
            counts[e["kind"]] = counts.get(e["kind"], 0) + 1
            dup_locations += max(0, len(e.get("locations") or []) - 1)
        out: dict[str, Any] = {
            "schema": SCHEMA,
            "schema_version": SCHEMA_VERSION,
            "entries_by_kind": counts,
            "sample_files": len(self.sample_by_path),
            "duplicate_locations_merged": dup_locations,
            "roots": [
                {"id": r.root_id, "base": r.base, "subdirs": list(r.subdirs), "origin": r.origin}
                for r in self.roots
            ],
            "logic": self.logic,
            "sync": self.sync_status(),
            "scan": self.scan_stats,
            "index_path": self.index_path,
            "third_party": "AU-Bundle-Metadaten; Ladbarkeit und Freigabe nicht bestätigt",
        }
        if deep:
            self._load_all_sample_info()
            miss_samples = 0
            exs_incomplete = 0
            unreadable = sum(
                1
                for r in self.sample_by_path.values()
                if self._sample_info(r).get("readable") is False
            )
            for e in self.entries.values():
                if e["kind"] == "exs":
                    m = [x for x in self._link(e)["missing"] if x["type"] == "sample"]
                    miss_samples += len(m)
                    exs_incomplete += bool(m)
            out.update(
                missing_sample_refs=miss_samples,
                exs_with_missing_samples=exs_incomplete,
                unreadable_sample_files=unreadable,
            )
        return out

    def export_json(
        self, path: str, include_samples: bool = True, overwrite: bool = False
    ) -> dict[str, Any]:
        """Exportiert den Katalog (ohne Library-Dateien zu kopieren)."""
        if os.path.exists(path) and not overwrite:
            raise FileExistsError(f"Ziel existiert bereits: {path}")
        self._load_kinds(set(self._rows) | {"plugin"})
        entries = []
        for eid in sorted(self.entries):
            e = self.entries[eid]
            if e["kind"] in ("sample", "ir"):
                continue
            g = self.get(eid)
            if g and e["kind"] == "exs":
                g.pop("zones", None)  # Zonen bleiben über get(id) abrufbar
            entries.append(g)
        doc: dict[str, Any] = {
            "schema": SCHEMA,
            "schema_version": SCHEMA_VERSION,
            "generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "summary": self.summary(),
            "plugins": list(self._plugins.values()),
            "entries": entries,
            "license_note": LICENSE_NOTE,
        }
        if include_samples:
            self._load_all_sample_info()
            doc["samples"] = [
                {
                    "path": r["path"],
                    "root": r["root"],
                    "size": r["size"],
                    **{
                        k: self._sample_info(r).get(k)
                        for k in (
                            "format",
                            "readable",
                            "codec",
                            "sample_rate",
                            "channels",
                            "bit_depth",
                            "duration_s",
                            "root_note",
                            "error",
                        )
                    },
                }
                for r in sorted(self.sample_by_path.values(), key=lambda r: r["path"])
            ]
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, default=str)
        os.replace(tmp, path)
        return {"path": path, "entries": len(entries), "samples": len(doc.get("samples", []))}

    def check_orchestra_map(self, path: str = ORCHESTRA_MAP) -> dict[str, Any]:
        """Abgleich mit Kira-Orchester-Instrumente.json: jede genannte Datei im Katalog auflösen."""
        self._load_kinds(("patch", "cst", "exs", "acp"))
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        rows = []
        for t in doc.get("tracks", []):
            row: dict[str, Any] = {
                "track": t.get("track"),
                "role": t.get("role"),
                "preset": t.get("preset"),
                "file": t.get("file"),
            }
            if t.get("file"):
                e = self.resolve_path(t["file"])
                if e:
                    samples = e.get("samples") or []
                    row.update(
                        id=e["id"],
                        found=e["status"]["found"],
                        resolved=e["status"]["resolved"],
                        samples_total=len(samples),
                        samples_present=sum(1 for s in samples if s["exists"]),
                        missing=e["missing"][:20],
                        range=e.get("range"),
                    )
                else:
                    row.update(id=None, found=False, resolved=False, error="Datei nicht im Katalog")
            else:
                name = (t.get("preset") or "").casefold()
                cands = [
                    self._compact(self.entries[i])
                    for k in ("patch", "cst", "exs")
                    for bn, ids in self.by_name.get(k, {}).items()
                    if os.path.splitext(bn)[0] == name
                    for i in ids
                ]
                row.update(
                    id=None,
                    found=None,
                    resolved=False,
                    candidates=cands,
                    note="Kein Dateipfad in der Vorgabe; Kandidaten nur als Fakten, keine Auswahl.",
                )
            rows.append(row)
        return {
            "source": path,
            "tracks": rows,
            "all_files_resolved": all(r.get("resolved") for r in rows if r.get("file")),
        }


def _factory_profile(version: str | None) -> dict[str, Any]:
    if not version:
        return {"status": "logic_not_found", "version": None}
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", version):
        return {"status": "unsupported_version", "version": version}
    path = os.path.join(
        os.path.dirname(__file__), "knowledge", f"logic-{version}-stock-catalog.json"
    )
    try:
        with open(path, encoding="utf-8") as handle:
            profile = json.load(handle)
    except FileNotFoundError:
        return {"status": "unsupported_version", "version": version}
    except (OSError, ValueError):
        return {"status": "invalid_profile", "version": version}
    if profile.get("logic_version") != version or not isinstance(profile.get("entries"), list):
        return {"status": "invalid_profile", "version": version}
    return {"status": "exact_match", "version": version, **profile}


def stock_entries(profile: dict[str, Any], query="", family=None) -> list[dict[str, Any]]:
    tokens = query.casefold().split()
    family = (family or "").casefold()
    return [
        {**entry, "id": "stock:" + entry["id"], "factory_kind": entry["kind"], "kind": "stock"}
        for entry in profile.get("entries", [])
        if (not family or family in (entry["family"] + " " + entry["kind"]).casefold())
        and all(
            t in (entry["id"] + " " + entry["name"] + " " + entry["goal"]).casefold()
            for t in tokens
        )
    ]


def _logic_build() -> str:
    return json.dumps(plugins_mod.logic_version(), sort_keys=True)


def _cached_meta(con: sqlite3.Connection) -> dict[str, Any]:
    row = con.execute("SELECT value FROM meta WHERE key='last_scan'").fetchone()
    try:
        return json.loads(row[0]) if row else {}
    except (TypeError, ValueError):
        return {}


def _extra_paths(meta: dict[str, Any]) -> list[str]:
    return [r["base"] for r in meta.get("roots", []) if r.get("root_id", "").startswith("extra_")]


def build_catalog(
    roots=None,
    extra_roots: Iterable[str] = (),
    index_path: str | None = None,
    full: bool = False,
    progress=None,
) -> Catalog:
    path = index_path or scan_mod.DEFAULT_INDEX
    if roots is None and path != ":memory:" and os.path.isfile(path):
        old = scan_mod.open_index(path)
        try:
            extra_roots = [*_extra_paths(_cached_meta(old)), *extra_roots]
        finally:
            old.close()
    con, stats, rlist = scan_mod.scan(
        roots=roots,
        extra_roots=extra_roots,
        index_path=path,
        full=full,
        progress=progress,
        logic_build=_logic_build(),
    )
    return Catalog(con, rlist, stats.as_dict(), index_path or scan_mod.DEFAULT_INDEX)


def load_catalog(index_path: str | None = None) -> Catalog:
    """Open or incrementally refresh the per-user metadata index on demand."""
    path = index_path or scan_mod.DEFAULT_INDEX
    if path != ":memory:" and os.path.isfile(path):
        con = scan_mod.open_index(path)
        meta = _cached_meta(con)
        build = con.execute("SELECT value FROM meta WHERE key='logic_build'").fetchone()
        if (
            time.time() - meta.get("at", 0) < REFRESH_INTERVAL
            and build
            and build[0] == _logic_build()
        ):
            try:
                roots = [
                    scan_mod.Root(
                        r["root_id"], r["base"], tuple(r["subdirs"]), r["origin"], r["priority"]
                    )
                    for r in meta["roots"]
                ]
            except (KeyError, TypeError, ValueError):
                pass
            else:
                return Catalog(con, roots, meta.get("stats"), path)
        con.close()
    return build_catalog(index_path=path)
