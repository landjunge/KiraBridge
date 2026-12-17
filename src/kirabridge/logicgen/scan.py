"""Inkrementeller Scan der Logic-Sound-Library (nur Lesen) mit SQLite-Index.

Nur feste Startquellen auf dem internen Laufwerk (``DEFAULT_ROOTS``); zusätzliche Ordner nur
über ``extra_roots``. Keine Suche im ganzen Home, keine externen Volumes. Symlinks werden nie
verfolgt, sondern als ``skipped_symlink``/``skipped_external`` vermerkt; Verzeichnisse auf
fremden Geräten (``st_dev`` nicht intern) werden übersprungen.

Index (Standard ``~/Library/Application Support/KiraBridge/logicgen/catalog.sqlite``):
Tabelle ``files`` mit (path, root, size, mtime_ns, inode, dev, kind, content_key, info).
Ein Rescan liest nur Dateien neu, deren (size, mtime_ns, inode) sich geändert hat; verschobene
Dateien (gleiches dev/inode/size/mtime an neuem Pfad) übernehmen den alten Inhalt ohne
Neulesen; verschwundene Pfade werden entfernt.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
import zlib
from dataclasses import dataclass, field
from typing import Any, Iterable

from . import audioinfo, exs, patchfile, plugin_controls, plugins


def _cst_module_available() -> bool:
    try:
        from . import cst  # noqa: F401

        return hasattr(cst, "read_channel_strip")
    except Exception:  # noqa: BLE001
        return False


# Mit verfügbarem cst-Modul (Team "Format") werden .cst/.patch neu gelesen (+100).
_CST_BONUS = 100 if _cst_module_available() else 0

PARSER_VERSION = {
    "exs": 5,
    "cst": 3 + _CST_BONUS,
    "patch": 3 + _CST_BONUS,
    "pst": 1,
    "acp": 1,
    "aupreset": 1,
    "sample": 2,
    "ir": 2,
    "package": 1,
    "ultrabeat": 1,
}

HOME = os.path.expanduser("~")
DEFAULT_INDEX = os.path.join(HOME, "Library/Application Support/KiraBridge/logicgen/catalog.sqlite")


@dataclass(frozen=True)
class Root:
    root_id: str
    base: str
    subdirs: tuple[str, ...]
    origin: str
    priority: int


DEFAULT_ROOTS: tuple[Root, ...] = (
    Root(
        "library_bundle",
        os.path.join(HOME, "Music/Logic Pro Library.bundle"),
        (
            "Patches",
            "Channel Strip Settings",
            "Plug-In Settings",
            "Samples",
            "Impulse Responses",
            "Application Support/Package Definitions",
        ),
        "Logic Pro Library.bundle (~/Music)",
        0,
    ),
    Root(
        "logic_app_support",
        "/Library/Application Support/Logic",
        (
            "Channel Strip Settings",
            "Plug-In Settings",
            "Sampler Instruments",
            "EXS Factory Samples",
            "Samples",
            "Alchemy Samples",
            "Ultrabeat Samples",
        ),
        "/Library/Application Support/Logic",
        1,
    ),
    Root(
        "audio_music_apps",
        os.path.join(HOME, "Music/Audio Music Apps"),
        (
            "Patches",
            "Channel Strip Settings",
            "Plug-In Settings",
            "Sampler Instruments",
            "Samples",
            "Alchemy Samples",
        ),
        "~/Music/Audio Music Apps (Benutzer)",
        2,
    ),
    Root(
        "logic_app_factory",
        os.path.join(plugins.LOGIC_APP, plugins.APP_PLUGIN_SETTINGS),
        ("",),
        "Logic Pro.app Werks-Presets (Plug-In Settings)",
        3,
    ),
)

AUDIO_EXT = {".wav", ".aif", ".aiff", ".aifc", ".caf", ".sdir", ".aaz"}
SAMPLE_DIR_HINTS = ("Samples", "EXS Factory Samples", "Alchemy Samples", "Impulse Responses")
SMALL_HASH_LIMIT = 4 * 1024 * 1024


def internal_devices() -> set[int]:
    devs = set()
    for p in ("/", "/System/Volumes/Data", HOME, "/Library", "/Applications"):
        try:
            devs.add(os.stat(p).st_dev)
        except OSError:
            pass
    return devs


def classify(name: str, rel_dir: str) -> str | None:
    low = name.lower()
    ext = os.path.splitext(low)[1]
    if ext == ".patch":
        return "patch"
    if ext == ".cst":
        return "cst"
    if ext == ".exs":
        return "exs"
    if ext == ".pst":
        return "pst"
    if ext == ".acp":
        return "acp"
    if ext == ".aupreset":
        return "aupreset"
    if ext == ".ubs":
        return "ultrabeat"
    if ext == ".plist" and "Package Definitions" in rel_dir:
        return "package"
    if ext in AUDIO_EXT:
        return "ir" if rel_dir.startswith("Impulse Responses") or ext == ".sdir" else "sample"
    if (
        ext == ""
        and not low.startswith(".")
        and any(rel_dir.startswith(h) for h in SAMPLE_DIR_HINTS)
    ):
        return "sample"  # Logic-Samples liegen teils ohne Endung vor (Inhalt wird erkannt)
    return None


def _sha1_file(path: str) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha1_patch(path: str) -> str:
    h = hashlib.sha1()
    for fn in sorted(os.listdir(path)):
        p = os.path.join(path, fn)
        if os.path.isfile(p) and not fn.startswith("."):
            h.update(fn.encode())
            h.update(_sha1_file(p).encode())
    return h.hexdigest()


def partial_hash(path: str, size: int) -> str:
    """Größe + SHA-1 der ersten und letzten 64 KiB (für große Samples)."""
    h = hashlib.sha1(str(size).encode())
    with open(path, "rb") as f:
        h.update(f.read(65536))
        if size > 131072:
            f.seek(size - 65536)
            h.update(f.read(65536))
    return "p:" + h.hexdigest()


@dataclass
class ScanStats:
    started: float = 0.0
    seconds: float = 0.0
    walked: int = 0
    reused: int = 0
    reused_moved: int = 0
    parsed: int = 0
    removed: int = 0
    by_kind: dict[str, int] = field(default_factory=dict)
    skipped_external: list[str] = field(default_factory=list)
    skipped_symlink: list[str] = field(default_factory=list)
    missing_roots: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        d = dict(self.__dict__)
        d["skipped_external"] = self.skipped_external[:200]
        d["skipped_symlink"] = self.skipped_symlink[:200]
        d["errors"] = self.errors[:200]
        return d


SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
  path TEXT PRIMARY KEY, root TEXT, rel TEXT, size INTEGER, mtime_ns INTEGER, inode INTEGER,
  dev INTEGER, kind TEXT, parser INTEGER, content_key TEXT, info TEXT, scanned_at REAL
);
CREATE INDEX IF NOT EXISTS files_kind ON files(kind);
CREATE INDEX IF NOT EXISTS files_inode ON files(dev, inode);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS verified (
  id TEXT, kind TEXT, evidence TEXT, at TEXT, PRIMARY KEY (id, kind)
);
"""


