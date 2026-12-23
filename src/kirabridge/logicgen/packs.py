"""Read-only Apple factory Sound Library metadata, never download/install media."""

from __future__ import annotations

import plistlib
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from functools import cached_property, lru_cache
from pathlib import Path, PurePosixPath
from typing import Any

LEGACY_CATALOG = "logicpro1120"
LEGACY_ROOTS = (
    "/Library/Application Support/Logic",
    "/Library/Application Support/GarageBand",
    "/Library/Audio/Apple Loops/Apple",
)
CACHE = Path.home() / "Library/Caches/Logic/ContentDownload"
MAX_METADATA = 64 * 1024 * 1024
ID = re.compile(r"[A-Za-z0-9._-]{1,200}")


def _plist(path: Path) -> dict:
    try:
        if path.resolve() != path or path.stat().st_size > MAX_METADATA:
            return {}
        with path.open("rb") as source:
            data = plistlib.loads(source.read(MAX_METADATA + 1))
        return data if isinstance(data, dict) else {}
    except (OSError, RuntimeError, ValueError, plistlib.InvalidFileException):
        return {}


def modern_manifest(data: dict) -> dict:
    """Whitelist fields from Apple package definitions for the local index."""
    out = {
        k: data[k]
        for k in (
            "Bundle Identifier",
            "Bundle Name",
            "PackageVersion",
            "InstalledSize",
            "DownloadSize",
            "MinimumAppVersion",
            "Revision",
            "Build",
        )
        if isinstance(data.get(k), (str, int, float))
    }
    file_checks = data.get("FileChecks")
    if isinstance(file_checks, list):
        out["FileChecks"] = [p for p in file_checks if isinstance(p, str)]
    return out


def _pkgutil(*args: str) -> bytes:
    if sys.platform != "darwin":
        return b""
    try:
        call = subprocess.run(
            ["/usr/sbin/pkgutil", *args], check=True, capture_output=True, timeout=5
        )
        return call.stdout if len(call.stdout) <= MAX_METADATA else b""
    except (OSError, subprocess.SubprocessError):
        return b""


def _receipt_version(package_id: str) -> str | None:
    if not package_id.startswith("com.apple.pkg.") or not ID.fullmatch(package_id):
        return None
    try:
        r = plistlib.loads(_pkgutil("--pkg-info-plist", package_id))
    except (ValueError, plistlib.InvalidFileException):
        return None
    version = r.get("pkg-version")
    if r.get("pkgid") != package_id:
        return None
    return str(version) if isinstance(version, (str, int, float)) else None


def _version(value: Any) -> tuple[int, ...] | None:
    value = str(value)
    if not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,9}){0,7}", value):
        return None
    parts = tuple(map(int, value.split(".")))
    return parts + (0,) * (8 - len(parts))


def _version_update(entries: list[dict], installed_ids: set[str]) -> dict:
    comparable = []
    attempts = 0
    for package in entries:
        package_id = str(package.get("PackageID") or "")
        if package_id not in installed_ids:
            continue
        if attempts >= 16:
            break
        attempts += 1
        local = _version(_receipt_version(package_id))
        offered = _version(package.get("PackageVersion"))
        if local is not None and offered is not None and not package.get("NeverUpdateLegacy"):
            comparable.append(local < offered)
    state = (
        "newer_version_in_catalog"
        if any(comparable)
        else "catalog_versions_match_or_older"
        if comparable and len(comparable) == len(entries)
        else "unknown"
    )
    return {"state": state, "receipt_comparisons": len(comparable)}


def _localized(row: dict) -> dict:
    rows = row.get("_LOCALIZABLE_")
    return rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}


