"""Logic-Patches (.patch-Bundle) und Kanalzug-Verweise, nur Lesen.

Ein .patch ist ein Ordner mit ``data.plist`` (Liste ``channels``; je Kanal ``Filename`` auf
eine .cst im Bundle, z. B. ``#Root.cst``, sowie Sends/Aux-Tags), optional
``com.apple.musicapps.tags.plist`` (Soundpack, Inhaltstyp) und
``com.apple.musicapps.metadata.plist``.

Für .cst gilt der Vertrag ``kirabridge.logicgen.cst.read_channel_strip``. Fehlt das Modul
oder scheitert es, extrahiert ``read_cst`` als Rückfall eingebettete Dateiverweise per
String-Suche (``source: "string-scan"``).
"""

from __future__ import annotations

import os
import plistlib
import re
from typing import Any

REF_EXT = (".exs", ".pst", ".aupreset", ".sdir", ".cst", ".patch", ".wav", ".aif", ".aiff", ".caf")
_TAGS = {"MELC", "PMAS", "1MAS", "GAME", "TSPP", "SDIR", "RDIR", "IRIR", "x8PL"}
_STR_RE = re.compile(rb"[\x20-\x7e\x80-\xff]{4,}")


def _load_plist(path: str) -> Any:
    try:
        with open(path, "rb") as f:
            return plistlib.load(f)
    except (OSError, plistlib.InvalidFileException, ValueError):
        return None


def _decode(b: bytes) -> str:
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        return b.decode("mac_roman", errors="replace")


def string_scan_cst(data: bytes, known_plugins: set[str] | None = None) -> dict[str, Any]:
    """Rückfall: Dateiverweise und bekannte Plug-in-Namen als Strings aus den .cst-Bytes."""
    refs: list[str] = []
    plugins: list[str] = []
    for m in _STR_RE.finditer(data):
        s = _decode(m.group(0)).strip("\x00 ")
        low = s.lower()
        for ext in REF_EXT:
            i = low.rfind(ext)
            if i > 0 and (i + len(ext) == len(low)):
                # Logic hängt 4-Zeichen-Kennungen wie "MELC", "PMAS", "1MAS" vor den Namen.
                if "/" in s:
                    s = s[s.index("/") :]
                else:
                    while len(s) > 4 and s[:4] in _TAGS:
                        s = s[4:]
                if s not in refs:
                    refs.append(s)
                break
        if known_plugins and s in known_plugins and s not in plugins:
            plugins.append(s)
    return {"refs": refs, "plugins_mentioned": plugins}


def read_cst(path: str, known_plugins: set[str] | None = None) -> dict[str, Any]:
    """Kanalzug lesen: bevorzugt über ``cst.read_channel_strip`` (Team "Format")."""
    out: dict[str, Any] = {
        "path": path,
        "source": None,
        "slots": [],
        "referenced_files": [],
        "error": None,
    }
    try:
        from kirabridge.logicgen.cst import read_channel_strip  # type: ignore
    except Exception:  # noqa: BLE001 - Modul fehlt (noch) -> Rückfall
        read_channel_strip = None
    if read_channel_strip is not None:
        try:
            cs = read_channel_strip(path)
            out["source"] = "cst-module"
            out["slots"] = list(cs.get("slots") or [])
            out["referenced_files"] = [str(p) for p in (cs.get("referenced_files") or [])]
            for k in ("instrument", "name", "warnings"):
                if k in cs:
                    out[k] = cs[k]
            return out
        except Exception as exc:  # noqa: BLE001 - Rückfall statt Abbruch, Fehler bleibt sichtbar
            out["cst_module_error"] = f"{type(exc).__name__}: {exc}"
    try:
        with open(path, "rb") as f:
            data = f.read(8 * 1024 * 1024)
    except OSError as exc:
        out["error"] = str(exc)
        return out
    scan = string_scan_cst(data, known_plugins)
    out["source"] = "string-scan"
    out["referenced_files"] = scan["refs"]
    out["plugins_mentioned"] = scan["plugins_mentioned"]
    return out


def read_patch(path: str, known_plugins: set[str] | None = None) -> dict[str, Any]:
    """Liest ein .patch-Bundle samt enthaltener Kanalzüge."""
    out: dict[str, Any] = {
        "path": path,
        "name": os.path.splitext(os.path.basename(path.rstrip("/")))[0],
        "channels": [],
        "soundpacks": [],
        "content_types": [],
        "metadata": {},
        "errors": [],
    }
    data = _load_plist(os.path.join(path, "data.plist"))
    if not isinstance(data, dict):
        out["errors"].append("data.plist fehlt oder ist nicht lesbar")
        data = {}
    tags = _load_plist(os.path.join(path, "com.apple.musicapps.tags.plist"))
    if isinstance(tags, dict):
        t = tags.get("MASKTagging") or {}
        out["soundpacks"] = [
            x.get("MASKTagLabel") for x in t.get("Soundpack", []) if isinstance(x, dict)
        ]
        out["content_types"] = [
            x.get("MASKTagLabel") for x in t.get("Content Type", []) if isinstance(x, dict)
        ]
    meta = _load_plist(os.path.join(path, "com.apple.musicapps.metadata.plist"))
    if isinstance(meta, dict):
        out["metadata"] = {
            str(k): v for k, v in meta.items() if isinstance(v, (str, int, float, bool))
        }
    for ch in data.get("channels", []) or []:
        if not isinstance(ch, dict):
            continue
        fn = ch.get("Filename")
        cpath = os.path.join(path, fn) if fn else None
        entry: dict[str, Any] = {
            "name": ch.get("Channel_name"),
            "root": bool(ch.get("Root")),
            "category": ch.get("Channel_chaStrCategory"),
            "cst_file": fn,
            "cst_exists": bool(cpath and os.path.isfile(cpath)),
            "sends": [
                {
                    "aux": s.get("auxTag"),
                    "volume": s.get("sendVolume"),
                    "muted": bool(s.get("sendIsMuted")),
                }
                for s in ch.get("Channel_sends", []) or []
                if isinstance(s, dict) and s.get("auxTag")
            ],
        }
        if cpath and entry["cst_exists"]:
            entry["cst"] = read_cst(cpath, known_plugins)
        elif fn:
            out["errors"].append(f"Kanalzug fehlt im Bundle: {fn}")
        out["channels"].append(entry)
    # Bundles ohne data.plist-Einträge: vorhandene .cst trotzdem lesen
    if not out["channels"]:
        try:
            for fn in sorted(os.listdir(path)):
                if fn.lower().endswith(".cst"):
                    out["channels"].append(
                        {
                            "name": None,
                            "root": fn.startswith("#Root"),
                            "category": None,
                            "cst_file": fn,
                            "cst_exists": True,
                            "sends": [],
                            "cst": read_cst(os.path.join(path, fn), known_plugins),
                        }
                    )
        except OSError as exc:
            out["errors"].append(str(exc))
    return out


def patch_stat(path: str) -> tuple[int, int]:
    """(Summe Größe, max mtime_ns) über die Dateien eines .patch-Bundles."""
    size = 0
    mt = 0
    try:
        st = os.stat(path)
        mt = st.st_mtime_ns
        for e in os.scandir(path):
            if e.is_file(follow_symlinks=False):
                s = e.stat(follow_symlinks=False)
                size += s.st_size
                mt = max(mt, s.st_mtime_ns)
    except OSError:
        pass
    return size, mt