def open_index(index_path: str | None) -> sqlite3.Connection:
    path = index_path or DEFAULT_INDEX
    if path != ":memory:":
        os.makedirs(os.path.dirname(path), exist_ok=True)
    con = sqlite3.connect(path, check_same_thread=False)
    con.executescript(SCHEMA)
    return con


def resolve_roots(roots: Iterable[Root] | None, extra_roots: Iterable[str] = ()) -> list[Root]:
    out = list(roots if roots is not None else DEFAULT_ROOTS)
    for i, p in enumerate(extra_roots or ()):
        p = os.path.abspath(os.path.expanduser(str(p)))
        out.append(Root(f"extra_{i}:{os.path.basename(p)}", p, ("",), f"Zusatzordner {p}", 10 + i))
    return out


def encode_info(kind: str, info: dict[str, Any]) -> str | bytes:
    """JSON; große EXS-Zonentabellen zlib-komprimiert als BLOB."""
    text = json.dumps(info, ensure_ascii=False, default=str, separators=(",", ":"))
    if kind == "exs" and len(text) > 4096:
        return zlib.compress(text.encode("utf-8"), 6)
    return text


def decode_info(raw: str | bytes | None) -> dict[str, Any]:
    if not raw:
        return {}
    if isinstance(raw, bytes):
        raw = zlib.decompress(raw).decode("utf-8")
    return json.loads(raw)