class ApplePacks:
    def __init__(self, modern, bundle, app, cache, indexed=None):
        self.bundle: Path | None = Path(bundle) if bundle else None
        self.indexed = indexed
        self.rows: dict[str, dict] = {}
        for data in modern:
            apple_id = data.get("Bundle Identifier")
            name = data.get("Bundle Name")
            if (
                not isinstance(apple_id, str)
                or not ID.fullmatch(apple_id)
                or not isinstance(name, str)
            ):
                continue
            self.rows["sound_pack:bundle:" + apple_id] = {
                "name": name,
                "apple_id": apple_id,
                "source": "library_bundle_definition",
                "manifest": data,
            }

        self.legacy_db: Path | None = None
        self.legacy_dbinfo: dict[str, str] = {}
        cache = Path(cache)
        app_catalog = Path(app) / "Contents" / "Resources" / (LEGACY_CATALOG + ".plist")
        cached = _plist(cache / LEGACY_CATALOG)
        database = cache / (LEGACY_CATALOG + "_PackageContents.db")
        if cached and (dbinfo := _matching_db(database, cached)):
            legacy = cached
            self.legacy_db = database
            self.legacy_dbinfo = dbinfo
            source = "apple_cached_legacy_catalog"
        else:
            legacy = _plist(app_catalog)
            source = "apple_app_legacy_catalog"
        self.packages = legacy.get("Packages") or {}
        self.legacy_config = legacy.get("ConfigVersion")
        collections = legacy.get("Content") or {}
        if not isinstance(collections, dict) or not isinstance(self.packages, dict):
            return
        for category in collections.get("en") or []:
            group = category.get("Name") if isinstance(category, dict) else None
            if group not in {
                "SoundPacks",
                "Producer Packs",
                "Alchemy",
                "DrumKits",
                "OrchestralInstruments",
                "WorldInstruments",
            }:
                continue
            self._read_collections(category, group, source)

    def _read_collections(self, parent: dict, family: str, source: str, depth: int = 0):
        children = parent.get("SubContent")
        if depth >= 8 or not isinstance(children, list):
            return
        for row in children:
            if not isinstance(row, dict):
                continue
            apple_id = row.get("Name")
            name = _localized(row).get("DisplayName") or apple_id
            members = row.get("Packages")
            if not isinstance(apple_id, str) or not apple_id or not isinstance(name, str):
                continue
            if (
                isinstance(members, list)
                and members
                and all(isinstance(p, str) and p in self.packages for p in members)
            ):
                self.rows.setdefault(
                    "sound_pack:legacy:" + apple_id,
                    {
                        "name": name,
                        "apple_id": apple_id,
                        "source": source,
                        "category": family,
                        "component_ids": list(dict.fromkeys(members)),
                    },
                )
            self._read_collections(row, f"{family}/{apple_id}", source, depth + 1)

    def _checks(self, row: dict) -> list[Path | None]:
        if "manifest" in row:
            return [self._bundle_path(p) for p in row["manifest"].get("FileChecks", ())]
        return [_legacy_path(self.packages[p].get("FileCheck")) for p in row["component_ids"]]

    def _bundle_path(self, rel: str) -> Path | None:
        p = PurePosixPath(rel)
        if not self.bundle or not p.parts or p.is_absolute() or ".." in p.parts or "\x00" in rel:
            return None
        return self.bundle.joinpath(*p.parts)

    @cached_property
    def receipt_ids(self) -> set[str]:
        return set(_pkgutil("--pkgs").decode("utf-8", errors="replace").splitlines())

    def entry(
        self, catalog_id: str, *, detailed: bool = False, verify: bool = False, visible=None
    ) -> dict | None:
        row = self.rows.get(catalog_id)
        if row is None:
            return None
        checks = self._checks(row)
        allowed = [p for p in checks if p and (visible is None or visible(str(p)))]
        present = None
        if detailed or verify:
            present = sum(_present(path) for path in allowed)
        elif self.indexed is not None:
            present = sum(str(path) in self.indexed for path in allowed)
        if checks and not allowed and visible is not None:
            present = None
        manifest = row.get("manifest", {})
        packages = [self.packages[p] for p in row.get("component_ids", [])]
        state = "unknown"
        if present:
            state = "listed_checks_present" if present == len(checks) else "some_checks_present"
        result = {
            "id": catalog_id,
            "name": row["name"],
            "kind": "sound_pack",
            "family": row.get("category"),
            "apple_id": row["apple_id"],
            "offer": {"catalogued": True, "source": row["source"], "currently_downloadable": None},
            "availability": {
                "state": state,
                "listed_checks": len(checks),
                "checks_present": present,
                "evidence": "path_checks"
                if detailed or verify
                else "index_snapshot"
                if self.indexed is not None
                else None,
                "installed": None,
                "loaded_in_logic": False,
            },
            "update": _version_update(packages, self.receipt_ids)
            if detailed and packages and (visible is None or len(allowed) == len(checks))
            else {"state": "unknown", "receipt_comparisons": 0},
            "download_bytes": manifest.get("DownloadSize"),
            "minimum_app_version": manifest.get("MinimumAppVersion"),
            "catalog_version": manifest.get("PackageVersion") if manifest else self.legacy_config,
        }
        if detailed:
            result["membership"] = self.members(catalog_id, visible=visible)
        return result

    def members(self, catalog_id: str, *, visible=None) -> dict:
        row = self.rows[catalog_id]
        if "manifest" in row:
            paths = [p for p in self._checks(row) if p]
            return {
                "source": "apple_file_checks" if paths else None,
                "known_members": len(paths) if paths else None,
                "examples": [
                    {
                        "name": p.name,
                        "found_locally": _present(p)
                        if visible is None or visible(str(p))
                        else None,
                    }
                    for p in paths[:12]
                ],
            }
        db = self.legacy_db
        ids = row["component_ids"]
        if not db or not ids:
            return {"source": None, "known_members": None, "examples": []}
        query = """
            FROM assets JOIN packages USING(packageId)
            WHERE packages.packageName IN (%s)
        """ % ",".join("?" for _ in ids)
        try:
            with closing(_read_db(db)) as con:
                count = con.execute("SELECT COUNT(DISTINCT path) " + query, ids).fetchone()[0]
                paths = con.execute(
                    "SELECT DISTINCT path " + query + " ORDER BY path LIMIT 12", ids
                ).fetchall()
        except (OSError, sqlite3.Error):
            return {"source": None, "known_members": None, "examples": []}
        paths = [p for (r,) in paths if isinstance(r, str) and (p := _legacy_path(r[::-1]))]
        return {
            "source": "apple_cached_legacy_membership",
            "source_version": self.legacy_dbinfo.get("version"),
            "known_members": count,
            "examples": [
                {
                    "name": p.name,
                    "found_locally": _present(p) if visible is None or visible(str(p)) else None,
                }
                for p in paths
            ],
        }

    @cached_property
    def _modern_member_names(self) -> dict[str, set[str]]:
        names: dict[str, set[str]] = {}
        for key, row in self.rows.items():
            if "manifest" not in row:
                continue
            for path in self._checks(row):
                if path:
                    names.setdefault(path.name.casefold(), set()).add(key)
                    names.setdefault(path.stem.casefold(), set()).add(key)
        return names

    def _legacy_member_names(self, query: str) -> set[str]:
        if not self.legacy_db or "/" in query or len(query) > 160:
            return set()
        filenames = (
            [query]
            if PurePosixPath(query).suffix
            else [
                query + ext
                for ext in (
                    ".patch",
                    ".cst",
                    ".exs",
                    ".acp",
                    ".pst",
                    ".caf",
                    ".wav",
                    ".aif",
                    ".aiff",
                    ".aupreset",
                )
            ]
        )
        prefixes = [(name[::-1] + "/") for name in filenames]
        filters = " OR ".join("lower(substr(assets.path,1,?)) = ?" for _ in prefixes)
        args = [v for pref in prefixes for v in (len(pref), pref)]
        try:
            with closing(_read_db(self.legacy_db)) as con:
                rows = con.execute(
                    "SELECT DISTINCT packages.packageName FROM assets "
                    "JOIN packages USING(packageId) "
                    "WHERE " + filters,
                    args,
                ).fetchall()
        except (OSError, sqlite3.Error):
            return set()
        candidates = {name for (name,) in rows}
        return {
            key
            for key, row in self.rows.items()
            if candidates.intersection(row.get("component_ids", []))
        }

    def search(self, query="", family=None, limit=20, offset=0, *, visible=None) -> list[dict]:
        q = query.casefold().strip()
        tokens = q.split()
        group = (family or "").casefold()
        direct = [
            (key, r, "pack_name")
            for key, r in self.rows.items()
            if all(t in (r["name"] + " " + r["apple_id"]).casefold() for t in tokens)
        ]
        matches = direct
        if q and not direct:
            exact = self._modern_member_names.get(q, set()) | self._legacy_member_names(q)
            matches = [(key, self.rows[key], "exact_member_name") for key in exact]
        matches = [
            item
            for item in matches
            if not group or group in (item[1].get("category") or "").casefold()
        ]
        matches.sort(key=lambda i: ("manifest" not in i[1], i[1]["name"].casefold(), i[0]))
        return [
            {**self.entry(key, visible=visible), "matches_by": reason}
            for key, _, reason in matches[offset : offset + limit]
        ]

    def alternatives(self, target: dict, limit: int, *, visible=None) -> list[dict]:
        family = target.get("family")
        if not family:
            return []
        out = []
        for key, data in self.rows.items():
            if key == target["id"] or data.get("category") != family:
                continue
            row = self.entry(key, verify=True, visible=visible)
            if row["availability"]["state"] == "listed_checks_present":
                out.append(row)
                if len(out) >= limit:
                    break
        return out


