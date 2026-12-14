"""Load and validate the single machine-readable release version and source pins."""

from __future__ import annotations

import json
import re
from pathlib import Path

VERSION_FILE = Path(__file__).with_name("release-versions.json")
_HEX_SHA = re.compile(r"[0-9a-f]{40}")
_VERSION = re.compile(r"0\.\d+\.\d+(?:a|b|rc)\d+")
_REPOSITORIES = {"THREADDESK", "KIROS", "TOLLGATE"}


def load_release_versions(path: Path = VERSION_FILE) -> dict:
    """Return validated release values; malformed or incomplete sources fail closed."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"Cannot read release version source {path}") from error
    if not isinstance(value, dict) or set(value) != {"schema", "version", "repositories"}:
        raise ValueError("Release version source has an invalid shape")
    if value["schema"] != "kirabridge.release-versions.v1":
        raise ValueError("Unsupported release version schema")
    version = value["version"]
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        raise ValueError("Release version is invalid")
    repositories = value["repositories"]
    if not isinstance(repositories, dict) or set(repositories) != _REPOSITORIES:
        raise ValueError("Release repository pins are incomplete or unknown")
    if any(not isinstance(pin, str) or not _HEX_SHA.fullmatch(pin) for pin in repositories.values()):
        raise ValueError("Release repository pins must be full lowercase commit SHAs")
    return {"version": version, **repositories}