def _walk(root: Root, devs: set[int], stats: ScanStats):
    """Liefert (path, rel, kind, stat, is_patch_dir). Folgt keinen Symlinks."""
    for sub in root.subdirs:
        start = os.path.join(root.base, sub) if sub else root.base
        if os.path.islink(start):
            stats.skipped_symlink.append(start)
            continue
        try:
            st = os.stat(start)
        except OSError:
            stats.missing_roots.append(start)
            continue
        if st.st_dev not in devs:
            stats.skipped_external.append(start)
            continue
        stack = [start]
        while stack:
            d = stack.pop()
            try:
                it = list(os.scandir(d))
            except OSError as exc:
                stats.errors.append(f"{d}: {exc}")
                continue
            for e in it:
                if e.name.startswith("."):
                    continue
                if e.is_symlink():
                    try:
                        tst = os.stat(e.path)
                        (
                            stats.skipped_external
                            if tst.st_dev not in devs
                            else stats.skipped_symlink
                        ).append(e.path)
                    except OSError:
                        stats.skipped_symlink.append(e.path)
                    continue
                rel = os.path.relpath(e.path, root.base)
                rel_dir = os.path.dirname(rel)
                try:
                    if e.is_dir(follow_symlinks=False):
                        est = e.stat(follow_symlinks=False)
                        if est.st_dev not in devs:
                            stats.skipped_external.append(e.path)
                            continue
                        if e.name.lower().endswith(".patch"):
                            yield e.path, rel, "patch", est
                        elif e.name.lower().endswith(".logicx") or e.name.lower().endswith(".app"):
                            continue
                        else:
                            stack.append(e.path)
                        continue
                    kind = classify(
                        e.name,
                        rel_dir if root.root_id != "logic_app_factory" else "Plug-In Settings",
                    )
                    if kind is None:
                        continue
                    yield e.path, rel, kind, e.stat(follow_symlinks=False)
                except OSError as exc:
                    stats.errors.append(f"{e.path}: {exc}")


_AUDIO_REF = re.compile(r"\.(wav|aif|aiff|caf|aaz|sdir)$", re.I)


def read_acp(path: str) -> dict[str, Any]:
    """Alchemy-Preset (.acp, Text "Schlüssel = Wert"): Name, Version, Datei-Verweise."""
    info: dict[str, Any] = {"preset_name": None, "version": None, "product": None, "file_refs": []}
    try:
        with open(path, "rb") as f:
            text = f.read(4 * 1024 * 1024).decode("utf-8", errors="replace")
    except OSError as exc:
        return {"error": str(exc)}
    if "<alchemypreset>" not in text[:200]:
        info["error"] = "kein <alchemypreset>-Kopf"
    for line in text.splitlines():
        k, sep, v = line.partition(" = ")
        if not sep:
            continue
        k, v = k.strip(), v.strip()
        if k == "Name" and info["preset_name"] is None:
            info["preset_name"] = v
        elif k == "Version" and info["version"] is None:
            info["version"] = v
        elif k == "Product" and info["product"] is None:
            info["product"] = v
        elif _AUDIO_REF.search(v) and v not in info["file_refs"]:
            info["file_refs"].append(v)
    return info


def _parse(
    path: str, kind: str, size: int, known_plugins: set[str]
) -> tuple[str | None, dict[str, Any]]:
    """(content_key, info) für eine Datei. Liest Samples nur im Header."""
    if kind == "patch":
        info = patchfile.read_patch(path, known_plugins)
        return _sha1_patch(path), info
    if kind in ("sample", "ir"):
        info = audioinfo.read_audio_info(path)
        info.pop("path", None)
        return None, info  # Inhaltsschlüssel nur bei Namens-/Größenkollision (siehe dedupe)
    key = _sha1_file(path) if size <= SMALL_HASH_LIMIT else partial_hash(path, size)
    if kind == "exs":
        try:
            # Zonen vollständig, aber kompakt (Spaltentabelle); Abgeleitetes beim Laden
            info = exs.pack_info(exs.parse_exs(path))
        except (OSError, exs.ExsError) as exc:
            info = {"error": f"EXS nicht lesbar: {exc}"}
        return key, info
    if kind == "cst":
        return key, patchfile.read_cst(path, known_plugins)
    if kind == "pst":
        return key, {"pst": True}
    if kind == "acp":
        return key, read_acp(path)
    if kind == "aupreset":
        return key, plugins.read_aupreset(path)
    if kind == "package":
        try:
            import plistlib

            with open(path, "rb") as f:
                pl = plistlib.load(f)
            return key, {
                k: pl.get(k)
                for k in ("Bundle Identifier", "Bundle Name", "PackageVersion", "InstalledSize")
                if k in pl
            }
        except Exception as exc:  # noqa: BLE001
            return key, {"error": str(exc)}
    return key, {}