def _stamp(path: Path) -> tuple[str, int, int]:
    try:
        st = path.stat()
        return str(path), st.st_mtime_ns, st.st_size
    except OSError:
        return str(path), 0, 0


@lru_cache(maxsize=2)
def _load_fast(bundle: str, app: str, cache: str, stamp) -> ApplePacks:
    system = Path(bundle) / "Application Support" / "Package Definitions"
    manifests = (modern_manifest(_plist(path)) for path in sorted(system.glob("ml_*.plist")))
    return ApplePacks(manifests, bundle, app, cache)


def fast_packs(bundle: str, app: str, cache: Path | None = None) -> ApplePacks:
    """Small Apple metadata pass available even when the asset index is still building."""
    cache = cache or CACHE
    directory = Path(bundle) / "Application Support" / "Package Definitions"
    sources = [
        directory,
        *sorted(directory.glob("ml_*.plist")),
        cache / LEGACY_CATALOG,
        cache / (LEGACY_CATALOG + "_PackageContents.db"),
        Path(app) / "Contents" / "Resources" / (LEGACY_CATALOG + ".plist"),
    ]
    return _load_fast(bundle, app, str(cache), tuple(map(_stamp, sources)))


def _legacy_path(raw: Any) -> Path | None:
    if not isinstance(raw, str) or "\x00" in raw:
        return None
    path = Path(raw)
    if ".." in path.parts or not path.is_absolute():
        return None
    return path if any(path.is_relative_to(root) for root in LEGACY_ROOTS) else None


