"""Read the optional installed Atlas contract API and a device-local discovery delta.

Never import modules from card sources. The local delta selects known expressions
and warnings only. Neither card execution nor routing uses it.
"""

import importlib
import json
from functools import lru_cache
from pathlib import Path

from . import runtime

_LIMIT = 4_000_000


@lru_cache(maxsize=1)
def implementation():
    try:
        if runtime._package_root(runtime.ATLAS, "atlas"):
            return importlib.import_module(f"{runtime.ATLAS}.refinement")
    except (ImportError, ValueError, OSError):
        pass
    return None


def stamp(root):
    path = Path(root) / "evolution.json"
    try:
        st = path.stat()
        if st.st_size <= _LIMIT and not path.is_symlink() and path.is_file():
            return path, st.st_dev, st.st_ino, st.st_ctime_ns, st.st_mtime_ns, st.st_size
    except OSError:
        pass
    return None


def read(version, *, strict=False):
    try:
        return _read(version)
    except OSError:
        # A failed read must never become the cached result for this stamp.
        if strict:
            raise
        return {}


@lru_cache(maxsize=8)
def _read(version):
    if not version:
        return {}
    try:
        with version[0].open("rb") as stream:
            raw = stream.read(_LIMIT + 1)
        if len(raw) > _LIMIT or stamp(version[0].parent) != version:
            return {}
        data = json.loads(raw)
        if data.get("format") == "kb-discovery-delta/1" and isinstance(data.get("changes"), dict):
            return data["changes"]
    except (ValueError, TypeError, RecursionError, AttributeError):
        pass
    return {}


def project(changes, *, item=None, doc=None, entry=None):
    """The contract is advisory, even if the package is verified."""
    api = implementation()
    if api is None:
        return {}
    try:
        row = api.website(entry) if entry is not None else api.desktop(item, doc)
        labels, warnings = api.overlay(row, changes)
        patch = changes.get(row["key"])
        hints = {}
        if isinstance(patch, dict) and patch.get("binding") == row["binding"]:
            known = row["contract"].get("steps", []) if entry else row["source"]["routes"]
            for name in ("open_steps", "segment_review"):
                steps = patch.get(name)
                if (
                    isinstance(steps, list)
                    and 0 < len(steps) <= 16
                    and all(isinstance(s, str) and s in known for s in steps)
                ):
                    hints[name] = sorted(set(steps))
        return {
            "advice": {
                "format": row["format"],
                "binding": row["binding"],
                "contract": row["contract"],
                "discovery_terms": labels,
                "review": warnings,
                **({"navigation_hints": hints} if hints else {}),
            }
        }
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError):
        return {}


def enrich(changes, key, **source):
    if key not in changes:
        return []
    return project(changes, **source).get("advice", {}).get("discovery_terms", [])
