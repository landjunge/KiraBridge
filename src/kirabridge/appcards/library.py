"""Local offline store: <data>/appcards/<platform>/<card id>/<version>.kbcard.

Only direct import exists, so no stored package is trusted: trust needs a signed catalog.
"""

import os
from pathlib import Path

from kirabridge.private_files import write_private

from . import package, schema


def _order(path: Path) -> int:
    return int(path.stem) if path.stem.isdigit() else 0


def add(root: Path, data: bytes) -> dict:
    """Validate in memory, then keep the exact bytes. A version never changes its content."""
    item = package.load(data)
    card = item["card"]
    folder = root / card["platform"] / schema.ident(card["id"], "id")
    target = folder / f"{card['version']}.kbcard"
    if target.exists():
        if target.read_bytes() != data:
            raise schema.CardError("this version already exists with different content")
        return {**item, "imported": False}
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = folder / f".{card['version']}.{os.getpid()}.tmp"
    try:
        write_private(temporary, data)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return {**item, "imported": True}


def cards(root: Path, platform: str):
    """Newest version per card; a damaged entry is reported, never silently skipped."""
    base = root / platform
    for folder in sorted(base.iterdir()) if base.is_dir() else []:
        versions = sorted(folder.glob("*.kbcard"), key=_order)
        if not versions:
            continue
        try:
            yield package.read(versions[-1])
        except (OSError, ValueError) as exc:
            yield {"error": f"{folder.name}: {exc}"}