def _present(path: Path | None) -> bool:
    try:
        return bool(path and path.resolve() == path and path.exists())
    except (OSError, RuntimeError):
        return False


def _read_db(path: Path) -> sqlite3.Connection:
    if path.resolve() != path or path.stat().st_size > MAX_METADATA:
        raise OSError("Unzulässige lokale Apple-Metadatenbank")
    con = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    con.execute("PRAGMA trusted_schema=OFF")
    return con


def _matching_db(path: Path, catalog: dict) -> dict:
    try:
        with closing(_read_db(path)) as con:
            tables = dict(con.execute("SELECT name,type FROM sqlite_master"))
            if any(tables.get(t) != "table" for t in ("assets", "packages", "dbinfo")):
                return {}
            required = {"assets": {"packageId", "path"}, "packages": {"packageId", "packageName"}}
            for table, names in required.items():
                if not names <= {r[1] for r in con.execute(f"PRAGMA table_info({table})")}:
                    return {}
            info = dict(con.execute("SELECT type,value FROM dbinfo"))
            if info.get("plist") != LEGACY_CATALOG + ".plist":
                return {}
            actual = {name for (name,) in con.execute("SELECT packageName FROM packages")}
            return info if actual and actual == set(catalog.get("Packages") or {}) else {}
    except (OSError, RuntimeError, sqlite3.Error, ValueError, TypeError):
        return {}