def scan(
    roots: Iterable[Root] | None = None,
    extra_roots: Iterable[str] = (),
    index_path: str | None = None,
    full: bool = False,
    progress=None,
) -> tuple[sqlite3.Connection, ScanStats, list[Root]]:
    stats = ScanStats(started=time.time())
    t0 = time.monotonic()
    rlist = resolve_roots(roots, extra_roots)
    con = open_index(index_path)
    devs = internal_devices()
    known_plugins = (
        plugin_controls.documented_plugin_names()
        | {p["name"] for p in plugins.logic_internal_plugins()}
        | {"EXS24", "Sampler"}
    )
    old = {
        r[0]: r[1:]
        for r in con.execute(
            "SELECT path, size, mtime_ns, inode, dev, kind, parser, content_key FROM files"
        )
    }
    by_inode: dict[tuple[int, int, int, int], str] = {
        (v[3], v[2], v[0], v[1]): p for p, v in old.items()
    }
    seen: set[str] = set()
    batch: list[tuple] = []

    def flush():
        if batch:
            con.executemany(
                "INSERT OR REPLACE INTO files(path, root, rel, size, mtime_ns, inode, dev, kind,"
                " parser,"
                " content_key, info, scanned_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                batch,
            )
            con.commit()
            batch.clear()

    for root in rlist:
        for path, rel, kind, st in _walk(root, devs, stats):
            if path in seen:
                continue
            seen.add(path)
            stats.walked += 1
            stats.by_kind[kind] = stats.by_kind.get(kind, 0) + 1
            size, mtime = st.st_size, st.st_mtime_ns
            if kind == "patch":
                size, mtime = patchfile.patch_stat(path)
            pv = PARSER_VERSION.get(kind, 1)
            prev = old.get(path)
            if (
                not full
                and prev
                and prev[0] == size
                and prev[1] == mtime
                and prev[2] == st.st_ino
                and prev[4] == kind
                and prev[5] == pv
            ):
                stats.reused += 1
                con.execute(
                    "UPDATE files SET root=?, rel=? WHERE path=?", (root.root_id, rel, path)
                )
                continue
            moved_from = None if full else by_inode.get((st.st_dev, st.st_ino, size, mtime))
            if (
                moved_from
                and moved_from != path
                and moved_from not in seen
                and old[moved_from][5] == pv
            ):
                row = con.execute(
                    "SELECT content_key, info FROM files WHERE path=?", (moved_from,)
                ).fetchone()
                if row:
                    stats.reused_moved += 1
                    batch.append(
                        (
                            path,
                            root.root_id,
                            rel,
                            size,
                            mtime,
                            st.st_ino,
                            st.st_dev,
                            kind,
                            pv,
                            row[0],
                            row[1],
                            time.time(),
                        )
                    )
                    if len(batch) >= 500:
                        flush()
                    continue
            try:
                key, info = _parse(path, kind, size, known_plugins)
            except Exception as exc:  # noqa: BLE001 - Fehler je Datei festhalten, Scan fortsetzen
                key, info = None, {"error": f"{type(exc).__name__}: {exc}"}
                stats.errors.append(f"{path}: {exc}")
            stats.parsed += 1
            batch.append(
                (
                    path,
                    root.root_id,
                    rel,
                    size,
                    mtime,
                    st.st_ino,
                    st.st_dev,
                    kind,
                    pv,
                    key,
                    encode_info(kind, info),
                    time.time(),
                )
            )
            if len(batch) >= 500:
                flush()
            if progress and stats.parsed % 2000 == 0:
                progress(stats)
    flush()
    gone = [p for p in old if p not in seen]
    # Nur Pfade unter gescannten Wurzeln entfernen
    bases = [r.base for r in rlist]
    gone = [p for p in gone if any(p.startswith(b + os.sep) or p == b for b in bases)]
    con.executemany("DELETE FROM files WHERE path=?", [(p,) for p in gone])
    stats.removed = len(gone)
    _dedupe_samples(con)
    con.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES ('last_scan', ?)",
        (json.dumps({"at": time.time(), "roots": [r.__dict__ for r in rlist]}),),
    )
    con.commit()
    if stats.parsed + stats.removed > 2000:
        con.execute("VACUUM")  # Platz nach größeren Änderungen freigeben
    stats.seconds = round(time.monotonic() - t0, 2)
    return con, stats, rlist


def _dedupe_samples(con: sqlite3.Connection) -> None:
    """Teil-Hash nur für Samples mit gleichem Namen und gleicher Größe (Kopien erkennen).

    Einzelstücke erhalten den Schlüssel ``u:<pfad>``; sobald eine zweite Datei mit gleichem
    Namen und gleicher Größe auftaucht, bekommen alle Gruppenmitglieder einen Teil-Hash.
    """
    rows = con.execute(
        "SELECT path, size, content_key FROM files WHERE kind IN ('sample','ir')"
    ).fetchall()
    groups: dict[tuple[str, int], list[tuple[str, str | None]]] = {}
    for path, size, key in rows:
        groups.setdefault((os.path.basename(path).lower(), size), []).append((path, key))
    upd = []
    for (_name, size), members in groups.items():
        if len(members) == 1:
            path, key = members[0]
            if key is None or not key.startswith("u:"):
                upd.append((f"u:{path}", path))
            continue
        for path, key in members:
            if key and key.startswith("p:"):
                continue
            try:
                upd.append((partial_hash(path, size), path))
            except OSError:
                upd.append((f"u:{path}", path))
    con.executemany("UPDATE files SET content_key=? WHERE path=?", upd)
    con.commit()
